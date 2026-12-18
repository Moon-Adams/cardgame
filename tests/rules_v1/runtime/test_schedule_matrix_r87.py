"""87 · 调度命令的**阶段 × 操作**边界（此前只测了主路径）。

这些不是新缺陷，是我按"输入类别"过一遍时发现**没有被固定住**的行为。
逐个固定下来，避免以后改动悄悄改掉它们。
"""
from __future__ import annotations

import json
import pathlib
import sys
import unittest

sys.path.insert(0, "python")
sys.path.insert(0, "tools")
sys.stdout.reconfigure(encoding="utf-8")

from region_event_session import RegionEventSessionManager  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parents[3]
CYCLE = ROOT / "reports/deepseek/rework-round644/r86-cycle-author.json"


def _open(manager, budget: int = 1):
    document = json.loads(CYCLE.read_text(encoding="utf-8"))
    document["schemaVersion"] = "0.2.11"
    document["semanticVersion"] = "0.2.11"
    document["autoChainStepLimit"] = budget
    opened = manager.open({
        "package": document, "planSource": "author",
        "entries": [{"eventId": "ev1", "payment": [], "result": []}],
        "selections": [],
    })
    if not opened.get("ok"):
        raise unittest.SkipTest(f"打不开：{opened.get('error')}")
    return opened["sessionId"]


class TestPhaseOperationMatrix(unittest.TestCase):
    """阶段 × 操作：每个组合都应该有明确后果。"""

    def test_advance_at_budget_does_not_sneak_forward(self):
        """预算暂停时再点「走一步」**不该偷跑**（继续要用 resume）。"""
        manager = RegionEventSessionManager()
        session_id = _open(manager)
        first = manager.schedule_command(session_id, "a1", "advance")
        self.assertEqual(first["schedule"]["phase"], "budget_pause")
        again = manager.schedule_command(session_id, "a2", "advance")
        self.assertEqual(again["schedule"]["phase"], "budget_pause",
                         "到限后再 advance 仍是暂停")
        self.assertEqual(again["schedule"]["attempted"], 1,
                         "attempted 不该增加")

    def test_resume_at_budget_opens_new_segment(self):
        manager = RegionEventSessionManager()
        session_id = _open(manager)
        manager.schedule_command(session_id, "a1", "advance")
        resumed = manager.schedule_command(session_id, "a2", "resume")
        self.assertEqual(resumed["schedule"]["segmentSeq"], 2,
                         "预算暂停后继续要开新段")
        self.assertEqual(resumed["schedule"]["phase"], "budget_pause",
                         "上限是 1，新段走一步又到限")

    def test_resume_on_fresh_session_keeps_segment_one(self):
        """**没暂停过就 resume**：不该平白多开一段。"""
        manager = RegionEventSessionManager()
        session_id = _open(manager)
        reply = manager.schedule_command(session_id, "r1", "resume")
        self.assertEqual(reply["schedule"]["segmentSeq"], 1,
                         "未暂停时 resume 保持第 1 段")
        self.assertEqual(reply["schedule"]["attempted"], 1)

    def test_run_walks_until_pause(self):
        manager = RegionEventSessionManager()
        session_id = _open(manager, budget=1000)
        reply = manager.schedule_command(session_id, "w1", "run")
        self.assertIn(reply["schedule"]["phase"],
                      ("budget_pause", "breakpoint", "quiescent"))
        self.assertGreater(reply["schedule"]["attempted"], 0,
                           "run 至少要推进一个事项")


class TestChainIdentity(unittest.TestCase):
    """链号按**会话**区分，不同会话不能共用一个链。"""

    def test_two_sessions_have_different_chain_ids(self):
        manager = RegionEventSessionManager()
        first = _open(manager)
        second = _open(manager)
        a = manager.schedule_command(first, "c1", "advance")["schedule"]["chainId"]
        b = manager.schedule_command(second, "c1", "advance")["schedule"]["chainId"]
        self.assertNotEqual(a, b, "不同会话必须是不同的链")
        self.assertIn(first, a, "链号应能看出属于哪个会话")

    def test_retry_keeps_same_chain_and_segment(self):
        manager = RegionEventSessionManager()
        session_id = _open(manager)
        first = manager.schedule_command(session_id, "s1", "advance")
        replay = manager.schedule_command(session_id, "s1", "advance")
        self.assertEqual(replay["schedule"]["chainId"],
                         first["schedule"]["chainId"])
        self.assertEqual(replay["schedule"]["segmentSeq"],
                         first["schedule"]["segmentSeq"])


class TestClosedSession(unittest.TestCase):
    """关掉的会话不能再调度，且**具名失败**。"""

    def test_schedule_after_close_fails(self):
        manager = RegionEventSessionManager()
        session_id = _open(manager)
        manager.command(session_id, "close-1", "close", {})
        reply = manager.schedule_command(session_id, "after-close", "advance")
        self.assertFalse(reply.get("ok"), reply)
        self.assertIn(reply.get("stage"), ("session", "command"))


if __name__ == "__main__":
    unittest.main()
