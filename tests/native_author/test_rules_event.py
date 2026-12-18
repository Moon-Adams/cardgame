"""M026 事件模型回归（M026-model-C419）。

行内要点（逐条对应 C419 第 4 项）：

- `edit_event(project, event_id, operation, trigger, eligibility, payment, result)`；
- **新建、改名、删除**、**复制出口条件与清空条件**；
- **段保持 invocation ID 顺序**；
- 以实际 0.2.9 作者包为准；
- 保存重开后通过 `RegionEventSessionManager` 以 **author** 来源单步，
  核**结果失败后的已提交支付**。

契约依据：`EventWithSegments`（`additionalProperties: true`）与 `EventSegments`
（必填 `paymentInvocationIds`/`resultInvocationIds`，`additionalProperties: false`）；
编译期会核「段里引用的调用必须属于该事件」。

具名运行：
```powershell
./.venv/Scripts/python.exe -B -m unittest tests.native_author.test_rules_event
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

from native_author import rules_assembly as ra     # noqa: E402
from native_author import rules_document as rd     # noqa: E402
from native_author import rules_event as re_      # noqa: E402


def sample_project() -> dict:
    return ra.load_sample_project()


def event_of(project: dict, event_id: str) -> dict | None:
    for one in project["document"].get("events") or []:
        if isinstance(one, dict) and one.get("id") == event_id:
            return one
    return None


class ReadTests(unittest.TestCase):
    def test_lists_events_with_segments(self) -> None:
        events = re_.read_events(sample_project())
        self.assertEqual([one["eventId"] for one in events], ["qaFace"])
        self.assertEqual(events[0]["flowId"], "main")
        self.assertEqual(events[0]["state"], "tie")
        self.assertEqual(events[0]["result"], ["qaFaceOp"])


class CreateTests(unittest.TestCase):
    def test_create_with_segments(self) -> None:
        project = sample_project()
        result = re_.edit_event(
            project, "qaDraw", "create",
            {"flowId": "main", "binding": {"state": "tie"},
             "control": {"transition": "tie"}, "priority": 2},
            payment=["qaCost"], result=["qaFaceOp"])
        self.assertTrue(result.ok, result.diagnostics)
        one = event_of(result.package, "qaDraw")
        self.assertEqual(one["segments"],
                         {"paymentInvocationIds": ["qaCost"],
                          "resultInvocationIds": ["qaFaceOp"]})
        self.assertEqual(one["control"], {"transition": "tie"})
        self.assertEqual(one["priority"], 2)

    def test_create_requires_flow_and_state(self) -> None:
        result = re_.edit_event(sample_project(), "x", "create", {})
        self.assertFalse(result.ok)
        codes = {one["code"] for one in result.diagnostics}
        self.assertIn("EVENT-005", codes)
        self.assertIn("EVENT-006", codes)

    def test_create_duplicate_rejected(self) -> None:
        result = re_.edit_event(sample_project(), "qaFace", "create",
                                {"flowId": "main", "binding": {"state": "tie"}})
        self.assertFalse(result.ok)
        self.assertEqual(result.diagnostics[0]["code"], "EVENT-004")

    def test_empty_id_rejected(self) -> None:
        result = re_.edit_event(sample_project(), "  ", "create", {})
        self.assertFalse(result.ok)
        self.assertEqual(result.diagnostics[0]["code"], "EVENT-001")


class RenameRemoveTests(unittest.TestCase):
    def test_rename(self) -> None:
        result = re_.edit_event(sample_project(), "qaFace", "rename",
                                {"id": "qaFlip"})
        self.assertTrue(result.ok, result.diagnostics)
        self.assertIsNone(event_of(result.package, "qaFace"))
        self.assertIsNotNone(event_of(result.package, "qaFlip"))

    def test_rename_needs_new_id(self) -> None:
        result = re_.edit_event(sample_project(), "qaFace", "rename", {})
        self.assertFalse(result.ok)
        self.assertEqual(result.diagnostics[0]["code"], "EVENT-011")

    def test_rename_collision_rejected(self) -> None:
        project = sample_project()
        made = re_.edit_event(project, "qaDraw", "create",
                              {"flowId": "main", "binding": {"state": "tie"}})
        self.assertTrue(made.ok, made.diagnostics)
        result = re_.edit_event(made.package, "qaFace", "rename",
                                {"id": "qaDraw"})
        self.assertFalse(result.ok)
        self.assertEqual(result.diagnostics[0]["code"], "EVENT-013")

    def test_remove(self) -> None:
        project = sample_project()
        made = re_.edit_event(project, "qaDraw", "create",
                              {"flowId": "main", "binding": {"state": "tie"}})
        self.assertTrue(made.ok, made.diagnostics)
        result = re_.edit_event(made.package, "qaDraw", "remove")
        self.assertTrue(result.ok, result.diagnostics)
        self.assertIsNone(event_of(result.package, "qaDraw"))

    def test_remove_missing_lists_available(self) -> None:
        result = re_.edit_event(sample_project(), "ghost", "remove")
        self.assertFalse(result.ok)
        self.assertEqual(result.diagnostics[0]["code"], "EVENT-009")
        self.assertIn("qaFace", result.diagnostics[0]["message"])


class ConditionTests(unittest.TestCase):
    """**复制出口条件与清空条件**。"""

    def _two_events(self) -> dict:
        project = sample_project()
        made = re_.edit_event(project, "qaDraw", "create",
                              {"flowId": "main",
                               "binding": {"state": "tie"},
                               "control": {"transition": "tie"}})
        if not made.ok:
            raise AssertionError(made.diagnostics)
        return made.package

    def _with_graph(self) -> dict:
        """带一张 `committed_state` 查询图的工程（C421 条件依据同款）。"""
        import copy as _copy
        import json as _json
        from pathlib import Path as _Path
        raw = _json.loads(
            (_Path(__file__).resolve().parents[2] / 'reports' / 'codex'
             / 'TASK-00-15' / '20261210-round419' / 'build.json').read_bytes())
        query = _copy.deepcopy(raw['document']['queries'][-1])
        # 出口对齐本夹具的流程/状态
        query['expression']['exits'][0].update(state='tie', target='tie')
        project = self._two_events()
        project['document']['queries'] = [query]
        return project

    def test_copy_condition_takes_the_graph_not_the_target(self) -> None:
        """C421 `QA-M026-CONDITION01`：复制的是**条件图**，不是末尾目标。"""
        package = self._with_graph()
        before_control = event_of(package, "qaFace").get("control")
        result = re_.edit_event(
            package, "qaFace", "copy_condition",
            {"collection": "queries", "queryId": "qaNew", "exitId": "go"})
        self.assertTrue(result.ok, result.diagnostics)
        copied = event_of(result.package, "qaFace")
        self.assertEqual(copied.get("control"), before_control,
                         "末尾目标不该被动")
        graph = (copied.get("condition") or {}).get("graph") or {}
        self.assertEqual(graph.get("basis"), "committed_state")
        self.assertEqual([one.get("id") for one in graph.get("exits") or []],
                         ["go"], "只保留所选出口")
        exit_one = graph["exits"][0]
        self.assertEqual((exit_one.get("flow"), exit_one.get("state"),
                          exit_one.get("target")), ("main", "tie", "tie"))

    def test_clear_condition_removes_only_the_graph(self) -> None:
        """C421：`clear_condition` 只删 `condition.graph`，保留 `control` 与元数据。"""
        package = self._with_graph()
        event = event_of(package, "qaFace")
        event["condition"] = {"graph": {"basis": "committed_state",
                                        "nodes": [], "exits": []}}
        before_control = event.get("control")
        result = re_.edit_event(package, "qaFace", "clear_condition")
        self.assertTrue(result.ok, result.diagnostics)
        cleared = event_of(result.package, "qaFace")
        self.assertNotIn("condition", cleared, "条件图要清掉")
        self.assertEqual(cleared.get("control"), before_control,
                         "末尾目标必须保留")
        self.assertEqual(cleared.get("flowId"), "main", "元数据保留")

    def test_copy_needs_existing_source(self) -> None:
        result = re_.edit_event(sample_project(), "qaFace", "copy_condition",
                                {"collection": "queries", "queryId": "ghost"})
        self.assertFalse(result.ok)
        self.assertEqual(result.diagnostics[0]["code"], "EVENT-022")

    def test_copy_refuses_wrong_collection(self) -> None:
        """跨集合同名不算：`queries` 里没有时不许去 `patterns` 里凑。"""
        package = self._with_graph()
        result = re_.edit_event(
            package, "qaFace", "copy_condition",
            {"collection": "patterns", "queryId": "qaNew"})
        self.assertFalse(result.ok)
        self.assertIn("patterns", str(result.diagnostics[0]["message"]))

    def test_eligibility_has_no_slot(self) -> None:
        """0.2.9 没有作者侧资格字段：非空即拒，不自造。"""
        result = re_.edit_event(sample_project(), "qaFace", "clear_condition",
                                eligibility={"min": 1})
        self.assertFalse(result.ok)
        self.assertEqual(result.diagnostics[0]["code"], "EVENT-003")


class SegmentOrderTests(unittest.TestCase):
    """**段保持 invocation ID 顺序**。"""

    def _with_graph(self) -> dict:
        return ConditionTests()._with_graph()

    def test_result_order_preserved(self) -> None:
        project = sample_project()
        result = re_.edit_event(project, "qaFace", "update_segments",
                                result=["zOp", "aOp", "mOp"])
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(
            event_of(result.package, "qaFace")["segments"]
            ["resultInvocationIds"], ["zOp", "aOp", "mOp"],
            "作者给什么顺序就写什么顺序，不排序")

    def test_duplicate_ids_are_kept_in_order(self) -> None:
        """C421 `QA-M026-ORDER01`：重复 ID 要**保留**，不能静默去重。

        `eventSegmentsForm.ts` 的段是有序调用列表，同一个调用可以出现多次。
        v1 用 `seen` 集合把第二次吃掉，这条用例当时还把它断言成了正确行为。
        """
        project = sample_project()
        result = re_.edit_event(project, "qaFace", "update_segments",
                                result=["b", "a", "b"])
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(
            event_of(result.package, "qaFace")["segments"]
            ["resultInvocationIds"], ["b", "a", "b"],
            "重复项原序保留")

    def test_update_segments_leaves_condition_untouched(self) -> None:
        """`update_segments` 只替换段，不清条件、不动 `control`。"""
        package = self._with_graph()
        event = event_of(package, "qaFace")
        event["condition"] = {"graph": {"basis": "committed_state",
                                        "nodes": [], "exits": []}}
        before_condition = event.get("condition")
        before_control = event.get("control")
        result = re_.edit_event(package, "qaFace", "update_segments",
                                result=["qaFaceOp", "qaFaceOp"])
        self.assertTrue(result.ok, result.diagnostics)
        changed = event_of(result.package, "qaFace")
        self.assertEqual(changed.get("condition"), before_condition,
                         "不带条件操作就不能动 condition")
        self.assertEqual(changed.get("control"), before_control)
        self.assertEqual(changed["segments"]["resultInvocationIds"],
                         ["qaFaceOp", "qaFaceOp"])

    def test_unknown_operation(self) -> None:
        result = re_.edit_event(sample_project(), "qaFace", "explode")
        self.assertFalse(result.ok)
        self.assertEqual(result.diagnostics[0]["code"], "EVENT-002")


class SaveReopenRuntimeTests(unittest.TestCase):
    """保存重开后用 `RegionEventSessionManager` 以 **author** 来源单步。"""

    def _run(self, package: dict):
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
        return opened, stepped

    def _saved(self, package: dict) -> dict:
        directory = Path(tempfile.mkdtemp(prefix="m026event_"))
        try:
            target = directory / "事件 工程.json"
            saved = rd.save_rules_project(package, target)
            self.assertTrue(saved.ok, saved.diagnostics)
            back = rd.read_rules_project(target.read_text(encoding="utf-8"))
            self.assertTrue(back.ok, back.diagnostics)
            return back.package
        finally:
            for one in directory.glob("*"):
                one.unlink()
            directory.rmdir()

    def test_segments_run_in_order(self) -> None:
        """段顺序就是执行顺序：结果段保持 `qaFaceOp` 在首位。"""
        project = sample_project()
        adjusted = re_.edit_event(project, "qaFace", "update_segments",
                                  payment=[], result=["qaFaceOp"])
        self.assertTrue(adjusted.ok, adjusted.diagnostics)
        reopened = self._saved(adjusted.package)
        one = event_of(reopened, "qaFace")
        self.assertEqual(one["segments"]["paymentInvocationIds"], [])
        self.assertEqual(one["segments"]["resultInvocationIds"], ["qaFaceOp"])
        _, stepped = self._run(reopened)
        self.assertEqual(stepped.get("status"), "completed")

    def test_result_failure_keeps_committed_payment(self) -> None:
        """**结果失败保留支付**：支付段提交后结果段失败，支付不回滚。"""
        from native_author import rules_spatial as rs

        project = sample_project()
        # 结果段的"必失败"调用：Z.TRANSFER 的成员不在源区域
        made = rs.edit_move(project, "badMove", "Z.TRANSFER", "notThere",
                            "table", {"source": "discard",
                                      "eventId": "qaFace", "flowId": "main"})
        self.assertTrue(made.ok, made.diagnostics)
        package = made.package
        # 支付段：qaFaceOp（改朝向，段内必然成功）；结果段：必失败的那条
        adjusted = re_.edit_event(package, "qaFace", "update_segments",
                                  payment=["qaFaceOp"], result=["badMove"])
        self.assertTrue(adjusted.ok, adjusted.diagnostics)
        reopened = self._saved(adjusted.package)
        self.assertEqual(
            event_of(reopened, "qaFace")["segments"],
            {"paymentInvocationIds": ["qaFaceOp"],
             "resultInvocationIds": ["badMove"]})
        _, stepped = self._run(reopened)
        trace = stepped.get("trace") or []
        self.assertTrue(trace, "要有执行轨迹")
        self.assertEqual(stepped.get("status"), "completed",
                         "单步本身完成，失败记在段里")
        self.assertEqual(trace[0]["phase"], "failed")
        self.assertEqual(trace[0]["segmentStatus"], "result_error")
        # **支付段已提交**：轨迹里明确记着 `payment_committed`，且修订号已前进
        facts = trace[0].get("facts") or []
        committed = [one for one in facts
                     if one.get("kind") == "payment_committed"]
        self.assertEqual(len(committed), 1, "支付提交要留下事实记录")
        self.assertEqual(committed[0].get("calls"), 1, "支付段那一次调用已提交")
        self.assertEqual(trace[0]["afterRevision"], 1,
                         "支付已落账（结果失败不回滚支付）")
        # 失败原因要指向结果段，不是支付段
        self.assertEqual(trace[0]["diagnostic"]["segment"], "result")
        self.assertIn("notThere", trace[0]["diagnostic"]["reason"])


class ReferenceTests(unittest.TestCase):
    """C421 `QA-M026-REF01`：改名同步引用、在用拒删、无引用可改名可删。"""

    def test_rename_syncs_invocation_event_id(self) -> None:
        """改名要把所属 `invocation.eventId` 一起改，否则留下悬空事件 ID。"""
        project = sample_project()
        before = event_of(project, "qaFace")["id"]
        result = re_.edit_event(project, "qaFace", "rename",
                                {"id": "qaFaceNew"})
        self.assertTrue(result.ok, result.diagnostics)
        renamed = event_of(result.package, "qaFaceNew")
        self.assertEqual(renamed["id"], "qaFaceNew")
        call = next(one for one in result.package["document"]["invocations"]
                    if one.get("id") == "qaFaceOp")
        self.assertEqual(call.get("eventId"), "qaFaceNew",
                         "调用上的 eventId 要跟着改")
        self.assertNotEqual(call.get("eventId"), before)
        self.assertEqual(result.detail.get("syncedReferences"),
                         ["invocations[0](qaFaceOp).eventId"])

    def test_remove_in_use_is_refused_with_references(self) -> None:
        """在用时拒删，并列出引用。"""
        project = sample_project()
        before = json.dumps(project, sort_keys=True, ensure_ascii=False)
        result = re_.edit_event(project, "qaFace", "remove")
        self.assertFalse(result.ok, "被调用引用的事件不能删")
        self.assertEqual(result.diagnostics[0]["code"], "EVENT-017")
        message = str(result.diagnostics[0]["message"])
        self.assertIn("invocations[0](qaFaceOp).eventId", message)
        self.assertIsNotNone(event_of(result.package, "qaFace"),
                             "原件保留")
        self.assertEqual(
            json.dumps(result.package, sort_keys=True, ensure_ascii=False),
            before, "失败要保留原工程")

    def test_unreferenced_event_can_rename_and_remove(self) -> None:
        """对照：无引用的 `qaSpare` 可改名、可删除。"""
        project = sample_project()
        made = re_.edit_event(project, "qaSpare", "create",
                              trigger={"id": "qaSpare", "flowId": "main",
                                       "binding": {"state": "tie"}},
                              payment=[], result=[])
        self.assertTrue(made.ok, made.diagnostics)
        renamed = re_.edit_event(made.package, "qaSpare", "rename",
                                 {"id": "qaSpareNew"})
        self.assertTrue(renamed.ok, renamed.diagnostics)
        removed = re_.edit_event(renamed.package, "qaSpareNew", "remove")
        self.assertTrue(removed.ok, removed.diagnostics)
        gone = [one for one in removed.package["document"]["events"]
                if one.get("id") in ("qaSpare", "qaSpareNew")]
        self.assertEqual(gone, [])


class C423TighteningTests(unittest.TestCase):
    """C423 收紧：条件元数据保留与错属定位、订阅来源改名与拒删。"""

    def _graph_project(self) -> dict:
        return ConditionTests()._with_graph()

    # ── CONDITION01 收紧 ────────────────────────────────────────────
    def test_clear_keeps_condition_metadata(self) -> None:
        """`clear_condition` 只删 `graph`；有其他键时保留整个 `condition`。"""
        package = self._graph_project()
        event = event_of(package, "qaFace")
        event["condition"] = {"graph": {"basis": "committed_state",
                                        "nodes": [], "exits": []},
                              "qaNote": "keep"}
        result = re_.edit_event(package, "qaFace", "clear_condition")
        self.assertTrue(result.ok, result.diagnostics)
        kept = event_of(result.package, "qaFace")["condition"]
        self.assertEqual(kept, {"qaNote": "keep"},
                         "只删 graph，元数据与 control 都要留")

    def test_copy_keeps_condition_metadata(self) -> None:
        """复制条件只换 `graph`，`qaNote` 保留。"""
        package = self._graph_project()
        event = event_of(package, "qaFace")
        event["condition"] = {"graph": {"basis": "committed_state",
                                        "nodes": [], "exits": []},
                              "qaNote": "keep"}
        result = re_.edit_event(
            package, "qaFace", "copy_condition",
            {"collection": "queries", "queryId": "qaNew", "exitId": "go"})
        self.assertTrue(result.ok, result.diagnostics)
        holder = event_of(result.package, "qaFace")["condition"]
        self.assertEqual(holder.get("qaNote"), "keep")
        self.assertTrue(holder.get("graph", {}).get("exits"))

    def test_mismatched_field_is_named(self) -> None:
        """出口的 `flow`/`state`/`target` 与目标事件不符时要**写明字段**。"""
        for field, wrong in (("flow", "other"), ("state", "wrongState"),
                             ("target", "wrongTarget")):
            package = self._graph_project()
            expression = package["document"]["queries"][0]["expression"]
            expression["exits"][0][field] = wrong
            result = re_.edit_event(
                package, "qaFace", "copy_condition",
                {"collection": "queries", "queryId": "qaNew", "exitId": "go"})
            self.assertFalse(result.ok, f"{field} 错属要拒")
            self.assertEqual(result.diagnostics[0]["code"], "EVENT-031")
            self.assertIn(field, str(result.diagnostics[0]["message"]))

    def test_non_bool_node_is_refused(self) -> None:
        package = self._graph_project()
        expression = package["document"]["queries"][0]["expression"]
        expression["nodes"][0]["type"]["type"] = "integer"
        result = re_.edit_event(
            package, "qaFace", "copy_condition",
            {"collection": "queries", "queryId": "qaNew", "exitId": "go"})
        self.assertFalse(result.ok, "条件节点必须是 bool")
        self.assertEqual(result.diagnostics[0]["code"], "EVENT-029")

    def test_unknown_condition_node_is_refused(self) -> None:
        package = self._graph_project()
        expression = package["document"]["queries"][0]["expression"]
        expression["exits"][0]["condition"] = "unknown"
        result = re_.edit_event(
            package, "qaFace", "copy_condition",
            {"collection": "queries", "queryId": "qaNew", "exitId": "go"})
        self.assertFalse(result.ok)
        self.assertEqual(result.diagnostics[0]["code"], "EVENT-028")

    # ── REF01 订阅 ──────────────────────────────────────────────────
    def _with_subscription(self) -> dict:
        """让 `qaFace` 订阅 `qaSource`（`trigger.eventId`）。"""
        project = sample_project()
        made = re_.edit_event(project, "qaSource", "create",
                              trigger={"id": "qaSource", "flowId": "main",
                                       "binding": {"state": "tie"}},
                              payment=[], result=[])
        self.assertTrue(made.ok, made.diagnostics)
        package = made.package
        # `trigger` 的形状按契约：kind 固定 region_segment_committed，
        # 还要 eventId 与 segment（payment/result）
        event_of(package, "qaFace")["trigger"] = {
            "kind": "region_segment_committed",
            "eventId": "qaSource",
            "segment": "result",
        }
        return package

    def test_rename_syncs_subscription(self) -> None:
        """改名要同步订阅方的 `trigger.eventId`。"""
        package = self._with_subscription()
        result = re_.edit_event(package, "qaSource", "rename",
                                {"id": "qaSourceNew"})
        self.assertTrue(result.ok, result.diagnostics)
        trigger = event_of(result.package, "qaFace").get("trigger") or {}
        self.assertEqual(trigger.get("eventId"), "qaSourceNew")
        synced = result.detail.get("syncedReferences") or []
        self.assertTrue(any("trigger.eventId" in one for one in synced), synced)

    def test_remove_subscribed_source_is_refused(self) -> None:
        """有订阅的来源事件不能删；定位订阅方与 `trigger.eventId`，不级联删除。"""
        package = self._with_subscription()
        before = json.dumps(package, sort_keys=True, ensure_ascii=False)
        result = re_.edit_event(package, "qaSource", "remove")
        self.assertFalse(result.ok, "被订阅的事件不能删")
        self.assertEqual(result.diagnostics[0]["code"], "EVENT-018")
        message = str(result.diagnostics[0]["message"])
        self.assertIn("trigger.eventId", message)
        self.assertIn("qaFace", message, "要定位到订阅方")
        self.assertIsNotNone(event_of(result.package, "qaSource"), "原件保留")
        self.assertEqual(
            json.dumps(result.package, sort_keys=True, ensure_ascii=False),
            before, "不级联删除、返回原工程")


if __name__ == "__main__":
    unittest.main()
