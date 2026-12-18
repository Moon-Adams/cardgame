"""带恢复游标的服务入口（P2/P3/P4，业务恢复链第四片：接进服务；R12-02 按请求幂等）。

`MatchService.submit_invocation` 是 L0 的唯一协调入口，保持不动；本模块提供**新的**服务入口，
把“按请求记录 → 接纳 → 阶段执行（支付/结果）→ 同事务落盘”串起来。

语义（B 决定，记入 docs/15；对应 R12-02b 的分支顺序）：
1. 先按 `(matchId, requestId)` 读请求记录；**同 ID 不同摘要**返回 `conflict`，不执行任何动作。
2. 记录已 `sealed`：返回原协调回执——不执行 payment/result、不增加 revision、`state_changed=False`。
3. 记录 `paid=True` 且结果待续：沿用保存的游标继续，只跑 `result_control`，**不重付**；
   不因本次支付已推进 revision 而把原重试当作新请求拒绝。
4. 无记录：走 `MatchRuntime.accept_invocation`（同局/重复/上下文/固定参数）后使用新游标执行。
5. 支付失败：业务状态与记录都不写，返回明确失败；`service.receipt` 与返回一致。
6. 成功后协调回执、游标与业务状态**同一事务**写入；只有 `commit_state` 真写入才发布内存状态。

范围边界：不替换 L0 的 `submit_invocation`；跨进程传输与其余业务断点仍属后续。
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Callable, Mapping, Sequence

from rules_v1.application.service import MatchService
from rules_v1.domain.errors import BusinessFailure
from rules_v1.model.instance import MatchState
from rules_v1.runtime.commit_parts import commit_state
from rules_v1.runtime.host_end import finish_match
from rules_v1.runtime.host_runtime import HostState
from rules_v1.runtime.match_runtime import InputReceipt, InvocationRequest
from rules_v1.runtime.recovery_cursor import RecoveryCursor, run_cursor
from rules_v1.runtime.store import SQLiteStore
from rules_v1.runtime.submission_flow import DurableSubmission

StageCallable = Callable[[MatchState], MatchState]


@dataclass(frozen=True)
class DurableOutcome:
    """服务入口结果：协调回执 + 持久化驱动结果。"""
    receipt: InputReceipt
    durable: DurableSubmission | None = None
    state_changed: bool = False


def _identity(state: MatchState, cursor: RecoveryCursor) -> MatchState:
    return state


def _request_digest(runtime, request: InvocationRequest) -> str:
    """复用运行时对请求内容的摘要（R12-02b：同 ID 不同内容即冲突）。

    运行时没有摘要函数时退化为按请求字段自行计算——宁可算出一个稳定摘要，
    也不能返回空串让“同 ID 改名内容”被当成重放放行。
    """
    digest = getattr(runtime, "_digest", None)
    if callable(digest):
        return str(digest(request))
    import hashlib
    import json

    material = json.dumps({
        "requestId": request.requestId,
        "matchId": request.matchId,
        "stateInstance": request.stateInstance,
        "invocationSpecId": request.invocationSpecId,
        "batchId": request.batchId,
        "inputVersion": request.inputVersion,
        "viewGeneration": request.viewGeneration,
        "roundId": request.roundId,
        "roundGeneration": request.roundGeneration,
        "params": request.params,
    }, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def _receipt_payload(receipt: InputReceipt) -> dict:
    return {"requestId": receipt.requestId, "status": receipt.status,
            "acceptedVersion": receipt.acceptedVersion,
            "publicReason": receipt.publicReason, "executionRef": receipt.executionRef}


def _receipt_from_payload(payload: Mapping[str, object] | None) -> InputReceipt | None:
    if not isinstance(payload, Mapping):
        return None
    return InputReceipt(str(payload.get("requestId", "")),
                        str(payload.get("status", "accepted")),
                        int(payload.get("acceptedVersion", 0) or 0),
                        str(payload.get("publicReason", "")),
                        str(payload.get("executionRef", "")))


def _base_and_target_ok(runtime, store: SQLiteStore, match_id: str,
                        target_revision: int) -> str | None:
    """R14-01a：基础版本与目标版本的共用判断。

    库有已提交头时，候选状态必须由**该头**算出来（`runtime.revision == stored_head`），
    否则旧运行态可以用一个更大的编号覆盖新数据（例如把已扣费用恢复回去）。
    基础一致后，才要求目标编号高于当前头；允许合法跳号。

    返回拒绝原因，`None` 表示可以继续。空库（`stored_head is None`）沿用首次保存行为。
    """
    stored_head = store.latest_revision(match_id)
    if stored_head is not None and runtime.revision != stored_head:
        return "runtime base revision is stale"
    if target_revision <= max(runtime.revision, stored_head if stored_head is not None else 0):
        return "target revision is not newer than current head"
    return None


def _durable_row(request_id: str, digest: str, cursor: RecoveryCursor,
                 receipt: InputReceipt) -> dict:
    import json

    return {"request_id": request_id, "request_digest": digest,
            "cursor_json": json.dumps(cursor.to_payload(), ensure_ascii=False),
            "receipt_json": json.dumps(_receipt_payload(receipt), ensure_ascii=False)}


def submit_durable(service: MatchService, store: SQLiteStore, request: InvocationRequest,
                   payment: StageCallable, result: StageCallable,
                   revision: int | None = None,
                   receipts: Sequence[tuple[str, str]] = (),
                   host: HostState | None = None) -> DurableOutcome:
    """执行一次可恢复提交（按请求幂等，R12-01/02）。"""
    runtime = service.matches.get(request.matchId)
    if runtime is None:
        return DurableOutcome(InputReceipt(request.requestId, "rejected", 0,
                                           "unknown match", ""))
    digest = _request_digest(runtime, request)

    # 1) 按请求记录判断：同 ID 不同摘要 → 冲突；已封存 → 原结果；已付 → 续跑结果
    record = store.get_durable_request(request.matchId, request.requestId)
    if record is not None:
        if record.get("request_digest") != digest:
            return DurableOutcome(InputReceipt(request.requestId, "conflict",
                                               runtime.revision,
                                               "request content changed", ""))
        stored_receipt = _receipt_from_payload(record.get("receipt"))
        stored_cursor = (RecoveryCursor.from_payload(record["cursor"])
                         if isinstance(record.get("cursor"), Mapping) else None)
        if stored_cursor is None:
            # 记录存在但没有游标：无法判断支付是否已发生。拒绝而不是按新请求重跑，
            # 否则可能对已付请求再次扣费。
            return DurableOutcome(InputReceipt(request.requestId, "conflict",
                                               runtime.revision,
                                               "durable record missing cursor", ""))
        if stored_cursor.stage == "sealed":
            # R13-02a：重放同时恢复查询缓存——返回与 service.receipt 必须一致。
            # 不覆盖 runtime.receipts 里的 I2 接纳记录（那是另一张表）。
            if stored_receipt is not None:
                runtime.submission_results[request.requestId] = stored_receipt
            return DurableOutcome(stored_receipt)     # 2) 已完成：不重复执行
        resume_cursor = stored_cursor
    else:
        resume_cursor = RecoveryCursor(request.requestId)

    target_revision = runtime.revision + 1 if revision is None else revision
    # R14-01b：真正要新执行/续跑时，**先**校验基础与目标版本；无记录的新请求在 I2 接纳之前，
    # 避免过时运行态先登记一个注定被拒绝的输入。
    refuse = _base_and_target_ok(runtime, store, request.matchId, target_revision)
    if refuse is not None:
        refused = InputReceipt(request.requestId, "conflict", runtime.revision, refuse, "")
        return DurableOutcome(refused, None, state_changed=False)
    if record is None:
        accepted = runtime.accept_invocation(request)
        if accepted.status != "accepted":
            return DurableOutcome(accepted)

    actions = {
        "input": _identity,
        "adjudication": _identity,
        "payment": lambda state, cursor: payment(state),
        "result_control": lambda state, cursor: result(state),
    }
    if getattr(runtime.state, "lifecycle", "") == "ended":
        # R13-03b：已结束对局不再接受新的执行动作（已完成请求重放已在上面返回）
        ended = InputReceipt(request.requestId, "rejected", runtime.revision,
                             "match already ended", "")
        runtime.submission_results[request.requestId] = ended
        return DurableOutcome(ended)
    try:
        outcome = run_cursor(runtime.state, resume_cursor, actions)
    except BusinessFailure as failure:
        # 5) 支付失败：不写库、不改内存，协调查询与返回一致
        receipt = InputReceipt(request.requestId, "rejected", runtime.revision,
                               str(failure), f"exec-{request.requestId}")
        runtime.submission_results[request.requestId] = receipt
        return DurableOutcome(receipt)

    if outcome.cursor == resume_cursor:
        # 无阶段可执行（例如已封存但记录缺失）：不产生新提交
        stored = _receipt_from_payload(record.get("receipt") if record else None)
        return DurableOutcome(stored or InputReceipt(
            request.requestId, "accepted", runtime.revision, "",
            f"exec-{request.requestId}"))

    coordinated = InputReceipt(
        request.requestId,
        "rejected" if outcome.cursor.failed else "accepted",
        target_revision,
        "result failed" if outcome.cursor.failed else "",
        f"exec-{request.requestId}",
    )
    # 6) 协调回执 + 游标 + 请求记录 + 业务状态同一事务写入（R12-02c）
    committed = commit_state(store, request.matchId, target_revision, outcome.state,
                             host=host, cursor=outcome.cursor, receipts=receipts,
                             durable_request=_durable_row(request.requestId, digest,
                                                          outcome.cursor, coordinated))
    if not committed:
        # R12-01b：同 revision 已存在 → 不发布候选，内存与版本保持原值
        refused = InputReceipt(request.requestId, "conflict", runtime.revision,
                               "revision already committed", "")
        return DurableOutcome(refused, None, state_changed=False)

    runtime.state = outcome.state
    runtime.revision = target_revision
    runtime.submission_results[request.requestId] = coordinated
    durable = DurableSubmission(outcome=outcome, persisted=True, revision=target_revision)
    return DurableOutcome(coordinated, durable, state_changed=True)


@dataclass(frozen=True)
class MatchFinishOutcome:
    """对局结束的服务结果：结束后的宿主状态、落盘 revision 与被释放寄存。"""
    host: HostState
    revision: int
    released: tuple[tuple[str, tuple[str, ...]], ...]


def finish_durable(service: MatchService, store: SQLiteStore, match_id: str,
                   host: HostState, steps: Sequence[str],
                   revision: int | None = None,
                   seal_target: str | None = None,
                   cursor: RecoveryCursor | None = None,
                   receipts: Sequence[tuple[str, str]] = ()) -> MatchFinishOutcome | None:
    """结束对局并把结果（含可选的游标）与快照同段落盘；未知对局返回 None。

    注意：`extras` 表示**这一段**提交的部件。若这里不传 `cursor`，最新一段就只有宿主体，
    之后 `recover_cursor` 读最新 extras 会返回 None——需要保留游标的调用方应把它一并传入。
    """
    runtime = service.matches.get(match_id)
    if runtime is None:
        return None
    # R13-03b：以权威状态判断是否已结束，不依赖调用方传来的 host
    if getattr(runtime.state, "lifecycle", "") == "ended":
        raise BusinessFailure("BUSINESS-001", "match already ended")
    finished = finish_match(host, steps, seal_target=seal_target)
    target_revision = runtime.revision + 1 if revision is None else revision
    # R13-01a：结束也是一次权威提交，目标版本必须高于当前头
    stored_head = store.latest_revision(match_id) or 0
    if target_revision <= max(runtime.revision, stored_head):
        raise BusinessFailure("BUSINESS-001",
                              "target revision is not newer than current head")
    # R14-01c：结束也是一次新的权威写入——先共用同一基础/目标版本判断
    refuse = _base_and_target_ok(runtime, store, match_id, target_revision)
    if refuse is not None:
        raise BusinessFailure("BUSINESS-001", refuse)
    # R13-03a：先准备 ended 的对局候选，与结束 host 同段保存
    ended_state = replace(runtime.state, lifecycle="ended")
    committed = commit_state(store, match_id, target_revision, ended_state,
                             host=finished.host, cursor=cursor, receipts=receipts)
    if not committed:
        # R12-01c：未真正写入时不发布，内存版本与状态保持原值
        raise BusinessFailure("BUSINESS-001",
                              f"revision {target_revision} already committed")
    runtime.state = ended_state
    runtime.revision = target_revision
    return MatchFinishOutcome(host=finished.host, revision=target_revision,
                              released=finished.released)


__all__ = ["DurableOutcome", "submit_durable", "MatchFinishOutcome", "finish_durable"]
