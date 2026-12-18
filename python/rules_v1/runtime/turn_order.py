"""同设备多玩家依次操作（hot-seat）：跨包通用的回合顺序机制。

**依据来源与限制**：本模块的「同设备多玩家依次操作」要求来自
`docs/12-delivery-plan.md` 的 17F 条目（ready 项），**不是**来自场景调研——
`新规则书/场景调研/` 中没有麻将与狼人杀的 G 场景条目。因此本模块只实现
「谁是当前玩家、如何轮到下一个、非当前玩家不得行动」这层**纯机制**，
不涉及任何一个包的具体规则、投票、出局或胜负判定。

机制要点：
- 回合顺序是**显式列表**，不是隐式集合遍历——否则并列或跳过时顺序不确定；
- `advance` 跳过「本回合不参与」的玩家（如 17B 全部棋子入狱），
  但**不改变**成员列表，跳过只影响本轮指针；
- 非当前玩家行动一律拒绝：hot-seat 的核心约束是同设备只有一个人能操作。

明确不在本模块：方向反转（17D 需要，但涉及规则）、连掷、投票、遗言与披露时点。
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Sequence

from rules_v1.domain.errors import BusinessFailure


@dataclass(frozen=True)
class TurnOrder:
    """固定顺序的回合指针。`members` 顺序即行动顺序。"""
    members: tuple[str, ...]
    current_index: int = 0
    round_number: int = 1

    def __post_init__(self) -> None:
        if not self.members:
            raise BusinessFailure("BUSINESS-001", "turn order needs members")
        if len(set(self.members)) != len(self.members):
            raise BusinessFailure("BUSINESS-001", "duplicate member in turn order")
        if not 0 <= self.current_index < len(self.members):
            raise BusinessFailure(
                "BUSINESS-001", f"current index out of range: {self.current_index}")

    @classmethod
    def start(cls, members: Sequence[str]) -> "TurnOrder":
        return cls(members=tuple(members))

    @property
    def current(self) -> str:
        return self.members[self.current_index]

    def require_current(self, player: str) -> None:
        """断言由当前玩家操作；hot-seat 下这是唯一可执行者。"""
        if player != self.current:
            raise BusinessFailure(
                "BUSINESS-001",
                f"not {player}'s turn (current is {self.current})")

    def advance(self, skipped: Sequence[str] = ()) -> "TurnOrder":
        """轮到下一个**未被跳过**的成员；跳过不改变成员列表。

        若所有成员都被跳过则拒绝——那不是「继续转圈」，而是本轮无法推进。
        """
        skip = set(skipped)
        for member in skip:
            if member not in self.members:
                raise BusinessFailure(
                    "BUSINESS-001", f"skip target {member} is not a member")
        if len(skip) >= len(self.members):
            raise BusinessFailure("BUSINESS-001", "every member is skipped")

        index = self.current_index
        rounds = self.round_number
        for _ in range(len(self.members)):
            index += 1
            if index >= len(self.members):
                index = 0
                rounds += 1
            if self.members[index] not in skip:
                return replace(self, current_index=index, round_number=rounds)
        raise BusinessFailure("BUSINESS-001", "no eligible member to advance to")


__all__ = ["TurnOrder"]
