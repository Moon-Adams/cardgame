"""TASK-11 第五批验收：并发提交与损坏载荷检测。

覆盖：两个连接并发提交同一 revision 时只会写入一次（不多写、不丢写）；恢复前
`verify_integrity` 能分类报告快照/附加状态/宿主载荷的损坏，且真正读取时仍快速失败。
未覆盖：WAL 撕裂、断电与磁盘故障（无 OS 级注入），跨进程通知投递。
"""
from __future__ import annotations

import json
import shutil
import tempfile
import threading
import unittest
from pathlib import Path

from rules_v1.model.instance import MatchState
from rules_v1.runtime.host_runtime import HostLifecycle, HostState
from rules_v1.runtime.recovery import (
    commit_host, commit_segment, recover, recover_host, verify_integrity,
)
from rules_v1.runtime.store import SQLiteStore


def _state(match_id: str = "m1") -> MatchState:
    return MatchState(match_id=match_id, package_ref="pkg", semantic_version="1.0.0")


class TestConcurrentCommit(unittest.TestCase):
    def test_same_revision_committed_once(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)  # Windows 下 WAL 句柄可能残留
        path = str(Path(tmp) / "m.db")
        # 先在主线程建库并落盘，避免两个线程同时执行 WAL 切换时互相等待
        bootstrap = SQLiteStore(path)
        bootstrap.close()

        results: list[bool] = []
        errors: list[BaseException] = []
        barrier = threading.Barrier(2)

        def worker() -> None:
            store = SQLiteStore(path)
            try:
                barrier.wait(timeout=30)
                results.append(commit_segment(
                    store, "m1", 2, _state(), extras={"writer": threading.get_ident()}))
            except BaseException as exc:  # 记录线程内异常由主线程断言
                errors.append(exc)
            finally:
                store.close()

        threads = [threading.Thread(target=worker) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)
        self.assertEqual(errors, [])
        self.assertEqual(len(results), 2)
        self.assertEqual(sum(1 for r in results if r), 1)  # 恰好一个写入者
        store = SQLiteStore(path)
        try:
            rows = store.conn.execute(
                "SELECT COUNT(*) FROM snapshots WHERE match_id=? AND revision=?",
                ("m1", 2)).fetchone()[0]
            self.assertEqual(rows, 1)
            self.assertEqual(store.latest_revision("m1"), 2)
        finally:
            store.close()


class TestVerifyIntegrity(unittest.TestCase):
    def _seeded(self) -> tuple[SQLiteStore, str]:
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        path = str(Path(tmp) / "m.db")
        store = SQLiteStore(path)
        self.addCleanup(store.close)
        host = HostState(lifecycle=HostLifecycle(match_id="m1"))
        commit_host(store, "m1", 1, _state(), host, receipts=(("R1", "accepted"),))
        return store, path

    def test_clean_store_has_no_problems(self):
        store, _ = self._seeded()
        self.assertEqual(verify_integrity(store, "m1"), ())
        self.assertEqual(verify_integrity(store, "no-such-match"), ())

    def test_corrupt_extras_json_reported(self):
        store, _ = self._seeded()
        store.conn.execute("UPDATE commit_extras SET payload=? WHERE match_id=?",
                           ('{"broken"', "m1"))
        store.conn.commit()
        self.assertIn("extras:invalid-json", verify_integrity(store, "m1"))
        with self.assertRaises(ValueError):
            recover_host(store, "m1")

    def test_corrupt_host_payload_reported(self):
        store, _ = self._seeded()
        store.conn.execute("UPDATE commit_extras SET payload=? WHERE match_id=?",
                           (json.dumps({"host": {"timers": {}}}), "m1"))
        store.conn.commit()
        self.assertIn("host:invalid", verify_integrity(store, "m1"))
        with self.assertRaises(ValueError):
            recover_host(store, "m1")

    def test_missing_extras_for_latest_revision_reported(self):
        store, _ = self._seeded()
        # 只写快照（旧接口路径），造成最新 revision 缺同事务附加状态
        store.save_snapshot("m1", 2, _state())
        self.assertIn("extras:missing-for-latest-revision", verify_integrity(store, "m1"))

    def test_corrupt_snapshot_reported(self):
        store, _ = self._seeded()
        store.conn.execute("UPDATE snapshots SET snapshot=? WHERE match_id=?",
                           ('{"broken"', "m1"))
        store.conn.commit()
        self.assertIn("snapshot:invalid-json", verify_integrity(store, "m1"))
        with self.assertRaises(ValueError):
            recover(store, "m1")


if __name__ == "__main__":
    unittest.main()

