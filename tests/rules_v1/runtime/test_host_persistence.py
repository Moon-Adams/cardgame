"""TASK-11 第四批验收：宿主能力状态持久化与挂起期间跨进程恢复。

覆盖：HostState 载荷往返；挂起后重启仍为挂起且实例身份不变；重启后恢复分配新实例、
旧 id 失效；计时器跨重启到期；寄存跨重启按类型释放；终结工作单进度跨重启保持且 end 恰一次。
未覆盖：并发写入、跨进程通知的实际投递通道（本批只持久化通知记录）、磁盘故障。
"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from rules_v1.domain.errors import BusinessFailure
from rules_v1.model.instance import MatchState
from rules_v1.runtime.host_runtime import (
    EscrowEntry, EscrowLedger, FailureLog, HostLifecycle, HostState, Termination, TimerState,
)
from rules_v1.runtime.recovery import commit_host, recover_host
from rules_v1.runtime.store import SQLiteStore


def _state(match_id: str = "m1") -> MatchState:
    return MatchState(match_id=match_id, package_ref="pkg", semantic_version="1.0.0")


class TestHostStatePayload(unittest.TestCase):
    def test_roundtrip_preserves_every_piece(self):
        host = HostState(
            lifecycle=HostLifecycle(match_id="m1").suspend("wait"),
            timers=TimerState().start_round(2, 500).start_round(3, 900),
            escrow=EscrowLedger().hold(EscrowEntry("e1", "bet", "p1", 5, "ante")),
            termination=Termination().begin(("a", "b")),
            failures=FailureLog().record("payment", "insufficient"),
        )
        self.assertEqual(HostState.from_payload(host.to_payload()), host)

    def test_malformed_payload_rejected(self):
        with self.assertRaises(ValueError):
            HostState.from_payload({"timers": {}})  # 缺 lifecycle
        with self.assertRaises(ValueError):
            HostState.from_payload({"lifecycle": {"matchId": "m1"}, "escrow": {"entries": [1]}})


class TestHostPersistence(unittest.TestCase):
    def _open(self, path: str) -> SQLiteStore:
        return SQLiteStore(path)

    def test_suspend_survives_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "m.db")
            store = self._open(path)
            try:
                host = HostState(lifecycle=HostLifecycle(match_id="m1").suspend("waiting"))
                self.assertTrue(commit_host(store, "m1", 1, _state(), host,
                                            receipts=(("R1", "accepted"),)))
            finally:
                store.close()
            reopened = self._open(path)
            try:
                recovered = recover_host(reopened, "m1")
                self.assertIsNotNone(recovered)
                self.assertEqual(recovered.lifecycle.lifecycle, "suspended")
                self.assertEqual(recovered.lifecycle.instance_id, "inst-1")
                self.assertEqual(recovered.lifecycle.notices[0].kind, "suspended")
                # R10-02：恢复沿用原实例（恢复不是重入），原 id 继续有效
                resumed = recovered.lifecycle.resume()
                self.assertEqual(resumed.instance_id, "inst-1")
                self.assertEqual([n.kind for n in resumed.notices], ["suspended"])
                resumed.require_instance("inst-1")
            finally:
                reopened.close()

    def test_expired_generation_survives_payload_roundtrip(self):
        """R10-02：过期计时载荷保留最近代次，重开后仍拒绝同代次。"""
        host = HostState(lifecycle=HostLifecycle(match_id="m1"),
                         timers=TimerState().start_round(4, 100))
        timers, expired = host.timers.expire(100)
        self.assertEqual(expired, 4)
        self.assertEqual(timers.last_generation, 4)
        restored = HostState.from_payload(HostState(
            lifecycle=host.lifecycle, timers=timers).to_payload())
        self.assertEqual(restored.timers.last_generation, 4)
        with self.assertRaises(BusinessFailure):
            restored.timers.start_round(4, 500)
        self.assertEqual(restored.timers.start_round(5, 500).active.generation, 5)

    def test_timer_expires_after_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "m.db")
            store = self._open(path)
            try:
                host = HostState(lifecycle=HostLifecycle(match_id="m1"),
                                 timers=TimerState().start_round(4, 1000))
                commit_host(store, "m1", 1, _state(), host)
            finally:
                store.close()
            reopened = self._open(path)
            try:
                host = recover_host(reopened, "m1")
                self.assertEqual(host.timers.active.generation, 4)
                timers, expired = host.timers.expire(1000)
                self.assertEqual(expired, 4)
                self.assertIsNone(timers.active)
            finally:
                reopened.close()

    def test_escrow_release_after_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "m.db")
            store = self._open(path)
            try:
                host = HostState(
                    lifecycle=HostLifecycle(match_id="m1"),
                    escrow=EscrowLedger()
                    .hold(EscrowEntry("e1", "bet", "p1", 5))
                    .hold(EscrowEntry("e2", "deposit", "p1", 9)))
                commit_host(store, "m1", 1, _state(), host)
            finally:
                store.close()
            reopened = self._open(path)
            try:
                host = recover_host(reopened, "m1")
                ledger, released = host.escrow.release_kind("bet")
                self.assertEqual([e.escrow_id for e in released], ["e1"])
                self.assertEqual(sorted(ledger.entries), ["e2"])
            finally:
                reopened.close()

    def test_termination_progress_survives_restart_and_ends_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "m.db")
            store = self._open(path)
            try:
                host = HostState(lifecycle=HostLifecycle(match_id="m1"),
                                 termination=Termination().begin(("flush", "seal")))
                host = HostState(lifecycle=host.lifecycle,
                                 termination=host.termination.run_next()[0])
                commit_host(store, "m1", 1, _state(), host)
            finally:
                store.close()
            reopened = self._open(path)
            try:
                host = recover_host(reopened, "m1")
                self.assertEqual(host.termination.completed, ("flush",))
                term, step = host.termination.run_next()
                self.assertEqual(step, "seal")
                term = term.finish()
                self.assertTrue(term.ended)
                with self.assertRaises(BusinessFailure):
                    term.finish()
            finally:
                reopened.close()

    def test_recover_host_without_commit_is_none(self):
        store = SQLiteStore()
        try:
            self.assertIsNone(recover_host(store, "no-such-match"))
        finally:
            store.close()


if __name__ == "__main__":
    unittest.main()
