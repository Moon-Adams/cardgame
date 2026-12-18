"""M005-SET-RUN-C507 地点引用集合的整组赋值运行对照。

具名：*按 C507 只验地点引用集合整组赋值及撤销保值对照。*

沿已签单值路径，对**已有**地点引用集合 `berth` 用 `set_reference_write`
授权 `H.WRITE` 的 `set`，然后：

1. 用**容量内、可分辨的同名地点双键**做一次**整集合替换**，核对真实提交后的
   成员与**顺序**；
2. 撤销授权后**同一提交**应被拒绝，并**保留原集合**。

只验赋值；集合重置不在本单。

具名运行：
```powershell
./.venv/Scripts/python.exe -B -m unittest tests.native_author.test_material_ref_collection_runtime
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
FIELD = "berth"
RECEIVER = "left"
WRITE_ID = "writeBerth"

#: 整组替换的目标：**同名地点、不同地图**（可分辨），在容量内（maxCount=3）。
NEW_MEMBERS = [
    {"mapId": "boardA", "locationId": "camp"},
    {"mapId": "boardB", "locationId": "camp"},
]


def base_project() -> dict:
    """样例工程 + 一条 `H.WRITE` `set` 调用（参数里带整组值）。"""
    project = ra.load_sample_project()
    document = project["document"]
    document["invocations"] = list(document.get("invocations") or []) + [{
        "id": WRITE_ID,
        "flowId": "main",
        "eventId": "qaFace",
        "receiverBinding": {"instanceId": RECEIVER, "kind": "material"},
        "methodBinding": {"methodId": "H.WRITE"},
        "parameters": {"fieldPath": FIELD, "operation": "set",
                       "value": copy.deepcopy(NEW_MEMBERS)},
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
    """内嵌快照 → 可保存物料包（`berth` 已是地点引用集合）。"""
    snapshot = copy.deepcopy((project.get("materialImports") or [{}])[0])
    package = rd._snapshot_as_package(snapshot, "1.1.0")
    package["revision"] = int(package.get("revision") or 0) + 1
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
            author_package, match_id="m005-set-run",
            card_index=compiled.cardIndex,
            material_index=compiled.materialIndex)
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


def location_pairs(values) -> list[tuple[str, str]]:
    """把集合读成 `[(mapId, locationId)]`，保住**顺序**。"""
    pairs: list[tuple[str, str]] = []
    for one in values or []:
        if isinstance(one, dict):
            map_ref = one.get("mapRef") or {}
            map_id = (map_ref.get("instanceId") if isinstance(map_ref, dict)
                      else getattr(map_ref, "instanceId", None))
            pairs.append((str(map_id or one.get("mapId") or ""),
                          str(one.get("locationId") or "")))
            continue
        map_ref = getattr(one, "mapRef", None)
        map_id = (map_ref.get("instanceId") if isinstance(map_ref, dict)
                  else getattr(map_ref, "instanceId", None))
        pairs.append((str(map_id or ""),
                      str(getattr(one, "locationId", ""))))
    return pairs


class CollectionWriteRuntimeTests(unittest.TestCase):
    """整组赋值：授权后替换成功并保序；撤销后被拒并保留原集合。"""

    def _prepared(self, *, grant: bool):
        project = base_project()
        package = material_package(project)
        result = mrw.set_reference_write(package, CARD_DEFINITION, FIELD, grant)
        self.assertTrue(result.ok, [d.message for d in result.diagnostics])
        with tempfile.TemporaryDirectory(prefix="m005-set_") as holder:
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

    def test_authorized_set_replaces_members_in_order(self) -> None:
        """授权后：整组替换成功，成员与顺序与提交值一致。"""
        project = self._prepared(grant=True)
        compiled, state, breakpoint = build_runtime(project)
        if breakpoint is not None:
            self.fail(f"在 {breakpoint[0]} 阶段就失败（不是运行时拒绝）："
                      f"{breakpoint[1]}")
        declaration = ((compiled.cardIndex.get("definitions") or {})
                       .get(CARD_DEFINITION) or {}).get(FIELD) or {}
        self.assertIn("writes", declaration, "编译索引丢了 writes")
        self.assertIn("set", declaration["writes"].get("H.WRITE") or [])

        before = location_pairs(state.cardValues[RECEIVER].get(FIELD))
        self.assertNotEqual(before, [(one["mapId"], one["locationId"])
                                     for one in NEW_MEMBERS],
                            "原集合应与目标不同，才看得出被替换")
        runtime, receipt = submit(compiled, state)
        self.assertEqual(receipt.status, "accepted",
                         getattr(receipt, "publicReason", ""))
        after = location_pairs(runtime.state.cardValues[RECEIVER].get(FIELD))
        self.assertEqual(after,
                         [(one["mapId"], one["locationId"])
                          for one in NEW_MEMBERS],
                         "整组替换要保序")
        # 容量仍在
        self.assertLessEqual(len(after), int(declaration.get("maxCount") or 3))

    def test_revoked_set_rejected_and_collection_kept(self) -> None:
        """撤销授权后：同一提交被拒，原集合保持。"""
        project = self._prepared(grant=False)
        compiled, state, breakpoint = build_runtime(project)
        if breakpoint is not None:
            self.fail(f"在 {breakpoint[0]} 阶段就失败（不是运行时拒绝）："
                      f"{breakpoint[1]}")
        before = copy.deepcopy(location_pairs(
            state.cardValues[RECEIVER].get(FIELD)))
        runtime, receipt = submit(compiled, state)
        self.assertNotEqual(receipt.status, "accepted",
                            "没有授权不该被接受")
        after = location_pairs(runtime.state.cardValues[RECEIVER].get(FIELD))
        self.assertEqual(after, before, "被拒后原集合必须保持")
        reason = str(getattr(receipt, "publicReason", "") or "")
        self.assertIn("authorized", reason.lower(),
                      f"拒绝原因应点明未授权，实得 {reason!r}")


if __name__ == "__main__":
    unittest.main()
