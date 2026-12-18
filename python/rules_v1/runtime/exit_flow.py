"""EC-04 第 2 条：把正常出口的候选接进真实竞争链。

语义依据 `新规则书/编辑器能力/02-流程编排与执行语义.md` §3/§4：

- 恰有一个出口为真 → 形成该出口的**候选**，优先级固定 5，**仍参与既定竞争**；
- **形成候选不等于已跳转**：跳转由获选控制提交时执行，本模块只产出候选并调用既有
  `competition.freeze_and_select`，不直接改状态；
- 多真或任一出口出错 → **本次不予竞争**（暂停处理），不挑一个继续；
- 竞争落选的事件/出口按既定规则落选，由调用方读取 `execution_order`。

本模块不修改游戏状态、不扣费、不跳转，只做"出口裁决 → 候选 → 竞争"的接线。
"""
from __future__ import annotations

from dataclasses import dataclass

from rules_v1.model.expression import ExpressionGraph
from rules_v1.domain.errors import BusinessFailure
from rules_v1.runtime.competition import Candidate, CompetitionBatch, freeze_and_select
from rules_v1.runtime.exit_eval import ExitOutcome, Snapshot, evaluate_exits

#: 出口候选的固定优先级（02 §3：优先级固定为 5）
EXIT_PRIORITY = 5


@dataclass(frozen=True)
class ExitBatch:
    """一次出口判定的处理结果。"""

    kind: str                                  # awarded / held / paused
    outcome: ExitOutcome
    batch: CompetitionBatch | None = None
    exit_id: str | None = None                 # 本次判定的出口 id

    @property
    def selected(self) -> tuple[str, ...]:
        """**完整获选集合**（按获选顺序）。

        竞争会选中多个相容候选，不能只看第一项——只看首项会漏执行相容的出口（R26-02 第 4 条）。
        """
        if self.batch is None:
            return ()
        return tuple(item.get("selected", "") for item in self.batch.decisions
                     if item.get("selected"))

    @property
    def winner(self) -> str | None:
        """获选顺序的第一项（诊断用；执行判定请用 `selected`）。"""
        selected = self.selected
        return selected[0] if selected else None

    @property
    def exit_selected(self) -> bool:
        """本出口是否在获选集合中——只有此时才允许它引起跳转。"""
        return self.exit_id is not None and self.exit_id in self.selected


def _decision_key(exit_id: str, flow: str, state: str) -> str:
    """判定事项的稳定标识：同一实状态实例的同一判定事项。"""
    return f"exit:{flow}:{state}:{exit_id}"


def exit_candidates(outcome: ExitOutcome, graph: ExpressionGraph,
                    source_instance: str = "") -> tuple[Candidate, ...]:
    """把出口裁决结果转成竞争候选（R26-02b）。

    只有 `candidate` 会形成候选；`conflict` 与 `error` 都**不进入竞争**。

    **源实状态实例同时进入依赖集合与退出范围**：本次跳转依赖并结束该实例，
    因此依赖同一实例的事件会与它冲突。目标实状态是**单独的控制参数**，
    不作为已退出源实例的身份参与竞争。

    未提供源实例时**不构造候选**——不能用合成键（如 `_decision_key`）冒充实例身份。
    """
    if outcome.kind != "candidate" or outcome.candidate is None:
        return ()
    if not source_instance:
        # 缺失上下文不能静默停留：调用方无法区分「正常等待」与「没传实例」（R27-02b）
        raise BusinessFailure(
            "BUSINESS-001",
            "exit candidate needs the source state instance; "
            "an empty source_instance cannot be treated as a normal hold")
    chosen = outcome.candidate
    scope = frozenset({source_instance})
    return (
        Candidate(
            id=chosen.exit_id,
            depends=scope,
            exits=scope,
            priority=chosen.priority or EXIT_PRIORITY,
        ),
    )


def run_exit_flow(graph: ExpressionGraph, snapshot: Snapshot,
                  snapshot_revision: int = 0,
                  others: tuple[Candidate, ...] = (),
                  source_instance: str = "") -> ExitBatch:
    """出口裁决 → 候选 → 与其它候选一起参与既有竞争。

    `others` 把事件或其它出口候选并入同一批；`source_instance` 是当前实状态实例，
    作为本次跳转的退出范围（见 `exit_candidates`）。
    """
    outcome = evaluate_exits(graph, snapshot)
    if outcome.kind in ("error", "conflict"):
        return ExitBatch(kind="paused", outcome=outcome)
    if outcome.kind == "hold":
        return ExitBatch(kind="held", outcome=outcome)

    chosen = outcome.candidate
    exit_id = chosen.exit_id if chosen else None
    if chosen is not None and not source_instance:
        raise BusinessFailure(
            "BUSINESS-001",
            "run_exit_flow needs source_instance for a reached exit; "
            "pass the current state instance explicitly")
    candidates = tuple(others) + exit_candidates(outcome, graph, source_instance)
    if not candidates:
        return ExitBatch(kind="held", outcome=outcome, exit_id=exit_id)
    batch = freeze_and_select(candidates, snapshot_revision)
    return ExitBatch(kind="awarded", outcome=outcome, batch=batch, exit_id=exit_id)


__all__ = ["EXIT_PRIORITY", "ExitBatch", "exit_candidates", "run_exit_flow"]
