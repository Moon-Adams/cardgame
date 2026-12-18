"""C285 两条回归：继续真的消费、无订阅不报预算暂停。

两条都是 R300 之后的真实缺陷：
- **QA-EC87-BREAK01**：`_run_schedule` 在 resume 时**没把位置 id 传给**
  `begin_segment(release_item_id=…)`（只有单测直接传，真实调用者漏传）→
  继续仍停同一事项、revision 不动。
- **QA-EC87-NEXT01**：`_first_unregistered_record` 把登记三元组折成 `one[0]`
  并**直接把未登记记录判作匹配** → 无订阅也报 `budget_pause`/`freeze`，
  而真实冻结返回 `no_new_matches`。

C285 要求**经 `worker.handle` 发 run/resume** 验，所以这里就按它走。
"""
from __future__ import annotations

import copy
import json
import pathlib
import sys
import unittest

sys.path.insert(0, "python")
sys.path.insert(0, "tools")
sys.stdout.reconfigure(encoding="utf-8")

from region_event_session import RegionEventSessionManager  # noqa: E402
from region_event_worker import handle  # noqa: E402
from rules_v1.runtime.region_scheduler import (  # noqa: E402
    PHASE_BREAKPOINT, PHASE_QUIESCENT, RegionSchedulerState,
    advance_region_schedule)

ROOT = pathlib.Path(__file__).resolve().parents[3]
CYCLE = ROOT / "reports/deepseek/rework-round644/r86-cycle-author.json"


def _document(budget: int = 1, drop_subscription: bool = False):
    document = json.loads(CYCLE.read_text(encoding="utf-8"))
    document["schemaVersion"] = "0.2.11"
    document["semanticVersion"] = "0.2.11"
    document["autoChainStepLimit"] = budget
    if drop_subscription:
        for event in document["events"]:
            if event.get("id") == "ev2":
                event.pop("trigger", None)
    return document


def _open(document):
    manager = RegionEventSessionManager()
    opened = manager.open({
        "package": document, "planSource": "author",
        "entries": [{"eventId": "ev1", "payment": [], "result": []}],
        "selections": [],
    })
    if not opened.get("ok"):
        raise unittest.SkipTest(f"打不开：{opened.get('error')}")
    return manager, opened["sessionId"]


class TestResumeConsumesAfterBreakpoint(unittest.TestCase):
    """QA-EC87-BREAK01：继续必须**真的消费**当前事项。"""

    def _call(self, manager, session_id, operation, command_id):
        message = {"protocolVersion": "1", "operation": operation,
                   "sessionId": session_id, "commandId": command_id}
        return handle(manager, json.dumps(message))

    def test_worker_run_then_resume_advances(self):
        manager, session_id = _open(_document())
        session = manager.sessions[session_id]
        session.port.breakpoints.add("ev1")

        first = self._call(manager, session_id, "runRegionSchedule", "r1")
        schedule = first.get("schedule") or {}
        self.assertEqual(schedule.get("phase"), PHASE_BREAKPOINT, first)
        self.assertEqual(schedule.get("attempted"), 0, "断点在消费前，不该计步")
        revision_before = session.runtime.revision

        again = self._call(manager, session_id, "resumeRegionSchedule", "r2")
        resumed = again.get("schedule") or {}
        self.assertGreaterEqual(
            resumed.get("attempted", 0), 1,
            f"继续必须真的消费一次，实际 {resumed}")
        self.assertNotEqual(
            session.runtime.revision, revision_before,
            "继续之后 revision 必须动（说明事项被消费了）")

    def test_replaying_resume_keeps_state(self):
        """同 commandId 重放保持状态（不二次消费）。"""
        manager, session_id = _open(_document())
        session = manager.sessions[session_id]
        session.port.breakpoints.add("ev1")
        self._call(manager, session_id, "runRegionSchedule", "r1")
        self._call(manager, session_id, "resumeRegionSchedule", "r2")
        revision_after = session.runtime.revision
        attempted_after = manager.sessions[session_id].schedule.attempted

        replay = self._call(manager, session_id, "resumeRegionSchedule", "r2")
        self.assertTrue(replay.get("replayed"), "同命令应回原回执")
        self.assertEqual(session.runtime.revision, revision_after,
                         "重放不该再消费")
        self.assertEqual(manager.sessions[session_id].schedule.attempted,
                         attempted_after)


class TestNoSubscriptionIsQuiescent(unittest.TestCase):
    """QA-EC87-NEXT01：无订阅 → `quiescent`，不是 `budget_pause`。"""

    def test_no_subscription_reports_no_work(self):
        manager, session_id = _open(_document(drop_subscription=True))
        session = manager.sessions[session_id]
        state = RegionSchedulerState(chain_id="c1", limit=1)

        view = None
        for _ in range(4):
            view = advance_region_schedule(manager, session, state)
            if view["phase"] == PHASE_QUIESCENT:
                break
        self.assertEqual(view["phase"], PHASE_QUIESCENT,
                         f"无订阅应为静止，实际 {view}")
        self.assertIsNone(view["nextPosition"],
                          "没有工作时不该报出下一位置")

    def test_no_subscription_leaves_registry_and_quota_alone(self):
        manager, session_id = _open(_document(drop_subscription=True))
        session = manager.sessions[session_id]
        state = RegionSchedulerState(chain_id="c1", limit=1)
        for _ in range(3):
            advance_region_schedule(manager, session, state)
        self.assertEqual(session.registered_keys, set(),
                         "无订阅不该登记任何键")
        self.assertEqual(dict(session.quota_used), {}, "无订阅不该扣额")

    def test_real_freeze_agrees_with_no_new_matches(self):
        """反向对照：只读判断说"没工作"，真实冻结也应说 `no_new_matches`。"""
        manager, session_id = _open(_document(drop_subscription=True))
        session = manager.sessions[session_id]
        state = RegionSchedulerState(chain_id="c1", limit=1)
        for _ in range(3):
            advance_region_schedule(manager, session, state)
        frozen = manager.freeze_region_checkpoint(session_id, "probe-freeze")
        self.assertEqual(frozen.get("status"), "no_new_matches",
                         f"真实冻结应与只读判断一致：{frozen}")


if __name__ == "__main__":
    unittest.main()
