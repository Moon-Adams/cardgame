"""TASK-10/11 后续验收：对局结束与封存序列（end 固定 / 最终封存的可运行形态）。

覆盖：固定顺序（释放寄存 → 结清工作单 → 宿主结束 → 封存标记）；寄存按类型全部释放且可核对；
终结工作单逐项完成、`end` 恰一次；二次结束拒绝；缺工作单拒绝；失败不返回部分状态。
未覆盖：具体终结动作的业务含义、接事件队列/服务端。
"""
from __future__ import annotations

import unittest

from rules_v1.domain.errors import BusinessFailure
from rules_v1.runtime.host_end import SEAL_MARK, finish_match
from rules_v1.runtime.host_runtime import (
    EscrowEntry, EscrowLedger, HostLifecycle, HostState, Termination,
)


def _host() -> HostState:
    return HostState(
        lifecycle=HostLifecycle(match_id="m1"),
        escrow=EscrowLedger()
        .hold(EscrowEntry("e2", "bet", "p1", 3))
        .hold(EscrowEntry("e1", "deposit", "p2", 5))
        .hold(EscrowEntry("e3", "bet", "p2", 1)),
    )


class TestFinishMatch(unittest.TestCase):
    def test_sequence_ends_host_seals_and_releases_escrow(self):
        outcome = finish_match(_host(), ("flush", "seal"))
        host = outcome.host
        self.assertEqual(host.lifecycle.lifecycle, "ended")
        self.assertTrue(host.termination.ended)
        self.assertEqual(host.termination.completed, ("flush", "seal"))
        self.assertEqual(dict(host.escrow.entries), {})          # 全部释放
        self.assertTrue(host.marks.has("m1", SEAL_MARK))          # 封存标记
        self.assertEqual(outcome.released, (("bet", ("e2", "e3")), ("deposit", ("e1",))))

    def test_original_host_is_not_mutated(self):
        host = _host()
        finish_match(host, ("flush",))
        self.assertEqual(host.lifecycle.lifecycle, "active")
        self.assertEqual(len(host.escrow.entries), 3)

    def test_second_finish_rejected(self):
        first = finish_match(_host(), ("flush",))
        with self.assertRaises(BusinessFailure):
            finish_match(first.host, ("again",))

    def test_empty_worklist_rejected(self):
        with self.assertRaises(BusinessFailure):
            finish_match(_host(), ())

    def test_no_escrow_is_fine(self):
        host = HostState(lifecycle=HostLifecycle(match_id="m1"))
        outcome = finish_match(host, ("flush",))
        self.assertEqual(outcome.released, ())
        self.assertTrue(outcome.host.termination.ended)

    def test_custom_seal_target(self):
        outcome = finish_match(_host(), ("flush",), seal_target="match:m1")
        self.assertTrue(outcome.host.marks.has("match:m1", SEAL_MARK))

    def test_failure_does_not_return_partial_state(self):
        # 已结束的宿主再走一次：结束时抛错，调用方拿不到“释放了寄存但没结束”的半成品
        host = HostState(lifecycle=HostLifecycle(match_id="m1"),
                         escrow=EscrowLedger().hold(EscrowEntry("e1", "bet", "p1", 1)))
        finished = finish_match(host, ("flush",)).host
        snapshot = (
            dict(finished.escrow.entries),
            finished.termination.completed,
            finished.lifecycle.lifecycle,
        )
        with self.assertRaises(BusinessFailure):
            finish_match(finished, ("again",))
        self.assertEqual((dict(finished.escrow.entries),
                          finished.termination.completed,
                          finished.lifecycle.lifecycle), snapshot)


if __name__ == "__main__":
    unittest.main()
