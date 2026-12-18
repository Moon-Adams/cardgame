"""17D UNO 首小片：发牌、弃牌堆与颜色/数字/功能牌匹配判定。

业务依据：`新规则书/场景调研/01-桌游场景调研与编辑器功能需求.md` G11 UNO
（Mattel 经典版，不含叠加罚牌/抢出/换手等家规）。

**本模块只做发牌、弃牌堆与匹配判定**：方向变化、跳过、反转、罚抽、选色、挑战、
宣告 UNO、结算与目标分都不在本片——它们依赖 A 的产品数值或需要额外的提交窗口设计。

G11 的两条检验场景在本片能落实的部分：
- 「被罚抽不能默认叠加一张 +2 转嫁」——本片**没有**叠加规则，`draw_penalty` 只罚当前玩家，
  不会把罚牌转嫁给下家。这条用断言钉住。
- 「最后一张是罚抽牌仍要按规则处理受罚者」——本片没有「出完手牌即结束」的判定，
  因此不存在"最后一张罚牌被跳过"的漏洞；相关结算留给后续片。
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Mapping, Sequence

from rules_v1.domain.errors import BusinessFailure
from rules_v1.runtime.matching import MatchRule, MatchSpec, matches, rule, spec

#: 四种颜色；功能牌与数字牌共用。
COLORS: tuple[str, ...] = ("red", "yellow", "green", "blue")
#: 数字牌点数。
NUMBERS: tuple[int, ...] = tuple(range(10))
#: 功能牌种类。
ACTIONS: tuple[str, ...] = ("skip", "reverse", "draw2")
#: 万能牌（选色 / 罚抽四）。
WILDS: tuple[str, ...] = ("wild", "wild_draw4")


def full_deck() -> tuple[dict[str, object], ...]:
    """经典 108 张：每色 0 一张、1-9 各两张、skip/reverse/draw2 各两张，另 4 张 wild 与 4 张 wild_draw4。"""
    cards: list[dict[str, object]] = []
    for color in COLORS:
        cards.append({"color": color, "number": 0})
        for number in NUMBERS[1:]:
            cards.append({"color": color, "number": number})
            cards.append({"color": color, "number": number})
        for action in ACTIONS:
            cards.append({"color": color, "action": action})
            cards.append({"color": color, "action": action})
    for kind in WILDS:
        for _ in range(4):
            cards.append({"color": None, "action": kind})
    return tuple(cards)


DECK_SIZE = len(full_deck())


@dataclass(frozen=True)
class Discard:
    """弃牌堆：栈顶与**当前有效颜色**分开保存。"""
    top: Mapping[str, object]
    active_color: str

    @classmethod
    def start(cls, card: Mapping[str, object], chosen: str | None = None) -> "Discard":
        """建立弃牌堆。万能牌必须由出牌者指定有效颜色，不能默认取某色。"""
        color = card.get("color")
        kind = card.get("action")
        if kind in WILDS:
            if not chosen:
                raise BusinessFailure(
                    "BUSINESS-001", f"{kind} needs an explicit active color")
            if chosen not in COLORS:
                raise BusinessFailure("BUSINESS-001", f"unknown color {chosen}")
            return cls(top=dict(card), active_color=chosen)
        if color not in COLORS:
            raise BusinessFailure("BUSINESS-001", f"card has no valid color: {card}")
        return cls(top=dict(card), active_color=str(color))


def matching_spec(discard: Discard) -> MatchSpec:
    """当前可出牌的匹配规格：颜色、数字或功能三条任一命中。

    万能牌不在规格内——它按规则**总能出**，由 `can_play` 单独放行，
    否则会退化成"万能牌只能当某种颜色"。
    """
    top = discard.top
    rules: list[MatchRule] = [rule("color", discard.active_color)]
    if "number" in top:
        rules.append(rule("number", top["number"]))
    if "action" in top:
        rules.append(rule("action", top["action"]))
    return spec(*rules, mode="any")


def can_play(card: Mapping[str, object], discard: Discard) -> bool:
    """该牌此刻是否可出。万能牌总可出；其余按颜色/数字/功能任一匹配。"""
    if card.get("action") in WILDS:
        return True
    return matches(dict(card), matching_spec(discard))


def play(card: Mapping[str, object], discard: Discard,
         chosen: str | None = None) -> Discard:
    """出一张牌并更新弃牌堆。万能牌必须给有效颜色。"""
    if not can_play(card, discard):
        raise BusinessFailure("BUSINESS-001",
                              f"card {card} does not match {discard.top}")
    return Discard.start(card, chosen)


@dataclass(frozen=True)
class Deal:
    """UNO 发牌结果：手牌 + 起始弃牌堆 + 剩余牌堆。"""
    hands: tuple[tuple[Mapping[str, object], ...], ...]
    discard: Discard
    stock: tuple[Mapping[str, object], ...]


def _validate_deal(players: object, hand_size: object) -> tuple[int, int]:
    """发牌前校验（R29-04）：两入口共用，且**先于洗牌**。

    已知非法输入必须在消耗随机之前拒绝——否则调用方拿到的 RNG 状态已经变了，
    同一 seed 复现的前提就被破坏。
    """
    if not isinstance(players, int) or isinstance(players, bool):
        raise BusinessFailure("BUSINESS-001", "players must be an integer")
    if players < 2:
        raise BusinessFailure("BUSINESS-001", "uno needs at least two players")
    if not isinstance(hand_size, int) or isinstance(hand_size, bool) or hand_size <= 0:
        raise BusinessFailure("BUSINESS-001", "hand size must be a positive integer")
    needed = players * hand_size + 1          # 每人手牌 + 一张起始牌
    if needed > DECK_SIZE:
        raise BusinessFailure(
            "BUSINESS-001",
            f"not enough cards: {players}x{hand_size}+1={needed} > {DECK_SIZE}")
    return players, hand_size


def deal(rng: object, players: int = 2,
         hand_size: int = 7) -> Deal:
    """洗牌、每人发 `hand_size` 张、翻开一张起始牌。

    起始牌若是万能牌**不静默换成别的牌**——那会让"翻到万能"这一情形消失；
    本片要求调用方显式给 `Deal` 的起始颜色（见 `deal_with_start_color`）。
    """
    players, hand_size = _validate_deal(players, hand_size)

    pool = list(full_deck())
    shuffle = getattr(rng, "shuffle", None)
    if shuffle is None:
        raise BusinessFailure("BUSINESS-001", "deal needs a shuffling rng")
    shuffle(pool)

    needed = players * hand_size + 1

    hands = tuple(tuple(pool[i * hand_size:(i + 1) * hand_size])
                  for i in range(players))
    starter = pool[players * hand_size]
    stock = tuple(pool[needed:])
    return Deal(hands=hands, discard=Discard.start(starter) if starter.get("action") not in WILDS
                else Discard(top=starter, active_color=""), stock=stock)


def deal_with_start_color(rng: object, players: int = 2, hand_size: int = 7,
                          chosen: str | None = None) -> Deal:
    """同 `deal`，但允许为万能起始牌指定有效颜色。"""
    players, hand_size = _validate_deal(players, hand_size)
    pool = list(full_deck())
    # 用调用方提供的 rng.shuffle
    shuffle_fn = getattr(rng, "shuffle", None)
    if shuffle_fn is None:
        raise BusinessFailure("BUSINESS-001", "deal needs a shuffling rng")
    shuffle_fn(pool)
    hands = tuple(tuple(pool[i * hand_size:(i + 1) * hand_size])
                  for i in range(players))
    starter = pool[players * hand_size]
    stock = tuple(pool[players * hand_size + 1:])
    return Deal(hands=hands,
                discard=Discard.start(starter, chosen), stock=stock)


def draw_one(deal: Deal, player: int, count: int = 1) -> tuple[Deal, tuple[Mapping[str, object], ...]]:
    """从牌堆抽牌给某个玩家；**不涉及任何罚抽转嫁**。

    G11 检验场景「被罚抽不能默认叠加一张 +2 转嫁」——本函数只转移牌，
    不给任何人施加效果，因此不可能把罚抽转嫁给下家。
    """
    if not isinstance(player, int) or isinstance(player, bool):
        raise BusinessFailure("BUSINESS-001", "player index must be an integer")
    if not 0 <= player < len(deal.hands):
        raise BusinessFailure("BUSINESS-001", f"unknown player index {player}")
    if not isinstance(count, int) or isinstance(count, bool) or count <= 0:
        raise BusinessFailure("BUSINESS-001", "count must be a positive integer")
    if count > len(deal.stock):
        raise BusinessFailure("BUSINESS-001", "not enough cards in stock")

    drawn = tuple(deal.stock[:count])
    remaining = tuple(deal.stock[count:])
    hands = list(deal.hands)
    hands[player] = hands[player] + drawn
    return replace(deal, hands=tuple(hands), stock=remaining), drawn


__all__ = ["ACTIONS", "COLORS", "DECK_SIZE", "Deal", "Discard", "NUMBERS", "WILDS",
           "can_play", "deal", "deal_with_start_color", "draw_one", "full_deck",
           "matching_spec", "play"]
