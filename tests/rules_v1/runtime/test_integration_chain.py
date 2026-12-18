"""跨任务端到端集成验收：可见性 + 输入轮 + 多阶段编排 + 提交游标 + 重启恢复。

目的：证明各切片**组合后**仍成立，而不是只在各自单测里通过。本文件不修改产品代码。

组合链路（L0 之外的最小业务形状，不含任何六包数值）：
1. 建对局并隐藏 p1 的手牌 C9（TASK-14 可见性）；
2. 输入轮收齐两名玩家的回应（TASK-14 收集 + 计票）；
3. 多阶段编排按序推进两组收集（TASK-15 编排）；
4. 一次请求走 输入→裁决→支付→结果控制→封存 的提交游标（TASK-10/11 恢复链）；
5. 全部状态与快照同事务提交；关库重开后恢复并继续：**已付不重付**、隐藏仍隐藏、
   阶段结果与并列顺序不变、通知邮箱待投递状态保持、完整性核对无问题。
"""
from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path

from rules_v1.domain import match as match_domain
from rules_v1.model.identity import ObjectRef
from rules_v1.model.instance import MatchState
from rules_v1.model.representations import CompiledPackage
from rules_v1.runtime.host_runtime import HostLifecycle, HostState, InstanceNotice
from rules_v1.runtime.input_round import InputRound, Participant
from rules_v1.runtime.match_runtime import MatchRuntime
from rules_v1.runtime.phase_runner import Phase, PhaseRunner
from rules_v1.runtime.recovery import commit_host, recover, recover_host, verify_integrity
from rules_v1.runtime.recovery_cursor import (
    RecoveryCursor, commit_cursor, recover_cursor, run_cursor,
)
from rules_v1.runtime.store import SQLiteStore
from rules_v1.runtime.visibility import owner_visibility

HANDLES = {"p1": "seat-1", "p2": "seat-2"}
OWNERS = {"C9": "p1"}


def _compiled() -> CompiledPackage:
    return CompiledPackage(
        schemaVersion="0.1.9", semanticVersion="1.0.0", packageId="pkg",
        authorDigest="d", compilerVersion="t",
        methodBindings=({"id": "Q", "flowId": "F", "eventId": "E",
                         "actorSelector": {"player": "p1"},
                         "receiverBinding": {"kind": "region", "instanceId": "H"},
                         "methodBinding": {"methodId": "Z.TRANSFER"},
                         "parameters": [{"members": ["C9"], "target": {"region": "D"}}]},),
        flowIndex={"F": {"id": "F", "states": ["S_wait", "S_done"]}},
        eventIndex={"E": {"id": "E", "binding": {"state": "S_wait"},
                          "control": {"transition": "S_done"}}})


def _state(match_id: str = "m1") -> MatchState:
    state = MatchState(match_id=match_id, package_ref="pkg", semantic_version="1.0.0",
                       lifecycle="active", players=("p1", "p2"))
    state = match_domain.create_region(state, "H", "hand")
    state = match_domain.create_region(state, "D", "discard")
    return match_domain.insert_unplaced(state, "C9", "H")


def _runtime(state: MatchState, rnd: InputRound | None = None) -> MatchRuntime:
    return MatchRuntime(state=state, compiled=_compiled(), input_round=rnd,
                        visibility=owner_visibility({"C9"}, OWNERS))


def _phases() -> tuple[Phase, ...]:
    return (Phase("night", ("p1",), tally=True),
            Phase("vote", ("p1", "p2"), priority={"exile-wolf": 1, "exile-seer": 1}))


def _observer(player: str) -> ObjectRef:
    return ObjectRef("m1", "player", player)


class TestIntegrationChain(unittest.TestCase):
    def _seed_runner(self) -> PhaseRunner:
        runner = PhaseRunner(_phases(), HANDLES)
        runner.submit("p1", {"response": "hide"})
        runner.advance()                     # night 完成
        runner.submit("p2", {"response": "exile-seer"})
        runner.submit("p1", {"response": "exile-wolf"})
        return runner                    # vote 收齐但未推进（并列待裁决）

    def test_full_chain_survives_restart(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        path = str(Path(tmp) / "m.db")

        rnd = InputRound("round-1", (Participant("p1", "seat-1"), Participant("p2", "seat-2")))
        rt = _runtime(_state(), rnd)
        runner = self._seed_runner()

        cursor = RecoveryCursor("R1")
        actions = {stage: (lambda state, c: state)
                   for stage in ("input", "adjudication", "payment", "result_control")}
        outcome = run_cursor(rt.state, cursor, actions)
        self.assertEqual(outcome.cursor.stage, "sealed")
        self.assertTrue(outcome.cursor.paid)

        host = (HostState(lifecycle=HostLifecycle("m1"))
                .notify(InstanceNotice("inst-1", "suspended", "pause")))
        store = SQLiteStore(path)
        try:
            commit_host(store, "m1", 1, rt.state, host,
                        receipts=(("R1", "accepted"),))
            commit_host(store, "m1", 2, rt.state,
                        HostState(lifecycle=HostLifecycle("m1"),
                                  phases=runner.to_payload(),
                                  mailbox=host.mailbox),
                        receipts=(("R1", "sealed"),))
        finally:
            store.close()

        reopened = SQLiteStore(path)
        try:
            integrity = verify_integrity(reopened, "m1")
            recovered_host = recover_host(reopened, "m1")
            snapshot = recover(reopened, "m1")
        finally:
            reopened.close()

        self.assertEqual(integrity, ())
        self.assertEqual(snapshot.revision, 2)
        self.assertEqual(snapshot.receipts.get("R1"), "sealed")

        # 可见性：p1 看得到自己的 C9，p2 看不到
        restored_rt = _runtime(_state("m1"))
        self.assertIn("C9", {m for m, _ in restored_rt.project(_observer("p1")).visibleRegions})
        self.assertNotIn("C9", {m for m, _ in restored_rt.project(_observer("p2")).visibleRegions})

        # 阶段：恢复后推进 vote，并列按提交顺序（p2 先提交 → exile-seer 胜）
        restored_runner = PhaseRunner.from_payload(recovered_host.phases, _phases(), HANDLES)
        result = restored_runner.advance()
        self.assertEqual(result.winner, "exile-seer")
        self.assertEqual(result.tied, ("exile-seer", "exile-wolf"))
        self.assertTrue(restored_runner.done)

        # 通知：重开后仍未投递，确认后清空
        self.assertEqual(recovered_host.mailbox.pending_count, 1)
        self.assertEqual(recovered_host.deliver_notice(0).mailbox.pending_count, 0)

    def test_paid_request_is_not_repaid_after_restart(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        path = str(Path(tmp) / "m.db")

        def action(stage: str):
            def run(state: MatchState, cursor: RecoveryCursor) -> MatchState:
                if stage == "result_control":
                    from rules_v1.domain.errors import BusinessFailure
                    raise BusinessFailure("BUSINESS-001", "result rejected")
                return state
            return run

        actions = {stage: action(stage) for stage in
                   ("input", "adjudication", "payment", "result_control")}
        outcome = run_cursor(_state(), RecoveryCursor("R1"), actions)
        self.assertTrue(outcome.cursor.paid)     # 支付已提交
        self.assertTrue(outcome.cursor.failed)   # 结果失败停在结果段

        store = SQLiteStore(path)
        try:
            commit_host(store, "m1", 1, outcome.state,
                        HostState(lifecycle=HostLifecycle("m1")),
                        receipts=(("R1", "accepted"),))
            # 同一 revision 只能提交一次（R10-01）；游标作为下一段提交
            commit_cursor(store, "m1", 2, outcome.state, outcome.cursor,
                          receipts=(("R1", "paid"),))
        finally:
            store.close()

        reopened = SQLiteStore(path)
        try:
            recovered_cursor = recover_cursor(reopened, "m1")
        finally:
            reopened.close()
        self.assertEqual(recovered_cursor.paid, True)      # 重启后仍记得已付
        self.assertEqual(recovered_cursor.stage, "payment")

        retried: list[str] = []
        retry_actions = {
            "payment": lambda state, cursor: (retried.append("payment"), state)[1],
            "result_control": lambda state, cursor: (retried.append("result_control"), state)[1],
        }
        follow_up = run_cursor(outcome.state, recovered_cursor, retry_actions)
        self.assertNotIn("payment", retried)               # 已付不重付
        self.assertEqual(retried, ["result_control"])
        self.assertEqual(follow_up.cursor.stage, "sealed")

    def test_same_inputs_choose_same_winner_twice(self):
        def run_once() -> tuple[str | None, tuple[str, ...]]:
            runner = PhaseRunner(_phases(), HANDLES)
            runner.submit("p1", {"response": "hide"})
            runner.advance()
            runner.submit("p2", {"response": "exile-seer"})
            runner.submit("p1", {"response": "exile-wolf"})
            result = runner.advance()
            return result.winner, result.tied

        self.assertEqual(run_once(), run_once())


if __name__ == "__main__":
    unittest.main()
