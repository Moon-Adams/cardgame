"""EC-04 第 2 条：出口候选接入真实竞争链的验收测试。

依据 `02-流程编排与执行语义.md` §3/§4：形成候选不等于已跳转；候选仍参与既定竞争；
多真或出错则暂停本次处理，不挑一个继续。
"""
from __future__ import annotations

import unittest

from rules_v1.model.expression import ArgRef, ExprNode, ExpressionGraph, FlowExit
from rules_v1.model.value import TypedValue, ValueTypeDecl
from rules_v1.runtime.competition import Candidate
from rules_v1.runtime.exit_eval import Snapshot
from rules_v1.runtime.exit_flow import EXIT_PRIORITY, exit_candidates, run_exit_flow

BOOL = ValueTypeDecl(type="bool")
INT = ValueTypeDecl(type="integer")


def graph(threshold: int, extra: tuple[FlowExit, ...] = ()) -> ExpressionGraph:
    return ExpressionGraph(
        basis="committed_state",
        nodes=(
            ExprNode(id="t", kind="constant", type=INT,
                     literal=TypedValue(type="integer", value=threshold)),
            ExprNode(id="r", kind="read", type=INT,
                     read_from="m", read_field="n"),
            ExprNode(id="c", kind="tool", type=BOOL, tool="ge",
                     args=(ArgRef(param="a", from_node="r"),
                           ArgRef(param="b", from_node="t"))),
        ),
        exits=(FlowExit(id="e1", flow="main", state="s1",
                        condition="c", target="s2"), *extra),
    )


TWO = Snapshot(values={"m": {"n": 2}})
THREE = Snapshot(values={"m": {"n": 3}})


class TestExitCandidateReachesCompetition(unittest.TestCase):
    def test_priority_is_fixed_five(self):
        self.assertEqual(EXIT_PRIORITY, 5)

    def test_not_reached_holds_without_candidates(self):
        result = run_exit_flow(graph(3), TWO, 1, source_instance="main#1")
        self.assertEqual(result.kind, "held")
        self.assertIsNone(result.batch)

    def test_reached_is_awarded_and_carries_target(self):
        result = run_exit_flow(graph(3), THREE, 1, source_instance="main#1")
        self.assertEqual(result.kind, "awarded")
        self.assertEqual(result.winner, "e1")
        self.assertEqual(result.outcome.candidate.target, "s2")

    def test_exit_candidate_has_fixed_priority(self):
        outcome = run_exit_flow(graph(2), TWO, 1,
                                source_instance="main#1").outcome
        candidates = exit_candidates(outcome, graph(2), "main#1")
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0].priority, EXIT_PRIORITY)

    def test_exit_scope_is_source_instance_not_target(self):
        """R26-02 第 5 条：退出范围是**源实状态实例**，目标只是控制参数。"""
        outcome = run_exit_flow(graph(2), TWO, 1,
                                source_instance="main#1").outcome
        scoped = exit_candidates(outcome, graph(2), "main#1")
        self.assertEqual(scoped[0].exits, frozenset({"main#1"}))
        self.assertNotIn("s2", scoped[0].exits)

    def test_exit_competes_and_can_lose(self):
        """候选参与既定竞争：更高优先级的候选获选，出口落选但仍形成候选。"""
        rival = Candidate(id="event", depends=frozenset({"exit:main:s1:e1"}),
                          exits=frozenset({"s9"}), priority=9)
        result = run_exit_flow(graph(2), TWO, 1, others=(rival,), source_instance="main#1")
        self.assertEqual(result.kind, "awarded")
        self.assertEqual(result.winner, "event")
        self.assertIn("e1", [c.id for c in result.batch.candidates])

    def test_compatible_rival_does_not_block_exit(self):
        """相容候选（无冲突端点）与出口都可保留。"""
        rival = Candidate(id="free", depends=frozenset({"other"}),
                          exits=frozenset({"s7"}), priority=1)
        result = run_exit_flow(graph(2), TWO, 1, others=(rival,), source_instance="main#1")
        self.assertEqual(result.winner, "e1")
        self.assertIn("free", result.batch.execution_order)

    def test_two_true_exits_do_not_enter_competition(self):
        extra = (FlowExit(id="e2", flow="main", state="s1",
                          condition="c", target="s3"),)
        result = run_exit_flow(graph(2, extra), TWO, 1, source_instance="main#1")
        self.assertEqual(result.kind, "paused")
        self.assertIsNone(result.batch)
        self.assertEqual(result.outcome.conflicted, ("e1", "e2"))
        self.assertEqual(exit_candidates(result.outcome, graph(2, extra)), ())

    def test_error_pauses_without_picking_another_exit(self):
        broken = (FlowExit(id="e2", flow="main", state="s1",
                           condition="missing", target="s3"),)
        result = run_exit_flow(graph(2, broken), TWO, 1, source_instance="main#1")
        self.assertEqual(result.kind, "paused")
        self.assertIsNone(result.batch)

    def test_flow_does_not_mutate_snapshot(self):
        before = {"m": dict(TWO.values["m"])}
        run_exit_flow(graph(2), TWO, 1, source_instance="main#1")
        self.assertEqual(TWO.values, before)


if __name__ == "__main__":
    unittest.main()
