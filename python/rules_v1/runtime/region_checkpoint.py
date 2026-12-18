"""R206 / PLAN 85：**检查点资格冻结**（内部协议 `region-checkpoint/1`）。

本模块只做**无写入的准备**：在"显式队列已结清"的边界上，把当下这一份快照
里**符合条件**的「记录 × 事件」固化成候选，并保留未满足/关闭的原因。

边界（PLAN 明写，务必守住）：

- **不裁决**：`candidate` 只表示"等待 86 裁决"，本模块不占额度、不抽签、不入队、
  不派生新事件；`hold` 是本检查点的未满足终态，`delivery_closed` 是关闭终态。
- **纯函数**：`prepare_region_checkpoint` **不写任何东西** —— 不做登记、不推进
  `seq`/`revision`、不动队列。全部成功后由 Manager **一次性安装**。
- **快照只取一次**：`compiled` / `records` / `revision` / `flow_states` /
  `flow_instance_ids` / `region_condition_values` 全在调用方**同一次同步请求**里捕获，
  本模块不读 runtime、不二次预览。
- **整批要么全成要么全不成**：任何一条 error/conflict/缺身份 → **整次准备拒绝**，
  不做"先登记前几个、遇错再返回"。
- **不拼字符串猜流程**：`MatchKey` 用 83 给出的**原送达实例**；
  `source_instance = key.targetInstance`，不从 `flow#instance` 里切。
- **两个目标来源必须一致**：84 的 `condition.target` 与保存计划的
  `control.transition` 相等才允许冻结；不等即 `condition_control_mismatch`，
  **禁止任选一个或临时改计划**。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from typing import Any, Mapping, Sequence

from .region_condition_batch import (
    ConditionBatchItem,
    evaluate_region_match_batch,
)
from .region_occurrence_match import match_region_records
from .region_write_set import UnresolvedWrite, WritePath, planned_region_writes
from .saved_region_event_plan import (
    RegionEventPlan,
    build_saved_region_event_plan,
    saved_segments,
)

# 内部协议版本（PLAN 85 发布）
CHECKPOINT_PROTOCOL_VERSION = "region-checkpoint/1"

# 单条登记状态：candidate 只表示**等待裁决**，不是获选
ENTRY_CANDIDATE = "candidate"
ENTRY_HOLD = "hold"
ENTRY_CLOSED = "delivery_closed"

# 准备结果
PREPARED = "prepared"
NO_NEW_MATCHES = "no_new_matches"
REJECTED = "rejected"

# **拒绝码顺序即优先级**（PLAN 明确"依次为"）
REJECT_SESSION_CLOSED = "session_closed"
REJECT_AUTHOR_MODE_REQUIRED = "author_mode_required"
REJECT_MATCH_ENDED = "match_ended"
REJECT_PORT_MISMATCH = "port_mismatch"
REJECT_QUEUE_NOT_DRAINED = "queue_not_drained"
REJECT_PORT_ERROR = "port_error"
# 准备阶段的具名拒绝
REJECT_MATCH_FAILED = "match_failed"
REJECT_NO_RECORD_ORDER = "no_record_order"
REJECT_CONDITION_CONTROL_MISMATCH = "condition_control_mismatch"
REJECT_BATCH_ERRORS = "batch_errors"
REJECT_CONFLICT = "conflict"
REJECT_PRIORITY_INVALID = "priority_invalid"
REJECT_PLAN_FAILED = "plan_failed"


@dataclass(frozen=True)
class RegionFrozenCandidate:
    """一个**冻结候选**。`candidate` 语义只到"等待裁决"。

    内部结构不可变；对外由 `to_public_json` 深复制成纯值。
    """

    candidate_id: str
    key: tuple[str, str, str]        # (recordId, eventId, targetInstance)
    order: int                       # 检查点内从 0 递增（记录序 / 定义序）
    flow_id: str
    source_state: str
    source_instance: str             # = key[2]，**不拼字符串**
    priority: float | int            # **有限 int/float 原数值**；拒 bool/非有限
    depends: tuple[str, ...]         # 精确实例元组
    exits: tuple[str, ...]           # 精确实例元组；同名目标时**仍使源实例退出**
    condition: ConditionBatchItem    # 84 原项（全部诊断/冲突出口）
    plan: RegionEventPlan            # 完整内部方法计划（不外发）
    # **R207-SOURCE01**：两段调用 ID 元组，**按保存计划原序**
    # （`RegionMethodCall` 只有 method_id/receiver_id/params，方法名还原不出调用编号）
    payment_invocation_ids: tuple[str, ...] = ()
    result_invocation_ids: tuple[str, ...] = ()
    actor_id: str | None = None
    write_set: tuple[WritePath, ...] = ()
    write_set_unresolved: tuple[UnresolvedWrite, ...] = ()


@dataclass(frozen=True)
class RegionCheckpointEntry:
    """检查点里的一条登记（含未满足/关闭终态）。"""

    key: tuple[str, str, str]
    status: str                      # candidate / hold / delivery_closed
    order: int
    item: ConditionBatchItem         # 84 原项
    candidate_id: str = ""           # 只有 candidate 才有


@dataclass(frozen=True)
class RegionCheckpoint:
    """一次检查点的**不可变**冻结结果。"""

    protocol_version: str
    checkpoint_id: str
    seq: int
    session_id: str
    match_id: str
    author_digest: str
    revision: int
    flow_states: tuple[tuple[str, str], ...]
    flow_instances: tuple[tuple[str, str], ...]
    record_order: tuple[str, ...]
    entries: tuple[RegionCheckpointEntry, ...]
    candidates: tuple[RegionFrozenCandidate, ...]
    flow_lifetimes: tuple[tuple[str, str], ...] | None = None
    round_instances: tuple[tuple[tuple[str, str], str], ...] = ()
    players: tuple[str, ...] = ()


@dataclass(frozen=True)
class PreparedRegionCheckpoint:
    """准备结果。**没写任何东西** —— 安装由 Manager 做。"""

    status: str                       # prepared / no_new_matches / rejected
    # 拟登记的 key（prepared 时非空）
    keys: tuple[tuple[str, str, str], ...] = ()
    entries: tuple[RegionCheckpointEntry, ...] = ()
    candidates: tuple[RegionFrozenCandidate, ...] = ()
    # 来源快照（prepared 时填，供 Manager 直接构造检查点）
    session_id: str = ""
    match_id: str = ""
    author_digest: str = ""
    revision: int = 0
    flow_states: tuple[tuple[str, str], ...] = ()
    flow_instances: tuple[tuple[str, str], ...] = ()
    record_order: tuple[str, ...] = ()
    diagnostics: tuple[dict[str, str], ...] = field(default_factory=tuple)

    @property
    def ok(self) -> bool:
        return self.status != REJECTED


def _diag(code: str, path: str, message: str) -> dict[str, str]:
    """诊断统一形状 `{code, path, message}`（PLAN 85 明确）。"""
    return {"code": code, "path": path, "message": message}


def _reject(code: str, path: str, message: str,
            *, diagnostics: Sequence[Mapping[str, Any]] = (),
            ) -> PreparedRegionCheckpoint:
    """整次准备拒绝：**一个都不登记**。"""
    extra = tuple(
        _diag(str(one.get("code", code)), str(one.get("path", path)),
              str(one.get("message", message)))
        for one in diagnostics)
    head = _diag(code, path, message)
    return PreparedRegionCheckpoint(
        status=REJECTED,
        diagnostics=(head,) + extra if extra else (head,),
    )


def _pairs(raw: Any) -> tuple[tuple[str, str], ...]:
    """把 flow 映射/序列归一成有序键值对（对外 JSON 仍用对象）。"""
    if isinstance(raw, Mapping):
        return tuple(sorted((str(k), str(v)) for k, v in raw.items()))
    if isinstance(raw, Sequence) and not isinstance(raw, (str, bytes)):
        out: list[tuple[str, str]] = []
        for one in raw:
            if isinstance(one, Mapping):
                out.append((str(one.get("flowId", "")), str(one.get("state", ""))))
            else:
                out.append((str(getattr(one, "flowId", "")),
                            str(getattr(one, "state", ""))))
        return tuple(out)
    return ()


def _priority_of(compiled: Any, event_id: str, *,
                 default: int | None = None) -> tuple[bool, float | int]:
    """取作者写的 priority。**保留有限 int/float 原数值**；拒 bool / 非有限 / 缺失。

    R207-PRIORITY01：原实现把 float 折成 int，于是作者写 `2.5` 被误拒。
    编译器允许 `2.5` 并能量开局，所以这里**保原数值**，不四舍五入、不折整。
    """
    index = getattr(compiled, "eventIndex", None) or {}
    if not isinstance(index, Mapping):
        return False, 0
    event = index.get(event_id)
    if not isinstance(event, Mapping):
        return False, 0
    raw = event.get("priority")
    if raw is None and default is not None:
        return True, default
    # `bool` 是 `int` 的子类 —— 必须显式拒掉
    if isinstance(raw, bool) or raw is None:
        return False, 0
    if isinstance(raw, int):
        return True, raw
    if isinstance(raw, float):
        if not math.isfinite(raw):
            return False, 0
        # **保原值**（2.5 就是 2.5，不折成 2）
        return True, raw
    return False, 0


def _queue_state(port: Any) -> tuple[bool, str]:
    """读**真实**队列状态：`port.queue.active` / `port.queue.pending`。

    R207-QUEUE01：原实现读 `port.active` / `port.pending` —— 那两个属性**不存在**
    （真实端口把它们放在 `port.queue` 里），于是队列门永远放行。
    缺队列对象本身就是具名拒绝的理由，不能当成"空队列"。
    """
    queue = getattr(port, "queue", None)
    if queue is None:
        return False, "missing"
    active = getattr(queue, "active", None)
    pending = getattr(queue, "pending", None)
    if active not in (None, "", ()) and active is not None:
        return False, "active"
    if pending:
        return False, "pending"
    return True, ""


def _drop_registered_hits(matches: Any,
                          registered: set[tuple[str, str, str]]) -> Any:
    """**R207-ONCE01**：在 83 的 `EventMatchReport.hits` **层**剔除已登记匹配。

    原实现是在 84 **结果**上过滤 —— 那已经是**求值之后**了，旧项被白白重算一遍
    （真实求值器调用计数会多出来）。正确做法是：**先**按三元 key 把旧 hits 拿掉，
    **再**把同一快照与**原 `record_order`** 送进 84，这样旧项一次都不求值。

    - 保留**原定义序**（`events` 的次序与每份报告内 hits 的次序都不动）；
    - 保留**整份匹配结构诊断**（只裁 hits/matchedRecordIds，不动 `diagnostics`/`ok`）。
    """
    if not registered:
        return matches
    events = getattr(matches, "events", ()) or ()
    rebuilt: list[Any] = []
    for report in events:
        kept = []
        for hit in (getattr(report, "hits", ()) or ()):
            key = (str(getattr(hit, "recordId", "") or ""),
                   str(getattr(hit, "eventId", "") or ""),
                   str(getattr(hit, "targetInstance", "") or ""))
            if key not in registered:
                kept.append(hit)
        matched_ids = tuple(
            str(getattr(hit, "recordId", "") or "") for hit in kept
            if bool(getattr(hit, "matched", False)))
        rebuilt.append(
            type(report)(
                eventId=getattr(report, "eventId", ""),
                flowId=getattr(report, "flowId", ""),
                hits=tuple(kept),
                matchedRecordIds=matched_ids,
            ))
    return type(matches)(
        ok=getattr(matches, "ok", False),
        matchId=getattr(matches, "matchId", ""),
        authorDigest=getattr(matches, "authorDigest", ""),
        recordCount=getattr(matches, "recordCount", 0),
        events=tuple(rebuilt),
        unconfiguredEventCount=getattr(matches, "unconfiguredEventCount", 0),
        diagnostics=getattr(matches, "diagnostics", ()),
    )


def _transition_target(plan: Any) -> str:
    """末尾流程方法与旧 control 段使用同一目标校验。"""
    call = getattr(plan, "flow_control_call", None)
    if call is None:
        return str(getattr(plan, "target_state", "") or "")
    key = {"F.TRANSITION": "targetState", "F.ENTER": "stateId"}.get(call.method_id)
    target = call.params.get(key) if key else None
    return target if isinstance(target, str) else ""


def prepare_region_checkpoint(
    runtime: Any,
    port: Any,
    registered_keys: Sequence[tuple[str, str, str]],
    *,
    session_id: str = "",
    plan_source: str = "",
    session_closed: bool = False,
) -> PreparedRegionCheckpoint:
    """**无写入**准备一次资格冻结。

    拒绝码按 PLAN 的顺序：`session_closed` → `author_mode_required` →
    `match_ended` → `port_mismatch` → `queue_not_drained` → `port_error`，
    之后才是准备阶段的具名拒绝。
    """
    # ---- ① 会话与模式门（顺序即优先级）----
    if session_closed:
        return _reject(REJECT_SESSION_CLOSED, "session",
                       "会话已关闭，不能建立检查点")
    if plan_source != "author":
        return _reject(REJECT_AUTHOR_MODE_REQUIRED, "planSource",
                       "检查点只在 author 会话开放（experiment 仍用于显式实验）")
    state = getattr(runtime, "state", None)
    lifecycle = str(getattr(state, "lifecycle", "") or "")
    if lifecycle == "ended":
        return _reject(REJECT_MATCH_ENDED, "lifecycle",
                       "这一局已结束，不能建立检查点")
    port_runtime = getattr(port, "runtime", None)
    if port_runtime is not None and port_runtime is not runtime:
        return _reject(REJECT_PORT_MISMATCH, "port",
                       "调试端口不属于当前 runtime")
    # **R207-QUEUE01**：读真实 `port.queue.active` / `port.queue.pending`，
    # 并且必须在**取记录之前**就返回 —— 队列没结清时不该先抓一份快照。
    drained, why = _queue_state(port)
    if not drained:
        if why == "missing":
            return _reject(REJECT_PORT_ERROR, "port.queue",
                           "调试端口没有队列对象，无法判断是否结清")
        return _reject(REJECT_QUEUE_NOT_DRAINED, "port.queue",
                       f"显式队列尚未结清（有 {why}）")
    if str(getattr(port, "status", "") or "") == "error":
        return _reject(REJECT_PORT_ERROR, "port",
                       "调试端口处于 error，不能冻结资格")

    # ---- ② 同一次同步调用里捕获全部快照 ----
    compiled = getattr(runtime, "compiled", None)
    expanded = getattr(compiled, "schemaVersion", None) == "0.2.12"
    # **R207-SOURCE01**：`compiled.authorDigest` **一次捕获**，后面所有出口都用它
    author_digest = str(getattr(compiled, "authorDigest", "") or "")
    records = tuple(getattr(runtime, "region_records", ()) or ())
    record_order = tuple(str(getattr(one, "id", "")) for one in records)
    flow_states_raw = getattr(runtime, "flow_states", {}) or {}
    flow_instances_raw = getattr(runtime, "flow_instance_ids", {}) or {}
    revision = getattr(runtime, "revision", 0)
    match_id = str(getattr(state, "match_id", "") or "")
    if not record_order:
        # **没有记录 = 没有新匹配**，不是"顺序缺失"。PLAN：新匹配为空返回
        # `no_new_matches`、不建空检查点（ORDER01 的顺序校验只针对**有**记录时）。
        return PreparedRegionCheckpoint(
            status=NO_NEW_MATCHES,
            session_id=session_id,
            match_id=match_id,
            author_digest=author_digest,
            revision=int(revision or 0),
            flow_states=_pairs(flow_states_raw),
            flow_instances=_pairs(flow_instances_raw),
            record_order=(),
        )

    # ---- ③ 83 匹配 + 84 求值（原 record_order）----
    try:
        # **R229/89**：C 要求用 `runtime_condition_values`（区域值 + **本局卡牌值**），
        # 否则检查点读卡牌实例时一律"缺读取值"。仍**只调用一次**。
        from .event_condition import runtime_condition_values
        # **C286 / QA-EC89-CARDREAD01**：同样要传本局编译产物的卡牌声明，
        # 否则派生字段读不到 → 冻结被 `batch_errors` 拒。
        card_index = getattr(getattr(runtime, "compiled", None),
                             "cardIndex", None)
        values = runtime_condition_values(state, card_index)
    except Exception as failure:                      # noqa: BLE001
        return _reject(REJECT_PLAN_FAILED, "condition_values",
                       f"取条件快照失败：{failure}")
    try:
        matches = match_region_records(
            compiled, records,
            dict(flow_states_raw), dict(flow_instances_raw), match_id)
    except Exception as failure:                      # noqa: BLE001
        return _reject(REJECT_MATCH_FAILED, "records",
                       f"记录匹配失败：{failure}")

    # ---- ④ **求值之前**按已登记 key 剔除旧 hits（R207-ONCE01）----
    #
    # 原实现在 84 **结果**上过滤，等于旧项被**重新求值**了一遍
    # （真实求值器调用计数会多出来）。这里在 83 的 hits 层就裁掉，
    # 再把**同一快照 + 原 record_order** 送进 84 —— 旧项一次都不求值。
    registered = {tuple(str(x) for x in key) for key in registered_keys}
    filtered = _drop_registered_hits(matches, registered)
    view = evaluate_region_match_batch(
        compiled, filtered, values,
        flow_states_raw, flow_instances_raw, revision, record_order)
    if not view.ok:
        # 83 匹配本身失败或顺序不一致 —— 整次拒绝，保原诊断
        return _reject(REJECT_MATCH_FAILED, "batch",
                       "批次求值失败，未建立检查点",
                       diagnostics=view.diagnostics)

        # **not_matched** 只是展示匹配原因 → 跳过登记（不算新匹配）
    fresh = [one for one in view.items if one.conditionKind != "not_matched"]
    if expanded:
        # 触发匹配已通过。作者没有配置资格条件时，使用声明的控制意图。
        fresh = [
            replace(one, conditionKind=ENTRY_CANDIDATE, ok=True, reason="")
            if one.conditionKind == "not_configured" else one
            for one in fresh
        ]
    if not fresh:
        return PreparedRegionCheckpoint(
            status=NO_NEW_MATCHES,
            session_id=session_id,
            match_id=match_id,
            author_digest=author_digest,
            revision=int(revision or 0),
            flow_states=_pairs(flow_states_raw),
            flow_instances=_pairs(flow_instances_raw),
            record_order=record_order,
        )

    # ---- ⑤ 全批检查：任一 error/conflict/缺身份 → 整次拒绝 ----
    conflicts: list[dict[str, str]] = []
    for one in fresh:
        key = (one.recordId, one.eventId, one.targetInstance)
        path = f"items[{one.recordId}/{one.eventId}]"
        if one.recordId == "" or one.eventId == "" or one.targetInstance == "":
            return _reject(REJECT_MATCH_FAILED, path,
                           "匹配项缺少身份（recordId/eventId/targetInstance）")
        if one.conditionKind == "missing":
            return _reject(REJECT_MATCH_FAILED, path,
                           "快照里没有这条记录")
        if one.conditionKind == "error":
            return _reject(REJECT_BATCH_ERRORS, path, one.reason or "条件求值出错",
                           diagnostics=[{"code": "error", "path": path,
                                         "message": d} for d in one.diagnostics])
        if one.conditionKind == "conflict":
            conflicts.append({"code": REJECT_CONFLICT, "path": path,
                              "message": "条件出现冲突出口："
                                         + "、".join(one.conflicted)})
            continue
        if one.conditionKind in ("not_configured", "unsupported"):
            return _reject(REJECT_BATCH_ERRORS, path,
                           f"条件状态 {one.conditionKind}，不能冻结资格")
        del key
    if conflicts:
        return _reject(REJECT_CONFLICT, "batch", "本批含冲突出口，不能冻结资格",
                       diagnostics=conflicts)

    # ---- ⑥ 为 candidate 生成冻结计划，并核两个目标来源 ----
    entries: list[RegionCheckpointEntry] = []
    candidates: list[RegionFrozenCandidate] = []
    actors = {getattr(row, "id", None): getattr(row, "actor_id", None) for row in records}
    order = 0
    for one in fresh:
        key = (one.recordId, one.eventId, one.targetInstance)
        item_path = f"items[{one.recordId}/{one.eventId}]"
        if one.conditionKind == ENTRY_CLOSED:
            # 关闭是**原身份终态**，登记而不生成候选
            entries.append(RegionCheckpointEntry(
                key=key, status=ENTRY_CLOSED, order=order, item=one))
            order += 1
            continue
        if one.conditionKind == ENTRY_HOLD:
            entries.append(RegionCheckpointEntry(
                key=key, status=ENTRY_HOLD, order=order, item=one))
            order += 1
            continue
        if one.conditionKind != ENTRY_CANDIDATE:
            return _reject(REJECT_BATCH_ERRORS, item_path,
                           f"未知条件状态 {one.conditionKind}")
        # **R207-SOURCE01**：保存计划**只建一次**；构建失败保 `plan_failed` 原诊断，
        # 成功之后再核目标（原实现用 `_control_target` 里再建一次并吞掉异常）。
        try:
            if expanded:
                plan = build_saved_region_event_plan(compiled, one.eventId, allow_no_transition=True)
            else:
                plan = build_saved_region_event_plan(compiled, one.eventId)
        except Exception as failure:                  # noqa: BLE001
            return _reject(REJECT_PLAN_FAILED, item_path,
                           f"生成保存计划失败：{failure}")
        # **两个目标来源必须一致**（用**已建好**的计划核）
        plan_target = _transition_target(plan)
        if ((not expanded and (not plan_target or plan_target != one.target))
                or (expanded and plan_target and one.target and plan_target != one.target)):
            return _reject(
                REJECT_CONDITION_CONTROL_MISMATCH, item_path,
                "条件目标与保存计划控制不一致（condition.target="
                f"{one.target!r} / control.transition={plan_target!r}），"
                "不任选其一、不改计划")
        ok_priority, priority = _priority_of(
            compiled, one.eventId, default=5 if expanded and not plan_target else None)
        if not ok_priority:
            return _reject(
                REJECT_PRIORITY_INVALID, item_path,
                "含跳转的事件必须有作者显式有限 priority（拒 bool/非有限/缺失）")
        # 核来源：作者摘要（**用同一次捕获的 digest 比对**）
        plan_digest = str(getattr(plan, "author_digest", "") or "")
        if plan_digest != "" and plan_digest != author_digest:
            return _reject(REJECT_PLAN_FAILED, item_path,
                           "保存计划的作者摘要与本次捕获的 compiled.authorDigest 不一致")
        # **R207-SOURCE01**：两段调用 ID 从 `saved_segments(compiled, event_id)` 取
        # （**按原序**）。`RegionMethodCall` 只有 method_id/receiver_id/params ——
        # 方法名**还原不出**调用编号，所以只能从段配置里保。
        try:
            raw_payment, raw_result = saved_segments(compiled, one.eventId)
        except Exception as failure:                  # noqa: BLE001
            return _reject(REJECT_PLAN_FAILED, item_path,
                           f"取保存段调用 ID 失败：{failure}")
        payment_ids = tuple(str(x) for x in (raw_payment or ()))
        result_ids = tuple(str(x) for x in (raw_result or ()))
        source_instance = key[2]        # **只用 83 给的原送达实例**
        control = getattr(plan, "flow_control_call", None)
        exits_source = bool(plan_target) or getattr(control, "method_id", None) == "F.FINISH"
        write_set, unresolved = planned_region_writes(runtime, plan, source_instance) if expanded else ((), ())
        candidate = RegionFrozenCandidate(
            candidate_id=f"cand-{len(candidates) + 1}",
            key=key,
            order=order,
            flow_id=str(getattr(plan, "flow_id", "") or ""),
            source_state=str(getattr(plan, "source_state", "") or ""),
            source_instance=source_instance,
            priority=priority,
            # .12 的本局订阅也由作者声明实际绑定，本次执行依赖其精确送达实例。
            depends=(source_instance,),
            # 同名重入仍结束原实例。普通结果、启动子流程只保留依赖。
            exits=(source_instance,) if exits_source else (),
            condition=one,
            plan=plan,
            payment_invocation_ids=payment_ids,
            result_invocation_ids=result_ids, actor_id=actors.get(one.recordId),
            write_set=write_set, write_set_unresolved=unresolved,
        )
        candidates.append(candidate)
        entries.append(RegionCheckpointEntry(
            key=key, status=ENTRY_CANDIDATE, order=order, item=one,
            candidate_id=candidate.candidate_id))
        order += 1

    # 单源流程的一致性核对：捕获的 flowInstances 必须含每个候选的源实例
    captured = dict(_pairs(flow_instances_raw))
    for candidate in candidates:
        if captured.get(candidate.flow_id, "") != candidate.source_instance:
            return _reject(
                REJECT_PLAN_FAILED,
                f"candidates[{candidate.candidate_id}]",
                "候选的源实例与捕获的 flowInstances 不一致（"
                f"{candidate.flow_id}: {captured.get(candidate.flow_id)!r} != "
                f"{candidate.source_instance!r}）")

    return PreparedRegionCheckpoint(
        status=PREPARED,
        keys=tuple(one.key for one in entries),
        entries=tuple(entries),
        candidates=tuple(candidates),
        session_id=session_id,
        match_id=match_id,
        author_digest=author_digest,
        revision=int(revision or 0),
        flow_states=_pairs(flow_states_raw),
        flow_instances=_pairs(flow_instances_raw),
        record_order=record_order,
    )


def _key_json(key: tuple[str, str, str]) -> dict[str, str]:
    """`MatchKey` 对外用对象，**不让 LLM 解析拼接 ID**。"""
    return {"recordId": key[0], "eventId": key[1], "targetInstance": key[2]}


def checkpoint_to_json(checkpoint: RegionCheckpoint) -> dict[str, Any]:
    """公开 JSON：camelCase、深复制、**不含完整内部方法计划**。"""
    return {
        "protocolVersion": checkpoint.protocol_version,
        "checkpointId": checkpoint.checkpoint_id,
        "seq": checkpoint.seq,
        "sessionId": checkpoint.session_id,
        "matchId": checkpoint.match_id,
        "authorDigest": checkpoint.author_digest,
        "revision": checkpoint.revision,
        # flow 映射用**对象**
        "flowStates": dict(checkpoint.flow_states),
        "flowInstances": dict(checkpoint.flow_instances),
        "recordOrder": list(checkpoint.record_order),
        "entries": [
            {
                "key": _key_json(one.key),
                "status": one.status,
                "order": one.order,
                "candidateId": one.candidate_id,
                "conditionKind": one.item.conditionKind,
                "reason": one.item.reason,
                "diagnostics": [str(d) for d in one.item.diagnostics],
                "conflicted": [str(c) for c in one.item.conflicted],
            }
            for one in checkpoint.entries
        ],
        "candidates": [candidate_to_json(one) for one in checkpoint.candidates],
    }


def candidate_to_json(candidate: RegionFrozenCandidate) -> dict[str, Any]:
    """公开候选：**只列计划来源与两段调用 ID**，完整方法计划留服务端。"""
    plan = candidate.plan
    return {
        "candidateId": candidate.candidate_id,
        "key": _key_json(candidate.key),
        "order": candidate.order,
        "flowId": candidate.flow_id,
        "sourceState": candidate.source_state,
        "targetState": _transition_target(plan),
        "sourceInstance": candidate.source_instance,
        "priority": candidate.priority,
        "depends": list(candidate.depends),
        "exits": list(candidate.exits),
        "paymentInvocationIds": list(candidate.payment_invocation_ids),
        "resultInvocationIds": list(candidate.result_invocation_ids),
        "condition": {
            "conditionKind": candidate.condition.conditionKind,
            "ok": candidate.condition.ok,
            "reason": candidate.condition.reason,
            "exitId": candidate.condition.exitId,
            "target": candidate.condition.target,
            "diagnostics": [str(d) for d in candidate.condition.diagnostics],
            "conflicted": [str(c) for c in candidate.condition.conflicted],
        },
    }


def prepared_to_json(prepared: PreparedRegionCheckpoint) -> dict[str, Any]:
    """准备结果的公开形状（**不含完整内部计划**）。"""
    return {
        "status": prepared.status,
        "ok": prepared.ok,
        "sessionId": prepared.session_id,
        "matchId": prepared.match_id,
        "authorDigest": prepared.author_digest,
        "revision": prepared.revision,
        "flowStates": dict(prepared.flow_states),
        "flowInstances": dict(prepared.flow_instances),
        "recordOrder": list(prepared.record_order),
        "keys": [_key_json(key) for key in prepared.keys],
        "entries": [
            {
                "key": _key_json(one.key),
                "status": one.status,
                "order": one.order,
                "candidateId": one.candidate_id,
                "conditionKind": one.item.conditionKind,
                "reason": one.item.reason,
            }
            for one in prepared.entries
        ],
        "candidates": [candidate_to_json(one) for one in prepared.candidates],
        "diagnostics": [dict(one) for one in prepared.diagnostics],
    }
