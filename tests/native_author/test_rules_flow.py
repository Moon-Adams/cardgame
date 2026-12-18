"""M025 流程与状态编辑回归（C410 前向继续，C403 细则 2）。

行内要点：

- `edit_flow(project, flow_id, operation, states, exits, input_spec)` 返回候选与诊断；
- 必验：**状态增改、排序、在用删除定位、入口出口、选牌收集区**；
- 保存重开后用 `tools/compile_run_driver.py` 核所选出口及等待输入。

契约依据：`FlowDefinition`（必填 `id`/`states`，**首项为入口**，出口与事件按
`flows[].states` 取值校验）；「等待输入」在 0.2.9 不是作者字段，由
`compile_run_driver` 运行后以 `waitingAt` 报出（第 659-785 行）。

具名运行：
```powershell
./.venv/Scripts/python.exe -B -m unittest tests.native_author.test_rules_flow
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
from native_author import rules_flow as rf         # noqa: E402
from native_author import rules_query as rq       # noqa: E402


def sample_project() -> dict:
    return ra.load_sample_project()


def flow_of(project: dict, flow_id: str = "main") -> dict:
    for one in project["document"]["flows"]:
        if one["id"] == flow_id:
            return one
    raise AssertionError(f"没有流程 {flow_id}")


class ReadTests(unittest.TestCase):
    def test_lists_flow_with_entry_and_events(self) -> None:
        project = sample_project()
        flows = rf.read_flows(project)
        self.assertEqual([one["flowId"] for one in flows], ["main"])
        self.assertEqual(flows[0]["states"], ["tie"])
        self.assertEqual(flows[0]["entry"], "tie", "首项是入口状态")
        self.assertEqual(flows[0]["events"], ["qaFace"])


class CreateRemoveTests(unittest.TestCase):
    def test_create_requires_at_least_one_state(self) -> None:
        project = sample_project()
        result = rf.edit_flow(project, "side", "create", states=[])
        self.assertFalse(result.ok)
        self.assertEqual(result.diagnostics[0]["code"], "FLOW-004")

    def test_create_then_read(self) -> None:
        project = sample_project()
        result = rf.edit_flow(project, "side", "create", states=["a", "b"])
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(flow_of(result.package, "side")["states"], ["a", "b"])
        self.assertEqual(rf.read_flows(result.package)[1]["entry"], "a")

    def test_create_duplicate_flow_rejected(self) -> None:
        project = sample_project()
        result = rf.edit_flow(project, "main", "create", states=["x"])
        self.assertFalse(result.ok)
        self.assertEqual(result.diagnostics[0]["code"], "FLOW-003")

    def test_remove_in_use_flow_is_located(self) -> None:
        """流程被事件使用 → 拒绝并指出是哪个事件。"""
        project = sample_project()
        result = rf.edit_flow(project, "main", "remove")
        self.assertFalse(result.ok)
        self.assertEqual(result.diagnostics[0]["code"], "FLOW-006")
        self.assertIn("qaFace", result.diagnostics[0]["message"])

    def test_remove_free_flow_works(self) -> None:
        project = sample_project()
        made = rf.edit_flow(project, "side", "create", states=["a"])
        self.assertTrue(made.ok, made.diagnostics)
        removed = rf.edit_flow(made.package, "side", "remove")
        self.assertTrue(removed.ok, removed.diagnostics)
        self.assertEqual([one["flowId"]
                          for one in rf.read_flows(removed.package)], ["main"])


class StateTests(unittest.TestCase):
    def test_add_state_appends(self) -> None:
        project = sample_project()
        result = rf.edit_flow(project, "main", "add_state", states=["tie2"])
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(flow_of(result.package)["states"], ["tie", "tie2"])
        self.assertEqual(rf.read_flows(result.package)[0]["entry"], "tie",
                         "追加不改入口")

    def test_add_duplicate_state_rejected(self) -> None:
        project = sample_project()
        result = rf.edit_flow(project, "main", "add_state", states=["tie"])
        self.assertFalse(result.ok)
        self.assertEqual(result.diagnostics[0]["code"], "FLOW-009")

    def test_remove_in_use_state_is_located(self) -> None:
        """**在用删除定位**：把事件绑定与 control.transition 两处都列出来。"""
        project = sample_project()
        result = rf.edit_flow(project, "main", "remove_state", states=["tie"])
        self.assertFalse(result.ok)
        diagnostic = result.diagnostics[0]
        self.assertEqual(diagnostic["code"], "FLOW-012")
        self.assertIn("binding.state", diagnostic["message"])
        self.assertIn("control.transition", diagnostic["message"])
        self.assertIn("qaFace", diagnostic["message"])

    def test_state_references_public_helper(self) -> None:
        project = sample_project()
        refs = rf.state_references(project, "main", "tie")
        self.assertEqual(len(refs), 2)
        self.assertTrue(any("binding.state" in one for one in refs))
        self.assertTrue(any("control.transition" in one for one in refs))

    def test_remove_unknown_state_rejected(self) -> None:
        project = sample_project()
        result = rf.edit_flow(project, "main", "remove_state", states=["absent"])
        self.assertFalse(result.ok)
        self.assertEqual(result.diagnostics[0]["code"], "FLOW-011")

    def test_cannot_remove_last_state(self) -> None:
        project = sample_project()
        added = rf.edit_flow(project, "side", "create", states=["only"])
        self.assertTrue(added.ok, added.diagnostics)
        result = rf.edit_flow(added.package, "side", "remove_state",
                              states=["only"])
        self.assertFalse(result.ok)
        self.assertEqual(result.diagnostics[0]["code"], "FLOW-013")


class ReorderTests(unittest.TestCase):
    def test_reorder_changes_entry(self) -> None:
        project = sample_project()
        added = rf.edit_flow(project, "main", "add_state", states=["tie2"])
        self.assertTrue(added.ok, added.diagnostics)
        reordered = rf.edit_flow(added.package, "main", "reorder_states",
                                 states=["tie2", "tie"])
        self.assertTrue(reordered.ok, reordered.diagnostics)
        self.assertEqual(flow_of(reordered.package)["states"], ["tie2", "tie"])
        self.assertEqual(rf.read_flows(reordered.package)[0]["entry"], "tie2",
                         "排序后首项就是新入口")

    def test_reorder_must_be_same_set(self) -> None:
        project = sample_project()
        result = rf.edit_flow(project, "main", "reorder_states",
                              states=["tie", "extra"])
        self.assertFalse(result.ok)
        self.assertEqual(result.diagnostics[0]["code"], "FLOW-014")


class ExitBindingTests(unittest.TestCase):
    """同流程**同一状态**只允许绑定一个查询出口。"""

    def _with_query_exit(self, project: dict, query_id: str,
                         state_id: str) -> dict:
        created = rq.edit_query(project, query_id, "create",
                                {"basis": "committed_state"})
        self.assertTrue(created.ok, created.diagnostics)
        added = rq.edit_query(created.package, query_id, "add_exit", {
            "exit": {"id": f"{query_id}_e", "flow": "main",
                     "state": state_id, "condition": "allow",
                     "target": state_id}})
        self.assertTrue(added.ok, added.diagnostics)
        return added.package

    def test_two_queries_on_same_state_are_refused(self) -> None:
        project = sample_project()
        first = self._with_query_exit(project, "q1", "tie")
        second = self._with_query_exit(first, "q2", "tie")
        # 现在同 state 被 q1/q2 两个出口绑定 → 再加状态时应被拒
        result = rf.edit_flow(second, "main", "add_state", states=["tie3"])
        self.assertFalse(result.ok)
        self.assertEqual(result.diagnostics[0]["code"], "FLOW-010")
        self.assertIn("q1", result.diagnostics[0]["message"])
        self.assertIn("q2", result.diagnostics[0]["message"])

    def test_single_query_exit_does_not_block(self) -> None:
        project = sample_project()
        one = self._with_query_exit(project, "q1", "tie")
        result = rf.edit_flow(one, "main", "add_state", states=["tie3"])
        self.assertTrue(result.ok, result.diagnostics)


class UnsupportedTests(unittest.TestCase):
    def test_exits_are_not_stored_on_flow(self) -> None:
        project = sample_project()
        result = rf.edit_flow(project, "main", "add_state", states=["x"],
                              exits=[{"id": "e"}])
        self.assertFalse(result.ok)
        self.assertEqual(result.diagnostics[0]["code"], "FLOW-001")

    def test_input_spec_has_no_slot_in_029(self) -> None:
        """「等待输入」不是作者字段；非空即拒，不自造字段。"""
        project = sample_project()
        result = rf.edit_flow(project, "main", "add_state", states=["x"],
                              input_spec={"kind": "pick_card"})
        self.assertFalse(result.ok)
        self.assertEqual(result.diagnostics[0]["code"], "FLOW-002")
        self.assertIn("waitingAt", result.diagnostics[0]["message"])

    def test_diagnostics_keep_project(self) -> None:
        project = sample_project()
        before = json.dumps(project, sort_keys=True)
        rf.edit_flow(project, "main", "remove_state", states=["tie"])
        self.assertEqual(json.dumps(project, sort_keys=True), before)


class SaveReopenRunTests(unittest.TestCase):
    """保存重开后用 `compile_run_driver` 核等待输入（C403 要求的真跑）。"""

    def test_saved_flow_survives_and_runs(self) -> None:
        project = sample_project()
        # 只**追加**状态：入口仍是 tie，事件绑定保持一致
        added = rf.edit_flow(project, "main", "add_state", states=["tie2"])
        self.assertTrue(added.ok, added.diagnostics)

        directory = Path(tempfile.mkdtemp(prefix="m025flow_"))
        try:
            target = directory / "流程 工程.json"
            saved = rd.save_rules_project(added.package, target)
            self.assertTrue(saved.ok, saved.diagnostics)
            back = rd.read_rules_project(target.read_text(encoding="utf-8"))
            self.assertTrue(back.ok, back.diagnostics)
            self.assertEqual(flow_of(back.package)["states"], ["tie", "tie2"])
            self.assertEqual(rf.read_flows(back.package)[0]["entry"], "tie")

            # 真跑：选出入口状态的事件并读 waitingAt
            assembled = ra.assemble_project(back.package)
            self.assertTrue(assembled.ok, assembled.diagnostics)
            from region_event_session import RegionEventSessionManager
            manager = RegionEventSessionManager()
            opened = manager.open({
                "package": assembled.document, "planSource": "author",
                "entries": [{"eventId": "qaFace"}], "selections": [],
            })
            self.assertTrue(opened.get("ok"),
                            opened.get("diagnostics") or opened.get("error"))
            stepped = manager.command(opened["sessionId"], "s1", "step", {})
            self.assertTrue(stepped.get("ok"), stepped.get("error"))
            self.assertIn("pending", stepped, "回执要带等待输入的位置")
        finally:
            for one in directory.glob("*"):
                one.unlink()
            directory.rmdir()

    def test_reordering_entry_away_breaks_bound_events(self) -> None:
        """**真跑抓到的真实约束**：把入口改到别的状态后，绑在旧状态的事件会被运行端拒绝。

        这说明排序不是纯数组操作——事件 `binding.state` 与 `control.transition`
        必须跟着一致。本片**不自动搬动事件绑定**（那会改到事件语义），
        所以这里把守卫钉住：不一致就该被拒绝，而不是悄悄跑起来。
        """
        project = sample_project()
        added = rf.edit_flow(project, "main", "add_state", states=["tie2"])
        self.assertTrue(added.ok, added.diagnostics)
        reordered = rf.edit_flow(added.package, "main", "reorder_states",
                                 states=["tie2", "tie"])
        self.assertTrue(reordered.ok, "模型层允许排序（它是数组操作）")

        assembled = ra.assemble_project(reordered.package)
        self.assertTrue(assembled.ok, assembled.diagnostics)
        from region_event_session import RegionEventSessionManager
        manager = RegionEventSessionManager()
        opened = manager.open({
            "package": assembled.document, "planSource": "author",
            "entries": [{"eventId": "qaFace"}], "selections": [],
        })
        self.assertFalse(opened.get("ok"),
                         "入口换走后事件仍绑旧状态，运行端必须拒绝")
        text = json.dumps(opened.get("error") or opened.get("diagnostics"),
                          ensure_ascii=False)
        self.assertIn("tie2", text)


class ReferenceAndBindingTests(unittest.TestCase):
    """C411 `QA-M025-REF01` / `QA-M025-BIND01`。"""

    def _base(self):
        from native_author import rules_assembly as ra
        project = ra.load_sample_project()
        document = project["document"]
        document["flows"] = [{"id": "main", "states": ["s1", "s2", "s3"],
                              "entry": "s1"}]
        document["queries"] = [{
            "id": "qA",
            "expression": {"basis": "committed_state", "nodes": [], "exits": [
                {"id": "e", "flow": "main", "state": "s1",
                 "target": "s2"}]},
        }]
        document["patterns"] = []
        document["events"] = []
        return project

    def test_pattern_exit_target_blocks_state_removal(self) -> None:
        """牌型图的 `exits[].target` 引用状态 -> 拒绝删除并给路径。"""
        project = self._base()
        project["document"]["patterns"] = [{
            "id": "qaPattern",
            "expression": {"basis": "committed_state", "nodes": [], "exits": [
                {"id": "qaPatternExit", "flow": "main", "state": "s2",
                 "target": "s3"}]}}]
        result = rf.edit_flow(project, "main", "remove_state", ["s3"])
        self.assertFalse(result.ok, "牌型引用必须拦")
        message = str(result.diagnostics[0])
        self.assertIn("patterns[0](qaPattern)", message)

    def test_event_condition_graph_blocks_state_removal(self) -> None:
        """事件条件图的 `exits[].target` 引用状态 -> 拒绝。"""
        project = self._base()
        project["document"]["events"] = [{
            "id": "qaFace", "flowId": "main",
            "condition": {"graph": {
                "basis": "committed_state", "nodes": [],
                "exits": [{"id": "qaEventConditionExit", "flow": "main",
                           "state": "s1", "target": "s3"}]}}}]
        result = rf.edit_flow(project, "main", "remove_state", ["s3"])
        self.assertFalse(result.ok, "事件条件图引用必须拦")
        self.assertIn("condition", str(result.diagnostics[0]))

    def test_rename_blocked_by_query_exit_flow(self) -> None:
        """查询出口 `<flow>` 引用流程 -> 改名要拒。"""
        result = rf.edit_flow(self._base(), "main", "rename", ["mainRenamed"])
        self.assertFalse(result.ok, "被引用的流程不能改名")
        message = str(result.diagnostics[0])
        self.assertIn("queries[0](qA).exits[0].flow", message)

    def test_remove_flow_blocked_by_non_entry_refs(self) -> None:
        """只有非入口状态被引用时也不能删整个流程。"""
        project = self._base()
        project["document"]["queries"][0]["expression"]["exits"] = [
            {"id": "e", "flow": "main", "state": "s2", "target": "s3"}]
        result = rf.edit_flow(project, "main", "remove", [])
        self.assertFalse(result.ok, "流程仍被出口引用")
        self.assertIn("仍被引用", str(result.diagnostics[0]))

    def test_unused_state_still_removable(self) -> None:
        """对照：没有任何引用时仍可删状态。"""
        result = rf.edit_flow(self._base(), "main", "remove_state", ["s3"])
        self.assertTrue(result.ok, result.diagnostics)

    def test_competing_graphs_across_collections_refused(self) -> None:
        """同源状态的另一张图（跨 `queries`/`patterns`）要拒并列出双方。"""
        project = self._base()
        project["document"]["patterns"] = [{
            "id": "pCompeting",
            "expression": {"basis": "committed_state", "nodes": [], "exits": [
                {"id": "competingExit", "flow": "main", "state": "s1",
                 "target": "s3"}]}}]
        result = rf.edit_flow(project, "main", "add_state", ["s4"])
        self.assertFalse(result.ok, "两张图竞争同一源状态必须拒")
        message = str(result.diagnostics[0])
        self.assertIn("pCompeting", message)
        self.assertIn("qA", message)

    def test_same_graph_multi_exit_and_else_is_legal(self) -> None:
        """对照：同一张图多个出口 + `isElse` 兜底都合法。"""
        project = self._base()
        project["document"]["queries"][0]["expression"]["exits"] = [
            {"id": "e1", "flow": "main", "state": "s1", "target": "s2"},
            {"id": "e2", "flow": "main", "state": "s1", "target": "s3"},
            {"id": "e3", "isElse": True, "flow": "main", "state": "s1",
             "target": "s3"}]
        result = rf.edit_flow(project, "main", "add_state", ["s4"])
        self.assertTrue(result.ok, result.diagnostics)


class InputRoundAndGraphIdentityTests(unittest.TestCase):
    """C413：`inputRounds` 挂在**流程**上；图身份要含**集合 + ID**。"""

    def _with_rounds(self, *, state: str, round_state: str) -> dict:
        from native_author import rules_assembly as ra
        project = ra.load_sample_project()
        document = project["document"]
        document["flows"] = [{
            "id": "main",
            "states": [state, "win", "loss", "tie"],
            "entry": state,
            "inputRounds": [
                {"id": "pick", "stateId": state, "mode": "all"},
                {"id": "second", "stateId": round_state, "mode": "one"},
            ],
        }]
        document["queries"] = []
        document["patterns"] = []
        document["events"] = []
        return project

    def test_flow_input_round_reference_is_found(self) -> None:
        """输入轮引用的状态要能定位到 `flows[i].inputRounds[j].stateId`。

        C413：v1 从 `event.get("inputRounds")` 取轮，位置错了——轮挂在**流程**上。
        """
        project = self._with_rounds(state="s1", round_state="s1")
        refs = rf.state_references(project, "main", "s1")
        self.assertTrue(any("inputRounds[1].stateId" in one for one in refs),
                        refs)
        self.assertTrue(any("inputRounds[0].stateId" in one for one in refs),
                        refs)

    def test_round_referenced_state_removal_refused(self) -> None:
        project = self._with_rounds(state="s1", round_state="s1")
        result = rf.edit_flow(project, "main", "remove_state", ["s1"])
        self.assertFalse(result.ok, "被输入轮引用的状态不能删")
        self.assertIn("inputRounds", str(result.diagnostics[0]))

    def test_same_name_graphs_in_two_collections_refused(self) -> None:
        """`queries/qA` 与 `patterns/qA` 是**两张**图，要按集合区分。"""
        project = self._with_rounds(state="s1", round_state="s1")
        document = project["document"]
        document["flows"][0]["inputRounds"] = []
        document["queries"] = [{
            "id": "qA",
            "expression": {"basis": "committed_state", "nodes": [], "exits": [
                {"id": "e", "flow": "main", "state": "s1",
                 "target": "win"}]}}]
        document["patterns"] = [{
            "id": "qA",
            "expression": {"basis": "committed_state", "nodes": [], "exits": [
                {"id": "e2", "flow": "main", "state": "s1",
                 "target": "loss"}]}}]
        result = rf.edit_flow(project, "main", "add_state", ["probe413"])
        self.assertFalse(result.ok, "同名不同集合的两张图必须算竞争")
        message = str(result.diagnostics[0])
        self.assertIn("queries/qA", message)
        self.assertIn("patterns/qA", message)

    def test_conflict_returns_input_package(self) -> None:
        """冲突时要用**原工程**返回，不能把新状态留在结果包里。"""
        project = self._with_rounds(state="s1", round_state="s1")
        document = project["document"]
        document["flows"][0]["inputRounds"] = []
        document["queries"] = [{
            "id": "qA",
            "expression": {"basis": "committed_state", "nodes": [], "exits": [
                {"id": "e", "flow": "main", "state": "s1",
                 "target": "win"}]}}]
        document["patterns"] = [{
            "id": "qA",
            "expression": {"basis": "committed_state", "nodes": [], "exits": [
                {"id": "e2", "flow": "main", "state": "s1",
                 "target": "loss"}]}}]
        before = json.dumps(project, sort_keys=True, ensure_ascii=False)
        result = rf.edit_flow(project, "main", "add_state", ["probe413"])
        self.assertFalse(result.ok)
        after = json.dumps(result.package, sort_keys=True, ensure_ascii=False)
        self.assertEqual(after, before, "失败要返回输入工程")


if __name__ == "__main__":
    unittest.main()
