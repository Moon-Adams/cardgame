"""Region 区域内容纯方法（P1）。

区域内容（成员顺序、余额、库存、容量、空间映射）在本文件维护；放置账
（member → region/facing/membershipRevision）由 domain.match 协调。本文件方法
接收不可变 RegionState，返回新 RegionState，失败抛 BusinessFailure。
"""
from __future__ import annotations

from dataclasses import replace
from typing import Mapping, Sequence

from rules_v1.domain.attached_capacity import count_capacity_members
from rules_v1.model.instance import MatchState, RegionState
from rules_v1.domain.errors import BusinessFailure


def check_member_types(match: MatchState, region: RegionState, members: Sequence[str]) -> None:
    allowed = region.policy.member_kinds
    if allowed is None:
        return
    for member in members:
        if match.member_kinds.get(member) not in allowed:
            raise BusinessFailure("BUSINESS-001",
                                  f"区域 {region.region_id} 不接纳物料 {member} 的类型")


def capacity_member_count(region: RegionState, attachments: Mapping[str, str] | None) -> int:
    if region.include_attached_capacity and attachments is None:
        raise BusinessFailure("BUSINESS-001", f"区域 {region.region_id} 的计容需要本局附着关系")
    return count_capacity_members(
        region.members, attachments if region.include_attached_capacity else None)


def check_region_contents(region: RegionState, *,
                          attachments: Mapping[str, str] | None = None) -> None:
    """按最终状态检查余额、库存的独立容量和区域共同容量。"""
    policy = region.policy
    for stored, allowed, caps, minimums in (
            (region.balances, policy.balance_kinds, policy.balance_caps, policy.balance_minimums),
            (region.stocks, policy.stock_kinds, policy.stock_caps, policy.stock_minimums)):
        for key, minimum in minimums.items():
            if stored.get(key, 0) < minimum:
                raise BusinessFailure("BUSINESS-001", f"区域 {region.region_id} 的 {key} 低于下限 {minimum}")
        for key, quantity in stored.items():
            if quantity and allowed is not None and key not in allowed:
                raise BusinessFailure("BUSINESS-001",
                                      f"区域 {region.region_id} 不接纳数量类型 {key}")
            limit = caps.get(key)
            if limit is not None and quantity > limit:
                raise BusinessFailure("BUSINESS-001",
                                      f"区域 {region.region_id} 的 {key} 超过容量 {limit}")
    if policy.combined_limit is None:
        return
    member_usage = (capacity_member_count(region, attachments) * policy.member_weight
                    if policy.member_weight else 0)
    used = (member_usage
            + sum(region.balances.get(k, 0) * w for k, w in policy.balance_weights.items())
            + sum(region.stocks.get(k, 0) * w for k, w in policy.stock_weights.items()))
    if used > policy.combined_limit:
        raise BusinessFailure("BUSINESS-001",
                              f"区域 {region.region_id} 超过共同容量 {policy.combined_limit}")


def adjust_quantity(state: RegionState, kind: str, key: str, delta: int, *,
                    attachments: Mapping[str, str] | None = None) -> RegionState:
    """余额/库存本地增减（kind ∈ {balance, stock}）。

    读取本区当前量，核验整数增量、下限（默认零）与最终容量（键同名的计量单位），
    成功写入本区。
    """
    if not isinstance(delta, int) or isinstance(delta, bool):
        raise BusinessFailure("BUSINESS-001", "quantity delta must be an integer")
    if kind == "balance":
        field, allowed = "balances", state.policy.balance_kinds
    elif kind == "stock":
        field, allowed = "stocks", state.policy.stock_kinds
    else:
        raise BusinessFailure("BUSINESS-001", f"unknown quantity kind: {kind}")
    if allowed is not None and key not in allowed:
        raise BusinessFailure("BUSINESS-001", f"区域 {state.region_id} 不接纳数量类型 {key}")
    storage = dict(getattr(state, field))
    final = storage.get(key, 0) + delta
    if final < 0:
        raise BusinessFailure("BUSINESS-001", f"quantity below lower bound for {key}")
    cap = state.capacities.get(key)
    if cap is not None and final > cap:
        raise BusinessFailure("BUSINESS-001", f"capacity exceeded for {key} ({final} > {cap})")
    storage[key] = final
    candidate = replace(state, **{field: storage})
    check_region_contents(candidate, attachments=attachments)
    return candidate


def transfer_quantity(state: MatchState, source: RegionState, target: RegionState,
                      kind: str, key: str, amount: int) -> MatchState:
    """从同一计量定义成对扣增，两区通过最终约束后一起应用。"""
    if source.match_id != state.match_id or target.match_id != state.match_id:
        raise BusinessFailure("RUNTIME-003", "cross-match quantity transfer rejected")
    if type(amount) is not int or amount <= 0:
        raise BusinessFailure("BUSINESS-001", "transfer quantity must be a positive integer")
    reduced = adjust_quantity(source, kind, key, -amount, attachments=state.attachments)
    if source.region_id == target.region_id:
        return state
    increased = adjust_quantity(target, kind, key, amount, attachments=state.attachments)
    return state.with_region(reduced).with_region(increased)


def reorder(state: RegionState, new_order: Sequence[str]) -> RegionState:
    """重排：按给定顺序重排全部成员；数量、朝向、实例身份与位置版本保持。

    仅推进 order_version，不改变放置账的 membershipRevision。
    """
    new_order = tuple(new_order)
    if set(new_order) != set(state.members):
        raise BusinessFailure("BUSINESS-001", "reorder must cover exactly the member set")
    if len(set(new_order)) != len(new_order):
        raise BusinessFailure("BUSINESS-001", "duplicate member in reorder")
    return replace(state, members=new_order, order_version=state.order_version + 1)


def inspect(state: RegionState) -> dict:
    """只读查看：返回成员列表、余额与库存（P1 不涉及观察者授权过滤）。"""
    return {
        "region_id": state.region_id,
        "members": list(state.members),
        "balances": dict(state.balances),
        "stocks": dict(state.stocks),
    }


def allows_observation(match: MatchState, region: RegionState, observer_id: str,
                       facet: str) -> bool:
    """按本局当前归属、控制关系计算该观察者对一个区域字段的资格。"""
    target = ("region", region.region_id)
    audience = region.policy.visibility.get(facet, "public")
    if audience == "public":
        return True
    if observer_id not in match.players:
        return False
    if audience == "owner":
        return match.owners.get(target) == observer_id
    if audience == "controllers":
        return observer_id in match.controllers.get(target, ())
    return False


def inspect_visible(match: MatchState, region_id: str, observer_id: str) -> dict | None:
    """按可见资格查看区域。此处仅返回已授权的稳定成员 ID。"""
    region = match.region(region_id)

    def allows(facet: str) -> bool:
        return allows_observation(match, region, observer_id, facet)

    if not allows("existence"):
        return None
    result: dict = {"region_id": region_id}
    if allows("count"):
        result.update(count=len(region.members), balances=dict(region.balances),
                      stocks=dict(region.stocks))
    if allows("identity"):
        members = region.members if allows("order") else sorted(region.members)
        result["members"] = list(members)
        faces = {}
        for member in members:
            placement = match.placements.get(member)
            if placement is None:
                continue
            facet = {"face_up": "front", "face_down": "back"}.get(placement.facing)
            if facet is not None and allows(facet):
                faces[member] = placement.facing
        if faces:
            result["facing"] = faces
    return result


__all__ = ["adjust_quantity", "transfer_quantity", "reorder", "inspect", "inspect_visible",
           "allows_observation", "check_member_types", "check_region_contents"]
