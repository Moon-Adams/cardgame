"""TASK-10/11 后续第一片验收：业务恢复游标与“已付不重付”。

覆盖：阶段顺序与跳级/回退拒绝；已付后恢复计划跳过 payment；结果失败保留支付并只重试结果段；
崩溃发生在支付前时恢复计划仍含 payment；游标随快照同事务提交、重开后可读；载荷往返与损坏拒绝；
同 revision 重试不改写已提交游标（复用 R10-01 语义）。
未覆盖：把游标接到事件队列/执行器的自动推进、其余业务断点（工作封口、end 固定、最终封存）。
"""
from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path

from rules_v1.domain.errors import BusinessFailure
from rules_v1.model.instance import MatchState
from rules_v1.runtime.recovery import SimulatedCrash, commit_segment, recover
from rules_v1.runtime.recovery_cursor import (
    STAGES, RecoveryCursor, commit_cursor, recover_cursor, run_cursor,
)
from rules_v1.runtime.store import SQLiteStore


def _state() -> MatchState:
    return MatchState(match_id="m1", package_ref="pkg", semantic_version="1.0.0")


def _tmp_db(test: unittest.TestCase) -> str:
    tmp = tempfile.mkdtemp()
    test.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
    return str(Path(tmp) / "m.db")


class TestCursorStages(unittest.TestCase):
    def test_advance_moves_one_stage_forward(self):
        cursor = RecoveryCursor("R1").advance("input").advance("adjudication")
        self.assertEqual(cursor.stage, "adjudication")
        self.assertEqual(cursor.remaining(), ("payment", "result_control", "sealed"))

    def test_new_cursor_starts_before_input(self):
        cursor = RecoveryCursor("R1")
        self.assertEqual(cursor.index, -1)
        self.assertEqual(cursor.remaining(), STAGES)

    def test_skip_and_backwards_rejected(self):
        cursor = RecoveryCursor("R1")
        with self.assertRaises(BusinessFailure):
            cursor.advance("payment")          # 跳级
        with self.assertRaises(BusinessFailure):
            RecoveryCursor("R1", stage="payment").advance("adjudication")  # 回退
        with self.assertRaises(BusinessFailure):
            cursor.advance("unknown")

    def test_sealed_has_no_remaining(self):
        cursor = RecoveryCursor("R1", stage="sealed")
        self.assertEqual(cursor.remaining(), ())


class TestPaidNeverReplayed(unittest.TestCase):
    def test_paid_skips_payment_in_remaining(self):
        cursor = RecoveryCursor("R1", stage="adjudication").mark_paid()
        self.assertTrue(cursor.paid)
        self.assertEqual(cursor.remaining(), ("result_control", "sealed"))
        self.assertFalse(cursor.can_retry_payment)

    def test_result_failure_keeps_payment_and_retries_result_only(self):
        cursor = RecoveryCursor("R1", stage="payment").mark_paid().mark_failed()
        self.assertTrue(cursor.paid)
        self.assertTrue(cursor.failed)
        self.assertEqual(cursor.remaining(), ("result_control", "sealed"))

    def test_failure_before_payment_still_plans_payment(self):
        cursor = RecoveryCursor("R1", stage="adjudication").mark_failed()
        self.assertFalse(cursor.paid)
        self.assertIn("payment", cursor.remaining())


class TestCursorPersistence(unittest.TestCase):
    def test_cursor_survives_reopen(self):
        path = _tmp_db(self)
        store = SQLiteStore(path)
        try:
            cursor = RecoveryCursor("R1", stage="payment").mark_paid()
            self.assertTrue(commit_cursor(store, "m1", 1, _state(), cursor,
                                          receipts=(("R1", "accepted"),)))
        finally:
            store.close()
        reopened = SQLiteStore(path)
        try:
            recovered = recover_cursor(reopened, "m1")
        finally:
            reopened.close()
        self.assertEqual(recovered, RecoveryCursor("R1", stage="payment", paid=True))
        self.assertEqual(recovered.remaining(), ("result_control", "sealed"))

    def test_crash_before_commit_leaves_previous_cursor(self):
        path = _tmp_db(self)
        store = SQLiteStore(path)
        try:
            commit_cursor(store, "m1", 1, _state(),
                          RecoveryCursor("R1", stage="adjudication"))
            with self.assertRaises(SimulatedCrash):
                commit_cursor(store, "m1", 2, _state(),
                              RecoveryCursor("R1", stage="payment", paid=True),
                              crash_at="payment")
            self.assertEqual(recover_cursor(store, "m1"),
                             RecoveryCursor("R1", stage="adjudication"))
            self.assertEqual(recover(store, "m1").revision, 1)
        finally:
            store.close()

    def test_duplicate_revision_does_not_rewrite_cursor(self):
        path = _tmp_db(self)
        store = SQLiteStore(path)
        try:
            commit_cursor(store, "m1", 1, _state(), RecoveryCursor("R1", stage="input"))
            self.assertFalse(commit_cursor(store, "m1", 1, _state(),
                                           RecoveryCursor("R1", stage="payment", paid=True)))
            self.assertEqual(recover_cursor(store, "m1"),
                             RecoveryCursor("R1", stage="input"))
        finally:
            store.close()

    def test_payload_roundtrip_and_invalid(self):
        cursor = RecoveryCursor("R1", stage="result_control", paid=True, failed=True)
        self.assertEqual(RecoveryCursor.from_payload(cursor.to_payload()), cursor)
        with self.assertRaises(ValueError):
            RecoveryCursor.from_payload({"stage": "input"})
        with self.assertRaises(ValueError):
            RecoveryCursor.from_payload(None)  # type: ignore[arg-type]

    def test_missing_cursor_returns_none(self):
        store = SQLiteStore()
        try:
            self.assertIsNone(recover_cursor(store, "no-such-match"))
            commit_segment(store, "m1", 1, _state(), extras={"other": 1})
            self.assertIsNone(recover_cursor(store, "m1"))
        finally:
            store.close()


class TestRunCursor(unittest.TestCase):
    def _actions(self, log: list[str], fail_result: bool = False):
        def make(stage: str):
            def action(state: MatchState, cursor: RecoveryCursor) -> MatchState:
                log.append(stage)
                if stage == "result_control" and fail_result:
                    raise BusinessFailure("BUSINESS-001", "result rejected")
                return state
            return action
        stages = ("input", "adjudication", "payment", "result_control")
        actions = {stage: make(stage) for stage in stages}
        return actions

    def test_full_run_reaches_sealed_and_marks_paid(self):
        log: list[str] = []
        outcome = run_cursor(_state(), RecoveryCursor("R1"), self._actions(log))
        self.assertEqual(log, ["input", "adjudication", "payment", "result_control"])
        self.assertEqual(outcome.cursor.stage, "sealed")
        self.assertTrue(outcome.cursor.paid)
        self.assertEqual(outcome.cursor.remaining(), ())

    def test_paid_cursor_never_replays_payment(self):
        log: list[str] = []
        cursor = RecoveryCursor("R1", stage="payment", paid=True)
        outcome = run_cursor(_state(), cursor, self._actions(log))
        self.assertNotIn("payment", log)
        self.assertEqual(log, ["result_control"])
        self.assertEqual(outcome.cursor.stage, "sealed")

    def test_result_failure_keeps_payment_and_stops(self):
        log: list[str] = []
        outcome = run_cursor(_state(), RecoveryCursor("R1"),
                             self._actions(log, fail_result=True))
        self.assertTrue(outcome.cursor.paid)
        self.assertTrue(outcome.cursor.failed)
        self.assertEqual(outcome.cursor.stage, "payment")
        self.assertEqual(outcome.cursor.remaining(), ("result_control", "sealed"))
        # 重试结果段：不重付
        retry_log: list[str] = []
        retried = run_cursor(_state(), outcome.cursor, self._actions(retry_log))
        self.assertEqual(retry_log, ["result_control"])
        self.assertTrue(retried.cursor.paid)

    def test_payment_failure_leaves_cursor_unchanged(self):
        log: list[str] = []

        def bad_payment(state: MatchState, cursor: RecoveryCursor) -> MatchState:
            log.append("payment")
            raise BusinessFailure("BUSINESS-001", "payment rejected")

        actions = self._actions(log)
        actions["payment"] = bad_payment
        cursor = RecoveryCursor("R1", stage="adjudication")
        with self.assertRaises(BusinessFailure):
            run_cursor(_state(), cursor, actions)
        self.assertEqual(cursor.stage, "adjudication")   # 旧游标不变
        self.assertFalse(cursor.paid)

    def test_sealed_cursor_does_nothing(self):
        log: list[str] = []
        outcome = run_cursor(_state(), RecoveryCursor("R1", stage="sealed"), self._actions(log))
        self.assertEqual(log, [])
        self.assertEqual(outcome.executed, ())

    def test_missing_action_rejected(self):
        with self.assertRaises(BusinessFailure):
            run_cursor(_state(), RecoveryCursor("R1"), {})

    def test_resume_after_crash_skips_paid_stage(self):
        path = _tmp_db(self)
        log: list[str] = []
        store = SQLiteStore(path)
        try:
            outcome = run_cursor(_state(), RecoveryCursor("R1"),
                                 self._actions(log, fail_result=True))
            commit_cursor(store, "m1", 1, outcome.state, outcome.cursor)
        finally:
            store.close()
        reopened = SQLiteStore(path)
        try:
            cursor = recover_cursor(reopened, "m1")
        finally:
            reopened.close()
        retry_log: list[str] = []
        retried = run_cursor(_state(), cursor, self._actions(retry_log))
        self.assertNotIn("payment", retry_log)
        self.assertTrue(retried.cursor.paid)
        self.assertEqual(retried.cursor.stage, "sealed")


if __name__ == "__main__":
    unittest.main()
