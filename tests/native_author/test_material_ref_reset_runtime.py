"""M005-RESET-RUN-C507 单值卡引用重置绑定的运行对照。

具名：*按 C507 只验单值卡引用重置绑定提交和解除对照。*

链条（与已签单值赋值运行入口同一套，只读复用）：

`set_reference_reset` 绑定 → 原生保存重开 → 升版替换快照 → `assemble_project`
→ `build_package` → `compiler.compile_package`（真实编译索引）
→ `initialize_match`（真实开局实例）→ `MatchRuntime.submit_invocation`。

要点（C507）：

- 只建**一条** `H.WRITE` `reset` 调用，参数取字段与操作，**不传 `value`**
  （`reset` 的取值来自字段声明的 `resets[调用 id]`）；
- 卡牌引用用**不同的默认与目标实例**，好看出"只改了接收实例"；
- 绑定后编译索引里**保留授权与调用键**，真实提交只改接收实例的字段；
- 用 `remove_reference_reset` 解除后**授权保留**，同一调用**不得**继续用旧目标，
  记录实际拒绝阶段与保值结果。

具名运行：
```powershell
./.venv/Scripts/python.exe -B -m unittest tests.native_author.test_material_ref_reset_runtime
```
"""
from __future__ import annotations

import copy
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
# **必须**含 ROOT：`inspect` 链里要 `from tools.compile_run_driver import ...`
sys.path[:0] = [str(ROOT), str(ROOT / "python"), str(ROOT / "tools")]
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from native_author import material_document as md              # noqa: E402
from native_author import material_ref_reset as mrreset        # noqa: E402
from native_author import rules_assembly as ra                 # noqa: E402
from native_author import rules_document as rd                 # noqa: E402

CARD_DEFINITION = "black"
FIELD = "buddy"
RESET_ID = "resetBuddy"
#: 接收实例（被重置的那张牌）与重置目标：**两者不同**才看得出只改接收实例
RECEIVER = "left"
DEFAULT_TARGET = "left"
BOUND_TARGET = "right"


def base_project() -> dict:
    """样例工程 + 一条 `H.WRITE` `reset` 调用（不传 value）。"""
    project = ra.load_sample_project()
    document = project["document"]
    document["invocations"] = list(document.get("invocations") or []) + [{
        "id": RESET_ID,
        "flowId": "main",
        "eventId": "qaFace",
        "receiverBinding": {"instanceId": RECEIVER, "kind": "material"},
        "methodBinding": {"methodId": "H.WRITE"},
        "parameters": {"fieldPath": FIELD, "operation": "reset"},
    }]
    for event in document.get("events") or []:
        if event.get("id") != "qaFace":
            continue
        segments = dict(event.get("segments") or {})
        result = list(segments.get("resultInvocationIds") or [])
        if RESET_ID not in result:
            result.append(RESET_ID)
        segments["resultInvocationIds"] = result
        event["segments"] = segments
    return project


def material_package(project: dict) -> dict:
    """内嵌快照 → 可保存物料包；加一个实例来源的单值卡引用。"""
    snapshot = copy.deepcopy((project.get("materialImports") or [{}])[0])
    package = rd._snapshot_as_package(snapshot, "1.1.0")
    package["revision"] = int(package.get("revision") or 0) + 1
    for one in package["materials"]:
        if one.get("id") != CARD_DEFINITION:
            continue
        one["body"]["cardAttributes"][FIELD] = {
            "type": "ref", "refKind": "card", "source": "instance",
            "default": DEFAULT_TARGET}
    return package


def import_id_of(project: dict) -> str:
    return str(((project.get("materialImports") or [{}])[0]).get("importId") or "")


def build_runtime(project: dict):
    """真实装配 → 编译 → 初始化；返回 `(compiled, state, 断点)`。"""
    from rules_v1 import compiler
    from rules_v1.runtime.init import initialize_match
    from tools.compile_run_driver import build_package

    assembly = ra.assemble_project(project)
    if not assembly.ok or assembly.document is None:
        return None, None, ("assemble", [
            f"{d.path} {d.message}" for d in assembly.diagnostics])
    author_package = build_package(assembly.document)
    compiled, problems = compiler.compile_package(
        author_package, ra._load_catalog(), {}, "0.1.2")
    if compiled is None:
        return None, None, ("compile", [
            f"{getattr(p, 'code', '')} {getattr(p, 'message', p)}"
            for p in (problems or [])])
    try:
        initialized = initialize_match(
            author_package, match_id="m005-reset-run",
            card_index=compiled.cardIndex,
            material_index=compiled.materialIndex)
    except Exception as error:                      # noqa: BLE001
        return None, None, ("setup", [f"{type(error).__name__}: {error}"])
    return compiled, initialized.state, None


def submit(compiled, state):
    """照 `test_card_ref_r275.py` 的提交方式（`params` 留空，值来自声明）。"""
    from rules_v1.runtime.match_runtime import InvocationRequest, MatchRuntime

    runtime = MatchRuntime(state=state, compiled=compiled)
    request = InvocationRequest(
        requestId="r1", matchId=state.match_id,
        stateInstance=runtime.state_instance,
        invocationSpecId=RESET_ID, inputVersion=runtime.revision,
        viewGeneration=runtime.revision, params={})
    return runtime, runtime.submit_invocation(request)


def reference_id(value) -> str | None:
    """把卡引用值读成实例 id（初态可能是对象或字符串）。"""
    if value is None:
        return None
    if isinstance(value, str):
        return value
    for name in ("instanceId", "targetId", "cardId", "id"):
        found = getattr(value, name, None)
        if isinstance(found, str):
            return found
    if isinstance(value, dict):
        for name in ("instanceId", "targetId", "cardId", "id"):
            if isinstance(value.get(name), str):
                return value[name]
    return str(value)


class ResetBindingRuntimeTests(unittest.TestCase):
    """绑定 → 提交改值；解除 → 同一调用被拒并保值。"""

    def _prepared(self, *, bind: bool):
        """造出"只差是否绑定"的一份工程，并跑到真实编译/开局。"""
        project = base_project()
        package = material_package(project)
        if bind:
            result = mrreset.set_reference_reset(
                package, CARD_DEFINITION, FIELD, project, RESET_ID,
                BOUND_TARGET)
            self.assertTrue(result.ok, [d.message for d in result.diagnostics])
            package = result.package
        with tempfile.TemporaryDirectory(prefix="m005-rr_") as holder:
            target = Path(holder) / "material.json"
            saved = md.save_material_package(package, target)
            self.assertTrue(saved.ok, [d.message for d in saved.diagnostics])
            material_text = target.read_text(encoding="utf-8")
            reopened = md.read_material_package(material_text)
            self.assertTrue(reopened.ok,
                            [d.message for d in reopened.diagnostics])
        outcome = rd.update_material_snapshot(
            project, import_id_of(project), material_text)
        self.assertTrue(outcome.ok, [d.message for d in outcome.diagnostics])
        return outcome.project

    def test_bound_reset_changes_only_receiver(self) -> None:
        """绑定后：编译索引保留授权与调用键，提交只改接收实例。"""
        project = self._prepared(bind=True)
        compiled, state, breakpoint = build_runtime(project)
        if breakpoint is not None:
            self.fail(f"在 {breakpoint[0]} 阶段就失败（不是运行时拒绝）："
                      f"{breakpoint[1]}")

        # 编译索引里要能读到授权与调用键
        declaration = ((compiled.cardIndex.get("definitions") or {})
                       .get(CARD_DEFINITION) or {}).get(FIELD) or {}
        self.assertIn("writes", declaration,
                      "编译索引丢了 writes，授权读不到")
        self.assertIn("reset", declaration["writes"].get("H.WRITE") or [],
                      "绑定应带 reset 授权进编译产物")
        self.assertEqual(declaration.get("resets"), {RESET_ID: BOUND_TARGET},
                         "绑定键与目标要进编译产物")

        before = copy.deepcopy(state.cardValues[RECEIVER])
        other_before = copy.deepcopy(state.cardValues.get("right"))
        runtime, receipt = submit(compiled, state)
        self.assertEqual(receipt.status, "accepted",
                         getattr(receipt, "publicReason", ""))
        after = runtime.state.cardValues[RECEIVER]
        self.assertEqual(reference_id(after.get(FIELD)), BOUND_TARGET,
                         "重置应把接收实例的字段改成绑定目标")
        self.assertNotEqual(reference_id(before.get(FIELD)), BOUND_TARGET,
                            "原值应与目标不同，才看得出被改了")
        # 只改接收实例的这一个字段
        self.assertEqual(after.get("cost"), before.get("cost"),
                         "同实例其它字段不能动")
        self.assertEqual(runtime.state.cardValues.get("right"), other_before,
                         "别的实例不能动")

    def test_unbound_reset_rejected_and_value_kept(self) -> None:
        """解除绑定后：授权保留，但同一调用不得继续用旧目标。"""
        project = self._prepared(bind=True)
        package = material_package(project)
        # 先把绑定与授权写进去，再解除绑定（授权应保留）
        bound = mrreset.set_reference_reset(
            package, CARD_DEFINITION, FIELD, project, RESET_ID, BOUND_TARGET)
        self.assertTrue(bound.ok, [d.message for d in bound.diagnostics])
        removed = mrreset.remove_reference_reset(
            bound.package, CARD_DEFINITION, FIELD, RESET_ID)
        self.assertTrue(removed.ok, [d.message for d in removed.diagnostics])
        declaration = None
        for one in removed.package["materials"]:
            if one.get("id") == CARD_DEFINITION:
                declaration = one["body"]["cardAttributes"][FIELD]
        self.assertNotIn("resets", declaration, "绑定应已解除")
        self.assertIn("reset", declaration["writes"]["H.WRITE"],
                      "解除绑定要保留 reset 授权")

        with tempfile.TemporaryDirectory(prefix="m005-rr2_") as holder:
            target = Path(holder) / "material.json"
            saved = md.save_material_package(removed.package, target)
            self.assertTrue(saved.ok, [d.message for d in saved.diagnostics])
            material_text = target.read_text(encoding="utf-8")
        outcome = rd.update_material_snapshot(
            project, import_id_of(project), material_text)
        self.assertTrue(outcome.ok, [d.message for d in outcome.diagnostics])

        compiled, state, breakpoint = build_runtime(outcome.project)
        if breakpoint is not None:
            self.fail(f"在 {breakpoint[0]} 阶段就失败（不是运行时拒绝）："
                      f"{breakpoint[1]}")
        before = copy.deepcopy(state.cardValues[RECEIVER])
        runtime, receipt = submit(compiled, state)
        self.assertNotEqual(receipt.status, "accepted",
                            "没有绑定就不该重置成功")
        after = runtime.state.cardValues[RECEIVER]
        self.assertEqual(reference_id(after.get(FIELD)),
                         reference_id(before.get(FIELD)),
                         "被拒后原值必须保持")
        self.assertNotEqual(reference_id(after.get(FIELD)), BOUND_TARGET,
                            "不得继续使用旧目标")


if __name__ == "__main__":
    unittest.main()
