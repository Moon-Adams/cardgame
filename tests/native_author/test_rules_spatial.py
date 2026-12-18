"""M020 空间移动回归（M020-C412-F）。

行内要点（逐条对应 C412-F 与派工具名测试）：

- 在方法页用 `rules_locations.location_candidates` 按**地图实例**列地点，
  实例或地点错属时定位；沿 M018 保留**实例与地点的组合身份**；
- `edit_move(project, invocation_id, method_id, member_id, destination, parameters)`
  复用 `rules_invocation.edit_invocation`；Z.TRANSFER 的接收者是**源区域**、
  `members` 是成员集合、`target` 是目标区域；
- **区域和地图地点分别选择，地点 ID 不可充作区域**；
- **无实际执行处理器的地图移动方法显示原因**；
- 保存重开，沿 `RegionEventSessionManager.command` 单步核成员从源区域到目标区域
  及 **placement** 变化。

契约依据：`method-catalog.json` 的 `Z.TRANSFER`（`receiverType=region`、
`members`/`target`、`directWrites` 含 `placement.region_id`）、
`rules_v1.runtime.wiring.EXECUTABLE_METHODS`（运行端唯一来源，13 个）、
`region_method_plan.py`（`target.region`）。

具名运行：
```powershell
./.venv/Scripts/python.exe -B -m unittest tests.native_author.test_rules_spatial
```
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "python"), str(ROOT / "tools")]
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from native_author import rules_assembly as ra      # noqa: E402
from native_author import rules_document as rd      # noqa: E402
from native_author import rules_spatial as rs       # noqa: E402


def sample_project() -> dict:
    return ra.load_sample_project()


def invocation_of(project: dict, invocation_id: str) -> dict | None:
    for one in project["document"].get("invocations") or []:
        if isinstance(one, dict) and one.get("id") == invocation_id:
            return one
    return None


class LocationChoiceTests(unittest.TestCase):
    """按地图实例列地点，保留实例与地点的**组合身份**。"""

    def test_candidates_are_per_instance(self) -> None:
        project = sample_project()
        for map_instance in rs._map_instances(project):
            choices = rs.location_choices(project, map_instance)
            for one in choices:
                self.assertEqual(one["mapId"], map_instance,
                                 "每条都要记住是哪张地图")

    def test_same_location_on_two_instances_differs_by_map(self) -> None:
        """同名地点在两个实例上是**两条**不同引用。"""
        project = sample_project()
        instances = rs._map_instances(project)
        self.assertGreaterEqual(len(instances), 2, "样例要有两张地图")
        first = {one["locationId"] for one in
                 rs.location_choices(project, instances[0])}
        second = {one["locationId"] for one in
                  rs.location_choices(project, instances[1])}
        shared = first & second
        self.assertTrue(shared, f"样例应有同名地点；{first} / {second}")
        name = sorted(shared)[0]
        one = next(x for x in rs.location_choices(project, instances[0])
                   if x["locationId"] == name)
        another = next(x for x in rs.location_choices(project, instances[1])
                       if x["locationId"] == name)
        self.assertEqual(one["locationId"], another["locationId"])
        self.assertNotEqual(one["mapId"], another["mapId"],
                            "组合身份靠 mapId 区分")


class MethodStatusTests(unittest.TestCase):
    """未接入运行端的方法要**给出原因**（C412 第 3 点）。"""

    def test_every_region_method_has_a_status(self) -> None:
        statuses = rs.move_method_status()
        self.assertTrue(statuses)
        for one in statuses:
            self.assertIn(one["status"], ("ok", "not_executable"))

    def test_unimplemented_methods_explain_why(self) -> None:
        unusable = [one for one in rs.move_method_status()
                    if one["status"] == "not_executable"]
        self.assertTrue(unusable, "目录里确实有未接入的 region 方法")
        for one in unusable:
            self.assertIn("运行端", one["reason"])
            self.assertIn(one["methodId"], one["reason"])

    def test_status_matches_runtime_registry(self) -> None:
        """状态必须与运行端注册表**同源**，不能自己另抄一份。"""
        from rules_v1.runtime.wiring import executable_methods
        EXECUTABLE_METHODS = executable_methods("0.2.9")
        for one in rs.move_method_status():
            expected = "ok" if one["methodId"] in EXECUTABLE_METHODS \
                else "not_executable"
            self.assertEqual(one["status"], expected, one["methodId"])

    def test_editing_an_unimplemented_method_is_refused_with_reason(self) -> None:
        project = sample_project()
        before = json.dumps(project, sort_keys=True)
        result = rs.edit_move(project, "mvx", "Z.QUANTITY", "tokenA", "table",
                              {"source": "discard"})
        self.assertFalse(result.ok)
        self.assertEqual(result.diagnostics[0]["code"], "MOVE-002")
        self.assertIn("运行端", result.diagnostics[0]["message"])
        self.assertEqual(json.dumps(project, sort_keys=True), before)


class NamespaceTests(unittest.TestCase):
    """**地点 ID 不可充作区域**。"""

    def test_location_id_as_destination_is_refused_and_explained(self) -> None:
        project = sample_project()
        map_instance = rs._map_instances(project)[0]
        loc = rs.location_choices(project, map_instance)[0]["locationId"]
        before = json.dumps(project, sort_keys=True)
        result = rs.edit_move(project, "mv1", "Z.TRANSFER", "tokenA", loc,
                              {"source": "discard"})
        self.assertFalse(result.ok)
        self.assertEqual(result.diagnostics[0]["code"], "MOVE-005")
        message = result.diagnostics[0]["message"]
        self.assertIn(loc, message)
        self.assertIn(map_instance, message, "要指出它属于哪张地图")
        self.assertIn("地点", message)
        self.assertIn("不可充作区域", message)
        self.assertEqual(json.dumps(project, sort_keys=True), before,
                         "错属要保原件")

    def test_location_id_as_source_is_refused(self) -> None:
        project = sample_project()
        map_instance = rs._map_instances(project)[0]
        loc = rs.location_choices(project, map_instance)[0]["locationId"]
        result = rs.edit_move(project, "mv1", "Z.TRANSFER", "tokenA", "table",
                              {"source": loc})
        self.assertFalse(result.ok)
        self.assertEqual(result.diagnostics[0]["code"], "MOVE-005")

    def test_unknown_region_lists_available(self) -> None:
        project = sample_project()
        result = rs.edit_move(project, "mv1", "Z.TRANSFER", "tokenA",
                              "nowhere", {"source": "discard"})
        self.assertFalse(result.ok)
        self.assertEqual(result.diagnostics[0]["code"], "MOVE-006")
        self.assertIn("table", result.diagnostics[0]["message"])


class ShapeTests(unittest.TestCase):
    def test_transfer_record_shape(self) -> None:
        project = sample_project()
        result = rs.edit_move(project, "mv1", "Z.TRANSFER", "right", "table",
                              {"source": "discard"})
        self.assertTrue(result.ok, result.diagnostics)
        record = invocation_of(result.package, "mv1")
        self.assertEqual(record["receiverBinding"],
                         {"instanceId": "discard", "kind": "region"},
                         "接收者是**源区域**")
        self.assertEqual(record["methodBinding"], {"methodId": "Z.TRANSFER"})
        self.assertEqual(record["parameters"]["members"], ["right"])
        self.assertEqual(record["parameters"]["target"], {"region": "table"},
                         "运行端要 target.region，不是裸字符串")

    def test_empty_member_rejected(self) -> None:
        project = sample_project()
        result = rs.edit_move(project, "mv1", "Z.TRANSFER", "  ", "table",
                              {"source": "discard"})
        self.assertFalse(result.ok)
        self.assertEqual(result.diagnostics[0]["code"], "MOVE-007")

    def test_unknown_parameter_rejected(self) -> None:
        project = sample_project()
        result = rs.edit_move(project, "mv1", "Z.TRANSFER", "right", "table",
                              {"source": "discard", "colour": "red"})
        self.assertFalse(result.ok)
        self.assertEqual(result.diagnostics[0]["code"], "MOVE-008")

    def test_event_binding_is_written(self) -> None:
        """归属事件要落到记录上，否则挂进 segments 会被编译期拒。"""
        project = sample_project()
        result = rs.edit_move(project, "mv1", "Z.TRANSFER", "right", "table",
                              {"source": "discard", "eventId": "qaFace",
                               "flowId": "main"})
        self.assertTrue(result.ok, result.diagnostics)
        record = invocation_of(result.package, "mv1")
        self.assertEqual(record["eventId"], "qaFace")
        self.assertEqual(record["flowId"], "main")


def bound_project(event_id: str = "qaFace") -> dict:
    """把一次真实转移接到事件结果段上。"""
    project = sample_project()
    made = rs.edit_move(project, "mvRight", "Z.TRANSFER", "right", "table",
                        {"source": "discard", "eventId": event_id,
                         "flowId": "main"})
    if not made.ok:
        raise AssertionError(made.diagnostics)
    package = made.package
    for event in package["document"]["events"]:
        if event["id"] == event_id:
            segments = event.setdefault("segments", {})
            segments.setdefault("resultInvocationIds", []).append("mvRight")
    return package


class RuntimeMoveTests(unittest.TestCase):
    """C412 第 3 项：沿 `RegionEventSessionManager.command` 单步核真实变化。"""

    def _step(self, package: dict):
        from region_event_session import RegionEventSessionManager
        assembled = ra.assemble_project(package)
        self.assertTrue(assembled.ok, assembled.diagnostics)
        manager = RegionEventSessionManager()
        opened = manager.open({"package": assembled.document,
                               "planSource": "author",
                               "entries": [{"eventId": "qaFace"}],
                               "selections": []})
        self.assertTrue(opened.get("ok"),
                        opened.get("diagnostics") or opened.get("error"))
        stepped = manager.command(opened["sessionId"], "s1", "step", {})
        self.assertTrue(stepped.get("ok"), stepped.get("error"))
        return opened, stepped

    def test_member_moves_and_placement_changes(self) -> None:
        opened, stepped = self._step(bound_project())
        before = opened["regions"]
        after = stepped["regions"]
        # 源区域原本有 right，目标区域没有
        self.assertEqual(before["regions"]["discard"]["members"], ["right"])
        self.assertNotIn("right", before["regions"]["table"]["members"])
        self.assertEqual(before["placements"]["right"]["region"], "discard")

        # 单步之后：成员到了目标区域，placement 跟着改，源区域清空
        self.assertIn("right", after["regions"]["table"]["members"])
        self.assertEqual(after["regions"]["discard"]["members"], [])
        self.assertEqual(after["placements"]["right"]["region"], "table",
                         "placement.region_id 是 directWrites 之一")
        self.assertEqual(after["placements"]["right"]["facing"], "face_down",
                         "朝向不受转移影响")
        # 其他成员没被顺手移动
        self.assertIn("left", after["regions"]["table"]["members"])
        self.assertIn("pawnA", after["regions"]["table"]["members"])

    def test_trace_reports_completed_with_committed_calls(self) -> None:
        _, stepped = self._step(bound_project())
        trace = stepped.get("trace") or []
        self.assertEqual(trace[0]["phase"], "completed")
        facts = trace[0]["facts"]
        self.assertTrue(any(one.get("kind") == "result_committed"
                            for one in facts))


class SaveReopenTests(unittest.TestCase):
    def test_saved_move_survives_and_runs(self) -> None:
        package = bound_project()
        directory = Path(tempfile.mkdtemp(prefix="m020move_"))
        try:
            target = directory / "移动 工程.json"
            saved = rd.save_rules_project(package, target)
            self.assertTrue(saved.ok, saved.diagnostics)
            back = rd.read_rules_project(target.read_text(encoding="utf-8"))
            self.assertTrue(back.ok, back.diagnostics)
            record = invocation_of(back.package, "mvRight")
            self.assertEqual(record["parameters"]["target"],
                             {"region": "table"})
            from region_event_session import RegionEventSessionManager
            assembled = ra.assemble_project(back.package)
            self.assertTrue(assembled.ok, assembled.diagnostics)
            manager = RegionEventSessionManager()
            opened = manager.open({"package": assembled.document,
                                   "planSource": "author",
                                   "entries": [{"eventId": "qaFace"}],
                                   "selections": []})
            self.assertTrue(opened.get("ok"))
            stepped = manager.command(opened["sessionId"], "s1", "step", {})
            self.assertEqual(
                stepped["regions"]["placements"]["right"]["region"], "table",
                "重开后仍然真的移动")
        finally:
            for one in directory.glob("*"):
                one.unlink()
            directory.rmdir()


class MethodHandlerTests(unittest.TestCase):
    """C419 `QA-M020-METHOD01`：目录里有、运行端没接处理器的方法要给具名原因。"""

    NO_HANDLER = ("T.MOVE", "T.RELOCATE", "Z.QUANTITY")

    def _project(self) -> dict:
        from native_author import rules_assembly as ra
        return ra.load_sample_project()

    def test_catalogued_moves_without_handler_are_listed(self) -> None:
        """`T.MOVE`/`T.RELOCATE`（material 接收者）也要出现在清单里。

        修前 `move_method_status` 只收 `receiverType == "region"`，这两个
        **整个不出现**，作者看不到方法、更看不到没有处理器的原因。
        """
        listed = {one["methodId"]: one for one in rs.move_method_status()}
        for method_id in self.NO_HANDLER:
            self.assertIn(method_id, listed, f"{method_id} 必须列出来")
            self.assertEqual(listed[method_id]["status"], "not_executable")
            self.assertTrue(listed[method_id]["reason"].strip(),
                            f"{method_id} 要给非空原因")

    def test_edit_move_refuses_without_handler(self) -> None:
        """三个无处理器方法：具名拒绝、给原因、保留输入。"""
        for method_id in self.NO_HANDLER:
            project = self._project()
            before = json.dumps(project, sort_keys=True, ensure_ascii=False)
            result = rs.edit_move(project, "inv1", method_id, "pawnA",
                                  "discard", {"source": "table"})
            self.assertFalse(result.ok, f"{method_id} 不该被建出来")
            self.assertEqual(result.diagnostics[0]["code"], "MOVE-002",
                             f"{method_id} 要走『没有处理器』而不是『未知方法』")
            self.assertIn(method_id, str(result.diagnostics[0]["message"]))
            after = json.dumps(result.package, sort_keys=True,
                               ensure_ascii=False)
            self.assertEqual(after, before, "失败要保留输入工程")

    def test_transfer_still_executable(self) -> None:
        """对照：`Z.TRANSFER` 有处理器，仍可执行。"""
        result = rs.edit_move(self._project(), "inv1", "Z.TRANSFER",
                              "pawnA", "discard", {"source": "table"})
        self.assertTrue(result.ok, result.diagnostics)


if __name__ == "__main__":
    unittest.main()
