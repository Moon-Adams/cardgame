"""C286 两条回归：派生牌值可读、准备失败要变成 error。

- **QA-EC89-CARDREAD01**：`preview_condition_batch` 与 `prepare_region_checkpoint`
  调 `runtime_condition_values` 时**漏了第二参 `cardIndex`** → 派生字段
  （`left.high`）读不到 → 预览报"字段不可读"、冻结以 `batch_errors` 拒。
- **QA-EC87-NEXT01**：准备阶段的**具名拒绝**被统合成 `None`/`False`，
  于是 `run` 返回 ok + `quiescent`，作者看不到任何错误。

用 C286 的 `condition-results.json` 两份原例（`rank=8` 真 / `rank=5` 假）。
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
    PHASE_ERROR, PHASE_QUIESCENT, RegionSchedulerState, _rejected,
    advance_region_schedule)

ROOT = pathlib.Path(__file__).resolve().parents[3]
CASES = ROOT / ("reports/codex/TASK-00-15/20261201-round286"
                "/condition-results.json")


def _cases() -> list[dict]:
    if not CASES.exists():
        raise unittest.SkipTest("没有 C286 的派生条件原例")
    return json.loads(CASES.read_text(encoding="utf-8"))


def _open(case: dict):
    manager = RegionEventSessionManager()
    opened = manager.open({
        "package": case["source"], "planSource": "author",
        "entries": [{"eventId": "ev1", "payment": [], "result": []}],
        "selections": [],
    })
    if not opened.get("ok"):
        raise unittest.SkipTest(f"原例打不开：{opened.get('error')}")
    session_id = opened["sessionId"]
    return manager, session_id, manager.sessions[session_id]


class TestDerivedCardValueIsReadable(unittest.TestCase):
    """CARDREAD01：`left.high` 必须读得到，不能 `batch_errors`。"""

    def test_rank8_freezes_ev2_as_candidate(self):
        case = next(one for one in _cases() if one["rank"] == 8)
        manager, session_id, session = _open(case)
        manager.command(session_id, "s1", "step", {})
        frozen = manager.freeze_region_checkpoint(session_id, "f1")
        self.assertEqual(frozen.get("status"), "frozen",
                         f"rank=8 应能冻结，实际 {frozen}")
        codes = [one.get("code") for one in (frozen.get("diagnostics") or [])]
        self.assertNotIn("batch_errors", codes,
                         f"派生值读不到才会 batch_errors：{codes}")
        checkpoint = next(iter(session.checkpoints.values()))
        self.assertEqual([one.key[1] for one in checkpoint.candidates], ["ev2"],
                         "rank=8 时 ev2 应是候选")

    def test_rank5_is_legal_mismatch_without_candidate(self):
        case = next(one for one in _cases() if one["rank"] == 5)
        manager, session_id, session = _open(case)
        manager.command(session_id, "s1", "step", {})
        frozen = manager.freeze_region_checkpoint(session_id, "f1")
        self.assertEqual(frozen.get("status"), "frozen", frozen)
        checkpoint = next(iter(session.checkpoints.values()))
        self.assertEqual(checkpoint.candidates, (),
                         "rank=5 不该有候选（条件不成立）")
        statuses = {one.key[1]: one.status for one in checkpoint.entries}
        self.assertEqual(statuses.get("ev2"), "hold",
                         f"rank=5 时 ev2 应是 hold，实际 {statuses}")

    def test_preview_does_not_report_unreadable(self):
        for case in _cases():
            manager, session_id, _ = _open(case)
            manager.command(session_id, "s1", "step", {})
            preview = manager.preview_condition_batch(session_id)
            self.assertTrue(preview.get("ok"), f"rank={case['rank']} 预览失败")
            for item in preview.get("items") or []:
                self.assertNotEqual(
                    item.get("conditionKind"), "not_matched",
                    f"rank={case['rank']} 不该报字段不可读：{item}")


class TestRejectionBecomesError(unittest.TestCase):
    """NEXT01：准备阶段的具名拒绝要变成 `error`，不是 `quiescent`。"""

    def test_rejected_position_sets_error_phase(self):
        state = RegionSchedulerState(chain_id="c1", limit=10)
        state.next_position = {"kind": "rejected", "id": "rejected",
                               "code": "batch_errors",
                               "message": "字段不可读"}
        view = _rejected(state)
        self.assertIsNotNone(view)
        self.assertEqual(view["phase"], PHASE_ERROR)
        self.assertIn("batch_errors", str(view["stopReason"]))
        self.assertIn("字段不可读", str(view["stopReason"]))
        # **C287 / QA-EC87-NEXT01**：拒绝**不是**可执行的下一位置 ——
        # 留着它页面会显示「下一：rejected rejected」。
        self.assertIsNone(view["nextPosition"],
                          "拒绝时不该给出下一位置")

    def test_non_rejected_position_is_untouched(self):
        for kind in ("execute", "freeze", "arbitrate"):
            state = RegionSchedulerState(chain_id="c1", limit=10)
            state.next_position = {"kind": kind, "id": "x"}
            self.assertIsNone(_rejected(state),
                              f"{kind} 不该被当成拒绝")
            self.assertEqual(state.phase, "ready")


class TestViewNeverExposesRejected(unittest.TestCase):
    """**不变量**：公开视图里**永不**出现 {kind:"rejected"}。

    C287 报的现象是页面显示「下一：rejected rejected」。除了在
    _rejected() 里清空，视图出口也必须拦一次 —— 否则任何先返回的分支
    都能把它漏出去。
    """

    def test_rejected_never_reaches_the_view(self):
        from rules_v1.runtime.region_scheduler import view_of
        state = RegionSchedulerState(chain_id="c1", limit=5)
        state.next_position = {"kind": "rejected", "id": "rejected",
                               "code": "batch_errors", "message": "x"}
        self.assertIsNone(view_of(state)["nextPosition"])

    def test_real_positions_still_reach_the_view(self):
        from rules_v1.runtime.region_scheduler import view_of
        for kind in ("execute", "freeze", "arbitrate"):
            state = RegionSchedulerState(chain_id="c2", limit=5)
            state.next_position = {"kind": kind, "id": "a"}
            self.assertEqual(view_of(state)["nextPosition"],
                             {"kind": kind, "id": "a"})


if __name__ == "__main__":
    unittest.main()
