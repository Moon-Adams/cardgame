"""17C 发牌与底牌：三人斗地主的发牌机制。

业务依据：`新规则书/场景调研/01-桌游场景调研与编辑器功能需求.md` G01 斗地主
（三人 54 张、每人 17 张 + 三张底牌）。

**本模块只做发牌**：不决定谁是地主、不叫分、不算倍数。叫地主与底分、倍数封顶、
终局结算都依赖 A 的产品数值，不在本模块。

发牌是**原子**的：要么一次发完 54 张，要么一张不动。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

from rules_v1.domain.errors import BusinessFailure

#: 点数枚举序（沿用 17C 已定次序：3 最小、大王最大）。
RANKS: tuple[str, ...] = ("3", "4", "5", "6", "7", "8", "9", "10",
                          "J", "Q", "K", "A", "2")
#: 花色。
SUITS: tuple[str, ...] = ("♠", "♥", "♣", "♦")

PLAYERS_PER_DEAL = 3
HAND_SIZE = 17
KITTY_SIZE = 3
DECK_SIZE = PLAYERS_PER_DEAL * HAND_SIZE + KITTY_SIZE   # 3*17+3 = 54


def full_deck() -> tuple[str, ...]:
    """一副 54 张牌：13 点数 × 4 花色 + 小王 + 大王。"""
    cards = [f"{rank}{suit}" for rank in RANKS for suit in SUITS]
    cards.append("小王")
    cards.append("大王")
    return tuple(cards)


@dataclass(frozen=True)
class Deal:
    """一次发牌结果：三家各 17 张 + 3 张底牌。"""
    hands: tuple[tuple[str, ...], ...]
    kitty: tuple[str, ...]

    @property
    def total(self) -> int:
        return sum(len(hand) for hand in self.hands) + len(self.kitty)


def _shuffle(cards: Sequence[str], rng: object) -> list[str]:
    pool = list(cards)
    shuffle = getattr(rng, "shuffle", None)
    if shuffle is None:
        raise BusinessFailure("BUSINESS-001",
                              "deal needs a shuffling rng (e.g. random.Random)")
    shuffle(pool)
    return pool


def deal(rng: object, players: int = PLAYERS_PER_DEAL,
         deck: Sequence[str] | None = None) -> Deal:
    """洗牌并按每人 17 张发出，余下 3 张作底牌。

    校验先于洗牌：牌堆必须是 54 张、玩家必须是 3 人，否则**不改动任何状态**。
    """
    if not isinstance(players, int) or isinstance(players, bool):
        raise BusinessFailure("BUSINESS-001", "players must be an integer")
    if players != PLAYERS_PER_DEAL:
        raise BusinessFailure(
            "BUSINESS-001", f"dou dizhu deals to {PLAYERS_PER_DEAL} players, got {players}")
    pool = tuple(deck) if deck is not None else full_deck()
    if len(pool) != DECK_SIZE:
        raise BusinessFailure(
            "BUSINESS-001", f"deck must hold {DECK_SIZE} cards, got {len(pool)}")
    if len(set(pool)) != len(pool):
        raise BusinessFailure("BUSINESS-001", "deck has duplicate cards")

    shuffled = _shuffle(pool, rng)
    hands = tuple(
        tuple(shuffled[index * HAND_SIZE:(index + 1) * HAND_SIZE])
        for index in range(players)
    )
    kitty = tuple(shuffled[players * HAND_SIZE:])
    result = Deal(hands=hands, kitty=kitty)

    # 发牌后自检：牌不重不漏
    issued = [card for hand in result.hands for card in hand] + list(result.kitty)
    if len(issued) != DECK_SIZE or set(issued) != set(pool):
        raise BusinessFailure("BUSINESS-001", "deal lost or duplicated cards")
    return result


def kitty_to_landlord(result: Deal, landlord: int) -> tuple[str, ...]:
    """地主收底牌（叫地主之后才调用；本模块不判断谁当地主）。"""
    if not isinstance(landlord, int) or isinstance(landlord, bool):
        raise BusinessFailure("BUSINESS-001", "landlord must be an integer")
    if not 0 <= landlord < len(result.hands):
        raise BusinessFailure("BUSINESS-001", f"unknown player index {landlord}")
    if len(result.kitty) != KITTY_SIZE:
        raise BusinessFailure("BUSINESS-001", "kitty is not intact")
    return result.hands[landlord] + result.kitty


__all__ = ["DECK_SIZE", "Deal", "HAND_SIZE", "KITTY_SIZE", "PLAYERS_PER_DEAL",
           "RANKS", "SUITS", "deal", "full_deck", "kitty_to_landlord"]
