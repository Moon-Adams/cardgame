"""端到端验收：对局结束序列 + 恢复游标 + 重启后一致性。

目的：把“已付不重付”的提交游标与“释放寄存/结清工作单/宿主结束/封存”的结束序列组合起来，
验证两者在同一库里共存、重启后都保持，且失败不会留下半成品。本文件不改产品代码。

场景：
1. 一次请求走到“已付、结果失败”并落盘（游标 paid/failed）；
2. 随后结束对局：释放寄存 → 结清终结工作单 → 宿主结束 → 封存标记，并把宿主状态另段落盘；
3. 关库重开：游标仍 paid、宿主已 ended 且带 sealed 标记、寄存为空、回执都在；
4. 再次结束被拒绝，且已提交状态不变。
"""
from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path

from rules_v1.domain.errors import BusinessFailure
from rules_v1.model.instance import MatchState
from rules_v1.runtime.host_end import SEAL_MARK, finish_match
from rules_v1.runtime.host_runtime import (
    EscrowEntry, EscrowLedger, HostLifecycle, HostState,
)
from rules_v1.runtime.commit_parts import commit_state
from rules_v1.runtime.recovery import commit_host, recover, recover_host, verify_integrity
from rules_v1.runtime.recovery_cursor import (
    RecoveryCursor, commit_cursor, recover_cursor, run_cursor,
)
from rules_v1.runtime.store import SQLiteStore


def _state() -> MatchState:
    return MatchState(match_id="m1", package_ref="pkg", semantic_version="1.0.0",
                      lifecycle="active")


def _host() -> HostState:
    return HostState(
        lifecycle=HostLifecycle(match_id="m1"),
        escrow=EscrowLedger()
        .hold(EscrowEntry("esc-1", "bet", "p1", 4))
        .hold(EscrowEntry("esc-2", "deposit", "p2", 6)),
    )


def _actions(fail_result: bool = True):
    def make(stage: str):
        def action(state: MatchState, cursor: RecoveryCursor) -> MatchState:
            if stage == "result_control" and fail_result:
                raise BusinessFailure("BUSINESS-001", "result rejected")
            return state
        return action

    return {stage: make(stage) for stage in
            ("input", "adjudication", "payment", "result_control")}


class TestEndAndRecoveryChain(unittest.TestCase):
    def _db(self) -> str:
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        return str(Path(tmp) / "m.db")

    def test_paid_cursor_and_ended_host_survive_restart(self):
        path = self._db()
        store = SQLiteStore(path)
        try:
            # 1) 已付、结果失败 → 游标落盘
            outcome = run_cursor(_state(), RecoveryCursor("R1"), _actions())
            self.assertTrue(outcome.cursor.paid)
            commit_host(store, "m1", 1, outcome.state, _host(),
                        receipts=(("R1", "accepted"),))
            commit_cursor(store, "m1", 2, outcome.state, outcome.cursor,
                          receipts=(("R1", "paid"),))
            # 2) 结束序列 → 宿主状态与游标**同段**落盘（避免 extras 互相覆盖）
            finished = finish_match(_host(), ("flush-records", "seal"))
            commit_state(store, "m1", 3, outcome.state, host=finished.host,
                         cursor=outcome.cursor, receipts=(("R1", "sealed"),))
        finally:
            store.close()

        reopened = SQLiteStore(path)
        try:
            integrity = verify_integrity(reopened, "m1")
            snapshot = recover(reopened, "m1")
            host = recover_host(reopened, "m1")
        finally:
            reopened.close()

        self.assertEqual(integrity, ())
        self.assertEqual(snapshot.revision, 3)
        self.assertEqual(snapshot.receipts.get("R1"), "sealed")
        self.assertEqual(host.lifecycle.lifecycle, "ended")
        self.assertTrue(host.termination.ended)
        self.assertEqual(dict(host.escrow.entries), {})
        self.assertTrue(host.marks.has("m1", SEAL_MARK))

        # 同一 revision(3) 里宿主体与游标都在
        self.assertIsNotNone(snapshot.extras.get("host"))
        self.assertIsNotNone(snapshot.extras.get("cursor"))

    def test_finish_after_end_rejected_and_store_unchanged(self):
        path = self._db()
        store = SQLiteStore(path)
        try:
            finished = finish_match(_host(), ("flush",)).host
            commit_host(store, "m1", 1, _state(), finished)
        finally:
            store.close()
        reopened = SQLiteStore(path)
        try:
            host = recover_host(reopened, "m1")
            before = (host.lifecycle.lifecycle, dict(host.escrow.entries),
                      host.termination.completed)
            with self.assertRaises(BusinessFailure):
                finish_match(host, ("again",))
            after_host = recover_host(reopened, "m1")
        finally:
            reopened.close()
        self.assertEqual((after_host.lifecycle.lifecycle,
                          dict(after_host.escrow.entries),
                          after_host.termination.completed), before)

    def test_cursor_recovered_from_its_own_revision(self):
        path = self._db()
        store = SQLiteStore(path)
        try:
            outcome = run_cursor(_state(), RecoveryCursor("R1"), _actions())
            commit_cursor(store, "m1", 1, outcome.state, outcome.cursor)
        finally:
            store.close()
        reopened = SQLiteStore(path)
        try:
            cursor = recover_cursor(reopened, "m1")
        finally:
            reopened.close()
        self.assertTrue(cursor.paid)
        self.assertTrue(cursor.failed)
        self.assertEqual(cursor.stage, "payment")


if __name__ == "__main__":
    unittest.main()
