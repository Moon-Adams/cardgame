"""对局结束与封存序列（P4，TASK-10/11 后续：end 固定与最终封存的可运行形态）。

程序计划第 10 节的“工作封口 / end 固定 / 最终封存”在实现上一直只是字段与单点方法，没有一条
可运行、可核对的顺序。本模块把既有原语（寄存账、终结工作单、宿主生命周期）按固定顺序串起来：

    释放寄存 → 结清终结工作单 → 宿主结束 → 封存标记

语义（B 决定，记入 docs/15）：
- `finish_match(host, steps)` 接收宿主状态与终结工作单步骤，返回新的宿主状态；
- **先释放全部寄存**：`EscrowLedger` 里每个类型调用 `release_kind`，结果按类型排序，便于核对；
- **再结清工作单**：`Termination.begin(steps)` 后逐项 `run_next`，全部完成才 `finish`（`end` 恰一次）；
- **然后宿主结束**：`HostLifecycle.end()`（二次调用仍拒绝）；
- **最后写封存标记**：在 `Marks` 上给对局实体挂 `sealed`，便于后续读取“已封存”；
- 任一步抛错则异常上抛、**不返回部分状态**（不可变值对象保证外部看不到半成品）。

范围边界：本序列只编排既有原语，不定义具体终结动作的业务含义；把它接到事件队列/服务端仍是后续。
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Sequence

from rules_v1.domain.errors import BusinessFailure
from rules_v1.runtime.host_runtime import (
    EscrowEntry, HostLifecycle, HostState, Marks,
)

SEAL_MARK = "sealed"


@dataclass(frozen=True)
class FinishOutcome:
    """结束序列的结果：新宿主状态与被释放的寄存项（按类型、按 id 排序）。"""
    host: HostState
    released: tuple[tuple[str, tuple[str, ...]], ...]


def finish_match(host: HostState, steps: Sequence[str],
                 seal_target: str | None = None) -> FinishOutcome:
    """按“释放寄存 → 结清工作单 → 宿主结束 → 封存标记”的顺序结束对局。"""
    if not steps:
        raise BusinessFailure("BUSINESS-001", "termination worklist required")
    if any(not str(step).strip() for step in steps):
        raise BusinessFailure("BUSINESS-001", "termination step name required")
    if len(set(steps)) != len(steps):
        raise BusinessFailure("BUSINESS-001", "termination steps must be unique")

    # 1) 释放全部寄存（按类型排序，结果可核对）
    ledger = host.escrow
    released: list[tuple[str, tuple[str, ...]]] = []
    for kind in sorted({entry.kind for entry in ledger.entries.values()}):
        ledger, entries = ledger.release_kind(kind)
        released.append((kind, tuple(sorted(e.escrow_id for e in entries))))

    # 2) 结清终结工作单（逐项一次，全部完成后 end 恰一次）
    termination = host.termination.begin(tuple(steps))
    while not termination.is_complete():
        termination, _ = termination.run_next()
    termination = termination.finish()

    # 3) 宿主结束（二次调用会拒绝）
    lifecycle = host.lifecycle.end()

    # 4) 封存标记
    marks: Marks = host.marks
    target = seal_target or host.lifecycle.match_id
    marks = marks.grant(target, SEAL_MARK)

    return FinishOutcome(
        host=replace(host, escrow=ledger, termination=termination,
                     lifecycle=lifecycle, marks=marks),
        released=tuple(released),
    )


__all__ = ["host_ownership_problem", "SEAL_MARK", "FinishOutcome", "finish_match"]

def host_ownership_problem(host: Any, match_id: str) -> str | None:
    """这个宿主能不能被本局结束；能就回 `None`，不能回**具名原因**。

    **QA-SETTLE-END01**：这个判定原来只写在 `MatchRuntime._method_match_end`
    里，而结果段（`execute_region_segments`）走的是另一条调用 ——
    于是**注入异局宿主时，结果段照样把外局结束了**。

    归属判定只该有一处，两条路径都调它。
    """
    if host is None:
        return ("本局没有宿主：M.END 需要会话提供 HostState（match_id 归属本局）")
    host_match = getattr(getattr(host, "lifecycle", None), "match_id", None)
    if str(host_match or "") != str(match_id or ""):
        return (f"宿主不属于本局：host.match_id={host_match!r}，"
                f"本局={match_id!r}；结束本局只能结束本局自己的宿主")
    return None
