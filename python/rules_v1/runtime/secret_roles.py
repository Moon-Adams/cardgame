"""秘密角色分配与披露（P4，TASK-17F 后续：角色分配与身份私有）。

能力账本里「角色分配与身份私有」一直是 `partial`：洗牌与私有字段都能用，但没有“分配—私有保存—
按需披露”的可复用结构，调用方各自拼容易出现“把私有身份直接放进投影”的事故。本模块补这一层：

语义（B 决定，记入 docs/15）：
- `assign_roles(rng, players, roles)`：按给定随机源洗牌后**一一分配**，玩家数与角色数必须相等且角色非空；
  同一随机源状态得到同一分配（可复现），不同玩家拿到不同角色引用；
- `SecretRoles.role_of(player)`：读取某玩家身份（**私有**，调用方不得投影）；
- `reveal(player)`：把某个玩家的身份标记为已披露（不可回退）；
- `public_payload()`：**唯一可投影**的视图——只包含已披露玩家的身份，未披露者不出现；
- `to_payload()`/`from_payload()`：完整状态（含未披露身份），只用于**持久化**，不能发给玩家。

范围边界：不定义角色含义与技能（属 A 的业务内容）；不做前端遮屏；不替代 `visibility` 的成员级隐藏。
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Mapping, Sequence

from rules_v1.domain.errors import BusinessFailure


@dataclass(frozen=True)
class RoleAssignment:
    """一名玩家的身份；`revealed` 表示已公开披露。"""
    player: str
    role: str
    revealed: bool = False


@dataclass(frozen=True)
class SecretRoles:
    """全部分配（含未披露身份）。"""
    assignments: tuple[RoleAssignment, ...] = ()

    def __post_init__(self) -> None:
        players = [item.player for item in self.assignments]
        if len(set(players)) != len(players):
            raise BusinessFailure("BUSINESS-001", "duplicate player in role assignment")

    def role_of(self, player: str) -> str:
        for item in self.assignments:
            if item.player == player:
                return item.role
        raise BusinessFailure("BUSINESS-001", f"no role assigned to {player}")

    def is_revealed(self, player: str) -> bool:
        for item in self.assignments:
            if item.player == player:
                return item.revealed
        raise BusinessFailure("BUSINESS-001", f"no role assigned to {player}")

    def reveal(self, player: str) -> "SecretRoles":
        """披露某玩家身份；未分配该玩家或重复披露都拒绝。"""
        updated: list[RoleAssignment] = []
        found = False
        for item in self.assignments:
            if item.player == player:
                if item.revealed:
                    raise BusinessFailure("BUSINESS-001", f"role of {player} already revealed")
                updated.append(replace(item, revealed=True))
                found = True
            else:
                updated.append(item)
        if not found:
            raise BusinessFailure("BUSINESS-001", f"no role assigned to {player}")
        return SecretRoles(tuple(updated))

    def public_payload(self) -> dict:
        """只含已披露身份——这是唯一可以投影给玩家的视图。"""
        return {"revealed": {item.player: item.role
                             for item in self.assignments if item.revealed}}

    def to_payload(self) -> dict:
        """完整状态（含私有身份），仅用于持久化。"""
        return {"assignments": [
            {"player": item.player, "role": item.role, "revealed": item.revealed}
            for item in self.assignments
        ]}

    @classmethod
    def from_payload(cls, payload: Mapping[str, object] | None) -> "SecretRoles":
        if payload is None:
            return cls()
        if not isinstance(payload, Mapping):
            raise ValueError("secret roles payload must be an object")
        raw = payload.get("assignments") or ()
        if not isinstance(raw, (list, tuple)):
            raise ValueError("secret roles assignments must be a list")
        try:
            assignments = tuple(
                RoleAssignment(str(item["player"]), str(item["role"]),
                               bool(item.get("revealed", False)))
                for item in raw)
        except (KeyError, TypeError) as exc:
            raise ValueError(f"invalid role assignment: {exc}") from exc
        return cls(assignments)


def assign_roles(rng, players: Sequence[str], roles: Sequence[str]) -> SecretRoles:
    """按给定随机源把 `roles` 一一分配给 `players`（可复现、无重复）。"""
    player_list = list(players)
    role_list = list(roles)
    if not player_list:
        raise BusinessFailure("BUSINESS-001", "no players to assign")
    if len(player_list) != len(role_list):
        raise BusinessFailure(
            "BUSINESS-001",
            f"players/roles count mismatch: {len(player_list)} != {len(role_list)}")
    if len(set(player_list)) != len(player_list):
        raise BusinessFailure("BUSINESS-001", "duplicate player")
    if any(not role for role in role_list):
        raise BusinessFailure("BUSINESS-001", "role name required")
    shuffled = list(role_list)
    rng.shuffle(shuffled)
    return SecretRoles(tuple(RoleAssignment(player, role)
                             for player, role in zip(player_list, shuffled)))


__all__ = ["RoleAssignment", "SecretRoles", "assign_roles"]
