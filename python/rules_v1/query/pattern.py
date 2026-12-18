"""牌型字典基础（P1）。

牌型识别返回多个解释（PatternInterpretation），每个解释含 pattern_id、匹配项、
分值及比较依据；多解释由合法玩家选择并复核比较依据（玩法高级查询在 TASK-15 补齐）。

构造约定（round15 边界补齐）：候选匹配必须是**这手牌的真实子集**，且每个匹配内部
不得重复使用同一成员——同一张牌不可能同时出现两次。`matches` 与 `scores` 长度必须
一致；原先用 `zip` 会在长度不齐时**静默丢弃**后面的解释，这里改为明确报错。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Sequence

from rules_v1.domain.errors import BusinessFailure


@dataclass(frozen=True)
class PatternInterpretation:
    pattern_id: str
    matches: tuple[Any, ...]   # 匹配的牌/元素
    score: int
    comparator: str            # 比较依据（如牌型等级、主牌值）


def interpret(hand: Sequence[Any], pattern_id: str, matches: Sequence[Sequence[Any]],
              scores: Sequence[int], comparator: str) -> list[PatternInterpretation]:
    """由给定的候选匹配构造多解释列表（每个候选一个解释）。

    校验（失败即抛 `BusinessFailure`，不返回半份结果）：
    - `pattern_id` 非空；
    - `matches` 与 `scores` 数量一致（不再静默截断）；
    - 每个匹配都在这手牌内，且匹配内部成员不重复。
    """
    if not pattern_id:
        raise BusinessFailure("BUSINESS-001", "pattern id required")
    if len(matches) != len(scores):
        raise BusinessFailure(
            "BUSINESS-001",
            f"matches/scores length mismatch: {len(matches)} vs {len(scores)}")
    available = list(hand)
    result: list[PatternInterpretation] = []
    for members, score in zip(matches, scores):
        chosen = list(members)
        if not chosen:
            raise BusinessFailure("BUSINESS-001",
                                  f"empty match for pattern {pattern_id}")
        if len(set(chosen)) != len(chosen):
            raise BusinessFailure("BUSINESS-001",
                                  f"duplicate member inside match for {pattern_id}")
        pool = list(available)
        for member in chosen:
            if member not in pool:
                raise BusinessFailure(
                    "BUSINESS-001",
                    f"match member {member!r} not in hand for {pattern_id}")
            pool.remove(member)
        result.append(PatternInterpretation(pattern_id=pattern_id,
                                            matches=tuple(chosen),
                                            score=score,
                                            comparator=comparator))
    return result


__all__ = ["PatternInterpretation", "interpret"]
