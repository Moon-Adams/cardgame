"""EC-02 有序子条件短路（01 §2.2）的验收测试。"""
from __future__ import annotations

import unittest

from rules_v1.model.expression import (
    ArgRef, ExprNode, ExpressionGraph, FlowExit, validate,
)
from rules_v1.model.value import TypedValue, ValueTypeDecl
from rules_v1.runtime.exit_eval import Snapshot, evaluate_exits

BOOL = ValueTypeDecl(type="bool")
INT = ValueTypeDecl(type="integer")
SNAP = Snapshot(values={})


def _graph(*args: ArgRef, tool: str = "all") -> ExpressionGraph:
    true_node = ExprNode(id="t", kind="constant", type=BOOL,
                         literal=TypedValue(type="bool", value=True))
    false_node = ExprNode(id="f", kind="constant", type=BOOL,
                          literal=TypedValue(type="bool", value=False))
    call = ExprNode(id="c", kind="tool", type=BOOL, tool=tool, args=tuple(args))
    return ExpressionGraph(
        basis="committed_state", nodes=(true_node, false_node, call),
        exits=(FlowExit(id="e1", flow="m", state="s1", condition="c", target="s2"),))


def _arg(node_id: str) -> ArgRef:
    return ArgRef(param=node_id, from_node=node_id)


class TestOrderedShortCircuit(unittest.TestCase):
    """all/any 按**声明顺序**短路；未执行子式不产生运行错误。"""

    def test_all_false_first_holds(self):
        outcome = evaluate_exits(_graph(_arg("f"), _arg("t"), tool="all"), SNAP)
        self.assertEqual(outcome.kind, "hold")

    def test_all_true_only_candidates(self):
        outcome = evaluate_exits(_graph(_arg("t"), _arg("t"), tool="all"), SNAP)
        self.assertEqual(outcome.kind, "candidate")
        self.assertEqual(outcome.candidate.target, "s2")

    def test_any_true_first_candidates(self):
        outcome = evaluate_exits(_graph(_arg("f"), _arg("t"), tool="any"), SNAP)
        self.assertEqual(outcome.kind, "candidate")

    def test_any_all_false_holds(self):
        outcome = evaluate_exits(_graph(_arg("f"), _arg("f"), tool="any"), SNAP)
        self.assertEqual(outcome.kind, "hold")

    def test_unexecuted_branch_does_not_raise(self):
        """01 §2.2：`all(false, max([])>0)` 为 false，未执行子式不报错。"""
        exploding = ExprNode(id="bad", kind="tool", type=BOOL, tool="max",
                             args=(ArgRef(param="v",
                                          literal=TypedValue(type="bounded_set", value=[])),))
        false_node = ExprNode(id="f", kind="constant", type=BOOL,
                              literal=TypedValue(type="bool", value=False))
        call = ExprNode(id="c", kind="tool", type=BOOL, tool="all",
                        args=(_arg("f"), _arg("bad")))
        graph = ExpressionGraph(basis="committed_state",
                                nodes=(false_node, exploding, call),
                                exits=(FlowExit(id="e1", flow="m", state="s1",
                                                condition="c", target="s2"),))
        self.assertEqual(evaluate_exits(graph, SNAP).kind, "hold")

    def test_swapping_order_propagates_error(self):
        """交换两项后立即报空集合错误——作者不能依赖重排。"""
        exploding = ExprNode(id="bad", kind="tool", type=BOOL, tool="max",
                             args=(ArgRef(param="v",
                                          literal=TypedValue(type="bounded_set", value=[])),))
        false_node = ExprNode(id="f", kind="constant", type=BOOL,
                              literal=TypedValue(type="bool", value=False))
        call = ExprNode(id="c", kind="tool", type=BOOL, tool="all",
                        args=(_arg("bad"), _arg("f")))
        graph = ExpressionGraph(basis="committed_state",
                                nodes=(false_node, exploding, call),
                                exits=(FlowExit(id="e1", flow="m", state="s1",
                                                condition="c", target="s2"),))
        outcome = evaluate_exits(graph, SNAP)
        self.assertEqual(outcome.kind, "error")
        self.assertTrue(any("empty collection" in d for d in outcome.diagnostics))

    def test_non_boolean_sub_condition_is_error(self):
        number = ExprNode(id="n", kind="constant", type=INT,
                          literal=TypedValue(type="integer", value=1))
        call = ExprNode(id="c", kind="tool", type=BOOL, tool="all",
                        args=(_arg("n"), _arg("n")))
        graph = ExpressionGraph(basis="committed_state", nodes=(number, call),
                                exits=(FlowExit(id="e1", flow="m", state="s1",
                                                condition="c", target="s2"),))
        self.assertEqual(evaluate_exits(graph, SNAP).kind, "error")


class TestSupportScope(unittest.TestCase):
    """两种支持形式：有序子条件 与 布尔值集合。"""

    def test_ordered_conditions_are_variadic(self):
        graph = _graph(_arg("t"), _arg("f"), _arg("t"))
        self.assertEqual(validate(graph, publish=False), [])

    def test_value_collection_form_still_supported(self):
        call = ExprNode(id="c", kind="tool", type=BOOL, tool="all",
                        args=(ArgRef(param="values",
                                     literal=TypedValue(type="bounded_set",
                                                        value=[True, False])),))
        graph = ExpressionGraph(basis="committed_state", nodes=(call,),
                                exits=(FlowExit(id="e1", flow="m", state="s1",
                                                condition="c", target="s2"),))
        self.assertEqual(validate(graph, publish=False), [])
        self.assertEqual(evaluate_exits(graph, SNAP).kind, "hold")

    def test_missing_inputs_rejected(self):
        call = ExprNode(id="c", kind="tool", type=BOOL, tool="all", args=())
        graph = ExpressionGraph(basis="committed_state", nodes=(call,))
        self.assertTrue(any("at least one input" in item
                            for item in validate(graph, publish=False)))

    def test_non_boolean_referenced_sub_condition_rejected_statically(self):
        """引用形式的子条件也要按**声明类型**在配置期拒绝（EC-02）。"""
        number = ExprNode(id="n", kind="constant", type=INT,
                          literal=TypedValue(type="integer", value=1))
        call = ExprNode(id="c", kind="tool", type=BOOL, tool="all",
                        args=(_arg("t"), _arg("n")))
        graph = ExpressionGraph(basis="committed_state", nodes=(number, call))
        problems = validate(graph, publish=False)
        self.assertTrue(any("must be a boolean sub-condition" in item
                            for item in problems), problems)

    def test_single_non_collection_input_rejected_statically(self):
        number = ExprNode(id="n", kind="constant", type=INT,
                          literal=TypedValue(type="integer", value=1))
        call = ExprNode(id="c", kind="tool", type=BOOL, tool="any",
                        args=(_arg("n"),))
        graph = ExpressionGraph(basis="committed_state", nodes=(number, call))
        problems = validate(graph, publish=False)
        self.assertTrue(any("single input must be a boolean or a collection" in item
                            for item in problems), problems)

if __name__ == "__main__":
    unittest.main()
