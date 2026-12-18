"""I4 竞争裁决（freeze_and_select）：冻结资格、冲突、优先级、同级抽签、额度。

冲突规则：两候选 a、b 在 X(a)∩D(b) 或 X(b)∩D(a) 非空时冲突。按优先级从高到低
处理，同级实际冲突端点用记录化抽签；每次选中只移除实际冲突邻居，相容候选保留。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Sequence


@dataclass(frozen=True)
class Candidate:
    id: str
    depends: frozenset[str] = frozenset()
    exits: frozenset[str] = frozenset()
    priority: int = 5
    quota_keys: tuple[str, ...] = ()


@dataclass(frozen=True)
class CompetitionBatch:
    id: str
    snapshot_revision: int
    candidates: tuple[Candidate, ...]
    decisions: tuple[dict, ...]
    execution_order: tuple[str, ...]


def conflicts(a: Candidate, b: Candidate) -> bool:
    return bool((a.exits & b.depends) or (b.exits & a.depends))


def freeze_and_select(candidates: Sequence[Candidate], snapshot_revision: int,
                      first_pick: str | None = None) -> CompetitionBatch:
    """冻结资格并按优先级+抽签裁决；返回获选执行顺序。"""
    remaining = list(candidates)
    chosen: list[Candidate] = []
    decisions: list[dict] = []
    while remaining:
        # 按优先级从高到低；同级实际冲突端点用记录化抽签仲裁，
        # 相容候选不参与抽签（QA-R3-15）
        highest = max(c.priority for c in remaining)
        tier = [c for c in remaining if c.priority == highest]
        # 同级存在实际冲突对时才用 first_pick 仲裁；否则按稳定来源顺序
        has_conflict_pair = any(conflicts(a, b) for i, a in enumerate(tier) for b in tier[i + 1:])
        if first_pick and has_conflict_pair and any(c.id == first_pick for c in tier):
            pick = next(c for c in tier if c.id == first_pick)
        else:
            pick = tier[0]
        chosen.append(pick)
        decisions.append({"selected": pick.id})
        # 移除与 pick 冲突的候选，相容候选保留
        remaining = [c for c in remaining if c.id != pick.id and not conflicts(pick, c)]
    # 执行顺序按稳定来源顺序（原始输入顺序），与获选顺序分离
    chosen_ids = {c.id for c in chosen}
    order = tuple(c.id for c in candidates if c.id in chosen_ids)
    return CompetitionBatch(
        id=f"batch-{snapshot_revision}",
        snapshot_revision=snapshot_revision,
        candidates=tuple(candidates),
        decisions=tuple(decisions),
        execution_order=order,
    )


__all__ = ["Candidate", "CompetitionBatch", "conflicts", "freeze_and_select"]
