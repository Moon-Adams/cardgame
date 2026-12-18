"""TASK-11 八断点恢复验收：真实 SQLite 单事务在八个位置崩溃后的一致性。

覆盖：每个断点崩溃后数据库仍停在上一提交版本、无部分产物；成功提交后完整可见；
重启（重新打开同一数据库文件）后恢复最新提交；同 revision 重复提交幂等。
不覆盖并发写入、跨进程崩溃、WAL 撕裂与磁盘故障。
"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from rules_v1.domain import match as match_domain
from rules_v1.model.instance import MatchState
from rules_v1.runtime.recovery import (
    BREAKPOINTS, SimulatedCrash, commit_segment, recover,
)
from rules_v1.runtime.store import SQLiteStore


def _state(match_id: str = "m1") -> MatchState:
    state = MatchState(match_id=match_id, package_ref="pkg", semantic_version="1.0.0")
    state = match_domain.create_region(state, "H", "hand")
    state = match_domain.create_region(state, "D", "discard", capacities={"members": 1})
    return match_domain.insert_unplaced(state, "C9", "H")


class TestEightBreakpoints(unittest.TestCase):
    def _seeded(self) -> SQLiteStore:
        """rev1 已提交：金额与回执就位，作为崩溃前的基线。"""
        store = SQLiteStore()
        base = _state()
        self.assertTrue(commit_segment(
            store, "m1", 1, base,
            extras={"termination": {"ended": False}, "escrow": {"e1": 5}},
            receipts=(("R1", "accepted"),)))
        return store

    def test_each_breakpoint_rolls_back_to_previous_commit(self):
        baseline = {
            "revision": 1,
            "extras": {"termination": {"ended": False}, "escrow": {"e1": 5}},
            "receipts": {"R1": "accepted"},
        }
        for breakpoint in BREAKPOINTS:
            with self.subTest(breakpoint=breakpoint):
                store = self._seeded()
                try:
                    moved = match_domain.transfer_members(_state(), "H", "D", ("C9",))
                    with self.assertRaises(SimulatedCrash):
                        commit_segment(
                            store, "m1", 2, moved,
                            extras={"termination": {"ended": True}, "escrow": {}},
                            receipts=(("R2", "accepted"),),
                            crash_at=breakpoint)
                    got = recover(store, "m1")
                    self.assertEqual(got.revision, baseline["revision"])
                    self.assertEqual(got.extras, baseline["extras"])
                    self.assertEqual(dict(got.receipts), baseline["receipts"])
                    # 崩溃后物料仍在 H：只可能读到 rev1 的快照
                    self.assertEqual(got.snapshot["placements"]["C9"]["region_id"], "H")
                finally:
                    store.close()

    def test_successful_commit_exposes_everything(self):
        store = self._seeded()
        try:
            moved = match_domain.transfer_members(_state(), "H", "D", ("C9",))
            self.assertTrue(commit_segment(
                store, "m1", 2, moved,
                extras={"termination": {"ended": True}, "escrow": {}},
                receipts=(("R2", "accepted"),)))
            got = recover(store, "m1")
            self.assertEqual(got.revision, 2)
            self.assertEqual(got.extras["termination"], {"ended": True})
            self.assertEqual(dict(got.receipts), {"R1": "accepted", "R2": "accepted"})
            self.assertEqual(got.snapshot["placements"]["C9"]["region_id"], "D")
        finally:
            store.close()

    def test_recommit_same_revision_is_idempotent(self):
        store = self._seeded()
        try:
            moved = match_domain.transfer_members(_state(), "H", "D", ("C9",))
            self.assertTrue(commit_segment(store, "m1", 2, moved, extras={"a": 1},
                                           receipts=(("R2", "accepted"),)))
            self.assertFalse(commit_segment(store, "m1", 2, moved, extras={"a": 2},
                                            receipts=(("R2", "rejected"), ("R3", "accepted"))))
            self.assertEqual(recover(store, "m1").extras, {"a": 1})
            self.assertEqual(recover(store, "m1").revision, 2)
        finally:
            store.close()

    def test_duplicate_revision_does_not_rewrite_any_product(self):
        """R10-01：同 revision 重试不得改写快照、附加状态或回执。"""
        store = self._seeded()
        try:
            first = recover(store, "m1")
            moved = match_domain.transfer_members(_state(), "H", "D", ("C9",))
            self.assertFalse(commit_segment(
                store, "m1", 1, moved,
                extras={"termination": {"ended": True}},
                receipts=(("R1", "rejected"), ("R2", "accepted"))))
            after = recover(store, "m1")
            self.assertEqual(after.revision, first.revision)
            self.assertEqual(after.extras, first.extras)
            self.assertEqual(dict(after.receipts), {"R1": "accepted"})  # 无 q2、q 未被改写
            self.assertEqual(after.snapshot, first.snapshot)
        finally:
            store.close()

    def test_recovery_after_reopen(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "match.db")
            store = SQLiteStore(path)
            try:
                self.assertTrue(commit_segment(store, "m1", 1, _state(),
                                               extras={"stage": "one"},
                                               receipts=(("R1", "accepted"),)))
                moved = match_domain.transfer_members(_state(), "H", "D", ("C9",))
                self.assertTrue(commit_segment(store, "m1", 2, moved,
                                               extras={"stage": "two"},
                                               receipts=(("R2", "accepted"),)))
            finally:
                store.close()
            reopened = SQLiteStore(path)  # 模拟进程重启
            try:
                got = recover(reopened, "m1")
                self.assertEqual(got.revision, 2)
                self.assertEqual(got.extras, {"stage": "two"})
                self.assertEqual(dict(got.receipts), {"R1": "accepted", "R2": "accepted"})
                self.assertEqual(got.snapshot["placements"]["C9"]["region_id"], "D")
            finally:
                reopened.close()

    def test_unknown_breakpoint_rejected(self):
        store = SQLiteStore()
        try:
            with self.assertRaises(ValueError):
                commit_segment(store, "m1", 1, _state(), crash_at="not-a-breakpoint")
            self.assertIsNone(recover(store, "m1").revision)
        finally:
            store.close()


if __name__ == "__main__":
    unittest.main()
