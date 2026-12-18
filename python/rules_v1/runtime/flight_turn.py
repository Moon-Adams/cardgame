"""17B 飞行棋首小片：多棋子、同格共存、入狱与取消续步。

业务依据：`docs/12-delivery-plan.md` 的 17B 条目与
`新规则书/场景调研/01-桌游场景调研与编辑器功能需求.md` 对 Ludo 类棋盘的通用要求。

**本模块只做机制**：多骰掷点由 `dice` 提供、路径推进由 `path_rules` 提供；
本模块补三件 `path_rules` 不管的事：

1. **多棋子**——每个玩家有多枚棋子，各自独立位置；
2. **同格多棋子共存**——本版**允许**同格共存，不做撞子送回（撞子属「待 A」）；
3. **入狱与取消续步**——入狱后该棋子暂停，且玩家本回合被跳过。

明确不在本片：超步回退、撞子送回、掷骰次数与连掷、终点判定（均属「待 A」）。
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Mapping, Sequence

from rules_v1.domain.errors import BusinessFailure
from rules_v1.runtime.path_rules import MapState


@dataclass(frozen=True)
class Token:
    """一枚棋子：所属玩家、当前地点、是否在狱中、是否已移出。"""
    token_id: str
    player: str
    location: str
    in_jail: bool = False
    finished: bool = False


@dataclass(frozen=True)
class Board:
    """棋子集合。同格多棋子是**合法**状态，因此不做唯一性校验。"""
    tokens: Mapping[str, Token] = field(default_factory=dict)

    def of_player(self, player: str) -> tuple[Token, ...]:
        return tuple(t for t in self.tokens.values() if t.player == player)

    def tokens_at(self, location: str) -> tuple[Token, ...]:
        """同格的**全部**棋子（可能来自不同玩家，本版允许共存）。"""
        return tuple(t for t in self.tokens.values() if t.location == location)


def add_token(board: Board, token: Token) -> Board:
    if token.token_id in board.tokens:
        raise BusinessFailure("BUSINESS-001",
                              f"token {token.token_id} already exists")
    if not token.player:
        raise BusinessFailure("BUSINESS-001", "token needs an owner")
    updated = dict(board.tokens)
    updated[token.token_id] = token
    return replace(board, tokens=updated)


def move_token(board: Board, map_state: MapState, token_id: str,
               steps: int, direction: str = "next") -> Board:
    """推进一枚棋子；**在狱中的棋子不能移动**。"""
    token = board.tokens.get(token_id)
    if token is None:
        raise BusinessFailure("BUSINESS-001", f"unknown token {token_id}")
    if token.in_jail:
        raise BusinessFailure("BUSINESS-001",
                              f"token {token_id} is in jail and cannot move")
    # R30-03：已移出棋盘的棋子不在场，不能再被推进
    if token.finished:
        raise BusinessFailure("BUSINESS-001",
                              f"token {token_id} has finished and cannot move")
    path = map_state.walk(token.location, direction, steps)
    destination = path[-1] if path else token.location
    updated = dict(board.tokens)
    # 同格共存：不检查目标是否已有其它棋子
    updated[token_id] = replace(token, location=destination)
    return replace(board, tokens=updated)


def send_to_jail(board: Board, token_id: str) -> Board:
    token = board.tokens.get(token_id)
    if token is None:
        raise BusinessFailure("BUSINESS-001", f"unknown token {token_id}")
    updated = dict(board.tokens)
    updated[token_id] = replace(token, in_jail=True)
    return replace(board, tokens=updated)


def release_from_jail(board: Board, token_id: str) -> Board:
    token = board.tokens.get(token_id)
    if token is None:
        raise BusinessFailure("BUSINESS-001", f"unknown token {token_id}")
    updated = dict(board.tokens)
    updated[token_id] = replace(token, in_jail=False)
    return replace(board, tokens=updated)


def player_is_skipped(board: Board, player: str) -> bool:
    """该玩家**全部**棋子都在狱中时本回合被跳过。

    只部分在狱中不跳过——这是「取消续步」的边界：入狱针对棋子，跳过针对回合。
    """
    tokens = board.of_player(player)
    if not tokens:
        raise BusinessFailure("BUSINESS-001", f"player {player} has no tokens")
    return all(token.in_jail for token in tokens)


def roll_and_move(board: Board, map_state: MapState, roll, token_id: str,
                  direction: str = "next") -> Board:
    """按骰点总数推进；玩家被跳过时不移动并返回原盘。"""
    token = board.tokens.get(token_id)
    if token is None:
        raise BusinessFailure("BUSINESS-001", f"unknown token {token_id}")
    if player_is_skipped(board, token.player):
        return board
    return move_token(board, map_state, token_id, int(roll.value), direction)


def finish_token(board: Board, map_state: MapState, token_id: str,
                 home_locations: Sequence[str]) -> Board:
    """把棋子**移出棋盘**（到达终点后的完成态）。

    依据 G10：「棋子全部进入内盘后可移出」「一方全部移出结束」。
    `home_locations` 是内盘/终点区域，由规则包给定——本模块不假定哪几格是终点。
    """
    token = board.tokens.get(token_id)
    if token is None:
        raise BusinessFailure("BUSINESS-001", f"unknown token {token_id}")
    if token.finished:
        raise BusinessFailure("BUSINESS-001", f"token {token_id} already finished")
    if token.in_jail:
        raise BusinessFailure("BUSINESS-001",
                              f"token {token_id} is in jail and cannot finish")
    if token.location not in set(home_locations):
        raise BusinessFailure(
            "BUSINESS-001",
            f"token {token_id} is at {token.location}, not in the home area")
    updated = dict(board.tokens)
    updated[token_id] = replace(token, finished=True)
    return replace(board, tokens=updated)


def has_won(board: Board, player: str) -> bool:
    """该玩家**全部**棋子都已移出即获胜（G10：一方全部移出结束）。"""
    tokens = board.of_player(player)
    if not tokens:
        raise BusinessFailure("BUSINESS-001", f"player {player} has no tokens")
    return all(token.finished for token in tokens)


def winner(board: Board) -> str | None:
    """返回已全数移出的玩家；无人达成返回 None。"""
    players = {token.player for token in board.tokens.values()}
    won = [player for player in sorted(players) if has_won(board, player)]
    if len(won) > 1:
        raise BusinessFailure("BUSINESS-001", "multiple players finished; state is invalid")
    return won[0] if won else None


__all__ = ["Board", "Token", "add_token", "finish_token", "has_won",
           "move_token", "player_is_skipped", "release_from_jail",
           "roll_and_move", "send_to_jail", "winner"]
