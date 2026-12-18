"""TASK-15 第四批验收：多阶段角色行动编排。

覆盖：阶段顺序推进、未收齐拒绝 advance、阶段参与者隔离（非本阶段玩家提交被拒）、
空参与者阶段自动跳过、可选优先级裁决与并列记录、完成后再提交拒绝、相同输入结果确定、
公共视图只含匿名句柄。
未覆盖：阶段内容与角色能力（规则包/A）、跨阶段派生事件、恢复持久化、前端遮屏（E）。
"""
from __future__ import annotations

import unittest

from rules_v1.domain.errors import BusinessFailure
from rules_v1.runtime.phase_runner import Phase, PhaseRunner

HANDLES = {"wolf": "seat-1", "seer": "seat-2", "witch": "seat-3", "villager": "seat-4"}


def _night() -> PhaseRunner:
    return PhaseRunner(
        phases=(
            Phase("wolves", ("wolf",)),
            Phase("seer", ("seer",)),
            Phase("witch", ("witch",), mode="first"),
            Phase("day", ("wolf", "seer", "witch", "villager"), tally=True),
        ),
        handles=HANDLES)


class TestPhaseOrder(unittest.TestCase):
    def test_phases_open_in_declared_order(self):
        runner = _night()
        self.assertEqual(runner.current_phase.phase_id, "wolves")
        runner.submit("wolf", {"response": "kill", "target": "seer"})
        runner.advance()
        self.assertEqual(runner.current_phase.phase_id, "seer")
        self.assertFalse(runner.done)

    def test_advance_rejected_before_phase_complete(self):
        runner = _night()
        with self.assertRaises(BusinessFailure):
            runner.advance()
        self.assertEqual(runner.current_phase.phase_id, "wolves")

    def test_participants_are_isolated_per_phase(self):
        runner = _night()
        with self.assertRaises(BusinessFailure):
            runner.submit("seer", {"response": "check"})  # 预言家不在狼人阶段
        runner.submit("wolf", {"response": "kill"})
        runner.advance()
        runner.submit("seer", {"response": "check", "target": "wolf"})
        runner.advance()
        runner.submit("witch", {"response": "save"})
        runner.advance()
        self.assertEqual(runner.current_phase.phase_id, "day")

    def test_submit_after_done_rejected(self):
        runner = _night()
        runner.submit("wolf", {"response": "kill"})
        runner.advance()
        runner.submit("seer", {"response": "check"})
        runner.advance()
        runner.submit("witch", {"response": "save"})
        runner.advance()
        for player in ("wolf", "seer", "witch", "villager"):
            runner.submit(player, {"response": "exile-wolf"})
        runner.advance()
        self.assertTrue(runner.done)
        with self.assertRaises(BusinessFailure):
            runner.submit("wolf", {"response": "late"})


class TestSkippedAndAdjudication(unittest.TestCase):
    def test_empty_phase_is_skipped(self):
        runner = PhaseRunner(
            phases=(Phase("dead-role", ()), Phase("alive", ("wolf",))),
            handles=HANDLES)
        self.assertEqual(runner.current_phase.phase_id, "alive")
        self.assertTrue(runner.results[0].skipped)
        self.assertEqual(runner.results[0].phase_id, "dead-role")

    def test_priority_adjudication_records_winner_and_ties(self):
        runner = PhaseRunner(
            phases=(Phase("vote", ("wolf", "seer"),
                          priority={"exile-wolf": 1, "exile-seer": 1}),),
            handles=HANDLES)
        runner.submit("wolf", {"response": "exile-seer"})
        runner.submit("seer", {"response": "exile-wolf"})
        result = runner.advance()
        self.assertEqual(result.winner, "exile-seer")  # 同优先级按提交顺序
        self.assertEqual(result.tied, ("exile-seer", "exile-wolf"))

    def test_no_priority_means_no_winner(self):
        runner = PhaseRunner(phases=(Phase("collect", ("wolf",)),), handles=HANDLES)
        runner.submit("wolf", {"response": "anything"})
        result = runner.advance()
        self.assertIsNone(result.winner)
        self.assertTrue(runner.done)


class TestDeclarationValidation(unittest.TestCase):
    """R11-02：全部阶段声明在开始收集前校验；推进先准备后发布。"""

    def test_invalid_later_phase_rejected_before_start(self):
        with self.assertRaises(BusinessFailure):
            PhaseRunner(phases=(Phase("one", ("wolf",)),
                                Phase("two", ("seer",), mode="unsupported")),
                        handles=HANDLES)

    def test_priority_and_tally_are_exclusive(self):
        with self.assertRaises(BusinessFailure):
            PhaseRunner(phases=(Phase("one", ("wolf",), priority={"a": 1}, tally=True),),
                        handles=HANDLES)

    def test_two_legal_phases_and_empty_phase_complete_in_order(self):
        runner = PhaseRunner(phases=(Phase("one", ("wolf",)),
                                     Phase("empty", ()),
                                     Phase("two", ("seer",))),
                             handles=HANDLES)
        runner.submit("wolf", {"response": "a"})
        runner.advance()
        self.assertEqual(runner.current_phase.phase_id, "two")  # 空阶段被跳过
        runner.submit("seer", {"response": "b"})
        runner.advance()
        self.assertTrue(runner.done)
        self.assertEqual([r.phase_id for r in runner.results], ["one", "empty", "two"])
        self.assertTrue(runner.results[1].skipped)


class TestFailureAndOrdering(unittest.TestCase):
    def test_failed_adjudication_leaves_phase_unlocked(self):
        runner = PhaseRunner(phases=(Phase("respond", ("wolf",), priority={"ok": 1}),),
                             handles=HANDLES)
        runner.submit("wolf", {"response": "unknown"})  # 未登记优先级 → 裁决失败
        before = runner.to_payload()
        with self.assertRaises(BusinessFailure):
            runner.advance()
        self.assertEqual(runner.to_payload(), before)   # 状态不变
        self.assertFalse(runner.current.locked)         # 未锁定
        runner.withdraw("wolf")                         # 可更正

    def test_submission_order_survives_payload_roundtrip(self):
        runner = PhaseRunner(phases=(Phase("respond", ("wolf", "seer"),
                                          priority={"exile-wolf": 1, "exile-seer": 1}),),
                             handles=HANDLES)
        runner.submit("seer", {"response": "exile-seer"})
        runner.submit("wolf", {"response": "exile-wolf"})
        before = runner.advance()
        restored = PhaseRunner.from_payload(runner.to_payload(), runner.phases, HANDLES)
        self.assertEqual(list(restored.results[0].responses), ["seer", "wolf"])
        self.assertEqual(restored.results[0], before)


class TestDeterminismAndPrivacy(unittest.TestCase):
    def test_same_inputs_produce_same_results(self):
        def run() -> tuple:
            runner = _night()
            runner.submit("wolf", {"response": "kill", "target": "seer"})
            runner.advance()
            runner.submit("seer", {"response": "check"})
            runner.advance()
            runner.submit("witch", {"response": "save"})
            runner.advance()
            runner.submit("wolf", {"response": "exile-wolf"})
            runner.submit("seer", {"response": "exile-seer"})
            runner.submit("witch", {"response": "exile-wolf"})
            runner.submit("villager", {"response": "exile-wolf"})
            runner.advance()
            return (tuple(r.phase_id for r in runner.results), tuple(runner.trace))

        self.assertEqual(run(), run())

    def test_public_view_hides_player_identifiers(self):
        runner = _night()
        runner.submit("wolf", {"response": "kill", "target": "seer"})
        view = runner.public_view("wolf")
        flattened = repr(view)
        self.assertNotIn("'seer'", flattened)
        self.assertIn("seat-1", view["submitted"])
        self.assertEqual(view["phase"], "wolves")

    def test_invalid_phase_declaration_rejected(self):
        with self.assertRaises(BusinessFailure):
            PhaseRunner(phases=(), handles=HANDLES)
        with self.assertRaises(BusinessFailure):
            PhaseRunner(phases=(Phase("a", ("wolf",)), Phase("a", ("seer",))), handles=HANDLES)
        with self.assertRaises(BusinessFailure):
            PhaseRunner(phases=(Phase("a", ("ghost",)),), handles=HANDLES)


if __name__ == "__main__":
    unittest.main()
