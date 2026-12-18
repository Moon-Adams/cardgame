"""R171 后置 70：按完整显式事项边界驱动内存调试端口。

PLAN 70 的目标：
> **一次 `step` 执行一个显式事件事项**的支付、结果、末尾跳转，**再处理下一项**；
> **事实读取实际段结果**。
> **旧 `DebugPort`/`DebugSession` 保持原单调用与历史语义**。

PLAN 70 的范围：
> **本片显式队列由内部调用方提供**，**不声称已经接真实竞争裁决/发生记录路由**，
> **也不自动重判或生成派生事项**；后续桥/作者页面依本端口再接。

PLAN 70①：
> 拟建不可变 `RegionEventItem(instance_id, match_id, source_instance, plan: RegionEventPlan)`。
> `instance_id` 是调用方给的**本次事项唯一标识**，**允许不同事项引用同一 `event` 定义**；
> `attach(runtime, items)` 要求**非空唯一事项 id**、**同 `match_id`**、
> `plan.author_digest` 等于 `runtime.compiled.authorDigest`，**保存稳定列表顺序**，
> 使用**现有 `EventQueue`** 存事项 id 并建 id→item 映射。
> **不得把 `event` 定义 id 当事项实例 id**、**不修改 `runtime` 或支付**、
> **不从 `availableInvocations` 自动推定完整事件**。

PLAN 70④ 的用词：`completed` 表示**此显式队列已处理完**，**不代表全局游戏结束**；
**重开暂由调用方新建 `runtime` 与新端口**，原 64 重开保持，**禁止复用旧事项 id/实例**。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence

from rules_v1.domain.errors import BusinessFailure
from rules_v1.runtime.event_queue import EventQueue
from rules_v1.runtime.region_event_plan import RegionEventPlan
from rules_v1.runtime.region_occurrence import RegionRecordContext
from rules_v1.runtime.region_segment_execution import (
    RegionFlowControl, execute_region_segments)

__all__ = ["RegionEventDebugPort", "RegionEventItem", "RegionEventTrace"]


@dataclass(frozen=True)
class RegionEventItem:
    """一个**显式事项**（不是一个事件定义）。

    - `instance_id` 由调用方给，是**本次事项的唯一标识**；
      **不同事项可以引用同一个 `event` 定义**（同一事件触发两次是两件事）。
    - `match_id` 必须与本端口绑定的 runtime 一致。
    - `source_instance` 是**精确的**当前流程实例身份（例如 `main#3`）——
      **不是** `plan.source_state` 那个定义名；**两者不混成一个字符串**。
    """
    instance_id: str
    match_id: str
    source_instance: str
    plan: RegionEventPlan
    actor_id: str | None = None
    awarded: bool = False


@dataclass(frozen=True)
class RegionEventTrace:
    """一项执行完的**真实**记录（PLAN 70③）。

    - `phase` 只有 `completed` / `failed` 两种 —— 对应"本事项已到终态"，
      **不表示全局游戏结束**；
    - `segment_status` 是 68 的原段状态（`segments_completed`/`payment_error`/`result_error`），
      **本片把这三者都视为本受限执行事项的已知终态**；
    - `facts` / `diagnostic` / `before_revision` / `after_revision` **全部复制自段结果**，
      **不由 `accepted` 回执造事实**。
    """
    instance_id: str
    event_id: str
    phase: str
    segment_status: str
    facts: tuple[Mapping[str, Any], ...] = ()
    diagnostic: Mapping[str, Any] | None = None
    before_revision: int = 0
    after_revision: int = 0
    pending_after: int = 0


class RegionEventDebugPort:
    """**逐项步进**的内存调试端口（不接服务、不接页面、不接作者配置）。"""

    def __init__(self, runtime: Any, items: Sequence[RegionEventItem],
                 queue: EventQueue, mapping: dict[str, RegionEventItem],
                 status: str = "idle") -> None:
        self.runtime = runtime
        self.items = tuple(items)
        self.queue = queue
        self._by_id = mapping
        self.breakpoints: set[str] = set()
        self.trace: list[RegionEventTrace] = []
        self.status = status

    # ---- 构造 -------------------------------------------------------

    @classmethod
    def attach(cls, runtime: Any,
               items: Sequence[RegionEventItem]) -> "RegionEventDebugPort":
        """绑定一批**显式事项**；全部校验通过才建端口。

        **不修改 runtime、不做任何支付**（PLAN 70①）。
        """
        # **89**：允许**零事项** —— 选牌轮本来没有事项可排，端口要能绑一个空队列，
        # 好让"玩家选牌 → 收齐 → 比较"这条链在不入队的情况下跑起来。
        # 非空路径的既有校验一字不变。
        if not items:
            # 空队列 + 空映射：端口可用，但没有事项可走（选牌轮就是这种）。
            return cls(runtime=runtime, items=(),
                       queue=EventQueue(pending=[]), mapping={})

        match_id = runtime.state.match_id
        digest = getattr(runtime.compiled, "authorDigest", None)
        seen: dict[str, RegionEventItem] = {}
        for item in items:
            if not isinstance(item.instance_id, str) or item.instance_id == "":
                raise BusinessFailure("BUSINESS-001", "event item needs a non-empty instance id")
            if item.instance_id in seen:
                raise BusinessFailure(
                    "BUSINESS-001",
                    f"duplicate event instance id {item.instance_id}")
            if item.match_id != match_id:
                raise BusinessFailure(
                    "BUSINESS-001",
                    f"event item {item.instance_id} belongs to match {item.match_id}, "
                    f"not {match_id}")
            if digest is not None and item.plan.author_digest != str(digest):
                raise BusinessFailure(
                    "BUSINESS-001",
                    f"event item {item.instance_id} was built from author digest "
                    f"{item.plan.author_digest!r}, not the runtime's {digest!r}")
            seen[item.instance_id] = item

        # **保存稳定列表顺序**；队列里放的是**事项 id**（不是 event 定义 id）
        ordered = tuple(items)
        queue = EventQueue(pending=[item.instance_id for item in ordered])
        return cls(runtime=runtime, items=ordered, queue=queue, mapping=seen)

    # ---- 查询 -------------------------------------------------------

    @property
    def pending_events(self) -> tuple[str, ...]:
        """待处理**事项 id** 的稳定次序。"""
        return tuple(self.queue.pending)

    @property
    def done(self) -> bool:
        return self.status == "completed"

    def item(self, instance_id: str) -> RegionEventItem | None:
        return self._by_id.get(instance_id)

    # ---- 断点 -------------------------------------------------------

    def pause_at(self, *event_ids: str) -> None:
        """按**事件定义 id** 设断点（PLAN 70④）。"""
        self.breakpoints.update(event_ids)

    def clear_breakpoints(self) -> None:
        self.breakpoints.clear()

    # ---- 步进 -------------------------------------------------------

    def _check_item(self, item: RegionEventItem) -> str | None:
        """执行前核五项（PLAN 70②）；失效返回**具名原因**，此刻**零支付**。"""
        plan = item.plan
        if item.match_id != self.runtime.state.match_id:
            return f"event item {item.instance_id} belongs to another match"
        digest = getattr(self.runtime.compiled, "authorDigest", None)
        if digest is not None and plan.author_digest != str(digest):
            return (f"event item {item.instance_id} was built from another author digest")
        flow_id = plan.flow_id
        if flow_id not in self.runtime.flow_states:
            return f"unknown flow: {flow_id}"
        if hasattr(self.runtime, "is_active_flow") and not self.runtime.is_active_flow(flow_id):
            return f"flow {flow_id} is suspended or finished"
        live = self.runtime.flow_instance_ids.get(flow_id)
        if not live:
            return f"flow {flow_id} has no live instance"
        if item.source_instance != live:
            return (f"source instance {item.source_instance} is not the live instance "
                    f"{live} of flow {flow_id}")
        if self.runtime.flow_states.get(flow_id) != plan.source_state:
            return (f"flow {flow_id} is in state {self.runtime.flow_states.get(flow_id)}, "
                    f"not the planned source {plan.source_state}")
        lifecycle = getattr(self.runtime.state, "lifecycle", None)
        if lifecycle == "ended":
            return "match lifecycle is ended"
        return None

    def step(self, *, pause_after_payment=False) -> RegionEventTrace:
        """执行**下一个显式事项**：支付、结果、末尾跳转一次做完，然后停下。

        **89**：队列为空时（选牌轮：没有事项可排）**不崩** —— 返回一条
        `held` 轨迹，如实说明"没有事项可走"。原来会走到
        `queue.start_next()` 抛错，让"选牌轮点一下"变成程序异常。
        """
        if not self.queue.pending and self.queue.active is None:
            self._note_status()
            return RegionEventTrace(
                instance_id="", event_id="", phase="held",
                segment_status="idle", facts=(),
                diagnostic={"segment": "precheck", "code": "NO-ITEMS",
                            "reason": "本会话没有待执行事项（选牌轮由玩家输入推进）"},
                before_revision=self.runtime.revision,
                after_revision=self.runtime.revision,
                pending_after=0)
        if getattr(self.runtime, "awaits_input_lock", lambda: False)():
            raise BusinessFailure("BUSINESS-001", "请先收齐并锁定本轮输入")
        from . import response_windows
        paid = getattr(self.runtime, "paid_cursor", None)
        if paid and self.queue.pending[:1] != [paid["item"]]:
            raise BusinessFailure("BUSINESS-001", "已支付的原事项不在队首")
        if self.queue.pending and not paid and not response_windows.pending(self.runtime):
            key = self.queue.pending[0]
            source = self.item(key)
            binding = getattr(self.runtime, "input_binding", None) or {}
            batch = getattr(self.runtime, "input_round", None)
            if (source and batch and not batch.locked and binding.get("instanceId") == source.source_instance
                    and response_windows.rule(self.runtime, source.plan.event_id)
                    and self.runtime._card_choice_declaration()
                    and (not batch.responses or key in self.runtime.responses.get("released", {}))):
                return RegionEventTrace(key, source.plan.event_id, "held", "card_selection",
                    before_revision=self.runtime.revision, after_revision=self.runtime.revision,
                    pending_after=len(self.queue.pending))
        if not paid and response_windows.should_pause(self):
            response_windows.suspend(self)
            row = response_windows.pending(self.runtime)
            return RegionEventTrace(row["itemId"], row["eventId"], "held", "response",
                                    before_revision=self.runtime.revision, after_revision=self.runtime.revision,
                                    pending_after=len(self.queue.pending))
        if self.queue.pending:
            next_item = self.item(self.queue.pending[0])
            if next_item and next_item.actor_id is None and any(
                    isinstance(value, Mapping) and "$source" in value
                    for call in (*next_item.plan.payment_calls, *next_item.plan.result_calls)
                    for value in call.params.values()):
                raise BusinessFailure("BUSINESS-001", "这个动作需要玩家身份，请从「代玩家操作」提交")
        instance_id = self.queue.start_next()      # active 未结清时会拒绝
        item = self._by_id.get(instance_id)
        if item is None:                            # pragma: no cover - attach 已保证
            self.queue.complete()
            raise BusinessFailure("BUSINESS-001", f"unknown event item {instance_id}")

        plan = item.plan
        problem = self._check_item(item)
        deferred = getattr(self.runtime, "deferred_actions", {}).get(instance_id)
        released = getattr(self.runtime, "responses", {}).get("released", {}).get(instance_id)
        if released == "cancel":
            problem = "响应已阻止该动作"
        if deferred and not paid:
            request = response_windows.resumed_request(self.runtime, deferred, instance_id)
            problem = problem or self.runtime._validate_new_request(request)
        if problem is not None:
            # **失效事项具名失败且零支付**
            self.queue.complete()
            self._note_status()
            entry = RegionEventTrace(
                instance_id=instance_id, event_id=plan.event_id, phase="failed",
                segment_status="invalid", facts=(),
                diagnostic={"segment": "precheck", "code": "BUSINESS-001",
                            "reason": problem},
                before_revision=self.runtime.revision,
                after_revision=self.runtime.revision,
                pending_after=len(self.queue.pending))
            if deferred:
                self.runtime.finish_action(entry)
            self.trace.append(entry)
            return entry

        # **298**：`step` **不判订阅资格**。
        #
        # 我一度在这里加了 trigger 校验（"四条入口要一致"）——那是错的：
        # `step` 执行的是**显式排队的事项**（`attach` 已校验 match/digest/实例/计划），
        # 作者明确要求执行它；而订阅资格是**系统自己挑候选**时的规则，
        # 归 `run_event_batch` 与 `_settle_after_compare` 管。
        #
        # 强加在这里的代价实测过：检查点 7 条用例 ERROR、调度器 5 条红
        # （`quiescent` 而非 `budget_pause`），因为真实夹具用**自引用触发**
        # （`trigger.eventId == 自己`）表达"本段提交后可再触发"。
        try:
            # **298**：末尾结束控制与普通结果调用分开传。
            #
            # 「普通结果调用只取其前缀」：末项那条 `M.END` 由 `match_end_call` 执行，
            # 不进 `_plan_all`（它不改 state），也**只执行一次**。
            end_call = getattr(plan, "match_end_call", None)
            plain_results = tuple(
                call for call in plan.result_calls
                if getattr(call, "method_id", "") != "M.END")
            # 结算事件没有 target_state（`""`）：有结束控制时不传 result_control，
            # 否则 `enter_state("")` 会失败 —— 结束由 `finish_match` 负责。
            control = None
            action = getattr(plan, "flow_control_call", None)
            if action is not None:
                control = RegionFlowControl(plan.flow_id, item.source_instance, "", action)
            elif end_call is None and plan.target_state:
                control = RegionFlowControl(
                    flow_id=plan.flow_id,
                    source_instance=item.source_instance,
                    target_state=plan.target_state)
            result = execute_region_segments(
                self.runtime, plan.payment_calls, plain_results,
                result_control=control,
                match_end_call=end_call,
                pause_after_payment=pause_after_payment,
                # **82**：记录上下文来自**已核实的**事项与计划（不接受 HTTP 伪造输入）：
                # item.match_id / plan.author_digest / item.instance_id /
                # plan.event_id / plan.flow_id / item.source_instance
                record_context=RegionRecordContext(
                    match_id=item.match_id,
                    author_digest=plan.author_digest,
                    item_id=item.instance_id,
                    event_id=plan.event_id,
                    flow_id=plan.flow_id,
                    source_instance=item.source_instance, actor_id=item.actor_id))
        except BaseException:
            # **未知程序异常原样抛出**，保 `active` 及已提交支付，标端口 error
            self.status = "error"
            raise

        if result.status == "payment_pause":
            self.queue.complete()
            self.queue.pending.insert(0, instance_id)
            return RegionEventTrace(instance_id, plan.event_id, "held", "payment_pause",
                facts=result.facts, before_revision=result.beforeRevision, after_revision=result.afterRevision,
                pending_after=len(self.queue.pending))
        if paid:
            self.runtime.paid_cursor = {}
        # 段状态三种都是**本受限执行事项的已知终态**；结束 active 后才能启动下一项
        self.queue.complete()
        if getattr(self.runtime.state, "ending", None):
            self.queue.pending.clear()
        window = response_windows.pending(self.runtime)
        if window and window["itemId"] == instance_id and window.get("timing") == "after":
            window["saved"] = list(self.queue.pending)
        self._note_status()
        phase = "completed" if result.status == "segments_completed" else "failed"
        entry = RegionEventTrace(
            instance_id=instance_id,
            event_id=plan.event_id,
            phase=phase,
            segment_status=result.status,
            facts=tuple(result.facts),
            diagnostic=result.diagnostic,
            before_revision=result.beforeRevision,
            after_revision=result.afterRevision,
            pending_after=len(self.queue.pending),
        )
        if deferred:
            self.runtime.finish_action(entry)
            self.retire_source(item.source_instance)
        self.trace.append(entry)
        return entry

    def retire_submission(self, instance_id: str, event_id: str) -> None:
        """同一状态只消费对应的一条手动调试项，保留其他事项和裁决结果。"""
        if getattr(self.runtime.state, "ending", None):
            self.queue.pending.clear()
            self._note_status()
            return
        if instance_id not in self.runtime.flow_instance_ids.values():
            self.retire_source(instance_id)
            return
        for key in self.queue.pending:
            item = self._by_id[key]
            if not item.awarded and item.source_instance == instance_id and item.plan.event_id == event_id:
                self.queue.pending.remove(key)
                self._note_status()
                break

    def retire_source(self, instance_id: str) -> None:
        """玩家提交推进流程后，移走旧状态尚未执行的事项，保留历史记录。"""
        if not instance_id or instance_id in self.runtime.flow_instance_ids.values():
            return
        self.queue.pending[:] = [key for key in self.queue.pending
                                 if self._by_id[key].source_instance != instance_id]
        self._note_status()

    def _note_status(self) -> None:
        """队列处理完就是 `completed` —— **只表示此显式队列处理完**。"""
        if not self.queue.pending:
            self.status = "completed"

    def run(self) -> list[RegionEventTrace]:
        """连续执行到**下一个事项的事件定义命中断点**；命中时该事项仍待执行。

        R172-ACTIVE01：**在检查 pending / 断点之前**先核 `active` ——
        否则"程序异常留下未结清事项"会被下一项的断点（或空 pending）掩盖成
        `paused-at-breakpoint` / 空返回，让人以为队列只是暂停了。
        """
        # 沿 `EventQueue.start_next` 的**既有约束**：未结清就不能推进。
        # **不清 active、不自动重试、不重新入队、不新增恢复机制。**
        if self.queue.active is not None:
            raise BusinessFailure(
                "RUNTIME-004",
                f"active event {self.queue.active} not complete")

        executed: list[RegionEventTrace] = []
        while self.queue.pending:
            next_id = self.queue.pending[0]
            item = self._by_id.get(next_id)
            if item is not None and item.plan.event_id in self.breakpoints:
                self.status = "paused-at-breakpoint"
                return executed
            entry = self.step()
            if entry.phase == "held":
                break
            executed.append(entry)
        return executed
