"""可持久化的提交驱动（P3/P4，业务恢复链第三片）。

`run_cursor` 能按游标执行阶段，但**执行与落盘仍是两件事**：调用方忘记提交，重启后就丢进度；
支付成功后崩溃却未落盘，重试就会重付。本模块把“执行 + 同事务落盘”合成一个入口：

- `run_and_persist(...)`：先跑阶段，再在**同一事务**写入对局快照与游标（复用 `commit_segment`）；
- 成功或“结果失败但已付”都落盘——后者正是重启后**不重付**的依据；
- 支付阶段失败则不落盘（旧游标不变），异常原样上抛；
- 落盘失败同样上抛，绝不返回“已完成”。

范围边界：本模块只提供持久化驱动；把它接进 `MatchRuntime.execute_invocation` 的自动推进、
以及其余业务断点（工作封口、end 固定、最终封存）的实际运行仍属后续。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, Sequence

from rules_v1.model.instance import MatchState
from rules_v1.runtime.commit_parts import commit_state
from rules_v1.runtime.host_runtime import HostState
from rules_v1.runtime.recovery_cursor import (
    RecoveryCursor, StageAction, StageOutcome, run_cursor,
)
from rules_v1.runtime.store import SQLiteStore


@dataclass(frozen=True)
class DurableSubmission:
    """持久化驱动结果：阶段结果 + 是否已落盘 + 落盘的 revision。"""
    outcome: StageOutcome
    persisted: bool
    revision: int | None


def run_and_persist(store: SQLiteStore, match_id: str, revision: int, state: MatchState,
                    cursor: RecoveryCursor, actions: Mapping[str, StageAction],
                    receipts: Sequence[tuple[str, str]] = (),
                    crash_at: str | None = None,
                    host: HostState | None = None) -> DurableSubmission:
    """执行阶段并在同一事务落盘快照与游标；支付失败不落盘。

    传入 `host` 时改用 `commit_state`，把宿主状态与游标合并进**同一 extras** 一次提交，
    避免两者同 revision 互相覆盖（见 `runtime/commit_parts.py`）。
    """
    outcome = run_cursor(state, cursor, actions)
    changed = outcome.cursor != cursor or outcome.state is not state
    if not changed:
        # 已封存等“没有可执行阶段”的情形：不产生新的提交
        return DurableSubmission(outcome=outcome, persisted=False, revision=None)
    # R12-01：只有数据库真的写入新版本，才报告本次已提交
    committed = commit_state(store, match_id, revision, outcome.state, host=host,
                             cursor=outcome.cursor, receipts=receipts, crash_at=crash_at)
    return DurableSubmission(outcome=outcome, persisted=committed,
                             revision=revision if committed else None)


__all__ = ["DurableSubmission", "run_and_persist"]
