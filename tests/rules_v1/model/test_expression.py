"""EC-01 最小判定表达式与正常出口配置的验收测试。

对应 `新规则书/编辑器能力/01-判定与查询工具.md`、`02-流程编排与执行语义.md`
与计划 EC-01 第 4 条：
- 一份合法条件配置能**序列化往返**；
- **未知工具、类型不兼容、无来源、无目标**的可执行发布被拒，诊断**定位到节点**；
- 草稿仍可保存缺项（但不能把未知工具/类型错误当"未填完"）。
"""
from __future__ import annotations

import json
import unittest

from rules_v1.model.expression import (
    CATALOG_PATH, SUPPORTED_TOOL_VERSIONS, TOOLS, ArgRef, ExprNode,
    ExpressionGraph, FlowExit, SourceLocation, catalog_path_for, from_dict,
    load_tools, to_dict, validate,
)
from rules_v1.model.value import TypedValue, ValueTypeDecl

BOOL = ValueTypeDecl(type="bool")
INT = ValueTypeDecl(type="integer")


def legal_graph() -> ExpressionGraph:
    """公开计数 ≥ 阈值 的一条合法条件链（02 §7 的最小验收形状）。"""
    return ExpressionGraph(
        basis="committed_state",
        nodes=(
            ExprNode(id="threshold", kind="constant", type=INT,
                     literal=TypedValue(type="integer", value=3),
                     source=SourceLocation(document="flow.json", line=12)),
            ExprNode(id="counter", kind="read", type=INT,
                     read_from="match", read_field="publicCount",
                     source=SourceLocation(document="flow.json", line=15)),
            ExprNode(id="atLeast", kind="tool", type=BOOL, tool="ge",
                     args=(ArgRef(param="a", from_node="counter"),
                           ArgRef(param="b", from_node="threshold")),
                     source=SourceLocation(document="flow.json", line=18)),
        ),
        exits=(FlowExit(id="e1", flow="main", state="s1", condition="atLeast",
                        target="s2", source=SourceLocation(document="flow.json", line=22)),),
    )


class TestLegalRoundTrip(unittest.TestCase):
    def test_legal_graph_is_structurally_valid(self):
        """结构/类型可以过；运行发布仍因工具未接线而拒绝（EC-01c）。"""
        self.assertEqual(validate(legal_graph(), publish=False), [])

    def test_legal_graph_publishes_because_ge_is_wired(self):
        """round23：整数 ge 已由 predicates→exit_eval 实际求值，不再按"未接线"拒绝。"""
        self.assertEqual(validate(legal_graph()), [])

    def test_unwired_tool_is_still_refused_on_publish(self):
        """sum 未接入图求值，发布期必须拒绝。"""
        graph = ExpressionGraph(basis="committed_state", nodes=(
            ExprNode(id="s", kind="tool", type=INT, tool="sum",
                     args=(ArgRef(param="values",
                                  literal=TypedValue(type="bounded_set", value=[])),)),))
        self.assertTrue(any("not wired into the runtime" in item
                            for item in validate(graph)))

    def test_legal_graph_publishes_once_tool_is_wired(self):
        """工具状态改为 implemented 后，同一张图即可发布。"""
        wired = {name: dict(meta, status="implemented") for name, meta in TOOLS.items()}
        import rules_v1.model.expression as expression_module
        original = expression_module.TOOLS
        try:
            expression_module.TOOLS = wired
            self.assertEqual(validate(legal_graph()), [])
        finally:
            expression_module.TOOLS = original

    def test_round_trip_is_exact(self):
        payload = to_dict(legal_graph())
        restored = from_dict(json.loads(json.dumps(payload)))
        self.assertEqual(to_dict(restored), payload)

    def test_threshold_change_survives_round_trip(self):
        """改阈值 3→2 后仍能保存重载（02 §7 / 03 §5 的配置驱动要求）。"""
        payload = to_dict(legal_graph())
        for node in payload["nodes"]:
            if node["id"] == "threshold":
                node["literal"]["value"] = 2
        restored = from_dict(json.loads(json.dumps(payload)))
        self.assertEqual(restored.node("threshold").literal.value, 2)
        self.assertEqual(validate(restored, publish=False), [])


class TestPublishRejections(unittest.TestCase):
    def test_unknown_tool_is_rejected_with_node_location(self):
        graph = ExpressionGraph(basis="committed_state", nodes=(
            ExprNode(id="x", kind="tool", type=BOOL, tool="no_such_tool"),))
        problems = validate(graph)
        self.assertTrue(problems)
        self.assertIn("unknown tool", problems[0])
        self.assertIn("node x", problems[0])

    def test_unknown_tool_rejected_even_for_draft(self):
        """未知工具不是"还没填完"，草稿期也要拒绝。"""
        graph = ExpressionGraph(basis="committed_state", nodes=(
            ExprNode(id="x", kind="tool", type=BOOL, tool="no_such_tool"),))
        self.assertTrue(validate(graph, publish=False))

    def test_type_incompatible_constant_is_rejected(self):
        graph = ExpressionGraph(basis="committed_state", nodes=(
            ExprNode(id="c", kind="constant", type=BOOL,
                     literal=TypedValue(type="integer", value=1)),))
        problems = validate(graph)
        self.assertTrue(problems)
        self.assertIn("literal type integer != declared bool", problems[0])

    def test_read_without_source_is_rejected(self):
        graph = ExpressionGraph(basis="committed_state", nodes=(
            ExprNode(id="r", kind="read", type=INT),))
        problems = validate(graph)
        self.assertTrue(any("needs a source object" in item for item in problems))

    def test_read_without_source_allowed_in_draft(self):
        graph = ExpressionGraph(basis="committed_state", nodes=(
            ExprNode(id="r", kind="read", type=INT),))
        self.assertFalse(any("needs a source object" in item
                             for item in validate(graph, publish=False)))

    def test_exit_without_target_is_rejected(self):
        graph = ExpressionGraph(
            basis="committed_state",
            nodes=(ExprNode(id="b", kind="constant", type=BOOL,
                            literal=TypedValue(type="bool", value=True)),),
            exits=(FlowExit(id="e", flow="main", state="s1",
                            condition="b", target=""),))
        problems = validate(graph)
        self.assertTrue(any("needs a target state" in item for item in problems))

    def test_exit_condition_must_be_boolean(self):
        """四值牌型关系不能直接接布尔出口（01 §4）。"""
        graph = ExpressionGraph(
            basis="committed_state",
            nodes=(ExprNode(id="i", kind="constant", type=INT,
                            literal=TypedValue(type="integer", value=2)),),
            exits=(FlowExit(id="e", flow="main", state="s1",
                            condition="i", target="s2"),))
        problems = validate(graph)
        self.assertTrue(any("must be bool" in item for item in problems))

    def test_cycle_is_rejected(self):
        graph = ExpressionGraph(basis="committed_state", nodes=(
            ExprNode(id="a", kind="tool", type=BOOL, tool="not",
                     args=(ArgRef(param="value", from_node="b"),)),
            ExprNode(id="b", kind="tool", type=BOOL, tool="not",
                     args=(ArgRef(param="value", from_node="a"),))))
        problems = validate(graph)
        self.assertTrue(any("cycle" in item for item in problems))

    def test_unknown_basis_is_rejected(self):
        graph = ExpressionGraph(basis="not_a_basis", nodes=(
            ExprNode(id="c", kind="constant", type=BOOL,
                     literal=TypedValue(type="bool", value=True)),))
        self.assertTrue(any("read basis" in item for item in validate(graph)))


class TestToolCatalog(unittest.TestCase):
    def test_declared_tool_cannot_publish(self):
        """目录里 status=declared 的工具：语义已定义但运行端未接入 → 拒绝发布。"""
        declared = [name for name, meta in TOOLS.items() if meta["status"] != "implemented"]
        self.assertTrue(declared, "本版至少应有一个 declared 工具用于区分范围")
        graph = ExpressionGraph(basis="committed_state", nodes=(
            ExprNode(id="s", kind="tool", type=INT, tool="sum",
                     args=(ArgRef(param="values", literal=TypedValue(type="integer", value=0)),)),))
        problems = validate(graph)
        self.assertTrue(any("not wired into the runtime" in item for item in problems), problems)

    def test_catalog_status_reflects_actual_wiring(self):
        """status 按「配置 → 公开分派 → 图求值」实际可运行标记，不是按函数是否存在。"""
        statuses = {meta["status"] for meta in TOOLS.values()}
        self.assertEqual(statuses, {"implemented", "declared"})
        self.assertEqual(TOOLS["ge"]["status"], "implemented")       # 已接入图求值
        self.assertEqual(TOOLS["sum"]["status"], "declared")        # 尚未接入

    def test_catalog_records_evaluator_separately(self):
        """「有求值函数」与「运行端能消费」分开记录，不能混为一谈。"""
        payload = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
        evaluator = {name: meta["evaluator"] for name, meta in payload["tools"].items()}
        self.assertEqual(evaluator["ge"], "implemented")
        self.assertEqual(evaluator["sum"], "unimplemented")


class TestVersionCatalogs(unittest.TestCase):
    """C401 `QA-M022-CATALOG01`：0.2.9 要读**它自己**的已发布工具目录。"""

    def test_029_is_supported(self):
        self.assertIn("0.2.9", SUPPORTED_TOOL_VERSIONS)

    def test_029_path_points_at_its_own_catalog(self):
        path = catalog_path_for("0.2.9")
        self.assertTrue(path.exists(), f"0.2.9 目录必须存在：{path}")
        self.assertIn("0.2.9", str(path))

    def test_029_has_consecutive_numeric(self):
        """0.2.9 的目录里有 `consecutive_numeric`（0.2.0 没有）。

        v1 不在 `SUPPORTED_TOOL_VERSIONS` 里，`compile._tools_for` 捕获 ValueError 后
        回落到 0.2.0 目录，作者校验和真实编译都丢掉连续工具。
        """
        tools = load_tools("0.2.9")
        self.assertIn("consecutive_numeric", tools)
        self.assertEqual(tuple(tools["consecutive_numeric"]["params"]),
                         ("values", "step"))

    def test_020_still_lacks_consecutive_numeric(self):
        """旧版本的目录范围不能被顺手放大。"""
        self.assertNotIn("consecutive_numeric", load_tools("0.2.0"))

    def test_unknown_version_still_rejected(self):
        self.assertTrue(catalog_path_for("0.2.11").is_file())
        with self.assertRaises(ValueError):
            catalog_path_for("0.2.99")

    def test_continuous_judgement_29(self):
        """C401 原输入：[7,3,5] 步长 2 为真、步长 1 为假。"""
        from rules_v1.query import predicates
        self.assertIs(predicates.consecutive_numeric((7, 3, 5), 2), True)
        self.assertIs(predicates.consecutive_numeric((7, 3, 5), 1), False)


class TestOperandCompatibility(unittest.TestCase):
    """已知标量比较要求操作数兼容（01 §2.1）。"""

    @staticmethod
    def _graph(*nodes):
        return ExpressionGraph(basis="committed_state", nodes=nodes)

    def test_boolean_cannot_be_ordered(self):
        graph = self._graph(
            ExprNode(id="a", kind="constant", type=BOOL,
                     literal=TypedValue(type="bool", value=True)),
            ExprNode(id="b", kind="constant", type=BOOL,
                     literal=TypedValue(type="bool", value=False)),
            ExprNode(id="c", kind="tool", type=BOOL, tool="lt",
                     args=(ArgRef(param="a", from_node="a"),
                           ArgRef(param="b", from_node="b"))))
        problems = validate(graph)
        self.assertTrue(any("needs an ordered operand" in item for item in problems))

    def test_integer_and_boolean_are_distinct(self):
        graph = self._graph(
            ExprNode(id="a", kind="constant", type=INT,
                     literal=TypedValue(type="integer", value=1)),
            ExprNode(id="b", kind="constant", type=BOOL,
                     literal=TypedValue(type="bool", value=True)),
            ExprNode(id="c", kind="tool", type=BOOL, tool="eq",
                     args=(ArgRef(param="a", from_node="a"),
                           ArgRef(param="b", from_node="b"))))
        problems = validate(graph)
        self.assertTrue(any("differ in type" in item for item in problems))

    def test_fixed_needs_same_unit_and_scale(self):
        left = ValueTypeDecl(type="fixed", unit="coin", scale=2)
        right = ValueTypeDecl(type="fixed", unit="coin", scale=3)
        graph = self._graph(
            ExprNode(id="a", kind="constant", type=left,
                     literal=TypedValue(type="fixed", value=100, scale=2)),
            ExprNode(id="b", kind="constant", type=right,
                     literal=TypedValue(type="fixed", value=100, scale=3)),
            ExprNode(id="c", kind="tool", type=BOOL, tool="lt",
                     args=(ArgRef(param="a", from_node="a"),
                           ArgRef(param="b", from_node="b"))))
        problems = validate(graph, publish=False)
        self.assertTrue(any("same unit" in item or "same scale" in item for item in problems),
                        problems)

    def test_enum_ordering_needs_declared_order(self):
        bare = ValueTypeDecl(type="enum")
        graph = self._graph(
            ExprNode(id="a", kind="constant", type=bare,
                     literal=TypedValue(type="enum", value="red")),
            ExprNode(id="b", kind="constant", type=bare,
                     literal=TypedValue(type="enum", value="blue")),
            ExprNode(id="c", kind="tool", type=BOOL, tool="lt",
                     args=(ArgRef(param="a", from_node="a"),
                           ArgRef(param="b", from_node="b"))))
        problems = validate(graph)
        self.assertTrue(any("declared domain" in item or "declared order" in item
                        for item in problems), problems)

    def test_integer_comparison_is_accepted(self):
        graph = self._graph(
            ExprNode(id="a", kind="constant", type=INT,
                     literal=TypedValue(type="integer", value=1)),
            ExprNode(id="b", kind="constant", type=INT,
                     literal=TypedValue(type="integer", value=2)),
            ExprNode(id="c", kind="tool", type=BOOL, tool="lt",
                     args=(ArgRef(param="a", from_node="a"),
                           ArgRef(param="b", from_node="b"))))
        self.assertEqual(validate(graph, publish=False), [])


class TestLiteralPayload(unittest.TestCase):
    """载荷类型要与声明一致；false / 0 / 空集是合法显式值。"""

    def test_boolean_payload_must_be_boolean(self):
        graph = ExpressionGraph(basis="committed_state", nodes=(
            ExprNode(id="a", kind="constant", type=BOOL,
                     literal=TypedValue(type="bool", value=1)),))
        self.assertTrue(any("payload is not a boolean" in item for item in validate(graph)))

    def test_integer_payload_must_be_integer(self):
        graph = ExpressionGraph(basis="committed_state", nodes=(
            ExprNode(id="a", kind="constant", type=INT,
                     literal=TypedValue(type="integer", value="3")),))
        self.assertTrue(any("payload is not an integer" in item for item in validate(graph)))

    def test_fixed_payload_needs_scale(self):
        graph = ExpressionGraph(basis="committed_state", nodes=(
            ExprNode(id="a", kind="constant", type=ValueTypeDecl(type="fixed"),
                     literal=TypedValue(type="fixed", value=100)),))
        self.assertTrue(any("needs scale" in item for item in validate(graph)))

    def test_false_zero_and_empty_set_are_valid_explicit_values(self):
        graph = ExpressionGraph(basis="committed_state", nodes=(
            ExprNode(id="f", kind="constant", type=BOOL,
                     literal=TypedValue(type="bool", value=False)),
            ExprNode(id="z", kind="constant", type=INT,
                     literal=TypedValue(type="integer", value=0)),
            ExprNode(id="e", kind="constant", type=ValueTypeDecl(type="bounded_set"),
                     literal=TypedValue(type="bounded_set", value=[])),))
        self.assertEqual(validate(graph), [])

    def test_zero_is_not_treated_as_missing(self):
        """0 不能被当成"没填"而报缺少字面量。"""
        graph = ExpressionGraph(basis="committed_state", nodes=(
            ExprNode(id="z", kind="constant", type=INT,
                     literal=TypedValue(type="integer", value=0)),))
        self.assertFalse(any("needs a literal value" in item for item in validate(graph)))


if __name__ == "__main__":
    unittest.main()
