"""87 · 调度命令层（`schedule_command` / `view_region_schedule` / worker 分发）。

判据来自 PLAN v2 第 3 条：
- 写命令要 `commandId`；视图只要 `sessionId`；
- 前端**不提交**额度、候选、随机状态或执行位置（`args` 必须为空对象）；
- 同 `commandId` 同内容 → 重放原回执；同 id 异内容 → 拒绝；
- 静止时继续返回"没有待处理事项"、错误态沿用原错误，**都不建新链**；
- 不存在的会话 / 来源不符 / 未知操作 → 具名失败、**保留原局**。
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
from region_event_worker import handle  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parents[3]
CYCLE = ROOT / "reports/deepseek/rework-round644/r86-cycle-author.json"


def _manager_and_session(plan_source: str = "author"):
    document = json.loads(CYCLE.read_text(encoding="utf-8"))
    manager = RegionEventSessionManager()
    opened = manager.open({
        "package": document, "planSource": plan_source,
        "entries": [{"eventId": "ev1", "payment": [], "result": []}],
        "selections": [],
    })
    if not opened.get("ok"):
        raise unittest.SkipTest(f"样例打不开：{opened.get('error')}")
    return manager, opened["sessionId"]


class TestViewIsReadOnly(unittest.TestCase):

    def test_view_before_any_advance_reports_ready(self):
        manager, session_id = _manager_and_session()
        reply = manager.view_region_schedule(session_id)
        self.assertTrue(reply.get("ok"), reply)
        schedule = reply["schedule"]
        self.assertEqual(schedule["attempted"], 0)
        self.assertEqual(schedule["phase"], "ready")
        # **只读**：查看不该建链
        self.assertIsNone(manager.sessions[session_id].schedule)

    def test_view_unknown_session_fails(self):
        manager, _ = _manager_and_session()
        reply = manager.view_region_schedule("rs-does-not-exist")
        self.assertFalse(reply.get("ok"))
        self.assertEqual(reply.get("stage"), "session")


class TestAdvanceCountsOneAttempt(unittest.TestCase):

    def test_advance_increments_attempted(self):
        manager, session_id = _manager_and_session()
        reply = manager.schedule_command(session_id, "c1", "advance")
        self.assertTrue(reply.get("ok"), reply)
        self.assertEqual(reply["schedule"]["attempted"], 1)


class TestReceiptReplay(unittest.TestCase):

    def test_same_command_replays_original_receipt(self):
        manager, session_id = _manager_and_session()
        first = manager.schedule_command(session_id, "c1", "advance")
        again = manager.schedule_command(session_id, "c1", "advance")
        self.assertTrue(again.get("replayed"),
                        "同命令必须回原回执，而不是再推一步")
        self.assertEqual(again["schedule"], first["schedule"])
        # 没有第二次推进的证据：attempted 保持 1
        self.assertEqual(manager.sessions[session_id].schedule.attempted, 1)

    def test_same_command_id_with_other_body_is_rejected(self):
        manager, session_id = _manager_and_session()
        manager.schedule_command(session_id, "c2", "advance")
        reply = manager.schedule_command(session_id, "c2", "run")
        self.assertFalse(reply.get("ok"))
        self.assertEqual(reply.get("stage"), "command")


class TestAuthorSourceOnly(unittest.TestCase):

    def test_non_author_session_is_rejected(self):
        # experiment 来源要求显式列出调用；按它的形状造，才能真测这道门
        document = json.loads(CYCLE.read_text(encoding="utf-8"))
        manager = RegionEventSessionManager()
        opened = manager.open({
            "package": document, "planSource": "experiment",
            "entries": [{"eventId": "ev1",
                          "paymentInvocationIds": ["pay1"],
                          "resultInvocationIds": ["badFace"]}],
            "selections": [],
        })
        if not opened.get("ok"):
            raise unittest.SkipTest(f"experiment 会话建不起来：{opened.get('error')}")
        session_id = opened["sessionId"]
        reply = manager.schedule_command(session_id, "c3", "advance")
        self.assertFalse(reply.get("ok"))
        self.assertIn("author", str(reply.get("error", "")))

    def test_unknown_operation_is_rejected(self):
        manager, session_id = _manager_and_session()
        reply = manager.schedule_command(session_id, "c4", "teleport")
        self.assertFalse(reply.get("ok"))


class TestWorkerDispatch(unittest.TestCase):
    """四个操作经 worker 分派；`args` 必须为空对象。"""

    def _call(self, manager, session_id, operation, **extra):
        message = {"protocolVersion": "1", "operation": operation,
                   "sessionId": session_id, **extra}
        return handle(manager, json.dumps(message))

    def test_view(self):
        manager, session_id = _manager_and_session()
        reply = self._call(manager, session_id, "viewRegionSchedule")
        self.assertTrue(reply.get("ok"), reply)

    def test_advance_and_run(self):
        manager, session_id = _manager_and_session()
        reply = self._call(manager, session_id, "advanceRegionSchedule",
                           commandId="w1")
        self.assertTrue(reply.get("ok"), reply)
        self.assertEqual(reply["schedule"]["attempted"], 1)
        reply = self._call(manager, session_id, "runRegionSchedule",
                           commandId="w2")
        self.assertTrue(reply.get("ok"), reply)

    def test_non_empty_args_are_rejected(self):
        manager, session_id = _manager_and_session()
        reply = self._call(manager, session_id, "advanceRegionSchedule",
                           commandId="w3", args={"limit": 5})
        self.assertFalse(reply.get("ok"),
                         "前端不该能提交额度/候选/位置")
        self.assertIn("empty args", str(reply.get("error", "")))

    def test_missing_command_id_is_rejected(self):
        manager, session_id = _manager_and_session()
        reply = self._call(manager, session_id, "advanceRegionSchedule")
        self.assertFalse(reply.get("ok"))
        self.assertIn("commandId", str(reply.get("error", "")))


class TestQuiescentResumeDoesNotStartNewChain(unittest.TestCase):

    def test_resume_when_quiescent_reports_no_work(self):
        manager, session_id = _manager_and_session()
        # 推到静止（NEXT01 修好后会真的裁决并入队，需要更多步）
        reply = None
        for index in range(20):
            reply = manager.schedule_command(session_id, f"q{index}", "advance")
            if reply["schedule"]["phase"] == "quiescent":
                break
        self.assertEqual(reply["schedule"]["phase"], "quiescent")
        chain_before = reply["schedule"]["chainId"]

        again = manager.schedule_command(session_id, "q-resume", "resume")
        self.assertTrue(again.get("ok"), again)
        self.assertEqual(again.get("message"), "没有待处理事项")
        self.assertEqual(again["schedule"]["chainId"], chain_before,
                         "静止时继续不该创建新链")
        self.assertEqual(again["schedule"]["segmentSeq"], 1,
                         "静止时继续不该开新段")


if __name__ == "__main__":
    unittest.main()
