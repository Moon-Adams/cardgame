"""多方可结算交易（P4，TASK-13 后续：势力间交易的多角色校验与原子结算）。

`convert_resource` 只处理**同一区域内部**两种余额的兑换，设施与转移也各自单点生效；能力账本里
「势力间交易（多方参与、可结算原子性）」长期是 partial：缺多角色校验，也没有“要么全成、要么全不动”
的结算入口。本模块补这一层：

语义（B 决定，记入 docs/15）：
- 一笔交易由若干 `SettlementLeg{payer, payee, kind, amount}` 组成，payer/payee 是**区域**（势力）id，
  `kind` 是资源类型，`amount` 为正整数；
- **净额结算**：先按 `(区域, 资源)` 汇总“应收 - 应付”，再要求每个区域每种资源的**结算后余额 >= 0**；
  因此允许链式结算（B 用从 A 收到的资源支付 C），这正是“可结算”的含义；
- 校验与计算全部通过后才产出新状态；任何一条不合法（负数/零、自付自收、未知区域、余额不足）
  都抛 `BusinessFailure` 且**原状态不变**；
- 未被交易涉及的区域/资源保持不变。

范围边界：只做结算本身（净额、原子）；交易对象（卡牌/区域归属）与价格规则属 A 的业务内容，不在本模块。
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Sequence

from rules_v1.domain.errors import BusinessFailure
from rules_v1.model.instance import MatchState


@dataclass(frozen=True)
class SettlementLeg:
    """一条结算腿：payer 付给 payee 指定资源与数量。"""
    payer: str
    payee: str
    kind: str
    amount: int


def _validate(legs: Sequence[SettlementLeg], state: MatchState) -> None:
    if not legs:
        raise BusinessFailure("BUSINESS-001", "settlement requires at least one leg")
    for leg in legs:
        if not isinstance(leg.amount, int) or leg.amount <= 0:
            raise BusinessFailure("BUSINESS-001",
                                  f"amount must be a positive integer: {leg.amount}")
        if not leg.kind:
            raise BusinessFailure("BUSINESS-001", "resource kind required")
        if leg.payer == leg.payee:
            raise BusinessFailure("BUSINESS-001",
                                  f"payer and payee must differ: {leg.payer}")
        for side in (leg.payer, leg.payee):
            if side not in state.regions:
                raise BusinessFailure("BUSINESS-001", f"unknown region {side}")


def settle_regions(state: MatchState, legs: Sequence[SettlementLeg]) -> MatchState:
    """按净额原子结算多笔区域间转移；任何一条不合法则不改动状态。"""
    _validate(legs, state)

    # 1) 汇总净额（应收 - 应付），按区域分组
    net: dict[str, dict[str, int]] = {}
    for leg in legs:
        incoming = net.setdefault(leg.payee, {})
        incoming[leg.kind] = incoming.get(leg.kind, 0) + leg.amount
        outgoing = net.setdefault(leg.payer, {})
        outgoing[leg.kind] = outgoing.get(leg.kind, 0) - leg.amount

    # 2) 全部校验通过后才产出新状态
    updated: dict[str, object] = {}
    for region_id, deltas in net.items():
        region = state.regions[region_id]
        balances = dict(region.balances)
        for kind, delta in deltas.items():
            after = balances.get(kind, 0) + delta
            if after < 0:
                raise BusinessFailure(
                    "BUSINESS-001",
                    f"settlement would overdraw {region_id}/{kind}: "
                    f"{balances.get(kind, 0)} {delta:+d} -> {after}")
            # R13-04：最终净额还要满足区域的资源容量（与 adjust_quantity 同一约定）
            capacity = region.capacities.get(kind)
            if capacity is not None and after > capacity:
                raise BusinessFailure(
                    "BUSINESS-001",
                    f"settlement would exceed capacity for {region_id}/{kind}: "
                    f"{after} > {capacity}")
            if after == 0:
                balances.pop(kind, None)
            else:
                balances[kind] = after
        updated[region_id] = replace(region, balances=balances)

    return replace(state, regions={**state.regions, **updated})


__all__ = ["SettlementLeg", "settle_regions"]
