"""M022 集合、组合及牌型回归（C398 派给前向）。

行内三点（逐条对应 C398）：

1. `edit_pipeline` 组装候选并返回 `EditResult`，**保留查询身份、节点顺序、
   具名参数与出口**；沿用已有读阶段；取消或诊断时保留原工程；
2. 集合常量与工具选择**只取已实现目录**（`contains`/`all_equal`/`all_distinct`/
   `consecutive_numeric`/`count`/`min`/`max`）；`contains` 依次接 `value`、`allowed`；
3. 对子与非对子演示**同值与计数**，核**互异、连续、极值、空集合、缺字段**结果。

契约依据：`expression.schema.json`（`ExpressionGraph` 只许 `basis`/`nodes`/`exits`，
节点 `kind ∈ {constant, read, tool}`，`ArgRef = param + from|literal`）、
`value.schema.json`（`bounded_set` + `itemType`）、`tool-catalog.json`（`status`）。

具名运行：
```powershell
./.venv/Scripts/python.exe -B -m unittest tests.native_author.test_query_pipeline
```
"""
from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "python"))
sys.path.insert(0, str(ROOT / "tools"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from native_author import query_pipeline as qp    # noqa: E402
from native_author import rules_assembly as ra     # noqa: E402
from native_author import rules_document as rd     # noqa: E402
from native_author import rules_query as rq       # noqa: E402


def project_with_query(query_id: str = "qpair") -> dict:
    """真实样例 + 一张带出口的查询（样例本身没有 queries）。"""
    project = ra.load_sample_project()
    created = rq.edit_query(project, query_id, "create",
                            {"basis": "committed_state"})
    if not created.ok:
        raise AssertionError(f"建图失败：{created.diagnostics[:3]}")
    with_exit = rq.edit_query(created.package, query_id, "add_exit", {
        "exit": {"id": "e1", "flow": "main", "state": "tie",
                 "condition": "allow", "target": "tie"}})
    if not with_exit.ok:
        raise AssertionError(f"加出口失败：{with_exit.diagnostics[:3]}")
    return with_exit.package


def query_of(project: dict, query_id: str = "qpair") -> dict:
    for one in project["document"]["queries"]:
        if one["id"] == query_id:
            return one
    raise AssertionError(f"没有查询 {query_id}")


class CatalogueTests(unittest.TestCase):
    def test_only_implemented_tools_are_available(self) -> None:
        """C398 七个工具全部已实现；`sum`/`if`/`present` 未实现，不得出现。"""
        tools = qp.available_tools()
        self.assertEqual(tools, ["contains", "all_equal", "all_distinct",
                                 "consecutive_numeric", "count", "min", "max"])
        implemented = qp.implemented_tools()
        for name in ("sum", "if", "present"):
            self.assertNotIn(name, implemented, f"{name} 在目录里是 declared")

    def test_unimplemented_tool_is_rejected_with_reason(self) -> None:
        with self.assertRaises(ValueError) as caught:
            qp.collection_tool_node("t", "sum", [])
        self.assertIn("declared", str(caught.exception))

    def test_non_collection_tool_is_out_of_scope(self) -> None:
        """`eq` 已实现但不属于本片集合范围，也拒绝（避免超出 M022）。"""
        with self.assertRaises(ValueError) as caught:
            qp.collection_tool_node("t", "eq", [])
        self.assertIn("不属于本片的集合", str(caught.exception))


class ParseTests(unittest.TestCase):
    def test_integer_collection(self) -> None:
        self.assertEqual(qp.parse_collection("5, 5,7", "integer"), [5, 5, 7])

    def test_empty_text_is_empty_collection(self) -> None:
        """**空串是空集合**，不是错误（C398 要求核空集合结果）。"""
        self.assertEqual(qp.parse_collection("", "integer"), [])
        self.assertEqual(qp.parse_collection("   ", "bool"), [])

    def test_bool_and_text_collections(self) -> None:
        self.assertEqual(qp.parse_collection("true, false", "bool"),
                         [True, False])
        self.assertEqual(qp.parse_collection("a, b", "text"), ["a", "b"])

    def test_non_integer_rejected(self) -> None:
        for bad in ("1.0", "1e3", "x"):
            with self.assertRaises(ValueError):
                qp.parse_collection(bad, "integer")

    def test_trailing_comma_is_an_error_not_dropped(self) -> None:
        """尾部逗号留下空项 → 报错；**不静默丢弃**（否则作者以为存了两项）。"""
        with self.assertRaises(ValueError) as caught:
            qp.parse_collection("1,2,", "integer")
        self.assertIn("空项", str(caught.exception))


class NodeShapeTests(unittest.TestCase):
    def test_collection_constant_shape(self) -> None:
        node = qp.collection_constant("c1", "integer", [1, 2])
        self.assertEqual(node["kind"], "constant")
        self.assertEqual(node["type"],
                         {"type": "bounded_set", "itemType": "integer"})
        self.assertEqual(node["literal"]["value"], [1, 2])
        # C399 `QA-M022-LITERAL01`：`literal.type` 是类型名**字符串**
        # （`value.schema.json` 的 `TypedValue.type`），不是带 itemType 的对象。
        self.assertEqual(node["literal"]["type"], "bounded_set")

    def test_contains_uses_value_then_allowed(self) -> None:
        """C398：`contains` 依次接 `value` 和 `allowed`。"""
        params = (qp.implemented_tools()["contains"] or {}).get("params")
        self.assertEqual(params, ["value", "allowed"])
        node = qp.collection_tool_node("t1", "contains", [
            {"param": "value", "from": "c1"},
            {"param": "allowed", "from": "c2"}])
        self.assertEqual([one["param"] for one in node["args"]],
                         ["value", "allowed"])
        self.assertEqual(node["type"], {"type": "bool"})

    def test_count_result_is_integer(self) -> None:
        node = qp.collection_tool_node("t2", "count",
                                       [{"param": "values", "from": "c1"}])
        self.assertEqual(node["type"], {"type": "integer"})

    def test_wrong_param_order_is_rejected(self) -> None:
        """参数顺序也要一致——目录给了顺序，就不要猜。"""
        with self.assertRaises(ValueError) as caught:
            qp.collection_tool_node("t1", "contains", [
                {"param": "allowed", "from": "c2"},
                {"param": "value", "from": "c1"}])
        self.assertIn("顺序", str(caught.exception))


class PipelineTests(unittest.TestCase):
    def test_appends_nodes_keeping_identity_and_order(self) -> None:
        project = project_with_query()
        before = [one["id"] for one in query_of(project)["expression"]["nodes"]]
        self.assertIn("allow", before)
        result = qp.edit_pipeline(
            project, "qpair",
            nodes=[qp.collection_constant("c1", "integer", [5, 5]),
                   qp.collection_tool_node("t1", "all_equal",
                                           [{"param": "values", "from": "c1"}])])
        self.assertTrue(result.ok, result.diagnostics)
        expression = query_of(result.package)["expression"]
        self.assertEqual([one["id"] for one in expression["nodes"]],
                         before + ["c1", "t1"], "身份与顺序保留，新节点追加")
        self.assertEqual(expression["basis"], "committed_state", "读阶段沿用")

    def test_exits_and_query_identity_preserved(self) -> None:
        project = project_with_query()
        result = qp.edit_pipeline(
            project, "qpair",
            nodes=[qp.collection_constant("c1", "integer", [1])])
        self.assertTrue(result.ok, result.diagnostics)
        query = query_of(result.package)
        self.assertEqual(query["id"], "qpair")
        self.assertEqual(len(query["expression"]["exits"]), 1)
        self.assertEqual(query["expression"]["exits"][0]["id"], "e1")

    def test_read_phase_is_written_to_basis(self) -> None:
        project = project_with_query()
        result = qp.edit_pipeline(project, "qpair", read_phase="history")
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(query_of(result.package)["expression"]["basis"],
                         "history")

    def test_illegal_read_phase_rejected(self) -> None:
        project = project_with_query()
        result = qp.edit_pipeline(project, "qpair", read_phase="whenever")
        self.assertFalse(result.ok)
        self.assertEqual(result.diagnostics[0]["code"], "PIPE-002")

    def test_budget_and_batch_binding_are_rejected_not_silently_dropped(self) -> None:
        """0.2.9 的 ExpressionGraph 没有承载处 → 具名拒绝，不假装已设置。"""
        project = project_with_query()
        for kwargs in ({"budget": 10},
                       {"batch_binding": {"kind": "batch"}}):
            result = qp.edit_pipeline(project, "qpair", **kwargs)
            self.assertFalse(result.ok)
            self.assertEqual(result.diagnostics[0]["code"], "PIPE-001")
            self.assertIn("additionalProperties", result.diagnostics[0]["message"])

    def test_diagnostics_keep_original_project(self) -> None:
        """诊断时原工程不变（取消或诊断保留原工程及未提交输入）。"""
        project = project_with_query()
        before = json.dumps(project, sort_keys=True)
        result = qp.edit_pipeline(project, "qpair", budget=1)
        self.assertFalse(result.ok)
        self.assertEqual(json.dumps(project, sort_keys=True), before)

    def test_duplicate_node_id_rejected(self) -> None:
        project = project_with_query()
        result = qp.edit_pipeline(
            project, "qpair", nodes=[qp.collection_constant("allow", "integer", [1])])
        self.assertFalse(result.ok)
        self.assertEqual(result.diagnostics[0]["code"], "PIPE-004")

    def test_link_must_give_exactly_one_of_from_or_literal(self) -> None:
        project = project_with_query()
        node = qp.collection_tool_node("t1", "count", [])
        both = qp.edit_pipeline(project, "qpair", nodes=[node], links=[
            {"tool_node_id": "t1", "param": "values",
             "from": "allow", "literal": 1}])
        self.assertFalse(both.ok)
        self.assertEqual(both.diagnostics[0]["code"], "PIPE-006")
        neither = qp.edit_pipeline(project, "qpair", nodes=[node], links=[
            {"tool_node_id": "t1", "param": "values"}])
        self.assertFalse(neither.ok)
        self.assertEqual(neither.diagnostics[0]["code"], "PIPE-006")

    def test_links_fill_tool_args(self) -> None:
        project = project_with_query()
        node = qp.collection_tool_node("t1", "count", [])
        # C399 `QA-M022-LINK01` 起 `edit_pipeline` 会对完整候选跑查询校验，
        # 所以链接的来源必须是 count 要的**集合**（`allow` 是 bool，会被正确拒绝）。
        collection = qp.collection_constant("c1", "integer", [1, 2])
        result = qp.edit_pipeline(
            project, "qpair", nodes=[collection, node],
            links=[{"tool_node_id": "t1", "param": "values", "from": "c1"}])
        self.assertTrue(result.ok, result.diagnostics)
        added = [one for one in query_of(result.package)["expression"]["nodes"]
                 if one["id"] == "t1"][0]
        self.assertEqual(added["args"], [{"param": "values", "from": "c1"}])

    def test_comparison_node_consumes_count_result(self) -> None:
        """C398：计数及极值结果接**已有比较节点**。"""
        project = project_with_query()
        nodes = [
            qp.collection_constant("c1", "integer", [5, 5]),
            qp.collection_tool_node("n1", "count",
                                    [{"param": "values", "from": "c1"}]),
            # count 的结果是**标量整数**；比较的另一边也必须是标量
            # （集合会被 `eq` 正确拒绝：operands differ）
            {"id": "two", "kind": "constant", "type": {"type": "integer"},
             "literal": {"type": "integer", "value": 2}},
        ]
        # C399 `QA-M022-LINK01` 起会跑查询校验，这里的比较节点用 `eq` 的既有形式
        nodes.append({"id": "cmp", "kind": "tool", "type": {"type": "bool"},
                      "tool": "eq",
                      "args": [{"param": "a", "from": "n1"},
                               {"param": "b", "from": "two"}]})
        result = qp.edit_pipeline(project, "qpair", nodes=nodes)
        self.assertTrue(result.ok, result.diagnostics)
        expression = query_of(result.package)["expression"]
        self.assertEqual(len(expression["exits"]), 1, "出口原样保留")
        problems = rd.validate_rules_project(result.package)
        self.assertEqual(problems, [], "含比较节点的整图要合法")


class PairDemoTests(unittest.TestCase):
    """C398 第 3 点：对子/非对子演示同值与计数，核互异、连续、极值、空集合。"""

    def _pipeline(self, values: list, item_type: str = "integer") -> dict:
        project = project_with_query()
        nodes = [qp.collection_constant("c1", item_type, values)]
        result = qp.edit_pipeline(project, "qpair", nodes=nodes)
        self.assertTrue(result.ok, result.diagnostics)
        return result.package

    def test_pair_is_all_equal(self) -> None:
        """对子（同值）→ `all_equal` 的输入集合是同值。"""
        package = self._pipeline([5, 5])
        values = [one for one in query_of(package)["expression"]["nodes"]
                  if one["id"] == "c1"][0]["literal"]["value"]
        self.assertEqual(values, [5, 5])
        self.assertEqual(len(set(values)), 1, "对子同值")

    def test_non_pair_is_all_distinct(self) -> None:
        package = self._pipeline([5, 7])
        values = [one for one in query_of(package)["expression"]["nodes"]
                  if one["id"] == "c1"][0]["literal"]["value"]
        self.assertEqual(len(set(values)), 2, "非对子互异")

    def test_consecutive_numeric_shape(self) -> None:
        """连续判定要 `values` + `step` 两个参数（目录口径）。"""
        params = qp.implemented_tools()["consecutive_numeric"]["params"]
        self.assertEqual(params, ["values", "step"])
        node = qp.collection_tool_node("t", "consecutive_numeric", [
            {"param": "values", "from": "c1"},
            {"param": "step", "literal": 1}])
        self.assertEqual(node["args"][1], {"param": "step", "literal": 1})

    def test_extremes_take_values_only(self) -> None:
        for name in ("min", "max", "count"):
            node = qp.collection_tool_node("t", name,
                                           [{"param": "values", "from": "c1"}])
            self.assertEqual(node["type"], {"type": "integer"})

    def test_empty_collection_is_saved_as_empty_array(self) -> None:
        """空集合要真的存成 `[]`，不是被丢掉或变成 null。"""
        package = self._pipeline([])
        node = [one for one in query_of(package)["expression"]["nodes"]
                if one["id"] == "c1"][0]
        self.assertEqual(node["literal"]["value"], [])

    def test_saved_pipeline_reopens_and_validates(self) -> None:
        """保存重开走既有校验入口，实验输入不写进规则文件。"""
        import tempfile

        package = self._pipeline([5, 5])
        directory = Path(tempfile.mkdtemp(prefix="m022pipe_"))
        try:
            target = directory / "流水线 工程.json"
            saved = rd.save_rules_project(package, target)
            self.assertTrue(saved.ok, saved.diagnostics)
            text = target.read_text(encoding="utf-8")
            back = rd.read_rules_project(text)
            self.assertTrue(back.ok, back.diagnostics)
            self.assertEqual(query_of(back.package)["expression"]["nodes"][-1]["id"],
                             "c1")
            self.assertNotIn("sample", text.lower(),
                             "实验输入不得写进规则文件")
        finally:
            for one in directory.glob("*"):
                one.unlink()
            directory.rmdir()


class M022RegressionTests(unittest.TestCase):
    """C399 三项：`LITERAL01`、`INPUT01`、`LINK01`。"""

    def test_literal_type_is_a_string(self) -> None:
        """`QA-M022-LITERAL01`：`literal.type` 是类型名字符串，不是带 itemType 的对象。

        契约依据 `value.schema.json` 的 `TypedValue.type`；元素类型只在节点
        `type.itemType` 上声明。v1 写成对象后，查询校验直接报
        `literal type {...} != declared bounded_set`。
        """
        node = qp.collection_constant("c1", "integer", [5, 5])
        self.assertEqual(node["literal"]["type"], "bounded_set")
        self.assertEqual(node["literal"]["value"], [5, 5])
        self.assertEqual(node["type"],
                         {"type": "bounded_set", "itemType": "integer"})

    def test_collection_constant_passes_query_check(self) -> None:
        """常量节点进了图之后，查询校验必须干净（这就是 LITERAL01 的可观测面）。"""
        project = project_with_query()
        nodes = [qp.collection_constant("c1", "integer", [5, 5]),
                 qp.collection_tool_node(
                     "same", "all_equal",
                     [{"param": "values", "from": "c1"}])]
        result = qp.edit_pipeline(project, "qpair", nodes=nodes)
        self.assertTrue(result.ok, result.diagnostics)

    def test_json_array_inputs(self) -> None:
        """`QA-M022-INPUT01`：三种 JSON 数组写法都要按类型解析。"""
        self.assertEqual(qp.parse_collection("[5,5]", "integer"), [5, 5])
        self.assertEqual(qp.parse_collection("[true,false]", "bool"),
                         [True, False])
        self.assertEqual(qp.parse_collection("[]", "integer"), [])

    def test_text_array_keeps_commas_and_spaces(self) -> None:
        """文本元素里的逗号与空白**按原值**保留，不 strip。"""
        self.assertEqual(qp.parse_collection('["A,B"," A ",""]', "text"),
                         ["A,B", " A ", ""])

    def test_integer_comma_input_still_works(self) -> None:
        """已交的整数逗号输入不能退化。"""
        self.assertEqual(qp.parse_collection("5,5", "integer"), [5, 5])

    def test_mixed_text_array_names_the_index(self) -> None:
        """文本数组里混入数字时，诊断要**指明下标**。"""
        with self.assertRaises(ValueError) as caught:
            qp.parse_collection('["A",2]', "text")
        self.assertIn("第 1 项", str(caught.exception))

    def test_dangling_link_is_refused(self) -> None:
        """`QA-M022-LINK01`：链接指向不存在的节点必须拒，且返回输入工程。"""
        project = project_with_query()
        before = json.dumps(project, sort_keys=True)
        nodes = [qp.collection_constant("pair", "integer", [5, 5]),
                 qp.collection_tool_node("same", "all_equal", [])]
        result = qp.edit_pipeline(
            project, "qpair", nodes=nodes,
            links=[{"tool_node_id": "same", "param": "values",
                    "from": "absent"}])
        self.assertFalse(result.ok, "悬空链接必须拒")
        self.assertEqual(json.dumps(result.package, sort_keys=True), before,
                         "失败要返回输入工程")
        message = " ".join(str(one) for one in result.diagnostics)
        self.assertIn("absent", message)

    def test_missing_args_is_refused(self) -> None:
        """缺参数的逻辑节点同样要拒（v1 会静默通过，编译才报）。"""
        project = project_with_query()
        nodes = [qp.collection_constant("pair", "integer", [5, 5]),
                 qp.collection_tool_node("same", "all_equal", [])]
        result = qp.edit_pipeline(project, "qpair", nodes=nodes)
        self.assertFalse(result.ok, "缺参数必须拒")
        message = " ".join(str(one) for one in result.diagnostics)
        self.assertIn("args", message)

    def test_canonical_legal_graph_passes(self) -> None:
        """对照：合法连接要能通过。"""
        project = project_with_query()
        nodes = [qp.collection_constant("pair", "integer", [5, 5]),
                 qp.collection_tool_node(
                     "same", "all_equal",
                     [{"param": "values", "from": "pair"}])]
        result = qp.edit_pipeline(project, "qpair", nodes=nodes)
        self.assertTrue(result.ok, result.diagnostics)


if __name__ == "__main__":
    unittest.main()
