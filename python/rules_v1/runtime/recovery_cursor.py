"""业务恢复游标（P3/P4，TASK-10/11 后续第一片）。

Codex round10 指出：`recovery.py` 的 8 个注入位置只证明单个事务的回滚，**不等于**程序计划第 10 节的
八个业务断点。本模块开始补业务链的第一段：让一次请求在“输入 → 裁决 → 支付 → 结果控制 → 封存”
上有一个可持久化的**运行游标**，并保证**已提交的支付在后续结果失败时不被重复支付**。

语义（B 决定，记入 docs/15）：
- 阶段顺序固定为 `input → adjudication → payment → result_control → sealed`；`advance` 只允许前进，
  回退或跳级明确拒绝。
- `paid` 一旦为真不会再被清除：`remaining()` 在已付时**跳过 payment**，因此恢复计划不会重付。
- 结果失败时 `mark_failed()` 保留 `paid` 与当前阶段，`remaining()` 给出“结果控制 + 封存”（重试结果，
  不重付）。
- 游标与对局快照同事务提交（复用 `commit_segment`），`recover_cursor` 只读已提交内容。

范围边界：本片只做游标与其持久化；把它接到事件队列/执行器的自动推进、以及其余业务断点
（工作封口、end 固定、最终封存的实际运行）仍属后续。
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Callable, Mapping, Sequence

from rules_v1.domain.errors import BusinessFailure
from rules_v1.model.instance import MatchState
from rules_v1.runtime.recovery import commit_segment
from rules_v1.runtime.store import SQLiteStore

STAGES: tuple[str, ...] = ("input", "adjudication", "payment", "result_control", "sealed")
#: 尚未完成任何阶段（新请求的初始位置）
NOT_STARTED = ""


@dataclass(frozen=True)
class RecoveryCursor:
    """一次请求在业务链上的位置；`paid` 表示支付段已提交。"""
    request_id: str
    stage: str = NOT_STARTED
    paid: bool = False
    failed: bool = False

    def __post_init__(self) -> None:
        if not self.request_id:
            raise BusinessFailure("BUSINESS-001", "cursor request id required")
        if self.stage != NOT_STARTED and self.stage not in STAGES:
            raise BusinessFailure("BUSINESS-001", f"unknown stage {self.stage}")

    @property
    def index(self) -> int:
        """已完成的最后一个阶段下标；尚未开始时为 -1。"""
        return -1 if self.stage == NOT_STARTED else STAGES.index(self.stage)

    def advance(self, to: str) -> "RecoveryCursor":
        """前进到 `to`；只允许相邻前进一步，回退与跳级拒绝。"""
        if to not in STAGES:
            raise BusinessFailure("BUSINESS-001", f"unknown stage {to}")
        if STAGES.index(to) != self.index + 1:
            raise BusinessFailure(
                "BUSINESS-001", f"cannot advance from {self.stage} to {to}")
        return replace(self, stage=to, failed=False)

    def mark_paid(self) -> "RecoveryCursor":
        """记录支付段已提交；此后不再重付。"""
        return replace(self, paid=True)

    def mark_failed(self) -> "RecoveryCursor":
        """结果失败：保留阶段与已付状态，等待重试结果段。"""
        return replace(self, failed=True)

    def remaining(self) -> tuple[str, ...]:
        """从当前阶段之后继续要做的阶段；已付时跳过 payment。"""
        rest = STAGES[self.index + 1:]
        if self.paid:
            rest = tuple(stage for stage in rest if stage != "payment")
        return rest

    @property
    def can_retry_payment(self) -> bool:
        return not self.paid

    def to_payload(self) -> dict[str, object]:
        return {"requestId": self.request_id, "stage": self.stage,
                "paid": self.paid, "failed": self.failed}

    @classmethod
    def from_payload(cls, payload: Mapping[str, object]) -> "RecoveryCursor":
        if not isinstance(payload, Mapping):
            raise ValueError("cursor payload must be an object")
        try:
            return cls(request_id=str(payload["requestId"]),
                       stage=str(payload.get("stage", NOT_STARTED)),
                       paid=bool(payload.get("paid", False)),
                       failed=bool(payload.get("failed", False)))
        except KeyError as exc:
            raise ValueError(f"cursor payload missing {exc}") from exc


def commit_cursor(store: SQLiteStore, match_id: str, revision: int, state: MatchState,
                  cursor: RecoveryCursor, receipts: Sequence[tuple[str, str]] = (),
                  crash_at: str | None = None) -> bool:
    """游标与对局快照同事务提交（复用 commit_segment 的幂等与回滚语义）。"""
    return commit_segment(store, match_id, revision, state,
                          extras={"cursor": cursor.to_payload()},
                          receipts=receipts, crash_at=crash_at)


def recover_cursor(store: SQLiteStore, match_id: str) -> RecoveryCursor | None:
    """读取最新已提交的游标；无提交或缺该载荷时返回 None。"""
    extras = store.load_extras(match_id)
    if not extras or "cursor" not in extras:
        return None
    return RecoveryCursor.from_payload(extras["cursor"])


@dataclass(frozen=True)
class StageOutcome:
    """阶段驱动结果：新状态、最终游标与本次实际执行的阶段。"""
    state: MatchState
    cursor: RecoveryCursor
    executed: tuple[str, ...]


StageAction = Callable[[MatchState, "RecoveryCursor"], MatchState]


def run_cursor(state: MatchState, cursor: RecoveryCursor,
               actions: Mapping[str, StageAction]) -> StageOutcome:
    """按 `cursor.remaining()` 顺序驱动各阶段动作（业务恢复链的可执行部分）。

    - 只执行 `remaining()` 列出的阶段：已付时**不会**再执行 payment。
    - payment 阶段成功后立即 `mark_paid()`；此后即使结果失败也不会重付。
    - `result_control` 失败：保留支付与阶段，返回 `failed=True` 的结果（调用方可重试结果段）。
    - 其他阶段失败：异常原样抛出且游标不变（调用方仍持有旧游标）。
    - 已 `sealed` 时不做任何事，`executed` 为空。
    """
    current = cursor
    moved = state
    executed: list[str] = []
    for stage in cursor.remaining():
        if stage == "sealed":
            # 封存是标记阶段，不需要动作
            current = current.advance("sealed")
            executed.append(stage)
            continue
        action = actions.get(stage)
        if action is None:
            raise BusinessFailure("BUSINESS-001", f"no action for stage {stage}")
        try:
            moved = action(moved, current)
        except BusinessFailure as failure:
            if stage == "result_control":
                # 结果失败：保留已付支付，停在结果段等待重试
                return StageOutcome(moved, current.mark_failed(), tuple(executed))
            raise failure
        executed.append(stage)
        current = current.advance(stage)
        if stage == "payment":
            current = current.mark_paid()
    return StageOutcome(moved, current, tuple(executed))


__all__ = ["STAGES", "RecoveryCursor", "StageOutcome", "run_cursor",
           "commit_cursor", "recover_cursor"]
