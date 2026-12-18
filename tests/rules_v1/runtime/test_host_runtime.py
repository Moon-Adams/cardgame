"""TASK-11 第一批验收：计时代次、寄存释放、挂起/恢复、有限终结与段提交原子性。

八断点恢复矩阵不在本批；此处只覆盖本批声明的四条语义与一个原子提交助手。
"""
from __future__ import annotations

import unittest

from rules_v1.domain.errors import BusinessFailure
from rules_v1.model.instance import MatchState
from rules_v1.runtime.host_runtime import (
    EscrowEntry, EscrowLedger, FailureLog, HostLifecycle, Termination, TimerState,
)
from rules_v1.runtime.store import SQLiteStore


class TestRoundTimer(unittest.TestCase):
    def test_same_instant_expires(self):
        state = TimerState().start_round(1, 100)
        state, expired = state.expire(100)
        self.assertEqual(expired, 1)
        self.assertIsNone(state.active)

    def test_before_deadline_does_not_expire(self):
        state = TimerState().start_round(1, 100)
        state, expired = state.expire(99)
        self.assertIsNone(expired)
        self.assertIsNotNone(state.active)

    def test_new_generation_cancels_old(self):
        state = TimerState().start_round(1, 100).start_round(2, 200)
        self.assertEqual(state.cancelled, (1,))
        self.assertEqual(state.active.deadline, 200)
        # 旧代次的截止时刻不再触发到期
        _, expired = state.expire(150)
        self.assertIsNone(expired)
        _, expired = state.expire(200)
        self.assertEqual(expired, 2)

    def test_stale_generation_rejected(self):
        state = TimerState().start_round(2, 200)
        for generation in (1, 2):
            with self.assertRaises(BusinessFailure):
                state.start_round(generation, 300)
        self.assertEqual(state.active.generation, 2)

    def test_expired_generation_cannot_be_reused(self):
        """R10-02：到期只清活动计时，已用代次仍被记住。"""
        state = TimerState().start_round(4, 100)
        state, expired = state.expire(100)
        self.assertEqual(expired, 4)
        self.assertEqual(state.last_generation, 4)
        with self.assertRaises(BusinessFailure):
            state.start_round(4, 500)
        state = state.start_round(5, 900)
        self.assertEqual(state.active.generation, 5)
        self.assertEqual(state.last_generation, 5)


class TestEscrow(unittest.TestCase):
    def _entry(self, escrow_id="e1", kind="bet", amount=5):
        return EscrowEntry(escrow_id, kind, "p1", amount, "ante")

    def test_hold_and_release_once(self):
        ledger = EscrowLedger().hold(self._entry())
        ledger, released = ledger.release("e1")
        self.assertEqual(released.amount, 5)
        self.assertEqual(dict(ledger.entries), {})
        with self.assertRaises(BusinessFailure):
            ledger.release("e1")

    def test_duplicate_hold_rejected(self):
        ledger = EscrowLedger().hold(self._entry())
        with self.assertRaises(BusinessFailure):
            ledger.hold(self._entry())

    def test_unknown_release_rejected(self):
        with self.assertRaises(BusinessFailure):
            EscrowLedger().release("missing")

    def test_invalid_amount_rejected(self):
        with self.assertRaises(BusinessFailure):
            EscrowLedger().hold(EscrowEntry("e1", "bet", "p1", 0))

    def test_release_by_kind_keeps_other_kinds(self):
        ledger = (EscrowLedger()
                  .hold(self._entry("e1", "bet", 5))
                  .hold(self._entry("e2", "bet", 3))
                  .hold(self._entry("e3", "deposit", 9)))
        ledger, released = ledger.release_kind("bet")
        self.assertEqual([e.escrow_id for e in released], ["e1", "e2"])
        self.assertEqual(sorted(ledger.entries), ["e3"])


class TestHostLifecycle(unittest.TestCase):
    def test_suspend_keeps_identity_and_resume_keeps_it(self):
        """R10-02：恢复沿用原实例，不发 superseded 通知（恢复不是重入）。"""
        host = HostLifecycle(match_id="m1")
        host = host.suspend("waiting")
        self.assertEqual(host.lifecycle, "suspended")
        self.assertEqual(host.instance_id, "inst-1")
        self.assertEqual(host.notices[-1].kind, "suspended")
        host = host.resume()
        self.assertEqual(host.lifecycle, "active")
        self.assertEqual(host.instance_id, "inst-1")
        self.assertEqual(host.instance_seq, 1)
        self.assertEqual([n.kind for n in host.notices], ["suspended"])

    def test_unknown_instance_rejected_after_resume(self):
        host = HostLifecycle(match_id="m1").suspend().resume()
        with self.assertRaises(BusinessFailure):
            host.require_instance("inst-9")
        host.require_instance("inst-1")  # 恢复后原实例仍有效

    def test_end_twice_rejected(self):
        host = HostLifecycle(match_id="m1").end()
        with self.assertRaises(BusinessFailure):
            host.end()


class TestTermination(unittest.TestCase):
    def test_end_exactly_once(self):
        term = Termination().begin(("release-escrow", "flush-records"))
        term, step = term.run_next()
        self.assertEqual(step, "release-escrow")
        term, step = term.run_next()
        self.assertEqual(step, "flush-records")
        term = term.finish()
        self.assertTrue(term.ended)
        with self.assertRaises(BusinessFailure):
            term.finish()

    def test_finish_requires_complete_worklist(self):
        term = Termination().begin(("a", "b"))
        with self.assertRaises(BusinessFailure):
            term.finish()

    def test_begin_after_end_rejected(self):
        term = Termination().begin(("a",)).run_next()[0].finish()
        with self.assertRaises(BusinessFailure):
            term.begin(("b",))

    def test_duplicate_steps_rejected(self):
        with self.assertRaises(BusinessFailure):
            Termination().begin(("a", "a"))


class TestFailureLog(unittest.TestCase):
    def test_continues_without_retrying_failed_segment(self):
        log = FailureLog().record("payment", "insufficient")
        self.assertEqual(log.segments(), ("payment",))
        self.assertEqual(log.continues(("payment", "result")), ("result",))


class TestStoreCommit(unittest.TestCase):
    def _state(self) -> MatchState:
        return MatchState(match_id="m1", package_ref="pkg", semantic_version="1.0.0")

    def test_commit_writes_snapshot_and_extras(self):
        store = SQLiteStore()
        try:
            self.assertTrue(store.commit("m1", 1, self._state(),
                                         {"termination": {"ended": False}}))
            self.assertIsNotNone(store.load_snapshot("m1"))
            self.assertEqual(store.load_extras("m1")["termination"], {"ended": False})
        finally:
            store.close()

    def test_commit_is_idempotent_per_revision(self):
        store = SQLiteStore()
        try:
            self.assertTrue(store.commit("m1", 1, self._state(), {"a": 1}))
            self.assertFalse(store.commit("m1", 1, self._state(), {"a": 2}))
            self.assertEqual(store.load_extras("m1"), {"a": 1})
        finally:
            store.close()

    def test_failed_serialization_leaves_nothing(self):
        store = SQLiteStore()
        try:
            with self.assertRaises(TypeError):
                store.commit("m2", 1, self._state(), {"bad": object()})
            self.assertIsNone(store.load_snapshot("m2"))
            self.assertIsNone(store.load_extras("m2"))
        finally:
            store.close()


if __name__ == "__main__":
    unittest.main()
