"""M005-HWRITE-RUN-C502 已签实例赋值授权的运行对照。

具名：*按 C502 只跑一条授权与撤销后的运行对照，记录真实断点。*

链条：`set_reference_write` 改授权 → 原生保存重开 → 快照升版更新 →
`assemble_project` → `build_package` → `compiler.compile_package`（**真实编译索引**）
→ `initialize_match`（**真实开局实例**）→ `MatchRuntime.submit_invocation`。

两份输入**只差** `H.WRITE` 的 `set` 授权，各自从相同初态开始；**不**手工替换
编译出的权限或 `cardValues`。提交方式照
`tests/rules_v1/runtime/test_card_ref_r275.py`（`InvocationRequest` +
`submit_invocation`），但索引与初态都来自真实编译/初始化。

若在编译或更早阶段就被拒，测试会如实报告**首个断点与诊断**，不把它说成运行时拒绝。

具名运行：
```powershell
./.venv/Scripts/python.exe -B -m unittest tests.native_author.test_material_ref_write_runtime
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
sys.path[:0] = [str(ROOT), str(ROOT / "python"), str(ROOT / "tools")]
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from native_author import material_document as md              # noqa: E402
from native_author import material_ref_write as mrw            # noqa: E402
from native_author import rules_assembly as ra                 # noqa: E402
from native_author import rules_document as rd                 # noqa: E402

CARD_DEFINITION = "black"
CARD_INSTANCE = "left"
FIELD = "home"
WRITE_ID = "writeHome"
TARGET = {"mapId": "boardB", "locationId": "port"}


def base_project() -> dict:
    """样例工程 + 一条 `H.WRITE` `set` 调用（列在 qaFace 的结果段）。"""
    project = ra.load_sample_project()
    document = project["document"]
    document["invocations"] = list(document.get("invocations") or []) + [{
        "id": WRITE_ID,
        "flowId": "main",
        "eventId": "qaFace",
        "receiverBinding": {"instanceId": CARD_INSTANCE, "kind": "material"},
        "methodBinding": {"methodId": "H.WRITE"},
        "parameters": {"fieldPath": FIELD, "operation": "set",
                       "value": TARGET},
    }]
    for event in document.get("events") or []:
        if event.get("id") != "qaFace":
            continue
        segments = dict(event.get("segments") or {})
        result = list(segments.get("resultInvocationIds") or [])
        if WRITE_ID not in result:
            result.append(WRITE_ID)
        segments["resultInvocationIds"] = result
        event["segments"] = segments
    return project


def material_package(project: dict) -> dict:
    """内嵌快照 → 可保存的物料包；内容变了要提升 revision。"""
    snapshot = copy.deepcopy((project.get("materialImports") or [{}])[0])
    package = rd._snapshot_as_package(snapshot, "1.1.0")
    package["revision"] = int(package.get("revision") or 0) + 1
    return package


def import_id_of(project: dict) -> str:
    return str(((project.get("materialImports") or [{}])[0]).get("importId") or "")


def build_runtime(project: dict):
    """真实装配 → 编译 → 初始化，返回 `(compiled, state, 首个断点信息)`。"""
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
            author_package, match_id="m005-runtime",
            card_index=compiled.cardIndex, material_index=compiled.materialIndex)
    except Exception as error:                      # noqa: BLE001
        return None, None, ("setup", [f"{type(error).__name__}: {error}"])
    return compiled, initialized.state, None


def submit(compiled, state):
    """照 `test_card_ref_r275.py` 的提交方式。"""
    from rules_v1.runtime.match_runtime import InvocationRequest, MatchRuntime

    runtime = MatchRuntime(state=state, compiled=compiled)
    request = InvocationRequest(
        requestId="r1", matchId=state.match_id,
        stateInstance=runtime.state_instance,
        invocationSpecId=WRITE_ID, inputVersion=runtime.revision,
        viewGeneration=runtime.revision, params={})
    return runtime, runtime.submit_invocation(request)


class WriteRuntimeTests(unittest.TestCase):
    """一条授权与撤销后的运行对照。"""

    def _prepare(self, *, grant: bool):
        """造出"只差授权"的一份工程，并跑到真实编译/开局。"""
        project = base_project()
        package = material_package(project)
        result = mrw.set_reference_write(package, CARD_DEFINITION, FIELD, grant)
        self.assertTrue(result.ok, [d.message for d in result.diagnostics])
        with tempfile.TemporaryDirectory(prefix="m005-run_") as holder:
            target = Path(holder) / "material.json"
            saved = md.save_material_package(result.package, target)
            self.assertTrue(saved.ok, [d.message for d in saved.diagnostics])
            material_text = target.read_text(encoding="utf-8")
            reopened = md.read_material_package(material_text)
            self.assertTrue(reopened.ok,
                            [d.message for d in reopened.diagnostics])
        outcome = rd.update_material_snapshot(
            project, import_id_of(project), material_text)
        self.assertTrue(outcome.ok, [d.message for d in outcome.diagnostics])
        return outcome.project

    def test_authorized_write_changes_value(self) -> None:
        """授权后：真实编译索引 + 开局实例，一次合法目标改值被接受。"""
        project = self._prepare(grant=True)
        compiled, state, breakpoint = build_runtime(project)
        if breakpoint is not None:
            self.fail(f"在 {breakpoint[0]} 阶段就失败（不是运行时拒绝）："
                      f"{breakpoint[1]}")
        before = dict(state.cardValues[CARD_INSTANCE])
        runtime, receipt = submit(compiled, state)
        self.assertEqual(receipt.status, "accepted",
                         getattr(receipt, "publicReason", ""))
        after = runtime.state.cardValues[CARD_INSTANCE][FIELD]
        self.assertIsNotNone(after, "授权后应写入目标地点")
        self.assertNotEqual(after, before.get(FIELD),
                            "值应真的变了")

    def test_revoked_write_rejected_and_value_kept(self) -> None:
        """撤销授权后：同一调用被拒，且原值保持。"""
        project = self._prepare(grant=False)
        compiled, state, breakpoint = build_runtime(project)
        if breakpoint is not None:
            self.fail(f"在 {breakpoint[0]} 阶段就失败（不是运行时拒绝）："
                      f"{breakpoint[1]}")
        before = copy.deepcopy(state.cardValues[CARD_INSTANCE].get(FIELD))
        runtime, receipt = submit(compiled, state)
        self.assertNotEqual(receipt.status, "accepted",
                            "没有授权不该被接受")
        after = runtime.state.cardValues[CARD_INSTANCE].get(FIELD)
        self.assertEqual(after, before, "被拒后原值必须保持")
        reason = str(getattr(receipt, "publicReason", "") or "")
        self.assertIn("authorized", reason.lower(),
                      f"拒绝原因应点明未授权，实得 {reason!r}")


if __name__ == "__main__":
    unittest.main()
