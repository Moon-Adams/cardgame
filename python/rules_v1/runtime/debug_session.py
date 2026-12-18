"""调试会话（P4，TASK-12 内核侧）：断点、事件级步进、继续与重新开局。

调试会话复用事件队列与段执行器：一次 `step` 只推进**一个完整事件**，随后暂停且下一个
事件仍在队列中；`run` 在下一个断点前停下（该事件保持待执行）；`restart` 用新的初始配置
产生新的测试对局标识，与正式游玩入口互不影响（两个会话各自独立的队列与跟踪）。

事实来源：支付/结果各段由 `SegmentExecutor` 记录 `facts`，因此结果段失败时跟踪里仍能看到
已提交的支付（“支付后结果失败显示原支付”）。

范围边界：只做内核侧调度与跟踪，不含 DOM/面板、来源定位 UI 与浏览器验证（E/TASK-12 界面部分）。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Mapping, Sequence

from rules_v1.domain import match as match_domain
from rules_v1.domain.errors import BusinessFailure
from rules_v1.model.instance import MatchState
from rules_v1.runtime.event_queue import EventQueue
from rules_v1.runtime.executor import SegmentExecutor


@dataclass(frozen=True)
class TraceEntry:
    """一条跟踪记录：事件、阶段、段事实与队列快照。"""
    seq: int
    event: str
    phase: str  # started / completed / failed / restarted
    facts: tuple[str, ...] = ()
    detail: Mapping[str, object] = field(default_factory=dict)


class DebugSession:
    """可暂停、可步进、可重新开局的调试会话（每个实例对应一个隔离的测试对局）。"""

    def __init__(self, match_id: str, state: MatchState, events: Sequence[str],
                 dispatch: Callable[[str], Sequence[str]]) -> None:
        self.base_match_id = match_id
        self.match_id = match_id
        # R10-03b：构造也走共享身份转换，保证会话/状态/区域身份一致
        self.state = match_domain.rebind_match_id(state, match_id)
        self.dispatch = dispatch
        self.queue = EventQueue(pending=list(events))
        self.executor = SegmentExecutor()
        self.breakpoints: set[str] = set()
        self.trace: list[TraceEntry] = []
        self.status = "idle"
        self.generation = 1
        self._seq = 0

    # ---- 断点与查询 -------------------------------------------------

    def pause_at(self, *event_ids: str) -> None:
        self.breakpoints.update(event_ids)

    def clear_breakpoints(self) -> None:
        self.breakpoints.clear()

    @property
    def next_event(self) -> str | None:
        return self.queue.pending[0] if self.queue.pending else None

    @property
    def pending_events(self) -> tuple[str, ...]:
        return tuple(self.queue.pending)

    def _record(self, event: str, phase: str, facts: tuple[str, ...] = (),
                detail: Mapping[str, object] | None = None) -> TraceEntry:
        self._seq += 1
        entry = TraceEntry(self._seq, event, phase, facts, dict(detail or {}))
        self.trace.append(entry)
        return entry

    # ---- 步进与继续 -------------------------------------------------

    def step(self) -> TraceEntry:
        """执行一个完整事件并暂停；`next_event` 随之推进。"""
        if self.status == "completed":
            raise BusinessFailure("RUNTIME-004", "debug session completed")
        event = self.queue.start_next()  # 有未结清事件时拒绝
        self._record(event, "started", detail={"pending": len(self.queue.pending)})
        # R10-03c：一次完整事件使用自己的执行上下文（工作区/提交标志/facts）
        self.executor = SegmentExecutor()
        try:
            derived = tuple(self.dispatch(event) or ())
        except BusinessFailure as failure:
            self.queue.complete()
            facts = tuple(str(f["kind"]) for f in self.executor.facts)
            entry = self._record(event, "failed", facts,
                                 {"reason": str(failure), "pending_after": len(self.queue.pending)})
            self.status = "completed" if not self.queue.pending else "idle"
            return entry
        self.queue.pending.extend(derived)
        self.queue.complete()
        facts = tuple(str(f["kind"]) for f in self.executor.facts)
        entry = self._record(event, "completed", facts,
                             {"derived": list(derived), "pending_after": len(self.queue.pending)})
        self.status = "completed" if not self.queue.pending else "idle"
        return entry

    def run(self) -> list[TraceEntry]:
        """连续执行直到队列为空或下一个事件命中断点；命中时该事件仍待执行。"""
        executed: list[TraceEntry] = []
        while self.queue.pending:
            if self.queue.pending[0] in self.breakpoints:
                self.status = "paused-at-breakpoint"
                self._record(self.queue.pending[0], "breakpoint",
                             detail={"pending": len(self.queue.pending)})
                return executed
            executed.append(self.step())
        return executed

    # ---- 重新开局 ---------------------------------------------------

    def restart(self, state: MatchState, events: Sequence[str],
                breakpoints: Sequence[str] = ()) -> str:
        """用新的初始配置开一个隔离的测试对局，返回新对局标识。

        R10-03b：先准备新身份与新状态，再一起赋值；转换失败时保留旧会话。
        """
        next_generation = self.generation + 1
        next_match_id = f"{self.base_match_id}#{next_generation}"
        rebound = match_domain.rebind_match_id(state, next_match_id)
        self.generation = next_generation
        self.match_id = next_match_id
        self.state = rebound
        self.queue = EventQueue(pending=list(events))
        self.executor = SegmentExecutor()
        self.breakpoints = set(breakpoints)
        self.status = "idle"
        self._record("-", "restarted", detail={
            "matchId": self.match_id, "generation": self.generation,
            "events": len(self.queue.pending)})
        return self.match_id


__all__ = ["TraceEntry", "DebugSession"]
