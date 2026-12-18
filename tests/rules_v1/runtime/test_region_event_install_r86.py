"""86 第 3 步：裁决一次、只入队一次、重试与拒绝路径。

C 的口径（PLAN 第 3 步）：

- `arbitrateRegionCheckpoint(sessionId, commandId, {checkpointId})` 的
  **同命令重试**返回同一结果（**不重复入队、不重复扣额**）；
- **同一冻结点重复裁决**（换 commandId）沿已有记录；
- 过期实例 / 另一会话 → 拒绝且**无新增事项或扣额**；
- 保留原有事项、轨迹与断点。
"""
from __future__ import annotations

import sys
import unittest

sys.path.insert(0, "python")
sys.path.insert(0, "tools")
sys.stdout.reconfigure(encoding="utf-8")

from rules_v1.runtime.region_event_debug import RegionEventItem  # noqa: E402
from rules_v1.runtime.region_event_install import (  # noqa: E402
    append_items, make_queue, sync_status)
from rules_v1.runtime.region_event_plan import RegionEventPlan  # noqa: E402


class _Port:
    """最小的端口替身：只带 `append_items` 需要的字段。"""

    def __init__(self) -> None:
        state = type("S", (), {"match_id": "rm-1"})()
        compiled = type("C", (), {"authorDigest": "d"})()
        runtime = type("R", (), {"state": state, "compiled": compiled})()
        self.runtime = runtime
        self.items: tuple = ()
        self._by_id: dict = {}
        self.queue = make_queue()
        self.trace: list = []
        self.breakpoints: set = set()
        self.status = "idle"


def _plan(digest: str = "d") -> RegionEventPlan:
    return RegionEventPlan(event_id="e1", author_digest=digest,
                           flow_id="main", source_state="s1",
                           target_state="s2", payment_calls=(),
                           result_calls=())


def _item(instance_id: str, digest: str = "d") -> RegionEventItem:
    return RegionEventItem(instance_id=instance_id, match_id="rm-1",
                           source_instance="main#1", plan=_plan(digest))


class TestAppendOnce(unittest.TestCase):
    def test_appends_and_preserves_existing(self):
        port = _Port()
        append_items(port, [_item("ev-1-a")])
        port.trace.append("t-old")
        port.breakpoints.add("ev-1-a")
        added = append_items(port, [_item("ev-1-b")])
        self.assertEqual(added, ("ev-1-b",))
        self.assertEqual([one.instance_id for one in port.items],
                         ["ev-1-a", "ev-1-b"])
        self.assertEqual(port.queue.pending, ["ev-1-a", "ev-1-b"])
        self.assertEqual(port.trace, ["t-old"])
        self.assertIn("ev-1-a", port.breakpoints)

    def test_same_id_is_idempotent(self):
        port = _Port()
        append_items(port, [_item("ev-1-a")])
        added = append_items(port, [_item("ev-1-a")])
        self.assertEqual(added, ())
        self.assertEqual(port.queue.pending, ["ev-1-a"])
        self.assertEqual(len(port.items), 1)

    def test_foreign_match_is_rejected(self):
        port = _Port()
        bad = RegionEventItem(instance_id="ev-x", match_id="rm-2",
                              source_instance="main#1", plan=_plan())
        with self.assertRaises(Exception):
            append_items(port, [bad])
        self.assertEqual(port.queue.pending, [])
        self.assertEqual(port.items, ())

    def test_foreign_digest_is_rejected(self):
        port = _Port()
        with self.assertRaises(Exception):
            append_items(port, [_item("ev-y", digest="other")])
        self.assertEqual(port.queue.pending, [])


class TestReplaySemantics(unittest.TestCase):
    def test_same_checkpoint_items_only_queue_once(self):
        """同一冻结点重试：第二次是空操作（不重复入队）。"""
        port = _Port()
        items = [_item("ev-1-a"), _item("ev-1-b")]
        first = append_items(port, items)
        second = append_items(port, items)
        self.assertEqual(first, ("ev-1-a", "ev-1-b"))
        self.assertEqual(second, ())
        self.assertEqual(port.queue.pending, ["ev-1-a", "ev-1-b"])



class TestInstallBoundariesR291(unittest.TestCase):
    """`append_items` / `sync_status` 的取值边界。

    这三个行为本来就是对的，但**没有一条测试固定住**：
    空批次、同一批里出现重复 ID、追加后状态与 pending 是否一致。
    """

    def test_empty_batch_changes_nothing(self):
        port = _Port()
        added = append_items(port, [])
        self.assertEqual(added, ())
        self.assertEqual(port.queue.pending, [])
        self.assertEqual(port.items, ())

    def test_duplicate_within_one_batch_queues_once(self):
        """同一批里同一 ID 出现两次 → 只入队一次（不是两次）。"""
        port = _Port()
        added = append_items(port, [_item("ev-x"), _item("ev-x")])
        self.assertEqual(added, ("ev-x",))
        self.assertEqual(port.queue.pending, ["ev-x"])
        self.assertEqual([one.instance_id for one in port.items], ["ev-x"])

    def test_sync_status_keeps_pending_from_looking_completed(self):
        """追加后 pending 非空 → 状态不能还是 `completed`。"""
        port = _Port()
        port.status = "completed"
        append_items(port, [_item("ev-y")])
        sync_status(port)
        self.assertNotEqual(port.status, "completed")
        self.assertEqual(port.queue.pending, ["ev-y"])

    def test_sync_status_clears_completed_when_queue_empty(self):
        port = _Port()
        port.status = "completed"
        sync_status(port)          # 队列本来就是空的
        self.assertEqual(port.status, "idle")

    def test_sync_status_does_not_touch_error(self):
        """端口处于 `error` 时不改写（那是真实故障，不是展示问题）。"""
        port = _Port()
        port.status = "error"
        sync_status(port)
        self.assertEqual(port.status, "error")


if __name__ == "__main__":
    unittest.main()
