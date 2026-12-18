"""通用计分与排名（P5/P6，TASK-15 第二批）。

六包里大富翁（资产）、斗地主（倍数结算）、立直麻将（点数）都需要同一件事：给玩家记整数分
并能稳定排名。本模块只提供**通用记账与排名**，不含任何具体规则数值（分值、倍数、点数表属
规则包，由 A 决定后在规则包层调用本模块）。

语义（B 决定，记入 docs/15）：
- 分数一律整数；`bool` 视为非法（避免 True/False 被当成 1/0 写进分数）。
- `add` 是纯函数，返回新 ScoreBoard；累加后总分 = 原总分 + 增量之和（守恒）。
- 排名用竞赛排名（1,2,2,4）：并列同名次，下一名次跳号；并列内部按玩家 id 升序，保证结果确定。
- 只读查询不修改账本。
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Mapping

from rules_v1.domain.errors import BusinessFailure


def _require_int(value: object, what: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool):
        raise BusinessFailure("BUSINESS-001", f"{what} must be an integer")
    return value


@dataclass(frozen=True)
class ScoreBoard:
    """玩家 → 整数分的账本。"""
    scores: Mapping[str, int] = field(default_factory=dict)

    def get(self, player: str) -> int:
        return int(self.scores.get(player, 0))

    def add(self, player: str, delta: int) -> "ScoreBoard":
        """给玩家加分（可为负）；返回新账本。"""
        _require_int(delta, "score delta")
        if not player:
            raise BusinessFailure("BUSINESS-001", "player required")
        updated = dict(self.scores)
        updated[player] = updated.get(player, 0) + delta
        return replace(self, scores=updated)

    def add_many(self, deltas: Mapping[str, int]) -> "ScoreBoard":
        """批量加分；任一非法增量整体拒绝。"""
        board = self
        for player, delta in deltas.items():
            board = board.add(player, delta)
        return board

    def total(self) -> int:
        return sum(int(v) for v in self.scores.values())

    def rank(self, descending: bool = True) -> tuple[tuple[int, str, int], ...]:
        """竞赛排名：返回 (名次, 玩家, 分数)；并列同名次，并列内按玩家 id 升序。"""
        ordered = sorted(self.scores.items(),
                         key=lambda item: (-item[1] if descending else item[1], item[0]))
        result: list[tuple[int, str, int]] = []
        previous_score: int | None = None
        previous_rank = 0
        for index, (player, score) in enumerate(ordered, start=1):
            if previous_score is not None and score == previous_score:
                rank = previous_rank
            else:
                rank = index
            result.append((rank, player, int(score)))
            previous_score = score
            previous_rank = rank
        return tuple(result)

    def top(self, count: int = 1, descending: bool = True) -> tuple[tuple[int, str, int], ...]:
        if count < 1:
            raise BusinessFailure("BUSINESS-001", "count must be positive")
        return self.rank(descending=descending)[:count]


__all__ = ["ScoreBoard"]
