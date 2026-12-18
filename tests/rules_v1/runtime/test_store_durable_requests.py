"""存储层新表面验收：`durable_requests` 表（R12-02a）与既有行为的回归。

`store.py` 是 L0 共享文件（快照/回执/extras 都经过它），本轮为按请求记录加了新表与 `commit` 的新参数，
因此单独固定两点：**新表面按计划工作**，**既有表面行为不变**。

覆盖：
- 新库自动建表、无记录返回 None、保存后往返；
- `commit(..., durable_request=...)` 与快照同事务写入；重复 revision 不写记录；
- 注入点失败时快照与请求记录一起回滚；
- 既有 `commit` 行为（幂等、extras 落盘）与回执读写不变；
- 同一路径重复打开（模拟旧库）仍可用。
"""
from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path

from rules_v1.model.instance import MatchState
from rules_v1.runtime.recovery import SimulatedCrash, commit_segment
from rules_v1.runtime.store import SQLiteStore


def _state(match_id: str = "m1") -> MatchState:
    return MatchState(match_id=match_id, package_ref="pkg", semantic_version="1.0.0")


def _row(request_id: str = "R1", digest: str = "d1") -> dict:
    return {"request_id": request_id, "request_digest": digest,
            "cursor_json": '{"requestId": "R1", "stage": "payment", "paid": true}',
            "receipt_json": '{"requestId": "R1", "status": "rejected"}'}


class TestDurableRequestsTable(unittest.TestCase):
    def _db(self) -> str:
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        return str(Path(tmp) / "m.db")

    def test_no_record_returns_none(self):
        store = SQLiteStore()
        self.addCleanup(store.close)
        self.assertIsNone(store.get_durable_request("m1", "nope"))

    def test_commit_then_get_roundtrip(self):
        store = SQLiteStore()
        self.addCleanup(store.close)
        row = {"request_id": "R1", "request_digest": "d1",
               "cursor_json": '{"requestId": "R1", "stage": "sealed"}',
               "receipt_json": '{"requestId": "R1", "status": "accepted"}'}
        commit_segment(store, "m1", 3, _state(), durable_request=row)
        record = store.get_durable_request("m1", "R1")
        self.assertEqual(record["request_digest"], "d1")
        self.assertEqual(record["cursor"]["stage"], "sealed")
        self.assertEqual(record["receipt"]["status"], "accepted")
        self.assertEqual(record["revision"], 3)

    def test_commit_writes_snapshot_extras_and_record_together(self):
        store = SQLiteStore()
        self.addCleanup(store.close)
        self.assertTrue(store.commit("m1", 1, _state(), extras={"cursor": {"a": 1}},
                                     durable_request=_row()))
        self.assertEqual(store.latest_revision("m1"), 1)
        self.assertEqual(store.load_extras("m1"), {"cursor": {"a": 1}})
        self.assertIsNotNone(store.get_durable_request("m1", "R1"))

    def test_duplicate_revision_does_not_write_record(self):
        store = SQLiteStore()
        self.addCleanup(store.close)
        store.commit("m1", 1, _state())
        self.assertFalse(store.commit("m1", 1, _state(), durable_request=_row("R2")))
        self.assertIsNone(store.get_durable_request("m1", "R2"))

    def test_crash_rolls_back_record_and_snapshot(self):
        store = SQLiteStore()
        self.addCleanup(store.close)
        with self.assertRaises(SimulatedCrash):
            commit_segment(store, "m1", 1, _state(), extras={"cursor": {}},
                           durable_request=_row(), crash_at="final_seal")
        self.assertIsNone(store.get_durable_request("m1", "R1"))
        self.assertIsNone(store.latest_revision("m1"))

    def test_previous_commit_survives_later_crash(self):
        store = SQLiteStore()
        self.addCleanup(store.close)
        commit_segment(store, "m1", 1, _state(), durable_request=_row("R1"))
        with self.assertRaises(SimulatedCrash):
            commit_segment(store, "m1", 2, _state(), durable_request=_row("R2"),
                           crash_at="result_control")
        self.assertIsNotNone(store.get_durable_request("m1", "R1"))
        self.assertIsNone(store.get_durable_request("m1", "R2"))
        self.assertEqual(store.latest_revision("m1"), 1)


class TestExistingStoreBehaviour(unittest.TestCase):
    """L0 共享路径回归：本轮新增参数不得改变既有语义。"""

    def _db(self) -> str:
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        return str(Path(tmp) / "m.db")

    def test_commit_is_still_idempotent(self):
        store = SQLiteStore()
        self.addCleanup(store.close)
        self.assertTrue(store.commit("m1", 1, _state()))
        self.assertFalse(store.commit("m1", 1, _state()))
        self.assertEqual(store.latest_revision("m1"), 1)

    def test_receipts_roundtrip_unchanged(self):
        store = SQLiteStore()
        self.addCleanup(store.close)
        store.save_receipt("m1", "R1", "accepted")
        self.assertEqual(store.load_receipt("m1", "R1"), "accepted")
        self.assertEqual(store.load_receipts("m1"), {"R1": "accepted"})

    def test_reopen_preserves_both_surfaces(self):
        path = self._db()
        first = SQLiteStore(path)
        try:
            commit_segment(first, "m1", 1, _state(), extras={"host": {"lifecycle": {}}},
                           durable_request=_row())
        finally:
            first.close()
        reopened = SQLiteStore(path)
        try:
            self.assertEqual(reopened.latest_revision("m1"), 1)
            self.assertIsNotNone(reopened.get_durable_request("m1", "R1"))
            self.assertTrue(reopened.has_extras_at("m1", 1))
        finally:
            reopened.close()


if __name__ == "__main__":
    unittest.main()
