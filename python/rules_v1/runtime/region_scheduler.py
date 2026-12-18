"""87 / 0.2.11 · 同一局的事件链自动推进（`RegionSchedulerState` + `advance_region_schedule`）。

设计要点（按 PLAN v2 第 2 条，逐条对应）：

- **一步 = 一个完整事项尝试**。业务失败、源失效也**算一次**（端口自己记账）。
- **断点在消费前停**：先看下一个事项有没有断点，命中就停，**不消费**。
- **冻结与空裁决不记步数**：它们只推进"登记位置"，不计 `attempted`。
- **到限只读判断**：达上限后只看还剩什么（`nextPosition`），**不登记、不扣额、不抽签**。
- **必须前进**：每轮循环要么消费一项、要么登记新键、要么退出；否则就是死循环。
- **不另开局**：复用 `port.step` 与既有的冻结/裁决入口。

这个模块**不实现**命令回执与传输 —— 那是 `region_event_session` 的事。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from rules_v1.runtime import region_checkpoint

#: 作者省略预算时的有效值（与编译侧 `AUTO_CHAIN_DEFAULT_LIMIT` 同一个数）。
DEFAULT_STEP_LIMIT = 1000

#: 阶段。页面据此区分"能继续推进 / 到预算了 / 撞断点 / 没事可做 / 出错"。
PHASE_READY = "ready"
PHASE_BUDGET_PAUSE = "budget_pause"
PHASE_BREAKPOINT = "breakpoint"
PHASE_QUIESCENT = "quiescent"
PHASE_ERROR = "error"


@dataclass
class RegionSchedulerState:
    """一条自动链的状态：链号、段号、已尝试数、上限、阶段、下一位置。

    `segment_seq` 在**显式继续**时自增并让步数**重计**（新连续段），
    但 `chain_id` 不变 —— 同一项工作的多个连续段属于同一条链。
    """

    chain_id: str
    limit: int = DEFAULT_STEP_LIMIT
    segment_seq: int = 1
    attempted: int = 0
    phase: str = PHASE_READY
    stop_reason: str | None = None
    #: 下一位置：`{"kind": "execute"|"freeze"|"arbitrate", "id": ...}`
    next_position: dict[str, Any] | None = None
    #: 本段（segment）内已走过的事项 id，用于"继续只放行一次"的断点语义
    released: set[str] = field(default_factory=set)
    #: 本链内部命令序号（内部冻结/裁决的 commandId 用，和外部命令分开）
    internal_seq: int = 0

    def begin_segment(self, release_item_id: str | None = None) -> None:
        """显式继续：沿同一 `chain_id` 开新连续段，步数重计。

        `release_item_id`：**只放行这一个事项一次**（C284：显式继续仅放行当前
        事项一次，同事件的下一事项再次停）。放行记录按事项实例记，不按事件。
        """
        self.segment_seq += 1
        self.attempted = 0
        self.phase = PHASE_READY
        self.stop_reason = None
        if release_item_id is not None:
            self.released.add(str(release_item_id))


def view_of(state: RegionSchedulerState) -> dict[str, Any]:
    """`ScheduleView`（PLAN v2 第 3 条给出的形状）。"""
    return {
        "chainId": state.chain_id,
        "segmentSeq": state.segment_seq,
        "attempted": state.attempted,
        "limit": state.limit,
        "phase": state.phase,
        "stopReason": state.stop_reason,
        # **C287 / QA-EC87-NEXT01（加固）**：视图层**从不**输出内部拒绝位置。
        # 原来只有 `_rejected()` 会清它 —— 但"settle 有进展"等分支可能先返回，
        # 于是 `{kind:"rejected",...}` 有缝隙漏到公开回执，页面显示成
        # 「下一：rejected rejected」。在**唯一出口**这里拦一次，不靠调用点自觉。
        "nextPosition": (
            None if _is_rejected(state)
            else (dict(state.next_position)
                  if state.next_position is not None else None)),
    }


def limit_of(compiled: Any) -> int:
    """从**本局编译产物**取上限；旧包没有该字段时用既有缺省。"""
    raw = getattr(compiled, "autoChainStepLimit", None)
    if isinstance(raw, int) and not isinstance(raw, bool) and raw >= 1:
        return raw
    return DEFAULT_STEP_LIMIT


def _queue_snapshot(port: Any) -> tuple[list[str], str | None]:
    """端口当前的待执行事项与 active。"""
    queue = getattr(port, "queue", None)
    pending = getattr(queue, "pending", None)
    pending_ids = [str(one) for one in (pending or ())]
    active = getattr(queue, "active", None)
    return pending_ids, (str(active) if active is not None else None)


def _has_breakpoint(port: Any, item_id: str) -> bool:
    """这个事项在消费前是否被断点挡住。

    **C284 / QA-EC87-BREAK01**：`port.breakpoints` 里记的是**事件 id**
    （`RegionEventDebugPort.run` 就是按事件判的），而 `item_id` 是**事项实例 id**。
    原来直接拿实例 id 去比，于是 `ev1` 上的断点**拦不住 ev1 的事项**，
    队列照样从 1 走到 0、revision 从 0 走到 1。
    """
    hits = getattr(port, "breakpoints", None)
    if not hits:
        return False
    event_id = _event_id_of_item(port, item_id)
    if event_id is None:
        return False
    try:
        return event_id in hits
    except TypeError:                                   # 不可哈希就当没有
        return False


def _event_id_of_item(port: Any, item_id: str) -> str | None:
    """事项实例 → 它所属的**事件 id**（沿端口里已存的计划取）。"""
    # 端口把已入队事项的计划保存在 `items` 上：`plan.event_id` 就是事件 id。
    for item in getattr(port, "items", ()) or ():
        if str(getattr(item, "instance_id", "")) != str(item_id):
            continue
        plan = getattr(item, "plan", None)
        event_id = getattr(plan, "event_id", None)
        if event_id:
            return str(event_id)
    return None


def _item_has_breakpoint(port: Any, item_id: str,
                         released: set[str]) -> bool:
    """断点判定 + **显式继续只放行当前事项一次**。

    C284 的口径：「显式继续仅放行当前事项一次，同事件的下一事项再次停」。
    所以放行是按**事项实例**记的，不是按事件。
    """
    if str(item_id) in released:
        return False
    return _has_breakpoint(port, item_id)


def advance_region_schedule(manager: Any, session: Any,
                            state: RegionSchedulerState, *, pause_after_payment=False) -> dict[str, Any]:
    """推进**一步**，返回 `ScheduleView`。

    `manager` 是本局的会话管理器：- 队列非空 → 用 `port.step()` 消费一项；
    - 队列空 → 先裁决本链已冻结未裁决的点，否则冻结新点；
    - 没有新登记 → `quiescent`。

    冻结与空裁决**都不计步数**，所以它们可以在同一次 `advance` 里连续发生，
    但每一轮都必须**有进展**（消费 / 登记 / 退出）。
    """
    port = session.port
    if state.phase == "input":
        state.phase, state.stop_reason = PHASE_READY, None
    state.next_position = None
    if getattr(getattr(getattr(session, "runtime", None), "state", None), "ending", None):
        state.phase, state.stop_reason = PHASE_QUIESCENT, "match-end"
        return view_of(state)

    if state.attempted >= state.limit:
        # **到限只读判断**：先算出"还剩什么"再暂停 —— 页面要能显示
        # 下一事项的 ID，但**不登记、不扣额、不抽签**（PLAN v2 第 2 条）。
        _refresh_next(state, session)
        # **C286**：准备阶段的**具名拒绝**要变成 `error`，不能显示成静止/到限。
        if _rejected(state) is not None:
            return view_of(state)
        # **C285 / QA-EC87-NEXT01**：**没有下一位置就是没事可做** ——
        # 这时报 `quiescent`，不是 `budget_pause`。否则无订阅的工程会
        # 显示成「被步数上限挡住」，作者去调预算，其实根本没有工作。
        if state.next_position is None:
            state.phase = PHASE_QUIESCENT
            state.stop_reason = "no-work"
            return view_of(state)
        _mark_paused(state, PHASE_BUDGET_PAUSE, "budget")
        return view_of(state)

    from .response_windows import pending as pending_response
    current = pending_response(getattr(session, "runtime", None))
    if current:
        state.next_position = {"kind": "response", "id": current["windowId"]}
        _mark_paused(state, "response", "waiting-for-players")
        return view_of(state)
    paid = getattr(getattr(session, "runtime", None), "paid_cursor", None)
    if not paid and getattr(manager, "_advance_lifecycle", None) and manager._advance_lifecycle(session):
        state.phase = PHASE_READY
        _refresh_next(state, session)
        return view_of(state)
    from . import board_movement
    if not paid and getattr(getattr(session, "runtime", None), "state", None) and board_movement.settle(session):
        state.phase = PHASE_READY
        _refresh_next(state, session)
        return view_of(state)
    pending, active = _queue_snapshot(port)

    # ---------- 1) 有待执行事项：断点在消费前 ----------
    if active is not None or pending:
        item_id = active if active is not None else pending[0]
        state.next_position = {"kind": "execute", "id": str(item_id)}
        if not paid and _item_has_breakpoint(port, str(item_id), state.released):
            # 断点在**消费前**停：不 step、不计步
            _mark_paused(state, PHASE_BREAKPOINT, "breakpoint")
            return view_of(state)

        try:
            entry = (session.port.step(pause_after_payment=True) if pause_after_payment else session.port.step())
            if getattr(entry, "segment_status", None) == "card_selection":
                state.phase, state.stop_reason = "input", "请从模拟席位选牌，响应结束后锁定选择"
                return view_of(state)
            if getattr(entry, "segment_status", None) == "payment_pause":
                state.phase, state.stop_reason = PHASE_BREAKPOINT, "payment-committed"
                return view_of(state)
            if getattr(entry, "phase", None) == "held" and pending_response(session.runtime):
                state.next_position = {"kind": "response", "id": pending_response(session.runtime)["windowId"]}
                _mark_paused(state, "response", "waiting-for-players")
                return view_of(state)
        except Exception as error:                      # noqa: BLE001
            # 程序异常沿原错误轨迹停在 error（不是 halt/静默）
            state.phase = PHASE_ERROR
            state.stop_reason = f"{type(error).__name__}: {error}"
            return view_of(state)
        # 一个完整事项尝试 = 一步，**业务失败也算**（端口自己记账）
        state.attempted += 1
        if getattr(getattr(session.runtime, "state", None), "ending", None):
            state.phase, state.stop_reason, state.next_position = PHASE_QUIESCENT, "match-end", None
            return view_of(state)
        if pending_response(session.runtime):
            state.next_position = {"kind": "response", "id": pending_response(session.runtime)["windowId"]}
            _mark_paused(state, "response", "waiting-for-players")
            return view_of(state)
        state.phase = PHASE_READY
        _refresh_next(state, session)
        if state.attempted >= state.limit:
            # 同上：具名拒绝优先于"到预算/静止"
            if _rejected(state) is not None:
                return view_of(state)
            # 没剩工作就是静止，不是「到预算」
            if state.next_position is None:
                state.phase = PHASE_QUIESCENT
                state.stop_reason = "no-work"
            else:
                _mark_paused(state, PHASE_BUDGET_PAUSE, "budget")
        return view_of(state)

    # ---------- 2) 队列空：已冻未裁 / 冻结新点（都不计步）----------
    progressed = _settle_registrations(manager, session, state)
    _refresh_next(state, session)
    # **C286**：冻结/裁决被**具名拒绝**时，作者必须看到原因（不是静止）。
    if _rejected(state) is not None:
        return view_of(state)
    if (not progressed and (state.next_position or {}).get("kind") == "movement"
            and board_movement.settle(session, idle=True)):
        state.phase = PHASE_READY
        return view_of(state)
    if not progressed:
        state.phase = PHASE_QUIESCENT
        state.stop_reason = "no-work"
        state.next_position = None
        return view_of(state)
    state.phase = PHASE_READY
    return view_of(state)


def _settle_registrations(manager: Any, session: Any,
                          state: RegionSchedulerState) -> bool:
    """处理"已冻结未裁决"与"需要新登记"，返回是否**有进展**。

    冻结与空裁决不记步数 —— 它们推进的是登记位置，不是事项尝试。
    """
    session_id = session.session_id

    # a) 本链已冻结、还没裁决的点：裁决一次
    for checkpoint_id, frozen in list(session.checkpoints.items()):
        decided = getattr(session, "arbitrations", None) or {}
        if checkpoint_id in decided:
            continue
        if not _checkpoint_has_candidates(frozen):
            continue
        # **命令号按动作稳定**：冻结点自己唯一，用它派生 → 同一冻结点重试
        # 会命中同一个回执（去重），不会每次新增一条。
        reply = manager.arbitrate_region_checkpoint(
            session_id, f"sched-arb-{state.chain_id}-{checkpoint_id}",
            checkpoint_id)
        return bool(reply.get("ok"))

    # b) 需要新登记：冻结一次。
    # 新版本可能出现新记录。把版本和已登记数量一起纳入命令号，避免复用先前的无匹配回执。
    registered = getattr(session, "registered_keys", None) or ()
    reply = manager.freeze_region_checkpoint(
        session_id, f"sched-freeze-{state.chain_id}-{session.runtime.revision}-{len(registered)}")
    if reply.get("ok") and reply.get("status") == "frozen":
        return True
    return False


def _checkpoint_has_candidates(frozen: Any) -> bool:
    """这个冻结点还有没有**等待裁决**的真实候选。

    **C284 / QA-EC87-NEXT01**：`session.checkpoints` 的值**直接是**
    `RegionCheckpoint`（属性 `candidates` 就在它自己身上），不是包了一层
    `.checkpoint`。原来读 `frozen.checkpoint.candidates` 于是**永远是空**，
    真实有 1 个候选中时自动调度却误报静止。
    """
    view = getattr(frozen, "checkpoint", None)
    if view is None:
        view = frozen                       # 直接就是 RegionCheckpoint
    candidates = getattr(view, "candidates", None)
    if candidates is None:
        candidates = getattr(view, "entries", None)
    for one in candidates or ():
        # 已裁决过的不算"待裁决"
        if getattr(one, "decided", False):
            continue
        return True
    return False


def _refresh_next(state: RegionSchedulerState, session: Any) -> None:
    """只读地记下"接下来做什么"，**不登记、不扣额、不抽签**。"""
    from .host_lifecycle import checkpoint_pending
    if getattr(getattr(session, "runtime", None), "state", None) and checkpoint_pending(session.runtime, session.port.queue.pending):
        state.next_position = {"kind": "deadline", "id": "clock"}
        return
    pending, active = _queue_snapshot(session.port)
    if active is not None or pending:
        item_id = active if active is not None else pending[0]
        state.next_position = {"kind": "execute", "id": str(item_id)}
        return
    for checkpoint_id, frozen in list(session.checkpoints.items()):
        decided = getattr(session, "arbitrations", None) or {}
        if checkpoint_id in decided:
            continue
        if _checkpoint_has_candidates(frozen):
            state.next_position = {"kind": "arbitrate", "id": str(checkpoint_id)}
            return
    # 队列空、也没有待裁的点：用**与冻结入口同一套判断**看还有没有新匹配。
    #
    # **C285 / QA-EC87-NEXT01**：原来我自己遍历 `region_records` 比 recordId，
    # **直接把"未登记记录"当成匹配** —— 于是没有订阅的工程也报「待冻结」，
    # 而真实冻结会返回 `no_new_matches`。现在复用 `prepare_region_checkpoint`：
    # 它**不写任何东西**（真实冻结才写），与会话冻结入口传同一组参数。
    state.next_position = _prepared_freeze_position(session)
    if state.next_position is None and getattr(getattr(session, "runtime", None), "state", None):
        from .board_movement import waiting
        if waiting(session.runtime):
            state.next_position = {"kind": "movement", "id": "location"}


def _prepared_freeze_position(session: Any) -> dict[str, Any] | None:
    """只读地问一次「现在冻结会得到什么」，据此给出下一位置。

    - 真的带来**新 entry.key** → `{"kind": "freeze", "id": <recordId>}`；
    - 没有新匹配 / 被拒 → `None`（由真实冻结去报具体原因）。

    这里**不登记、不扣额、不抽签、不改会话**。
    """
    runtime = getattr(session, "runtime", None)
    port = getattr(session, "port", None)
    if runtime is None or port is None:
        return None
    prepared = region_checkpoint.prepare_region_checkpoint(
        runtime, port, tuple(getattr(session, "registered_keys", None) or ()),
        session_id=getattr(session, "session_id", ""),
        plan_source=getattr(session, "plan_source", "experiment"),
        session_closed=bool(getattr(session, "closed", False)))
    status = getattr(prepared, "status", "")
    if status == region_checkpoint.PREPARED:
        for key in getattr(prepared, "keys", ()) or ():
            if isinstance(key, tuple) and key and str(key[0]) != "":
                return {"kind": "freeze", "id": str(key[0])}
        return None
    if status == region_checkpoint.NO_NEW_MATCHES:
        return None                      # 真的没事可做 → 静止
    # **C286 / QA-EC87-NEXT01**：`REJECTED` 不能当成"没事可做" ——
    # 那会让 `run` 返回 ok + quiescent，作者看不到任何错误。
    # 把它作为**具名拒绝**传上去（原码 + 原因），由调用方转成 `error`。
    return {"kind": "rejected",
            "id": str(getattr(prepared, "status", "")),
            "code": _prepared_code(prepared),
            "message": _prepared_message(prepared)}


def _prepared_code(prepared: Any) -> str:
    """准备失败的原码（`PreparedRegionCheckpoint.diagnostics` 的第一条）。"""
    for one in getattr(prepared, "diagnostics", ()) or ():
        if isinstance(one, dict):
            code = one.get("code") or one.get("reason")
            if code:
                return str(code)
    return str(getattr(prepared, "status", "")) or "rejected"


def _prepared_message(prepared: Any) -> str:
    """准备失败的可读原因（没有就退回原码）。"""
    for one in getattr(prepared, "diagnostics", ()) or ():
        if isinstance(one, dict):
            message = one.get("message") or one.get("detail")
            if message:
                return str(message)
    return _prepared_code(prepared)


def _rejected(state: RegionSchedulerState) -> dict[str, Any] | None:
    """如果下一位置是**准备阶段的具名拒绝**，把状态置为 `error` 并返回视图。

    **C286 / QA-EC87-NEXT01**：`batch_errors`/`plan_failed` 这类拒绝原来被
    统合成 `None`，于是 `run` 返回 ok + `quiescent` —— 作者看不到任何错误。
    现在：`phase=error`、`stopReason` 写成「原码：原因」，**局面一个字节不改**。
    """
    position = state.next_position
    if not isinstance(position, dict) or position.get("kind") != "rejected":
        return None
    code = str(position.get("code") or "rejected")
    message = str(position.get("message") or "")
    state.phase = PHASE_ERROR
    state.stop_reason = f"{code}：{message}" if message else code
    # **C287 / QA-EC87-NEXT01**：拒绝**不是**一个可执行的下一位置 ——
    # 留着它会让公开回执给出 {kind:"rejected",id:"rejected"}，
    # 页面就显示成「下一：rejected rejected」。这里清空。
    state.next_position = None
    return view_of(state)


def _is_rejected(state: RegionSchedulerState) -> bool:
    position = state.next_position
    return (isinstance(position, dict)
            and position.get("kind") == "rejected")


def _mark_paused(state: RegionSchedulerState, phase: str,
                 reason: str) -> None:
    state.phase = phase
    state.stop_reason = reason
