"""87/C286：准备失败时 `advance` 真的返回 error，且**局面保留、不消费**。

上一轮只测了 `_rejected()` 这个助手本身。这里测**端到端**：
把 `prepare_region_checkpoint` 换成返回 `REJECTED`，看调度会怎样 ——
C286 要求「作者看得到错误」且「已提交 A 原样保留」。
"""
from __future__ import annotations

import json
import pathlib
import sys
import unittest
from unittest import mock

sys.path.insert(0, "python")
sys.path.insert(0, "tools")
sys.stdout.reconfigure(encoding="utf-8")

from region_event_session import RegionEventSessionManager  # noqa: E402
from rules_v1.runtime import region_checkpoint  # noqa: E402
from rules_v1.runtime.region_scheduler import (  # noqa: E402
    PHASE_ERROR, PHASE_QUIESCENT, RegionSchedulerState,
    advance_region_schedule)

ROOT = pathlib.Path(__file__).resolve().parents[3]
CYCLE = ROOT / "reports/deepseek/rework-round644/r86-cycle-author.json"


def _open(manager):
    document = json.loads(CYCLE.read_text(encoding="utf-8"))
    document["schemaVersion"] = "0.2.11"
    document["semanticVersion"] = "0.2.11"
    document["autoChainStepLimit"] = 10      # 预算够，别让"到限"干扰判断
    opened = manager.open({
        "package": document, "planSource": "author",
        "entries": [{"eventId": "ev1", "payment": [], "result": []}],
        "selections": [],
    })
    if not opened.get("ok"):
        raise unittest.SkipTest(f"打不开：{opened.get('error')}")
    return opened["sessionId"], manager.sessions[opened["sessionId"]]


def _rejected(**over):
    """造一个 REJECTED 的准备结果。"""
    fields = dict(status=region_checkpoint.REJECTED)
    fields.update(over)
    return region_checkpoint.PreparedRegionCheckpoint(**fields)


def _rejecting(manager, prepared):
    """把**两条路**都换成同一份准备结果。

    为什么要两条：`_settle_registrations` 走**真实**的
    `manager.freeze_region_checkpoint`，而 `_refresh_next` 走**只读**的
    `prepare_region_checkpoint`。生产里它们**同源**（真实冻结内部也调 prepare），
    所以只桩一条会造成"只读说拒绝、真实却登记成功"的假场景。
    """
    return _Patched(manager, prepared)


class _Patched:
    def __init__(self, manager, prepared):
        self.manager = manager
        self.prepared = prepared
        self._patches = []

    def __enter__(self):
        rejection = {"ok": False, "stage": "session_region_checkpoint",
                     "status": region_checkpoint.REJECTED,
                     "error": {"stage": "batch_errors",
                               "message": "字段不可读"}}
        self._patches = [
            mock.patch.object(region_checkpoint, "prepare_region_checkpoint",
                              return_value=self.prepared),
            mock.patch.object(type(self.manager), "freeze_region_checkpoint",
                              return_value=rejection),
        ]
        for one in self._patches:
            one.start()
        return self

    def __exit__(self, *exc):
        for one in reversed(self._patches):
            one.stop()
        return False


class TestPreparationRejectionEndToEnd(unittest.TestCase):

    def test_rejection_becomes_error_not_quiescent(self):
        manager = RegionEventSessionManager()
        session_id, session = _open(manager)
        # 先把 A 消费掉，让队列空、走到"准备新冻结"这条路
        manager.command(session_id, "s1", "step", {})

        state = RegionSchedulerState(chain_id="c1", limit=10)
        with _rejecting(manager, _rejected(diagnostics=(
                {"code": "batch_errors", "message": "字段不可读"},))):
            view = advance_region_schedule(manager, session, state)

        self.assertEqual(view["phase"], PHASE_ERROR,
                         f"准备被拒必须是 error，不是静止：{view}")
        self.assertNotEqual(view["phase"], PHASE_QUIESCENT)
        self.assertIn("batch_errors", str(view["stopReason"]))
        self.assertIn("字段不可读", str(view["stopReason"]))

    def test_rejection_does_not_consume_or_change_the_match(self):
        """**局面保留**：不消费事项、不改 revision、不登记、不扣额。"""
        manager = RegionEventSessionManager()
        session_id, session = _open(manager)
        manager.command(session_id, "s1", "step", {})

        revision_before = session.runtime.revision
        pending_before = list(session.port.queue.pending)
        registered_before = set(session.registered_keys)
        used_before = dict(session.quota_used)

        state = RegionSchedulerState(chain_id="c1", limit=10)
        with _rejecting(manager, _rejected(diagnostics=(
                {"code": "plan_failed", "message": "计划取不到"},))):
            advance_region_schedule(manager, session, state)

        self.assertEqual(session.runtime.revision, revision_before,
                         "被拒时 revision 不许变")
        self.assertEqual(list(session.port.queue.pending), pending_before,
                         "被拒时队列不许变")
        self.assertEqual(session.registered_keys, registered_before,
                         "被拒时不许登记")
        self.assertEqual(dict(session.quota_used), used_before,
                         "被拒时不许扣额")

    def test_no_new_matches_is_still_quiescent(self):
        """反向对照：`NO_NEW_MATCHES` 仍然是**静止**，不是 error。"""
        manager = RegionEventSessionManager()
        session_id, session = _open(manager)
        manager.command(session_id, "s1", "step", {})

        state = RegionSchedulerState(chain_id="c1", limit=10)
        with _rejecting(manager, region_checkpoint.PreparedRegionCheckpoint(
                status=region_checkpoint.NO_NEW_MATCHES)):
            view = advance_region_schedule(manager, session, state)

        self.assertEqual(view["phase"], PHASE_QUIESCENT,
                         f"没有新匹配应静止：{view}")
        self.assertNotEqual(view["phase"], PHASE_ERROR)

    def test_prepared_with_keys_gives_freeze_position(self):
        """正向对照：`PREPARED` 且带新键 → 下一位置是 freeze。"""
        manager = RegionEventSessionManager()
        session_id, session = _open(manager)
        manager.command(session_id, "s1", "step", {})

        state = RegionSchedulerState(chain_id="c1", limit=10)
        prepared = region_checkpoint.PreparedRegionCheckpoint(
            status=region_checkpoint.PREPARED,
            keys=(("rec-9", "ev2", "main#1"),))
        with _rejecting(manager, prepared), mock.patch.object(
                type(manager), "freeze_region_checkpoint",
                return_value={"ok": True, "status": "frozen"}):
            advance_region_schedule(manager, session, state)

        self.assertEqual(state.next_position,
                         {"kind": "freeze", "id": "rec-9"})


if __name__ == "__main__":
    unittest.main()
