"""M021 查询图与节点回归（模型层）。

契约依据：`reports/codex/TASK-00-15/20261208-round369/m021.md` 与
`rules-v1/0.2.9/expression.schema.json#/$defs`（ExprNode / ExpressionGraph / FlowExit / ArgRef）。

行内验收：新建、改名、删除图和**读值/常量/参数/逻辑节点**，编排出口与顺序并重开；
**非法类型**、**在用删除定位节点**，未应用输入保留。

规则窗接线归 `rules_window.py`（当前由返修线持有）；独立判定页控件另行交付。
"""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "python"))

from native_author import rules_document as rd  # noqa: E402
from native_author import rules_query as rq  # noqa: E402

SAMPLE = (ROOT / "reports" / "codex" / "TASK-00-15" / "20261208-round369"
          / "m021-query.json")


def sample() -> dict:
    return json.loads(SAMPLE.read_text(encoding="utf-8"))


def constant(node_id: str, value) -> dict:
    return {"id": node_id, "kind": "constant", "type": {"type": "integer"},
            "literal": {"type": "integer", "value": value}}


def comparison(node_id: str, left: str, right: str) -> dict:
    return {"id": node_id, "kind": "tool", "type": {"type": "bool"},
            "tool": "ge", "args": [{"param": "a", "from": left},
                                   {"param": "b", "from": right}]}


class ReadTests(unittest.TestCase):
    def test_lists_both_graphs(self) -> None:
        got = rq.read_queries(sample())
        self.assertEqual([one["queryId"] for one in got], ["qA", "qB"])
        self.assertEqual({one["basis"] for one in got}, {"committed_state"})

    def test_read_full_graph(self) -> None:
        got = rq.read_query(sample(), "qA")
        self.assertEqual([one["id"] for one in got["nodes"]],
                         ["threshold", "pcv", "cmp"], "节点按原顺序")
        self.assertEqual([one["id"] for one in got["exits"]], ["e"])
        self.assertEqual(got["exits"][0]["condition"], "cmp")

    def test_two_graphs_may_reuse_node_ids(self) -> None:
        """**节点定位携带图 ID**，所以两个图可以沿用相同节点 ID。"""
        first = [one["id"] for one in rq.read_query(sample(), "qA")["nodes"]]
        second = [one["id"] for one in rq.read_query(sample(), "qB")["nodes"]]
        self.assertEqual(first, second, "真实样例就是这样")

    def test_unknown_graph(self) -> None:
        self.assertIsNone(rq.read_query(sample(), "nope"))

    def test_sample_still_reads(self) -> None:
        result = rd.read_rules_project(SAMPLE.read_text(encoding="utf-8"))
        self.assertTrue(result.ok, result.diagnostics)


class CreateRenameRemoveTests(unittest.TestCase):
    def test_create_default_graph(self) -> None:
        result = rq.edit_query(sample(), "qC", "create")
        self.assertTrue(result.ok, result.diagnostics)
        got = rq.read_query(result.package, "qC")
        self.assertEqual(got["basis"], "committed_state")
        self.assertEqual([one["kind"] for one in got["nodes"]], ["constant"])

    def test_create_duplicate_refused(self) -> None:
        result = rq.edit_query(sample(), "qA", "create")
        self.assertFalse(result.ok)
        self.assertIn("已经有图", str(result.diagnostics[0]))

    def test_rename(self) -> None:
        result = rq.edit_query(sample(), "qA", "rename", {"toId": "qZ"})
        self.assertTrue(result.ok, result.diagnostics)
        ids = [one["queryId"] for one in rq.read_queries(result.package)]
        self.assertIn("qZ", ids)
        self.assertNotIn("qA", ids)

    def test_rename_to_existing_refused(self) -> None:
        result = rq.edit_query(sample(), "qA", "rename", {"toId": "qB"})
        self.assertFalse(result.ok)
        self.assertIn("已经有图", str(result.diagnostics[0]))

    def test_rename_blank_refused(self) -> None:
        self.assertFalse(rq.edit_query(sample(), "qA", "rename",
                                       {"toId": "  "}).ok)

    def test_remove_unreferenced(self) -> None:
        result = rq.edit_query(sample(), "qA", "remove")
        self.assertTrue(result.ok, result.diagnostics)
        ids = [one["queryId"] for one in rq.read_queries(result.package)]
        self.assertEqual(ids, ["qB"])

    def test_remove_in_use_refused_with_location(self) -> None:
        project = sample()
        project["document"].setdefault("flows", []).append({
            "id": "main", "states": [{"id": "s1", "queryId": "qA"}]})
        result = rq.edit_query(project, "qA", "remove")
        self.assertFalse(result.ok)
        message = str(result.diagnostics[0])
        self.assertIn("flows[", message)
        self.assertIn("qA", message)

    def test_input_not_mutated(self) -> None:
        project = sample()
        before = json.dumps(project, sort_keys=True)
        rq.edit_query(project, "qC", "create")
        self.assertEqual(json.dumps(project, sort_keys=True), before)


class CompilerAgreementTests(unittest.TestCase):
    """C373 `QA-M021-VALIDATE01`：独立页不得采用编译器必拒的配置。"""

    def _refused(self, nodes) -> str:
        project = sample()
        project["document"]["queries"] = []
        result = rq.edit_query(project, "qX", "create", {"nodes": nodes})
        self.assertFalse(result.ok, "编译器会拒的配置必须在这里就拒")
        self.assertIsNone(result.package, "失败不返回可采用的候选")
        return " ".join(str(one) for one in result.diagnostics)

    def test_unknown_tool_rejected(self) -> None:
        message = self._refused([
            {"id": "n", "kind": "tool", "type": {"type": "bool"},
             "tool": "ghost", "args": [{"param": "a", "literal": 1}]}])
        self.assertIn("ghost", message)

    def test_missing_tool_argument_rejected(self) -> None:
        message = self._refused([
            {"id": "a", "kind": "constant", "type": {"type": "integer"},
             "literal": {"type": "integer", "value": 1}},
            {"id": "g", "kind": "tool", "type": {"type": "bool"},
             "tool": "ge", "args": [{"param": "a", "from": "a"}]}])
        self.assertIn("ge", message)
        self.assertIn("2 args", message)

    def test_operand_type_mismatch_rejected(self) -> None:
        message = self._refused([
            {"id": "a", "kind": "constant", "type": {"type": "integer"},
             "literal": {"type": "integer", "value": 1}},
            {"id": "b", "kind": "constant", "type": {"type": "bool"},
             "literal": {"type": "bool", "value": True}},
            {"id": "g", "kind": "tool", "type": {"type": "bool"},
             "tool": "ge", "args": [{"param": "a", "from": "a"},
                                    {"param": "b", "from": "b"}]}])
        self.assertIn("differ in type", message)

    def test_illegal_value_type_rejected(self) -> None:
        """模型原例：`type.type = not-a-type` 被冻结 ExpressionGraph 拒。"""
        message = self._refused([
            {"id": "n", "kind": "constant", "type": {"type": "not-a-type"},
             "literal": {"type": "integer", "value": 1}}])
        self.assertIn("not-a-type", message)

    def test_legal_graph_still_accepted(self) -> None:
        project = sample()
        project["document"]["queries"] = []
        result = rq.edit_query(project, "qX", "create", {"nodes": [
            {"id": "a", "kind": "constant", "type": {"type": "integer"},
             "literal": {"type": "integer", "value": 5}},
            {"id": "b", "kind": "constant", "type": {"type": "integer"},
             "literal": {"type": "integer", "value": 2}},
            {"id": "g", "kind": "tool", "type": {"type": "bool"},
             "tool": "ge", "args": [{"param": "a", "from": "a"},
                                    {"param": "b", "from": "b"}]}]})
        self.assertTrue(result.ok, result.diagnostics)


class AuthorReferenceTests(unittest.TestCase):
    """C378 `QA-M021-AUTHOR-REF01`：按**实际工程**核读取对象/字段与出口目标状态。

    `game` 定义只声明 `pc`；`main` 流程只有 `s1/s2/s3`。局部图校验看不出这些，
    所以未声明的读取字段与出口目标此前能被采用、保存，随后编译失败。
    """

    def _refused(self, operation, draft) -> str:
        result = rq.edit_query(sample(), "qA", operation, draft)
        self.assertFalse(result.ok, f"{operation} 必须在使用前拒")
        self.assertIsNone(result.package, "失败不返回候选")
        return " ".join(str(one) for one in result.diagnostics)

    def test_undefined_read_field_rejected(self) -> None:
        message = self._refused("add_node", {"node": {
            "id": "missingRead", "kind": "read", "type": {"type": "integer"},
            "readFrom": "game", "readField": "no_such_field"}})
        self.assertIn("no_such_field", message)
        self.assertIn("readField", message)
        self.assertIn("pc", message, "要列出该定义实际声明的字段")

    def test_undefined_exit_target_rejected(self) -> None:
        message = self._refused("add_exit", {"exit": {
            "id": "missingExit", "flow": "main", "state": "s1",
            "condition": "cmp", "target": "no_such_state"}})
        self.assertIn("no_such_state", message)
        self.assertIn("target", message)
        self.assertIn("s1", message, "要列出该流程实际声明的状态")

    def test_legal_read_field_accepted(self) -> None:
        result = rq.edit_query(sample(), "qA", "add_node", {"node": {
            "id": "pcr", "kind": "read", "type": {"type": "integer"},
            "readFrom": "game", "readField": "pc"}})
        self.assertTrue(result.ok, result.diagnostics)

    def test_legal_exit_target_accepted(self) -> None:
        result = rq.edit_query(sample(), "qA", "add_exit", {"exit": {
            "id": "newExit", "flow": "main", "state": "s1",
            "condition": "cmp", "target": "s3"}})
        self.assertTrue(result.ok, result.diagnostics)


class CardTemplateFieldTests(unittest.TestCase):
    """C379 邻例：卡模板来自**物料快照**，字段声明在 `body.cardAttributes`。

    内置 0.2.9 样例（`examples/assembly-0.2.9.json`）的开局卡 `left` 指向快照供给的
    `black`，它声明整数 `cost`（默认 3）。v1 的 `_project_context` 只读
    `document.definitions[].fields`，于是 `left.cost` 被误拒。
    """

    def _builtin(self) -> dict:
        from native_author import rules_assembly as ra
        return ra.load_sample_project()

    def test_snapshot_template_fields_are_known(self) -> None:
        """卡模板 `black` 的 `cost` 属于**卡实例**表，不属于定义自身表。

        C380：两张表必须分开——定义读取只看 `fields`，卡实例读取取模板 `cardAttributes`。
        """
        context = rq._project_context(self._builtin())
        self.assertIn("cost", context["card_fields"].get("left", set()),
                      "卡实例字段来自模板 cardAttributes")
        self.assertNotIn("cost", context["definitions"].get("black", set()),
                         "模板自身的定义表不该含 cardAttributes 键（否则 black.cost 会被误收）")

    def test_template_definition_read_is_refused(self) -> None:
        """C380 原例：读**模板定义** `black.cost` 必须在采用前被拒。

        编译器的定义读取只查本定义 `fields`；`cost` 只在 `body.cardAttributes` 里，
        所以读 `black.cost` 应当拒绝（v1 合并字段表时误收，编译才报 COMPILE-006）。
        """
        project = self._builtin()
        project["document"]["queries"] = []
        result = rq.edit_query(project, "card-read", "create", {"nodes": [
            {"id": "c380Ref", "kind": "read", "type": {"type": "integer"},
             "readFrom": "black", "readField": "cost"}]})
        self.assertFalse(result.ok, "读模板属性必须拒")
        message = str(result.diagnostics[0])
        self.assertIn("black", message)
        self.assertIn("cost", message)

    def test_legal_card_read_accepted(self) -> None:
        project = self._builtin()
        project["document"]["queries"] = []
        result = rq.edit_query(project, "card-read", "create", {"nodes": [
            {"id": "snapshotCost", "kind": "read", "type": {"type": "integer"},
             "readFrom": "left", "readField": "cost"}]})
        self.assertTrue(result.ok, result.diagnostics)

    def test_wrong_field_on_same_card_still_rejected(self) -> None:
        project = self._builtin()
        project["document"]["queries"] = []
        result = rq.edit_query(project, "card-read", "create", {"nodes": [
            {"id": "badCost", "kind": "read", "type": {"type": "integer"},
             "readFrom": "left", "readField": "no_such_card_field"}]})
        self.assertFalse(result.ok, "同一张卡不存在的字段仍要拒")
        self.assertIn("readField", str(result.diagnostics[0]))

    def test_existing_graph_can_still_be_edited(self) -> None:
        """已有 `left.cost` 读取的图，加一个无关常量不该被连带拒。"""
        project = self._builtin()
        project["document"]["queries"] = [{
            "id": "card-read",
            "expression": {"basis": "committed_state", "nodes": [
                {"id": "allow", "kind": "constant", "type": {"type": "bool"},
                 "literal": {"type": "bool", "value": True}},
                {"id": "snapshotCost", "kind": "read",
                 "type": {"type": "integer"}, "readFrom": "left",
                 "readField": "cost"}]}}]
        result = rq.edit_query(project, "card-read", "add_node", {"node": {
            "id": "additional", "kind": "constant", "type": {"type": "integer"},
            "literal": {"type": "integer", "value": 4}}})
        self.assertTrue(result.ok, result.diagnostics)

    def test_c378_bad_references_still_rejected(self) -> None:
        """C378 的两条原坏引用仍是拒绝对照。"""
        for node in ({"id": "missingRead", "kind": "read",
                      "type": {"type": "integer"}, "readFrom": "game",
                      "readField": "no_such_field"},):
            project = sample()
            project["document"]["queries"] = []
            result = rq.edit_query(project, "q", "create", {"nodes": [node]})
            self.assertFalse(result.ok, node["readField"])
        project = sample()
        result = rq.edit_query(project, "qA", "add_exit", {"exit": {
            "id": "missingExit", "flow": "main", "state": "s1",
            "condition": "cmp", "target": "no_such_state"}})
        self.assertFalse(result.ok, "不存在的出口目标仍要拒")


class NodeTests(unittest.TestCase):
    def _with_graph(self) -> dict:
        result = rq.edit_query(sample(), "qC", "create")
        self.assertTrue(result.ok, result.diagnostics)
        return result.package

    def test_add_constant_node(self) -> None:
        result = rq.edit_query(self._with_graph(), "qC", "add_node",
                               {"node": constant("two", 2)})
        self.assertTrue(result.ok, result.diagnostics)
        got = rq.read_query(result.package, "qC")
        self.assertEqual([one["id"] for one in got["nodes"]], ["allow", "two"])

    def test_add_read_node(self) -> None:
        result = rq.edit_query(self._with_graph(), "qC", "add_node", {
            "node": {"id": "pcv", "kind": "read", "type": {"type": "integer"},
                     "readFrom": "game", "readField": "pc"}})
        self.assertTrue(result.ok, result.diagnostics)

    def test_add_tool_node_with_ordered_args(self) -> None:
        middle = rq.edit_query(self._with_graph(), "qC", "add_node",
                               {"node": constant("two", 2)})
        self.assertTrue(middle.ok, middle.diagnostics)
        # C373 `QA-M021-VALIDATE01` 之后，`ge` 的两个操作数**类型必须一致**：
        # 原来拿整数 `two` 与默认的布尔 `allow` 比较，编译器必拒（整数 vs 布尔）。
        third = rq.edit_query(middle.package, "qC", "add_node",
                              {"node": constant("nine", 9)})
        self.assertTrue(third.ok, third.diagnostics)
        result = rq.edit_query(third.package, "qC", "add_node",
                               {"node": comparison("cmp2", "two", "nine")})
        self.assertTrue(result.ok, result.diagnostics)
        got = rq.read_query(result.package, "qC")
        args = got["nodes"][3]["args"]
        self.assertEqual([one["param"] for one in args], ["a", "b"], "顺序保留")

    def test_duplicate_node_id_refused(self) -> None:
        graph = self._with_graph()
        first = rq.edit_query(graph, "qC", "add_node", {"node": constant("two", 2)})
        self.assertTrue(first.ok, first.diagnostics)
        again = rq.edit_query(first.package, "qC", "add_node",
                              {"node": constant("two", 9)})
        self.assertFalse(again.ok)
        self.assertIn("必须唯一", str(again.diagnostics[0]))

    def test_illegal_node_kind_refused(self) -> None:
        result = rq.edit_query(self._with_graph(), "qC", "add_node", {
            "node": {"id": "x", "kind": "parameter", "type": {"type": "bool"}}})
        self.assertFalse(result.ok)
        self.assertIn("节点类型必须是", str(result.diagnostics[0]))

    def test_contract_extra_field_refused(self) -> None:
        """`ExprNode` 是 additionalProperties:false —— 多写 `links` 就是非法。"""
        result = rq.edit_query(self._with_graph(), "qC", "add_node", {
            "node": {"id": "x", "kind": "constant", "type": {"type": "bool"},
                     "literal": {"type": "bool", "value": True},
                     "links": []}})
        self.assertFalse(result.ok)
        self.assertIn("links", str(result.diagnostics[0]))

    def test_argref_with_both_from_and_literal_refused(self) -> None:
        graph = self._with_graph()
        first = rq.edit_query(graph, "qC", "add_node", {"node": constant("two", 2)})
        self.assertTrue(first.ok, first.diagnostics)
        result = rq.edit_query(first.package, "qC", "add_node", {
            "node": {"id": "bad", "kind": "tool", "type": {"type": "bool"},
                     "tool": "ge",
                     "args": [{"param": "a", "from": "two",
                               "literal": {"type": "integer", "value": 1}}]}})
        self.assertFalse(result.ok)
        self.assertIn("恰好", str(result.diagnostics[0]))

    def test_argref_pointing_nowhere_refused(self) -> None:
        result = rq.edit_query(self._with_graph(), "qC", "add_node",
                               {"node": comparison("cmp2", "ghost", "ghost")})
        self.assertFalse(result.ok)
        self.assertIn("不在本图里", str(result.diagnostics[0]))

    def test_remove_node_in_use_is_located(self) -> None:
        graph = self._with_graph()
        step = rq.edit_query(graph, "qC", "add_node", {"node": constant("two", 2)})
        self.assertTrue(step.ok, step.diagnostics)
        # 操作数类型必须一致（见 `QA-M021-VALIDATE01`）：两个整数才合法
        step = rq.edit_query(step.package, "qC", "add_node",
                             {"node": constant("nine", 9)})
        self.assertTrue(step.ok, step.diagnostics)
        step = rq.edit_query(step.package, "qC", "add_node",
                             {"node": comparison("cmp2", "two", "nine")})
        self.assertTrue(step.ok, step.diagnostics)
        result = rq.edit_query(step.package, "qC", "remove_node",
                               {"nodeId": "two"})
        self.assertFalse(result.ok)
        message = str(result.diagnostics[0])
        self.assertIn("args[", message)
        self.assertIn("two", message)

    def test_remove_unused_node_ok(self) -> None:
        graph = self._with_graph()
        step = rq.edit_query(graph, "qC", "add_node", {"node": constant("two", 2)})
        self.assertTrue(step.ok, step.diagnostics)
        result = rq.edit_query(step.package, "qC", "remove_node",
                               {"nodeId": "two"})
        self.assertTrue(result.ok, result.diagnostics)


class ExitTests(unittest.TestCase):
    def _graph_with_boolean(self) -> dict:
        graph = rq.edit_query(sample(), "qC", "create")
        self.assertTrue(graph.ok, graph.diagnostics)
        step = rq.edit_query(graph.package, "qC", "add_node",
                             {"node": constant("two", 2)})
        self.assertTrue(step.ok, step.diagnostics)
        step = rq.edit_query(step.package, "qC", "add_node",
                             {"node": comparison("cmp2", "two", "two")})
        self.assertTrue(step.ok, step.diagnostics)
        return step.package

    def test_add_valid_exit(self) -> None:
        result = rq.edit_query(self._graph_with_boolean(), "qC", "add_exit", {
            "exit": {"id": "e1", "flow": "main", "state": "s1",
                     "condition": "cmp2", "target": "s2"}})
        self.assertTrue(result.ok, result.diagnostics)
        got = rq.read_query(result.package, "qC")
        self.assertEqual(got["exits"][0]["target"], "s2")

    def test_exit_condition_must_be_boolean_node(self) -> None:
        result = rq.edit_query(self._graph_with_boolean(), "qC", "add_exit", {
            "exit": {"id": "e1", "flow": "main", "state": "s1",
                     "condition": "two", "target": "s2"}})
        self.assertFalse(result.ok)
        self.assertIn("布尔节点", str(result.diagnostics[0]))

    def test_exit_unknown_condition_refused(self) -> None:
        result = rq.edit_query(self._graph_with_boolean(), "qC", "add_exit", {
            "exit": {"id": "e1", "flow": "main", "state": "s1",
                     "condition": "nope", "target": "s2"}})
        self.assertFalse(result.ok)

    def test_exit_missing_field_refused(self) -> None:
        result = rq.edit_query(self._graph_with_boolean(), "qC", "add_exit", {
            "exit": {"id": "e1", "flow": "main", "state": "s1",
                     "condition": "cmp2"}})
        self.assertFalse(result.ok)
        self.assertIn("target", str(result.diagnostics[0]))

    def test_remove_exit_then_node(self) -> None:
        step = self._graph_with_boolean()
        step = rq.edit_query(step, "qC", "add_exit", {
            "exit": {"id": "e1", "flow": "main", "state": "s1",
                     "condition": "cmp2", "target": "s2"}})
        self.assertTrue(step.ok, step.diagnostics)
        blocked = rq.edit_query(step.package, "qC", "remove_node",
                                {"nodeId": "cmp2"})
        self.assertFalse(blocked.ok)
        self.assertIn("exits[", str(blocked.diagnostics[0]))
        step = rq.edit_query(step.package, "qC", "remove_exit", {"exitId": "e1"})
        self.assertTrue(step.ok, step.diagnostics)
        step = rq.edit_query(step.package, "qC", "remove_node",
                             {"nodeId": "cmp2"})
        self.assertTrue(step.ok, step.diagnostics)


class ReopenTests(unittest.TestCase):
    def test_edited_graph_survives_save_and_reopen(self) -> None:
        step = rq.edit_query(sample(), "qC", "create")
        self.assertTrue(step.ok, step.diagnostics)
        step = rq.edit_query(step.package, "qC", "add_node",
                             {"node": constant("two", 2)})
        self.assertTrue(step.ok, step.diagnostics)
        step = rq.edit_query(step.package, "qC", "add_node",
                             {"node": comparison("cmp2", "two", "two")})
        self.assertTrue(step.ok, step.diagnostics)
        step = rq.edit_query(step.package, "qC", "add_exit", {
            "exit": {"id": "e1", "flow": "main", "state": "s1",
                     "condition": "cmp2", "target": "s2"}})
        self.assertTrue(step.ok, step.diagnostics)
        directory = Path(tempfile.mkdtemp(prefix="m021_"))
        try:
            target = directory / "查询图 工程.json"
            saved = rd.save_rules_project(step.package, target)
            self.assertTrue(saved.ok, saved.diagnostics)
            back = rd.read_rules_project(target.read_text(encoding="utf-8"))
            self.assertTrue(back.ok, back.diagnostics)
            got = rq.read_query(back.package, "qC")
            self.assertEqual([one["id"] for one in got["nodes"]],
                             ["allow", "two", "cmp2"])
            self.assertEqual(got["exits"][0]["condition"], "cmp2")
        finally:
            shutil.rmtree(directory, ignore_errors=True)


class OperationTests(unittest.TestCase):
    def test_unknown_operation_refused(self) -> None:
        self.assertFalse(rq.edit_query(sample(), "qA", "boom").ok)

    def test_blank_query_id_refused(self) -> None:
        self.assertFalse(rq.edit_query(sample(), "  ", "create").ok)

    def test_operation_list(self) -> None:
        for name in ("create", "rename", "remove", "add_node", "remove_node",
                     "add_exit", "remove_exit"):
            self.assertIn(name, rq.OPERATIONS)


if __name__ == "__main__":
    unittest.main()
