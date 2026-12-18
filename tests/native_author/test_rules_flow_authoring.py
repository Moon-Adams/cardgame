"""M025 续作：选牌输入轮回归（C411-F 第 1 项，C413 派给前向）。

行内要点（逐条对应 C411-F 第 1 项）：

- `read_input_round(project, flow_id, round_id)` 与
  `edit_input_round(project, flow_id, declaration)` 按 **id** 读写选中流程的
  `inputRounds`，**保留其他轮**；
- 页面可配轮 ID、状态、参与者、选牌字段与各人取牌区，**保持 `mode="all"`**；
- 形状与判据照 `packages/editor/src/rules-v1/pageState.ts::applyInputRound`
  （第 2051-2215 行）：`id` 非空、`stateId` 必选、参与者非空且不重复、
  `cardChoice` 三态（缺省=保留 / `null`=删除 / 对象=更新）、
  `regionByPlayer` 键**恰等**参与者、区域必须是已定义的 region；
- 失败时**原工程不变**（与 `return {state, diagnostics}` 同义）。

**一句话更正**：我在 M025 首交时说「0.2.9 没有作者侧输入字段」是错的——声明在
`flows[].inputRounds`。本片就是补它。

具名运行：
```powershell
./.venv/Scripts/python.exe -B -m unittest tests.native_author.test_rules_flow_authoring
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

from native_author import rules_assembly as ra          # noqa: E402
from native_author import rules_document as rd          # noqa: E402
from native_author import rules_flow_authoring as rfa    # noqa: E402

C411 = ROOT / "reports/codex/TASK-00-15/20261209-round411"
C413 = ROOT / "reports/codex/TASK-00-15/20261209-round413"


def input1_project() -> dict:
    """C411 实测的 `input1.json` 文档，装进真实工程外壳。"""
    inner = json.loads((C411 / "input1.json").read_text(encoding="utf-8"))["package"]
    project = ra.load_sample_project()
    project["document"] = inner
    return project


def round_of(project: dict, round_id: str, flow_id: str = "main") -> dict | None:
    return rfa.read_input_round(project, flow_id, round_id)


class ReadTests(unittest.TestCase):
    def test_reads_rounds_in_document_order(self) -> None:
        project = input1_project()
        self.assertEqual([one["id"] for one in
                          rfa.read_input_rounds(project, "main")], ["pick"])

    def test_reads_one_round_by_id(self) -> None:
        project = input1_project()
        one = round_of(project, "pick")
        self.assertEqual(one["stateId"], "choose")
        self.assertEqual(one["mode"], "all")
        self.assertEqual(one["participantRefs"], ["p1", "p2"])
        self.assertEqual(one["cardChoice"]["inputField"], "cardId")
        self.assertEqual(one["cardChoice"]["regionByPlayer"],
                         {"p1": "tableA", "p2": "tableB"})

    def test_unknown_round_is_none(self) -> None:
        self.assertIsNone(round_of(input1_project(), "absent"))

    def test_unknown_flow_lists_available(self) -> None:
        with self.assertRaises(ValueError) as caught:
            rfa.read_input_rounds(input1_project(), "nope")
        self.assertIn("main", str(caught.exception))


class AddRoundTests(unittest.TestCase):
    def test_add_second_round_keeps_others(self) -> None:
        """**保留其他轮**是这条的核心。"""
        project = input1_project()
        result = rfa.edit_input_round(project, "main", {
            "id": "second", "stateId": "win", "participants": "p1, p2",
            "cardChoice": {"inputField": "cardId",
                           "regionByPlayer": {"p1": "tableA",
                                              "p2": "tableB"}}})
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual([one["id"] for one in
                          rfa.read_input_rounds(result.package, "main")],
                         ["pick", "second"])
        self.assertEqual(round_of(result.package, "pick")["stateId"], "choose",
                         "原轮原样保留")

    def test_mode_is_always_all(self) -> None:
        project = input1_project()
        result = rfa.edit_input_round(project, "main", {
            "id": "second", "stateId": "win", "participants": ["p1"],
            "mode": "each",
            "cardChoice": {"inputField": "cardId",
                           "regionByPlayer": {"p1": "tableA"}}})
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(round_of(result.package, "second")["mode"], "all",
                         "旧网页只写 all，不跟着表单乱改")

    def test_existing_round_replaced_in_place(self) -> None:
        """同 id 是**整轮替换**，且保持它在数组里的位置。"""
        project = input1_project()
        first = rfa.edit_input_round(project, "main", {
            "id": "second", "stateId": "win", "participants": ["p1", "p2"],
            "cardChoice": {"inputField": "cardId",
                           "regionByPlayer": {"p1": "tableA",
                                              "p2": "tableB"}}})
        self.assertTrue(first.ok, first.diagnostics)
        again = rfa.edit_input_round(first.package, "main", {
            "id": "pick", "stateId": "choose", "participants": ["p1", "p2"],
            "cardChoice": {"inputField": "cardId",
                           "regionByPlayer": {"p1": "tableB",
                                              "p2": "tableA"}}})
        self.assertTrue(again.ok, again.diagnostics)
        self.assertEqual([one["id"] for one in
                          rfa.read_input_rounds(again.package, "main")],
                         ["pick", "second"], "替换不改顺序")
        self.assertEqual(
            round_of(again.package, "pick")["cardChoice"]["regionByPlayer"],
            {"p1": "tableB", "p2": "tableA"})


class CardChoiceTriStateTests(unittest.TestCase):
    def test_omitted_keeps_existing_choice(self) -> None:
        """缺省 = **保留**（只改参与者时不该把取牌区悄悄删掉）。"""
        project = input1_project()
        result = rfa.edit_input_round(project, "main", {
            "id": "pick", "stateId": "choose", "participants": "p1, p2"})
        self.assertTrue(result.ok, result.diagnostics)
        one = round_of(result.package, "pick")
        self.assertIn("cardChoice", one)
        self.assertEqual(one["cardChoice"]["regionByPlayer"],
                         {"p1": "tableA", "p2": "tableB"})

    def test_null_deletes_choice(self) -> None:
        project = input1_project()
        result = rfa.edit_input_round(project, "main", {
            "id": "pick", "stateId": "choose", "participants": "p1, p2",
            "cardChoice": None})
        self.assertTrue(result.ok, result.diagnostics)
        self.assertNotIn("cardChoice", round_of(result.package, "pick"),
                         "null 是明确删除，不是留个 null 键")

    def test_object_updates_choice(self) -> None:
        project = input1_project()
        result = rfa.edit_input_round(project, "main", {
            "id": "pick", "stateId": "choose", "participants": "p1",
            "cardChoice": {"inputField": "cardId",
                           "regionByPlayer": {"p1": "tableA"}}})
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(round_of(result.package, "pick")["cardChoice"]
                         ["regionByPlayer"], {"p1": "tableA"})

    def test_shrinking_participants_is_refused_not_silently_narrowed(self) -> None:
        """**C415 `QA-M025-ROUND01`**：改小参与者时**不能**静默收窄。

        我原先把"静默丢掉 p2 的键"写成了正确行为并固化在这条测试里，那是错的：
        作者只改了参与者，配置却在没有诊断的情况下变了。正确口径是
        **先比较原映射键与新参与者**，缺失/多余/空区域一律具名拒绝并返回原工程。
        """
        project = input1_project()
        before = json.dumps(project, sort_keys=True)
        result = rfa.edit_input_round(project, "main", {
            "id": "pick", "stateId": "choose", "participants": "p1"})
        self.assertFalse(result.ok, "收窄必须被拒")
        codes = {one["code"] for one in result.diagnostics}
        self.assertIn("ROUND-015", codes, "多余参与者要被点名")
        self.assertEqual(json.dumps(project, sort_keys=True), before)
        # 原两人配置**一点没变**
        self.assertEqual(
            round_of(project, "pick")["cardChoice"]["regionByPlayer"],
            {"p1": "tableA", "p2": "tableB"})

    def test_growing_participants_is_refused(self) -> None:
        """加人同理：新参与者没有取牌区，不能静默补空。"""
        project = input1_project()
        result = rfa.edit_input_round(project, "main", {
            "id": "pick", "stateId": "choose", "participants": "p1, p2, p3"})
        self.assertFalse(result.ok)
        self.assertEqual(result.diagnostics[0]["code"], "ROUND-014")
        self.assertIn("p3", result.diagnostics[0]["message"])

    def test_explicit_full_mapping_still_works(self) -> None:
        """显式给完整映射是合法对照（改参与者同时给全取牌区）。"""
        project = input1_project()
        result = rfa.edit_input_round(project, "main", {
            "id": "pick", "stateId": "choose", "participants": "p1, p2, p3",
            "cardChoice": {"inputField": "cardId",
                           "regionByPlayer": {"p1": "tableA",
                                              "p2": "tableB",
                                              "p3": "tableA"}}})
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(
            round_of(result.package, "pick")["cardChoice"]["regionByPlayer"],
            {"p1": "tableA", "p2": "tableB", "p3": "tableA"})


class ValidationTests(unittest.TestCase):
    def _rejected(self, declaration: dict, code: str) -> dict:
        project = input1_project()
        before = json.dumps(project, sort_keys=True)
        result = rfa.edit_input_round(project, "main", declaration)
        self.assertFalse(result.ok, f"{code} 应当被拒")
        self.assertEqual(result.diagnostics[0]["code"], code)
        self.assertEqual(json.dumps(project, sort_keys=True), before,
                         "失败要保原工程")
        return result.diagnostics[0]

    def test_empty_id(self) -> None:
        self._rejected({"id": "  ", "stateId": "choose",
                        "participants": "p1"}, "ROUND-001")

    def test_empty_state(self) -> None:
        self._rejected({"id": "x", "stateId": "",
                        "participants": "p1"}, "ROUND-002")

    def test_empty_participants(self) -> None:
        self._rejected({"id": "x", "stateId": "choose",
                        "participants": " , "}, "ROUND-003")

    def test_duplicate_participants_located(self) -> None:
        diagnostic = self._rejected({"id": "x", "stateId": "choose",
                                     "participants": "p1, p1"}, "ROUND-004")
        self.assertIn("p1", diagnostic["message"])

    def test_unknown_state_lists_available(self) -> None:
        diagnostic = self._rejected({"id": "x", "stateId": "absent",
                                     "participants": "p1"}, "ROUND-006")
        self.assertIn("choose", diagnostic["message"], "应列出可选状态")

    def test_empty_input_field(self) -> None:
        self._rejected({"id": "x", "stateId": "choose",
                        "participants": "p1",
                        "cardChoice": {"inputField": " ",
                                       "regionByPlayer": {"p1": "tableA"}}},
                       "ROUND-008")

    def test_missing_region_for_participant(self) -> None:
        diagnostic = self._rejected({
            "id": "x", "stateId": "choose", "participants": "p1, p2",
            "cardChoice": {"inputField": "cardId",
                           "regionByPlayer": {"p1": "tableA"}}}, "ROUND-010")
        self.assertIn("p2", diagnostic["message"])

    def test_unknown_region_lists_available(self) -> None:
        diagnostic = self._rejected({
            "id": "x", "stateId": "choose", "participants": "p1",
            "cardChoice": {"inputField": "cardId",
                           "regionByPlayer": {"p1": "nowhere"}}}, "ROUND-011")
        self.assertIn("tableA", diagnostic["message"])

    def test_extra_player_in_mapping(self) -> None:
        diagnostic = self._rejected({
            "id": "x", "stateId": "choose", "participants": "p1",
            "cardChoice": {"inputField": "cardId",
                           "regionByPlayer": {"p1": "tableA",
                                              "p9": "tableB"}}}, "ROUND-012")
        self.assertIn("p9", diagnostic["message"])

    def test_participants_split_on_commas_and_spaces(self) -> None:
        self.assertEqual(rfa.parse_participants("p1, p2 p3，p4"),
                         ["p1", "p2", "p3", "p4"])


class SaveReopenTests(unittest.TestCase):
    def test_saved_rounds_survive_and_compile(self) -> None:
        """保存重开：轮声明还在，且整份工程仍能通过校验。"""
        project = input1_project()
        added = rfa.edit_input_round(project, "main", {
            "id": "second", "stateId": "win", "participants": ["p1", "p2"],
            "cardChoice": {"inputField": "cardId",
                           "regionByPlayer": {"p1": "tableA",
                                              "p2": "tableB"}}})
        self.assertTrue(added.ok, added.diagnostics)
        directory = Path(tempfile.mkdtemp(prefix="m025round_"))
        try:
            target = directory / "输入轮 工程.json"
            saved = rd.save_rules_project(added.package, target)
            self.assertTrue(saved.ok, saved.diagnostics)
            back = rd.read_rules_project(target.read_text(encoding="utf-8"))
            self.assertTrue(back.ok, back.diagnostics)
            self.assertEqual([one["id"] for one in
                              rfa.read_input_rounds(back.package, "main")],
                             ["pick", "second"])
            self.assertEqual(
                rfa.read_input_round(back.package, "main", "second")
                ["mode"], "all")
        finally:
            for one in directory.glob("*"):
                one.unlink()
            directory.rmdir()


class C413BeforeTests(unittest.TestCase):
    """C413 的 `before.json`：`second` 轮引用 `pickLater`，删除必须被拒。

    这条原本测的是 `rules_flow._state_owners`（返修持有的 REF01）。
    本片**不写** `rules_flow.py`，所以这里只核本模块能保证的事：
    能被正确读出的轮声明（供修复后的引用保护使用）。
    """

    def test_second_round_is_readable(self) -> None:
        path = C413 / "before.json"
        if not path.exists():
            self.skipTest("C413 before.json 不在")
        data = json.loads(path.read_text(encoding="utf-8"))
        drops = data if "package" in data else {"document": data}
        project = ra.load_sample_project()
        project["document"] = drops["package"]
        rounds = rfa.read_input_rounds(project, "main")
        self.assertEqual([one["id"] for one in rounds], ["pick", "second"])
        second = rfa.read_input_round(project, "main", "second")
        self.assertEqual(second["stateId"], "pickLater",
                         "second 轮指向 pickLater，删除该状态时不能放过")


class RenameStateTests(unittest.TestCase):
    """C411-F 第 2 项。在用保护复用 C414 已修并经 C 签的 `state_references`。"""

    def _project(self) -> dict:
        """`input1` 的四个状态**都被 `compare` 事件引用**，所以真实路径是：
        先加一个没有人引用的状态，再给它改名。
        """
        from native_author import rules_flow as rf
        project = input1_project()
        added = rf.edit_flow(project, "main", "add_state", states=["spare"])
        self.assertTrue(added.ok, added.diagnostics)
        # 确认它真的没被引用，否则这条测试就名不副实
        self.assertEqual(rf.state_references(added.package, "main", "spare"), [])
        return added.package

    def test_renames_unused_state_keeping_order(self) -> None:
        project = self._project()
        result = rfa.rename_state(project, "main", "spare", "reserve")
        self.assertTrue(result.ok, result.diagnostics)
        states = next(one["states"] for one in
                      (result.package["document"]["flows"])
                      if one["id"] == "main")
        self.assertEqual(states, ["choose", "win", "loss", "tie", "reserve"],
                         "只换名字，次序不变")

    def test_empty_name_rejected(self) -> None:
        project = self._project()
        result = rfa.rename_state(project, "main", "spare", "  ")
        self.assertFalse(result.ok)
        self.assertEqual(result.diagnostics[0]["code"], "RENAME-001")

    def test_duplicate_name_rejected(self) -> None:
        project = self._project()
        result = rfa.rename_state(project, "main", "spare", "tie")
        self.assertFalse(result.ok)
        self.assertEqual(result.diagnostics[0]["code"], "RENAME-005")

    def test_four_original_states_are_all_in_use(self) -> None:
        """反证：`input1` 的四个状态都真的在用，所以下面那条测试才有意义。"""
        from native_author import rules_flow as rf
        project = input1_project()
        for state in ("choose", "win", "loss", "tie"):
            self.assertTrue(rf.state_references(project, "main", state),
                            f"{state} 应当有引用")

    def test_unknown_state_lists_available(self) -> None:
        project = self._project()
        result = rfa.rename_state(project, "main", "absent", "new")
        self.assertFalse(result.ok)
        self.assertEqual(result.diagnostics[0]["code"], "RENAME-004")
        self.assertIn("choose", result.diagnostics[0]["message"])

    def test_in_use_state_is_located(self) -> None:
        """被引用（`loss` 被 `compare` 事件的出口 target 引用）就拒绝并给定位。"""
        project = input1_project()
        before = json.dumps(project, sort_keys=True)
        result = rfa.rename_state(project, "main", "loss", "defeat")
        self.assertFalse(result.ok)
        self.assertEqual(result.diagnostics[0]["code"], "RENAME-006")
        self.assertIn("compare", result.diagnostics[0]["message"])
        self.assertEqual(json.dumps(project, sort_keys=True), before,
                         "被拒要保原工程")


class BuildStateQueryTests(unittest.TestCase):
    """C411-F 第 3 项，判据照 `queryCreation.ts::buildStateQuery`。"""

    def _project(self) -> dict:
        project = input1_project()
        # 去掉可能存在的既有图，保证"首个图"的前提
        project["document"]["queries"] = []
        return project

    def test_creates_graph_matching_the_authoritative_shape(self) -> None:
        project = self._project()
        result = rfa.build_state_query(
            project, query_id="q1", flow_id="main", state_id="choose",
            target="win", condition="true")
        self.assertTrue(result.ok, result.diagnostics)
        bag = result.package["document"]["queries"]
        self.assertEqual(len(bag), 1)
        expression = bag[0]["expression"]
        self.assertEqual(expression["basis"], "committed_state")
        self.assertEqual([one["id"] for one in expression["nodes"]], ["allow"])
        node = expression["nodes"][0]
        self.assertEqual(node["type"], {"type": "bool"})
        # `literal.type` 必须是**字符串**（TypedValue.type）
        self.assertEqual(node["literal"], {"type": "bool", "value": True})
        self.assertEqual(expression["exits"][0],
                         {"id": "go", "flow": "main", "state": "choose",
                          "condition": "allow", "target": "win"})

    def test_second_graph_on_same_state_is_refused_with_existing(self) -> None:
        """**不悄悄建竞争图**：已有图要返回既有 id 并提示编辑。"""
        project = self._project()
        first = rfa.build_state_query(
            project, query_id="q1", flow_id="main", state_id="choose",
            target="win", condition="true")
        self.assertTrue(first.ok, first.diagnostics)
        again = rfa.build_state_query(
            first.package, query_id="q2", flow_id="main", state_id="choose",
            target="loss", condition="false")
        self.assertFalse(again.ok)
        self.assertEqual(again.diagnostics[0]["code"], "STATEQ-008")
        self.assertIn("q1", again.diagnostics[0]["message"])
        self.assertEqual((again.detail or {}).get("existing"), ["q1"])

    def test_multiple_existing_graphs_are_all_listed(self) -> None:
        """多个既有匹配图**必须全部列出**，不任选其一。"""
        project = self._project()
        one = rfa.build_state_query(
            project, query_id="qA", flow_id="main", state_id="choose",
            target="win", condition="true")
        self.assertTrue(one.ok, one.diagnostics)
        # 手工再放一张同状态的牌型图（另一个集合）
        one.package["document"].setdefault("patterns", []).append({
            "id": "pB",
            "expression": {"basis": "committed_state", "nodes": [],
                           "exits": [{"id": "go", "flow": "main",
                                      "state": "choose",
                                      "condition": "allow",
                                      "target": "tie"}]}})
        again = rfa.build_state_query(
            one.package, query_id="qC", flow_id="main", state_id="choose",
            target="win", condition="true")
        self.assertFalse(again.ok)
        message = again.diagnostics[0]["message"]
        self.assertIn("qA", message)
        self.assertIn("pB", message)
        self.assertIn("牌型", message, "要指明所在集合")

    def test_find_state_queries_across_collections(self) -> None:
        project = self._project()
        one = rfa.build_state_query(
            project, query_id="qA", flow_id="main", state_id="choose",
            target="win", condition="true")
        self.assertTrue(one.ok, one.diagnostics)
        found = rfa.find_state_queries_across(one.package, "main", "choose")
        self.assertEqual(found["ids"], ["qA"])
        self.assertEqual(found["collections"], ["queries"])
        self.assertEqual(
            rfa.find_state_queries_across(one.package, "main", "tie")["ids"],
            [], "目标状态不算源状态绑定")

    def test_missing_fields_named(self) -> None:
        project = self._project()
        result = rfa.build_state_query(
            project, query_id="", flow_id="main", state_id="choose",
            target="win", condition="true")
        self.assertFalse(result.ok)
        self.assertEqual(result.diagnostics[0]["code"], "STATEQ-001")

    def test_bad_condition(self) -> None:
        project = self._project()
        result = rfa.build_state_query(
            project, query_id="q1", flow_id="main", state_id="choose",
            target="win", condition="yes")
        self.assertFalse(result.ok)
        self.assertEqual(result.diagnostics[0]["code"], "STATEQ-002")

    def test_unknown_flow_state_target(self) -> None:
        project = self._project()
        for kwargs, code in (
                ({"flow_id": "nope", "state_id": "choose", "target": "win"},
                 "STATEQ-003"),
                ({"flow_id": "main", "state_id": "nope", "target": "win"},
                 "STATEQ-004"),
                ({"flow_id": "main", "state_id": "choose", "target": "nope"},
                 "STATEQ-005")):
            result = rfa.build_state_query(
                project, query_id="q1", condition="true", **kwargs)
            self.assertFalse(result.ok)
            self.assertEqual(result.diagnostics[0]["code"], code, kwargs)

    def test_duplicate_query_id_rejected(self) -> None:
        project = self._project()
        first = rfa.build_state_query(
            project, query_id="q1", flow_id="main", state_id="choose",
            target="win", condition="true")
        self.assertTrue(first.ok, first.diagnostics)
        again = rfa.build_state_query(
            first.package, query_id="q1", flow_id="main", state_id="tie",
            target="win", condition="true")
        self.assertFalse(again.ok)
        self.assertEqual(again.diagnostics[0]["code"], "STATEQ-007")


if __name__ == "__main__":
    unittest.main()
