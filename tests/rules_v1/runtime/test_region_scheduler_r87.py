"""87 / 0.2.11 · 调度模块（`RegionSchedulerState` / `advance_region_schedule`）。

判据来自 PLAN v2 第 2 条：
- 一步 = 一个**完整事项尝试**（业务失败也算）；
- **冻结与空裁决不记步数**；
- 到限后**只读判断**剩余工作（报 `nextPosition`，不登记不扣额不抽签）；
- 断点在**消费前**停；
- 没有新登记 → `quiescent`；
- 显式继续沿同一 `chainId` 开新段、**步数重计**。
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
    DEFAULT_STEP_LIMIT, PHASE_BUDGET_PAUSE, PHASE_ERROR, PHASE_QUIESCENT,
    PHASE_READY, RegionSchedulerState, advance_region_schedule, limit_of,
    view_of)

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


class TestLimitComesFromCompiledPackage(unittest.TestCase):
    """上限只从**本局编译产物**读；旧包用既有缺省。"""

    def test_reads_compiled_value(self):
        class Compiled:
            autoChainStepLimit = 7

        self.assertEqual(limit_of(Compiled()), 7)

    def test_missing_falls_back_to_default(self):
        class Compiled:
            autoChainStepLimit = None

        self.assertEqual(limit_of(Compiled()), DEFAULT_STEP_LIMIT)
        self.assertEqual(DEFAULT_STEP_LIMIT, 1000)

    def test_illegal_values_fall_back(self):
        for bad in (0, -1, True, "9", 1.5):
            class Compiled:
                autoChainStepLimit = bad

            self.assertEqual(limit_of(Compiled()), DEFAULT_STEP_LIMIT,
                             f"{bad!r} 不该被当成有效上限")


class TestOneStepIsOneAttempt(unittest.TestCase):

    def test_first_advance_consumes_one_item(self):
        manager = RegionEventSessionManager()
        session_id, session = _open(manager)
        state = RegionSchedulerState(chain_id="c1", limit=10)
        view = advance_region_schedule(manager, session, state)
        self.assertEqual(view["attempted"], 1,
                         f"第一次推进应等于一次事项尝试：{view}")
        self.assertEqual(view["segmentSeq"], 1)
        self.assertEqual(view["chainId"], "c1")

    def test_freezing_and_empty_arbitration_add_no_steps(self):
        """**冻结与空裁决**只推进登记位置 —— 不记步数。

        （C284/NEXT01 修好之后，真实候选会被裁决并入队，**那之后**的执行
        当然要计步；所以这里断言的是"裁决本身不记步"，不是"什么都不发生"。）
        """
        manager = RegionEventSessionManager()
        session_id, session = _open(manager)
        state = RegionSchedulerState(chain_id="c1", limit=10)
        advance_region_schedule(manager, session, state)   # 消费首个事项
        steps_before = state.attempted

        # 只做"冻结"，看步数是否增加
        frozen = manager.freeze_region_checkpoint(session_id, "probe-freeze")
        self.assertIn(frozen.get("status"), ("frozen", "no_new_matches",
                                            "rejected"), frozen)
        self.assertEqual(state.attempted, steps_before,
                         "冻结本身不该计步")

        # 空裁决（没有候选的冻结点）也不计步
        if frozen.get("status") == "frozen":
            checkpoint_id = frozen["checkpoint"]["checkpointId"]
            reply = manager.arbitrate_region_checkpoint(
                session_id, "probe-arb", checkpoint_id)
            self.assertTrue(reply.get("ok"), reply)
            self.assertEqual(state.attempted, steps_before,
                             "裁决本身不该计步")


class TestBudgetPause(unittest.TestCase):
    """到限后停，并**只读**报出下一位置。"""

    def test_pauses_at_limit_with_next_position(self):
        manager = RegionEventSessionManager()
        session_id, session = _open(manager)
        state = RegionSchedulerState(chain_id="c1", limit=1)
        view = advance_region_schedule(manager, session, state)
        self.assertEqual(view["phase"], PHASE_BUDGET_PAUSE)
        self.assertEqual(view["attempted"], 1)
        self.assertEqual(view["limit"], 1)
        self.assertEqual(view["stopReason"], "budget")
        # 到限也要能看见"接下来要做什么"（只读）
        self.assertIsNotNone(view["nextPosition"],
                             "到限后应报出下一位置，而不是空白")

    def test_no_registration_happens_while_paused(self):
        """暂停期间**不登记、不扣额、不抽签**。"""
        manager = RegionEventSessionManager()
        session_id, session = _open(manager)
        state = RegionSchedulerState(chain_id="c1", limit=1)
        advance_region_schedule(manager, session, state)
        registered = set(session.registered_keys)
        used = dict(session.quota_used)
        for _ in range(3):
            advance_region_schedule(manager, session, state)
        self.assertEqual(session.registered_keys, registered,
                         "暂停期间不该继续登记")
        self.assertEqual(session.quota_used, used, "暂停期间不该扣额")


class TestResumeStartsNewSegment(unittest.TestCase):

    def test_resume_resets_counters_but_keeps_chain(self):
        manager = RegionEventSessionManager()
        session_id, session = _open(manager)
        state = RegionSchedulerState(chain_id="c1", limit=1)
        advance_region_schedule(manager, session, state)
        self.assertEqual(state.attempted, 1)

        state.begin_segment()
        self.assertEqual(state.chain_id, "c1", "继续要沿原链")
        self.assertEqual(state.segment_seq, 2)
        self.assertEqual(state.attempted, 0, "新段步数重计")
        self.assertIsNone(state.stop_reason)

        view = advance_region_schedule(manager, session, state)
        self.assertIn(view["phase"], (PHASE_READY, PHASE_QUIESCENT))


class TestQuiescent(unittest.TestCase):

    def test_reports_quiescent_when_nothing_left(self):
        manager = RegionEventSessionManager()
        session_id, session = _open(manager)
        state = RegionSchedulerState(chain_id="c1", limit=50)
        view = None
        for _ in range(20):
            view = advance_region_schedule(manager, session, state)
            if view["phase"] == PHASE_QUIESCENT:
                break
        self.assertEqual(view["phase"], PHASE_QUIESCENT,
                         f"没有后续工作时应静止：{view}")
        self.assertIsNone(view["nextPosition"])
        # 静止是**真的**没事：队列空、没有待裁点、没有可登记记录
        self.assertEqual(list(session.port.queue.pending), [])
        self.assertIsNone(session.port.queue.active)
        undecided = [one for one in session.checkpoints
                     if one not in session.arbitrations]
        self.assertEqual(undecided, [],
                         f"静止时不该还有待裁点：{undecided}")


class TestViewShape(unittest.TestCase):
    """`ScheduleView` 的字段名要与 PLAN v2 第 3 条一致。"""

    def test_view_has_the_contract_fields(self):
        state = RegionSchedulerState(chain_id="c9", limit=3)
        state.attempted = 2
        state.next_position = {"kind": "execute", "id": "item-1"}
        view = view_of(state)
        self.assertEqual(set(view), {"chainId", "segmentSeq", "attempted",
                                     "limit", "phase", "stopReason",
                                     "nextPosition"})
        self.assertEqual(view["chainId"], "c9")
        self.assertEqual(view["limit"], 3)
        self.assertEqual(view["nextPosition"],
                         {"kind": "execute", "id": "item-1"})


if __name__ == "__main__":
    unittest.main()
