"""支付/结果分段执行（P3）：支付段与结果段分别提交；结果失败保留已提交支付并回滚结果。

结果段在独立工作区（workspace）上规划，只有整段成功才由 commit_fn 发布到实际状态；
失败则工作区丢弃，结果数据不发布。支付段直接提交，结果失败仍保留。

原子性边界（QA-R3-14）：commit_fn 的发布必须是原子的——一次事务成功后状态、索引、随机、
事实和下一位置才对外可见。内存实现无法自动回滚 commit_fn 就地修改的外部状态，故提供
rollback_fn 作为故障注入回滚接口；真正的原子发布由权威事务适配器（SQLite，TASK-10/16）
保证，属于未执行项。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

from rules_v1.domain.errors import BusinessFailure


@dataclass
class SegmentExecutor:
    """一次完整事件的段编排（工作区模式）。"""
    payment_committed: bool = False
    result_committed: bool = False
    facts: list[Any] = field(default_factory=list)
    workspace: dict[str, Any] = field(default_factory=dict)

    def execute(self, payment_fn: Callable[[], None],
                result_fn: Callable[[dict[str, Any]], None],
                commit_fn: Callable[[dict[str, Any]], None] | None = None,
                rollback_fn: Callable[[], None] | None = None) -> None:
        """先提交支付段；结果段在工作区规划，成功后 commit_fn 原子发布；失败回滚。

        commit_fn 发布后若抛 BusinessFailure，调用 rollback_fn 恢复已发布结果数据
        （QA-R3-14：不能以清空工作区代替回滚已发布数据）。
        """
        payment_fn()
        self.payment_committed = True
        self.facts.append({"kind": "payment_committed"})
        try:
            result_fn(self.workspace)
            if commit_fn is not None:
                commit_fn(self.workspace)
            self.result_committed = True
            self.facts.append({"kind": "result_committed"})
        except BusinessFailure:
            self.workspace.clear()
            if rollback_fn is not None:
                rollback_fn()
            raise


__all__ = ["SegmentExecutor"]
