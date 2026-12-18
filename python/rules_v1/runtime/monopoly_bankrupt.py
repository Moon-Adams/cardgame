"""17A 破产判定与出局：**只做「谁付不出、谁出局」，不做「资产怎么分」。**

依据与边界：
- G12 Monopoly 原文：「玩家通过交易、抵押等筹款 → 无力偿债则破产，剩余玩家继续，直到胜者产生」
  以及编辑器需求推导「破产后**资产去向依债权人不同**」。
- `docs/10` 明确把「**破产清算顺序与抵押品折价**」列为待 A 的未决定项。

因此本模块实现：
- `shortfall`：付不出多少（应付 − 现金）；
- `is_bankrupt`：现金是否不足以履行到期付款；
- `retire`：把破产者移出回合顺序，其余玩家继续；
- **`settlement_order` 是显式注入点**：债权人排序由调用方（规则包，A 决定）给出，
  本模块**不内置任何排序**，缺省时明确拒绝而不是猜一个顺序。

明确不在本模块：抵押与赎回、资产折价、拍卖破产者资产、向多名债权人的分配比例。
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Mapping, Sequence

from rules_v1.domain.errors import BusinessFailure
from rules_v1.runtime.monopoly_turn import Lot, Rules
from rules_v1.runtime.turn_order import TurnOrder


@dataclass(frozen=True)
class Bankruptcy:
    """一次破产判定的结果。"""
    player: str
    due: int
    cash: int
    shortfall: int
    retire: bool


def shortfall(cash: int, due: int) -> int:
    """付不出多少；现金够则为 0（不返回负数）。"""
    if due < 0:
        raise BusinessFailure("BUSINESS-001", "due must be non-negative")
    if cash < 0:
        raise BusinessFailure("BUSINESS-001", "cash must be non-negative")
    return max(0, due - cash)


def is_bankrupt(cash: int, due: int) -> bool:
    """到期付款付不出即为破产（是否有抵押可筹款属 A 的范围，本片不含）。"""
    return shortfall(cash, due) > 0


def assess(player: str, cash: int, due: int) -> Bankruptcy:
    gap = shortfall(cash, due)
    return Bankruptcy(player=player, due=due, cash=cash,
                      shortfall=gap, retire=gap > 0)


def retire(order: TurnOrder, player: str) -> TurnOrder:
    """把破产者移出回合顺序；其余玩家继续，顺序保持原相对次序。

    若破产者不是当前玩家，当前指针需按移除位置修正，否则会错位到别人头上。
    """
    if player not in order.members:
        raise BusinessFailure("BUSINESS-001", f"{player} is not in the turn order")
    if len(order.members) == 1:
        raise BusinessFailure("BUSINESS-001", "cannot retire the last player")
    index = order.members.index(player)
    members = tuple(m for m in order.members if m != player)
    if index < order.current_index:
        current = order.current_index - 1
    elif order.current_index >= len(members):
        current = 0
    else:
        current = order.current_index
    return TurnOrder(members=members, current_index=current,
                     round_number=order.round_number)


def settlement_order(player: str, creditors: Sequence[str],
                     declared: Mapping[str, Sequence[str]]) -> tuple[str, ...]:
    """**债权人分配顺序必须由规则包显式声明**（A 决定），本模块不猜。

    `declared` 形如 `{破产者: (债权人, ...)}`。未声明时明确拒绝——
    基于成员顺序或金额大小自动排序都是业务决定，不应由机制层代替。
    """
    if player not in declared:
        raise BusinessFailure(
            "BUSINESS-001",
            f"no declared creditor order for {player}; "
            f"asset distribution order is a product decision (docs/10)")
    order = tuple(declared[player])
    if set(order) != set(creditors):
        raise BusinessFailure(
            "BUSINESS-001",
            f"declared creditor order for {player} does not match actual creditors")
    return order


__all__ = ["Bankruptcy", "assess", "is_bankrupt", "retire", "settlement_order",
           "shortfall"]
