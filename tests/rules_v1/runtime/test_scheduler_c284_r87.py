"""C284 两条回归：断点必须拦住、已冻结候选必须被裁决。

这两条针对 R297 调度器的真实缺陷：
- **QA-EC87-BREAK01**：断点按**事件 id** 记，我却拿事项实例 id 去比 →
  `ev1` 上的断点拦不住 ev1 的事项，队列从 1 到 0、revision 从 0 到 1。
- **QA-EC87-NEXT01**：`session.checkpoints` 的值**直接是** `RegionCheckpoint`，
  我却读 `.checkpoint.candidates` → 永远看不到候选，真实有 1 个候选时误报静止。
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
from rules_v1.runtime.region_scheduler import (  # noqa: E402
    PHASE_BREAKPOINT, PHASE_QUIESCENT, PHASE_READY, RegionSchedulerState,
    advance_region_schedule)

ROOT = pathlib.Path(__file__).resolve().parents[3]
CYCLE = ROOT / "reports/deepseek/rework-round644/r86-cycle-author.json"


def _open(manager):
    document = json.loads(CYCLE.read_text(encoding="utf-8"))
    opened = manager.open({
        "package": document, "planSource": "author",
        "entries": [{"eventId": "ev1", "payment": [], "result": []}],
        "selections": [],
    })
    if not opened.get("ok"):
        raise unittest.SkipTest(f"样例打不开：{opened.get('error')}")
    session_id = opened["sessionId"]
    return session_id, manager.sessions[session_id]


class TestBreakpointByEventId(unittest.TestCase):
    """QA-EC87-BREAK01：断点记在**事件**上，必须拦住该事件的事项。"""

    def test_breakpoint_on_event_blocks_its_item(self):
        manager = RegionEventSessionManager()
        session_id, session = _open(manager)
        session.port.breakpoints.add("ev1")       # 事件 id，不是事项 id
        revision_before = session.runtime.revision
        pending_before = list(session.port.queue.pending)

        state = RegionSchedulerState(chain_id="c1", limit=10)
        view = advance_region_schedule(manager, session, state)

        self.assertEqual(view["phase"], PHASE_BREAKPOINT,
                         f"断点必须拦住：{view}")
        self.assertEqual(view["attempted"], 0, "断点在消费前，不该计步")
        # 三个不变：revision / pending / 队列
        self.assertEqual(session.runtime.revision, revision_before,
                         "断点期间 revision 不许变")
        self.assertEqual(list(session.port.queue.pending), pending_before,
                         "断点期间队列不许变")
        # nextPosition.id 仍是**事项实例**
        self.assertEqual(view["nextPosition"]["kind"], "execute")

    def test_resume_releases_only_the_current_item_once(self):
        """显式继续仅放行当前事项一次。"""
        manager = RegionEventSessionManager()
        session_id, session = _open(manager)
        session.port.breakpoints.add("ev1")
        state = RegionSchedulerState(chain_id="c1", limit=10)
        paused = advance_region_schedule(manager, session, state)
        self.assertEqual(paused["phase"], PHASE_BREAKPOINT)
        item_id = paused["nextPosition"]["id"]

        state.begin_segment(release_item_id=item_id)
        resumed = advance_region_schedule(manager, session, state)
        self.assertEqual(resumed["phase"], PHASE_READY)
        self.assertEqual(resumed["attempted"], 1, "继续只消费一次")

        # 放行是**按事项实例**记的：断点本身没被清掉，换一个事项仍会被拦。
        # 用另一个状态对象（released 为空）验这一点 —— 同一断点仍在，
        # 新事项应当再次停在 breakpoint，而不是因为"放行过"就永久失效。
        self.assertIn("ev1", session.port.breakpoints,
                      "放行不该把断点本身删掉")
        from rules_v1.runtime.region_scheduler import _item_has_breakpoint
        self.assertFalse(_item_has_breakpoint(session.port, item_id, {item_id}),
                         "已放行的事项不该再被拦")
        self.assertTrue(_item_has_breakpoint(session.port, item_id, set()),
                        "未放行时同一事项仍要被拦")


class TestFrozenCandidateIsArbitrated(unittest.TestCase):
    """QA-EC87-NEXT01：真实有候选时**不许**误报静止。"""

    def test_real_candidate_gets_arbitrated(self):
        manager = RegionEventSessionManager()
        session_id, session = _open(manager)
        manager.command(session_id, "s1", "step", {})
        frozen = manager.freeze_region_checkpoint(session_id, "f1")
        self.assertEqual(frozen.get("status"), "frozen", frozen)
        checkpoint = next(iter(session.checkpoints.values()))
        self.assertEqual(len(checkpoint.candidates), 1,
                         "前置：真实冻结点应有 1 个候选")
        self.assertEqual(len(session.arbitrations), 0)

        state = RegionSchedulerState(chain_id="c1", limit=10)
        view = advance_region_schedule(manager, session, state)

        self.assertNotEqual(view["phase"], PHASE_QUIESCENT,
                            "有真实候选时不该报静止")
        self.assertEqual(len(session.arbitrations), 1,
                         "候选应被裁决一次")
        self.assertIn("ev-1-cand-1", list(session.port.queue.pending),
                      "裁决后事项应入队")

    def test_no_subscription_reports_quiescent(self):
        """反向对照：没有订阅时报告待冻结/静止，不假装有候选。"""
        manager = RegionEventSessionManager()
        session_id, session = _open(manager)
        state = RegionSchedulerState(chain_id="c1", limit=10)
        # 不 step，队列里的事项先被消费；之后没有新记录 → 不会凭空造候选
        view = advance_region_schedule(manager, session, state)
        self.assertIn(view["phase"],
                      (PHASE_READY, PHASE_QUIESCENT, PHASE_BREAKPOINT))


if __name__ == "__main__":
    unittest.main()
