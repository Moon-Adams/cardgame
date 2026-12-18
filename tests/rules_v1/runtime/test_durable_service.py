"""TASK-10/11 后续第四片验收：服务层的可恢复提交入口。

覆盖：未知对局与 I2 拒绝（不执行、不落盘）；成功提交落盘并更新内存 revision；
结果失败仍落盘（paid 保留）并把回执标为 rejected；支付失败不落盘、内存状态不变；
落盘后可从库中读回游标与快照；L0 的 `submit_invocation` 行为未被替换。
未覆盖：跨进程传输与其余业务断点。
"""
from __future__ import annotations

import shutil
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from rules_v1.application.durable_service import finish_durable, submit_durable
from rules_v1.application.service import MatchService
from rules_v1.domain import match as match_domain
from rules_v1.domain.errors import BusinessFailure
from rules_v1.model.identity import ObjectRef
from rules_v1.model.instance import MatchState
from rules_v1.model.representations import CompiledPackage
from rules_v1.runtime.match_runtime import InvocationRequest
from rules_v1.runtime.host_end import SEAL_MARK
from rules_v1.runtime.host_runtime import (
    EscrowEntry, EscrowLedger, HostLifecycle, HostState,
)
from rules_v1.runtime.commit_parts import commit_state
from rules_v1.runtime.recovery import commit_host, recover, recover_host
from rules_v1.runtime.recovery_cursor import RecoveryCursor, recover_cursor
from rules_v1.runtime.store import SQLiteStore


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


def _state() -> MatchState:
    state = MatchState(match_id="seed", package_ref="pkg", semantic_version="1.0.0",
                       lifecycle="active", players=("p1", "p2"))
    state = match_domain.create_region(state, "H", "hand")
    state = match_domain.create_region(state, "D", "discard")
    return match_domain.insert_unplaced(state, "C9", "H")


def _request(match_id: str, request_id: str = "R1") -> InvocationRequest:
    return InvocationRequest(requestId=request_id, matchId=match_id,
                             stateInstance="S_wait", invocationSpecId="Q",
                             inputVersion=0, viewGeneration=0)


def _pay(state: MatchState) -> MatchState:
    return state


def _result(state: MatchState) -> MatchState:
    return state


class TestDurableService(unittest.TestCase):
    def _setup(self) -> tuple[MatchService, SQLiteStore, str]:
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        service = MatchService()
        match_id = service.create_match(_compiled(), _state())
        store = SQLiteStore(str(Path(tmp) / "m.db"))
        self.addCleanup(store.close)
        return service, store, match_id

    def test_unknown_match_rejected_without_persist(self):
        service, store, _ = self._setup()
        outcome = submit_durable(service, store, _request("no-such"), _pay, _result)
        self.assertEqual(outcome.receipt.status, "rejected")
        self.assertIsNone(outcome.durable)
        self.assertIsNone(recover(store, "no-such").revision)

    def test_stale_request_rejected_without_execution(self):
        service, store, match_id = self._setup()
        stale = InvocationRequest(requestId="R9", matchId=match_id, stateInstance="S_done",
                                  invocationSpecId="Q", inputVersion=0, viewGeneration=0)
        outcome = submit_durable(service, store, stale, _pay, _result)
        self.assertEqual(outcome.receipt.status, "rejected")
        self.assertIsNone(outcome.durable)
        self.assertIsNone(recover(store, match_id).revision)

    def test_success_persists_and_updates_runtime(self):
        service, store, match_id = self._setup()
        runtime = service.matches[match_id]
        outcome = submit_durable(service, store, _request(match_id), _pay, _result,
                                 receipts=(("R1", "accepted"),))
        self.assertEqual(outcome.receipt.status, "accepted")
        self.assertTrue(outcome.durable.persisted)
        self.assertTrue(outcome.state_changed)
        self.assertEqual(runtime.revision, 1)
        self.assertEqual(recover(store, match_id).revision, 1)
        self.assertEqual(recover_cursor(store, match_id).stage, "sealed")
        self.assertEqual(recover(store, match_id).receipts.get("R1"), "accepted")

    def test_result_failure_persists_paid_cursor(self):
        service, store, match_id = self._setup()

        def failing_result(state: MatchState) -> MatchState:
            raise BusinessFailure("BUSINESS-001", "result rejected")

        outcome = submit_durable(service, store, _request(match_id), _pay, failing_result)
        self.assertEqual(outcome.receipt.status, "rejected")
        self.assertTrue(outcome.durable.persisted)
        cursor = recover_cursor(store, match_id)
        self.assertTrue(cursor.paid)
        self.assertEqual(cursor.stage, "payment")

    def test_payment_failure_writes_nothing_and_keeps_runtime(self):
        service, store, match_id = self._setup()
        runtime = service.matches[match_id]

        def failing_payment(state: MatchState) -> MatchState:
            raise BusinessFailure("BUSINESS-001", "payment rejected")

        outcome = submit_durable(service, store, _request(match_id), failing_payment, _result)
        self.assertEqual(outcome.receipt.status, "rejected")
        self.assertIsNone(outcome.durable)
        self.assertEqual(runtime.revision, 0)
        self.assertIsNone(recover(store, match_id).revision)

    def test_host_state_persists_together_with_cursor(self):
        service, store, match_id = self._setup()
        host = HostState(lifecycle=HostLifecycle(match_id=match_id))
        outcome = submit_durable(service, store, _request(match_id), _pay, _result,
                                 host=host)
        self.assertTrue(outcome.durable.persisted)
        reopened_host = recover_host(store, match_id)
        self.assertIsNotNone(reopened_host)                      # 宿主体同段落盘
        self.assertEqual(reopened_host.lifecycle.lifecycle, "active")
        self.assertEqual(recover_cursor(store, match_id).stage, "sealed")

    def test_payment_failure_with_host_writes_nothing(self):
        service, store, match_id = self._setup()

        def failing_payment(state: MatchState) -> MatchState:
            raise BusinessFailure("BUSINESS-001", "payment rejected")

        host = HostState(lifecycle=HostLifecycle(match_id=match_id))
        outcome = submit_durable(service, store, _request(match_id), failing_payment,
                                 _result, host=host)
        self.assertEqual(outcome.receipt.status, "rejected")
        self.assertIsNone(recover_host(store, match_id))
        self.assertIsNone(recover_cursor(store, match_id))

    def test_l0_submit_path_is_unchanged(self):
        service, _, match_id = self._setup()
        # L0 入口仍按原语义执行（未绑定输入轮/游标时不做持久化）
        receipt = service.submit_invocation(match_id, _request(match_id, "R2"))
        self.assertEqual(receipt.status, "accepted")
        self.assertEqual(service.matches[match_id].state.member_index().get("C9"), "D")


class TestFinishDurable(unittest.TestCase):
    def _setup(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        service = MatchService()
        match_id = service.create_match(_compiled(), _state())
        store = SQLiteStore(str(Path(tmp) / "m.db"))
        self.addCleanup(store.close)
        return service, store, match_id

    def _host(self, match_id):
        return HostState(lifecycle=HostLifecycle(match_id=match_id),
                         escrow=EscrowLedger().hold(EscrowEntry("e1", "bet", "p1", 2)))

    def test_finish_persists_ended_host_and_revision(self):
        service, store, match_id = self._setup()
        finished = finish_durable(service, store, match_id, self._host(match_id),
                                  ("flush", "seal"))
        self.assertIsNotNone(finished)
        self.assertEqual(finished.revision, service.matches[match_id].revision)
        reopened = recover_host(store, match_id)
        self.assertEqual(reopened.lifecycle.lifecycle, "ended")
        self.assertTrue(reopened.marks.has(match_id, SEAL_MARK))
        self.assertEqual(dict(reopened.escrow.entries), {})
        self.assertEqual(recover(store, match_id).revision, finished.revision)

    def test_cursor_can_be_carried_forward(self):
        service, store, match_id = self._setup()
        cursor = RecoveryCursor("R1", stage="payment", paid=True)
        finish_durable(service, store, match_id, self._host(match_id), ("flush",),
                       cursor=cursor)
        recovered = recover_cursor(store, match_id)
        self.assertIsNotNone(recovered)
        self.assertTrue(recovered.paid)

    def test_without_cursor_latest_segment_has_host_only(self):
        service, store, match_id = self._setup()
        finish_durable(service, store, match_id, self._host(match_id), ("flush",))
        self.assertIsNotNone(recover_host(store, match_id))
        self.assertIsNone(recover_cursor(store, match_id))

    def test_unknown_match_returns_none(self):
        service, store, _ = self._setup()
        self.assertIsNone(finish_durable(service, store, "no-such",
                                         self._host("no-such"), ("flush",)))

    def test_failure_writes_nothing(self):
        service, store, match_id = self._setup()
        runtime = service.matches[match_id]
        with self.assertRaises(BusinessFailure):
            finish_durable(service, store, match_id, self._host(match_id), ())
        self.assertEqual(runtime.revision, 0)
        self.assertIsNone(recover(store, match_id).revision)


class TestIdempotentReplay(unittest.TestCase):
    """R12-02：重发与已付重试不得再次扣费，回执查询返回协调结果。"""

    def _setup(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        service = MatchService()
        match_id = service.create_match(_compiled(), _state())
        store = SQLiteStore(str(Path(tmp) / "m.db"))
        self.addCleanup(store.close)
        return service, store, match_id

    def _charged(self, amount: int = 2):
        calls: list[int] = []

        def pay(state):
            calls.append(amount)
            region = state.regions["H"]
            gold = region.balances.get("gold", 0) - amount
            regions = dict(state.regions)
            regions["H"] = replace(region, balances={**region.balances, "gold": gold})
            return replace(state, regions=regions)

        return pay, calls

    def _gold(self, service, match_id):
        return service.matches[match_id].state.regions["H"].balances.get("gold", 0)

    def test_replay_returns_original_result_without_recharging(self):
        service, store, match_id = self._setup()
        pay, calls = self._charged()
        first = submit_durable(service, store, _request(match_id, "R1"), pay, _result)
        second = submit_durable(service, store, _request(match_id, "R1"), pay, _result)
        self.assertEqual(len(calls), 1)                       # 只扣一次
        self.assertEqual(second.receipt, first.receipt)       # 原结果
        self.assertEqual(second.receipt.acceptedVersion,
                         first.receipt.acceptedVersion)
        self.assertFalse(second.state_changed)

    def test_paid_result_failure_retry_only_runs_result(self):
        service, store, match_id = self._setup()
        pay, calls = self._charged()

        def bad_result(state):
            raise BusinessFailure("BUSINESS-001", "result rejected")

        first = submit_durable(service, store, _request(match_id, "R1"), pay, bad_result)
        self.assertEqual(first.receipt.status, "rejected")
        gold_after_failure = self._gold(service, match_id)
        retry = submit_durable(service, store, _request(match_id), pay, _result)
        self.assertEqual(len(calls), 1)                       # 重试未再扣费
        self.assertEqual(self._gold(service, match_id), gold_after_failure)
        self.assertEqual(retry.receipt.status, "accepted")

    def test_service_receipt_reports_coordinated_result(self):
        service, store, match_id = self._setup()
        pay, _ = self._charged()

        def bad_result(state):
            raise BusinessFailure("BUSINESS-001", "result rejected")

        submitted = submit_durable(service, store, _request(match_id, "R1"), pay, bad_result)
        queried = service.receipt(match_id, "R1")
        self.assertEqual(queried, submitted.receipt)          # 协调结果优先
        self.assertEqual(queried.status, "rejected")

    def test_duplicate_revision_is_refused_and_not_published(self):
        service, store, match_id = self._setup()
        pay, _ = self._charged()
        submit_durable(service, store, _request(match_id, "R1"), pay, _result)
        before = service.matches[match_id].state
        # R14-01：同版本/旧版本都是 conflict（拒绝且不发布候选）
        outcome = submit_durable(service, store, _request(match_id, "R2"), pay, _result,
                                 revision=1)
        self.assertEqual(outcome.receipt.status, "conflict")
        self.assertFalse(outcome.state_changed)
        self.assertIsNone(outcome.durable)
        self.assertEqual(service.matches[match_id].state, before)   # 内存未被发布
        self.assertEqual(service.matches[match_id].revision, 1)




class TestDurableRequestRecords(unittest.TestCase):
    """R12-02e 补充：重开接续、后续请求不影响旧记录、改内容冲突、SQL 回滚无部分提交。"""

    def _setup(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        service = MatchService()
        match_id = service.create_match(_compiled(), _state())
        path = str(Path(tmp) / "m.db")
        store = SQLiteStore(path)
        self.addCleanup(store.close)
        return service, store, match_id, path

    def _charging(self, amount: int = 2):
        def pay(state):
            region = state.regions["H"]
            regions = dict(state.regions)
            regions["H"] = replace(region, balances={
                **region.balances, "gold": region.balances.get("gold", 0) - amount})
            return replace(state, regions=regions)
        return pay

    def test_resume_after_reopen_uses_stored_progress(self):
        service, store, match_id, path = self._setup()

        def bad_result(state):
            raise BusinessFailure("BUSINESS-001", "result rejected")

        submit_durable(service, store, _request(match_id, "R1"), self._charging(),
                       bad_result)
        store.close()

        reopened = SQLiteStore(path)
        self.addCleanup(reopened.close)
        record = reopened.get_durable_request(match_id, "R1")
        self.assertIsNotNone(record)                      # 进度随业务同事务保存
        self.assertTrue(record["cursor"]["paid"])
        # 同一个库、同一服务对象重试：只跑结果段，不再扣费
        before = service.matches[match_id].state.regions["H"].balances.get("gold", 0)
        retry = submit_durable(service, reopened, _request(match_id, "R1"),
                               self._charging(), _result)
        self.assertEqual(retry.receipt.status, "accepted")
        self.assertEqual(service.matches[match_id].state.regions["H"]
                         .balances.get("gold", 0), before)

    def test_later_request_keeps_earlier_record(self):
        service, store, match_id, _ = self._setup()
        pay = self._charging()
        submit_durable(service, store, _request(match_id, "R1"), pay, _result)
        submit_durable(service, store, _request(match_id, "R2"), pay, _result)
        # R2 提交后 R1 的记录仍在（表按 requestId 保存，不依赖最新 extras）
        self.assertIsNotNone(store.get_durable_request(match_id, "R1"))
        replay = submit_durable(service, store, _request(match_id, "R1"), pay, _result)
        self.assertEqual(replay.receipt.status, "accepted")
        self.assertFalse(replay.state_changed)            # 未重复执行

    def test_same_request_different_content_conflicts(self):
        service, store, match_id, _ = self._setup()
        pay = self._charging()
        submit_durable(service, store, _request(match_id, "R1"), pay, _result)
        changed = InvocationRequest(requestId="R1", matchId=match_id,
                                    stateInstance="S_wait", invocationSpecId="Q",
                                    inputVersion=0, viewGeneration=0, params={"x": 1})
        outcome = submit_durable(service, store, changed, pay, _result)
        self.assertEqual(outcome.receipt.status, "conflict")

    def test_sql_rollback_leaves_no_request_record(self):
        """R12-02c：同一事务内失败时，快照与请求记录一起回滚。"""
        from rules_v1.runtime.commit_parts import commit_state
        from rules_v1.runtime.recovery import SimulatedCrash

        service, store, match_id, _ = self._setup()
        row = {"request_id": "R1", "request_digest": "d",
               "cursor_json": None, "receipt_json": None}
        with self.assertRaises(SimulatedCrash):
            commit_state(store, match_id, 1, service.matches[match_id].state,
                         durable_request=row, crash_at="final_seal")
        self.assertIsNone(store.get_durable_request(match_id, "R1"))
        self.assertIsNone(recover(store, match_id).revision)

class TestRecordHardening(unittest.TestCase):
    """记录不完整时的兜底：宁可拒绝，也不对可能已付的请求再次扣费。"""

    def _setup(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        service = MatchService()
        match_id = service.create_match(_compiled(), _state())
        store = SQLiteStore(str(Path(tmp) / "m.db"))
        self.addCleanup(store.close)
        return service, store, match_id

    def _charging(self, amount: int = 2):
        def pay(state):
            region = state.regions["H"]
            regions = dict(state.regions)
            regions["H"] = replace(region, balances={
                **region.balances, "gold": region.balances.get("gold", 0) - amount})
            return replace(state, regions=regions)
        return pay

    def _fund(self, service, match_id, amount=10):
        runtime = service.matches[match_id]
        regions = dict(runtime.state.regions)
        regions["H"] = replace(regions["H"], balances={"gold": amount})
        runtime.state = replace(runtime.state, regions=regions)

    def test_record_without_cursor_is_refused(self):
        service, store, match_id = self._setup()
        self._fund(service, match_id)
        from rules_v1.application.durable_service import _request_digest

        from rules_v1.runtime.commit_parts import commit_state

        request = _request(match_id, "R1")
        digest = _request_digest(service.matches[match_id], request)
        # 该记录没有游标：无法判断支付是否已发生，必须拒绝而不是重跑
        commit_state(store, match_id, 1, service.matches[match_id].state,
                     durable_request={"request_id": "R1", "request_digest": digest,
                                      "cursor_json": None, "receipt_json": None})
        outcome = submit_durable(service, store, request, self._charging(), _result)
        self.assertEqual(outcome.receipt.status, "conflict")
        self.assertIn("cursor", outcome.receipt.publicReason)
        self.assertEqual(service.matches[match_id].state.regions["H"]
                         .balances.get("gold", 0), 10)      # 未扣费
        self.assertEqual(service.matches[match_id].revision, 0)

    def test_digest_fallback_separates_different_requests(self):
        from rules_v1.application.durable_service import _request_digest

        base = dict(requestId="R1", matchId="m1", stateInstance="S", invocationSpecId="Q",
                    inputVersion=0, viewGeneration=0)

        class _NoDigest:
            pass

        runtime = _NoDigest()
        first = _request_digest(runtime, InvocationRequest(**base))
        changed = _request_digest(runtime, InvocationRequest(**{**base, "params": {"x": 1}}))
        self.assertTrue(first)
        self.assertNotEqual(first, changed)                   # 内容不同 → 摘要不同
        self.assertEqual(first, _request_digest(runtime, InvocationRequest(**base)))
class TestRound13Fixes(unittest.TestCase):
    """R13-01/02/03：版本新鲜性、完成重放缓存、结束关闭权威对局。"""

    def _setup(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        service = MatchService()
        match_id = service.create_match(_compiled(), _state())
        store = SQLiteStore(str(Path(tmp) / "m.db"))
        self.addCleanup(store.close)
        return service, store, match_id

    def test_old_unused_revision_is_refused_before_executing(self):
        service, store, match_id = self._setup()
        runtime = service.matches[match_id]
        for revision in range(1, 6):                      # 推进到 head=5
            commit_state(store, match_id, revision, runtime.state)
        runtime.revision = 5
        calls: list[int] = []

        def pay(state):
            calls.append(1)
            return state

        stale_request = InvocationRequest(
            requestId="R1", matchId=match_id, stateInstance="S_wait",
            invocationSpecId="Q", inputVersion=5, viewGeneration=5)
        outcome = submit_durable(service, store, stale_request, pay, _result,
                                 revision=2)               # 未占用但过期
        self.assertEqual(outcome.receipt.status, "conflict")
        self.assertEqual(calls, [])                       # 未执行业务动作
        self.assertEqual(runtime.revision, 5)
        self.assertEqual(store.latest_revision(match_id), 5)

    def test_completed_replay_restores_receipt_cache(self):
        service, store, match_id = self._setup()
        first = submit_durable(service, store, _request(match_id, "R1"),
                               lambda s: s, _result)
        service.matches[match_id].submission_results.clear()   # 模拟新进程/缓存丢失
        replay = submit_durable(service, store, _request(match_id, "R1"),
                                lambda s: s, _result)
        self.assertEqual(replay.receipt, first.receipt)
        self.assertEqual(service.receipt(match_id, "R1"), first.receipt)

    def test_finish_closes_gameplay_authority(self):
        service, store, match_id = self._setup()
        runtime = service.matches[match_id]
        host = HostState(lifecycle=HostLifecycle(match_id=match_id),
                         escrow=EscrowLedger().hold(EscrowEntry("e1", "bet", "p1", 1)))
        finished = finish_durable(service, store, match_id, host, ("flush",))
        self.assertIsNotNone(finished)
        self.assertEqual(runtime.state.lifecycle, "ended")
        self.assertEqual(recover(store, match_id).snapshot["lifecycle"], "ended")
        self.assertEqual(runtime.project(ObjectRef(match_id, "player", "p1"))
                         .availableInvocations, ())
        later = runtime.submit_invocation(_request(match_id, "R9"))
        self.assertEqual(later.status, "rejected")
        with self.assertRaises(BusinessFailure):
            finish_durable(service, store, match_id, host, ("flush",))

    def test_finish_rejects_stale_revision(self):
        service, store, match_id = self._setup()
        runtime = service.matches[match_id]
        for revision in range(1, 4):
            commit_state(store, match_id, revision, runtime.state)
        runtime.revision = 3
        host = HostState(lifecycle=HostLifecycle(match_id=match_id))
        with self.assertRaises(BusinessFailure):
            finish_durable(service, store, match_id, host, ("flush",), revision=2)
        self.assertEqual(runtime.state.lifecycle, "active")


class TestCommitHostRecord(unittest.TestCase):
    """R13-02b：commit_host 显式携带的请求记录与 host 同事务写入。"""

    def test_host_and_record_commit_together(self):
        store = SQLiteStore()
        self.addCleanup(store.close)
        host = HostState(lifecycle=HostLifecycle(match_id="m1"))
        row = {"request_id": "R1", "request_digest": "d",
               "cursor_json": '{"requestId": "R1", "stage": "sealed"}',
               "receipt_json": '{"requestId": "R1", "status": "accepted"}'}
        self.assertTrue(commit_host(store, "m1", 1, _state(), host,
                                    durable_request=row))
        self.assertIsNotNone(recover_host(store, "m1"))
        self.assertIsNotNone(store.get_durable_request("m1", "R1"))
if __name__ == "__main__":
    unittest.main()
