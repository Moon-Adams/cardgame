"""Match 对象方法与放置协调（P1）。

放置关系集中保存于 MatchState.placements（按物料身份的放置账）：insert/transfer/
exchange/flip 在此协调，维护 per-member 的 membershipRevision 与朝向；区域内容
（顺序/余额/库存/空间映射）由 Region 纯方法维护。这样未移动成员的版本不变，
重排不改变位置戳，朝向随成员迁移。
"""
from __future__ import annotations

from dataclasses import replace
from typing import Mapping, Sequence

from rules_v1.model.instance import (
    PLAYER_PARTICIPATION_STATES, MatchState, PlacementRecord, RegionPolicy, RegionState,
)
from rules_v1.domain.region import (
    capacity_member_count, check_member_types, check_region_contents,
)
from rules_v1.domain.errors import BusinessFailure

_MEMBER_KEY = "members"


def _check_unique(members: Sequence[str]) -> None:
    if len(set(members)) != len(members):
        raise BusinessFailure("BUSINESS-001", "duplicate member reference in input")


def _check_contained(region: RegionState, members: Sequence[str]) -> None:
    missing = [m for m in members if m not in region.members]
    if missing:
        raise BusinessFailure("BUSINESS-001", f"source missing member(s): {missing}")


def _with_members(state: MatchState, region: RegionState,
                  members: Sequence[str], capacity_key: str) -> RegionState:
    candidate = replace(region, members=tuple(members))
    cap = region.capacities.get(capacity_key)
    if cap is not None:
        count = (capacity_member_count(candidate, state.attachments)
                 if capacity_key == _MEMBER_KEY else len(members))
        if count > cap:
            raise BusinessFailure("BUSINESS-001",
                                  f"capacity exceeded for {region.region_id} ({count} > {cap})")
    check_member_types(state, region, members)
    check_region_contents(candidate, attachments=state.attachments)
    return candidate


def create_region(state: MatchState, region_id: str, definition_id: str,
                  capacities: Mapping[str, int] | None = None, ordered: bool = False, *,
                  policy: RegionPolicy | None = None) -> MatchState:
    if region_id in state.regions:
        raise BusinessFailure("BUSINESS-001", f"region {region_id} already exists")
    region = RegionState(region_id=region_id, match_id=state.match_id,
                         definition_id=definition_id, capacities=dict(capacities or {}),
                         ordered=ordered if policy is None or policy.ordered is None else policy.ordered,
                         policy=policy if policy is not None else RegionPolicy())
    return state.with_region(region)


def insert_unplaced(state: MatchState, member: str, region_id: str,
                    facing: str = "face_up", capacity_key: str = _MEMBER_KEY) -> MatchState:
    """首次放入：目标区域接收尚无直接区域的物料引用。

    核验成员未在任何区域（无直接区域）、目标容量；建立放置账。已有无区账项时保留
    原 membershipRevision 并递增（无区期间保留版本，再放入不重置）。
    """
    region = state.region(region_id)
    if member in state.attachments:
        raise BusinessFailure("BUSINESS-001", f"附着标记 {member} 不能直接摆放")
    if member in state.placements and state.placements[member].region_id is not None:
        raise BusinessFailure("BUSINESS-001", f"member {member} already has a region")
    if member in region.members:
        raise BusinessFailure("BUSINESS-001", f"member {member} already in {region_id}")
    candidate = _with_members(state, region, region.members + (member,), capacity_key)
    old_rec = state.placements.get(member)
    new_revision = (old_rec.membership_revision + 1) if old_rec else 1
    state = state.with_placement(member, PlacementRecord(region_id, facing, new_revision))
    return state.with_region(candidate)


def transfer_members(state: MatchState, source_id: str, target_id: str,
                     members: Sequence[str], capacity_key: str = _MEMBER_KEY) -> MatchState:
    """来源区域接收各异成员列表和目标区域，转移成员。

    校验重复成员、真实来源、最终净容量；同区调用只允许改顺序/朝向（成员总数保持，
    位置版本不变）。跨区时被移动成员的 membershipRevision 递增、朝向随成员迁移，
    未移动成员版本不变。
    """
    members = tuple(members)
    _check_unique(members)
    source = state.region(source_id)
    target = state.region(target_id)
    if source.match_id != state.match_id or target.match_id != state.match_id:
        raise BusinessFailure("RUNTIME-003", "cross-match transfer rejected")
    _check_contained(source, members)
    if source_id == target_id:
        # 同区：去向重叠，成员总数保持；纯同区空操作不改变位置版本。
        return state
    new_source = tuple(m for m in source.members if m not in set(members))
    new_target = target.members + members
    updated_target = _with_members(state, target, new_target, capacity_key)
    updated_source = _with_members(state, source, new_source, capacity_key)
    state = state.with_region(updated_source).with_region(updated_target)
    for member in members:
        rec = state.placements.get(member, PlacementRecord(source_id))
        state = state.with_placement(member, PlacementRecord(
            region_id=target_id, facing=rec.facing,
            membership_revision=rec.membership_revision + 1))
    return state


def exchange(state: MatchState, a_id: str, b_id: str, a_members: Sequence[str],
             b_members: Sequence[str], capacity_key: str = _MEMBER_KEY) -> MatchState:
    """多向交换：双方按最终净容量判断，双方容量均满足即可完成。"""
    a_members = tuple(a_members)
    b_members = tuple(b_members)
    _check_unique(a_members)
    _check_unique(b_members)
    a = state.region(a_id)
    b = state.region(b_id)
    _check_contained(a, a_members)
    _check_contained(b, b_members)
    if a_id == b_id:
        return state
    a_out = set(a_members)
    b_out = set(b_members)
    new_a = tuple(m for m in a.members if m not in a_out) + b_members
    new_b = tuple(m for m in b.members if m not in b_out) + a_members
    updated_a = _with_members(state, a, new_a, capacity_key)
    updated_b = _with_members(state, b, new_b, capacity_key)
    state = state.with_region(updated_a).with_region(updated_b)
    for member in a_members:
        rec = state.placements.get(member, PlacementRecord(a_id))
        state = state.with_placement(member, PlacementRecord(
            region_id=b_id, facing=rec.facing,
            membership_revision=rec.membership_revision + 1))
    for member in b_members:
        rec = state.placements.get(member, PlacementRecord(b_id))
        state = state.with_placement(member, PlacementRecord(
            region_id=a_id, facing=rec.facing,
            membership_revision=rec.membership_revision + 1))
    return state


def flip_batch(state: MatchState, region_id: str, members: Sequence[str],
               facing: str) -> MatchState:
    """批量翻面：对选定成员统一改面（改放置账朝向），区域 facing_version 递增。"""
    members = tuple(members)
    _check_unique(members)
    region = state.region(region_id)
    _check_contained(region, members)
    for member in members:
        rec = state.placements.get(member, PlacementRecord(region_id))
        state = state.with_placement(member, PlacementRecord(
            region_id=rec.region_id, facing=facing,
            membership_revision=rec.membership_revision))
    return state.with_region(replace(region, facing_version=region.facing_version + 1))


def arrange_seats(state: MatchState, assignments: Mapping[str, str]) -> MatchState:
    """席位安排：先核验全部玩家，再构造最终席位映射，一次检查唯一性。

    支持同次交换（先移除被重新分配玩家的旧席位，再分配新席位）。
    """
    for player, seat in assignments.items():
        if player not in state.players:
            raise BusinessFailure("BUSINESS-001", f"unknown player {player}")
        if not isinstance(seat, str) or not seat.strip():
            raise BusinessFailure("BUSINESS-001", f"player {player} needs a non-empty seat")
    seats = dict(state.seats)
    for player in assignments:
        seats.pop(player, None)
    for player, seat in assignments.items():
        if seat in seats.values():
            raise BusinessFailure("BUSINESS-001", f"seat {seat} already occupied")
        seats[player] = seat
    return replace(state, seats=seats)


def set_participation(state: MatchState, player: str, participation: str) -> MatchState:
    if player not in state.players:
        raise BusinessFailure("BUSINESS-001", f"unknown player {player}")
    if participation not in PLAYER_PARTICIPATION_STATES:
        raise BusinessFailure("BUSINESS-001", "participation must be ready, playing, or left")
    if participation == state.participation_of(player):
        return state
    return replace(state, participation={**state.participation, player: participation})


def _relation_target(state: MatchState, target: tuple[str, str]) -> None:
    kind, identifier = target
    live = identifier in (state.regions if kind == "region" else state.member_kinds)
    if kind not in ("region", "material") or not live:
        raise BusinessFailure("BUSINESS-001", f"unknown {kind} receiver {identifier!r}")
    if target not in state.owners or target not in state.controllers:
        raise BusinessFailure("BUSINESS-001", f"{kind} {identifier!r} has no declared table relation")


def _changed_control(state, target):
    if target[0] != "material" or target[1] not in state.movement_data.get("active", {}):
        return state.movement_data
    versions = dict(state.movement_data.get("controlVersions", {}))
    versions[target[1]] = versions.get(target[1], 0) + 1
    return {**state.movement_data, "controlVersions": versions}


def set_owner(state: MatchState, target: tuple[str, str], owner: str | None) -> MatchState:
    _relation_target(state, target)
    if owner is not None and (not isinstance(owner, str) or owner not in state.players):
        raise BusinessFailure("BUSINESS-001", f"unknown owner {owner!r}")
    if state.owners[target] == owner:
        return state
    return replace(state, owners={**state.owners, target: owner}, movement_data=_changed_control(state, target))


def set_controllers(state: MatchState, target: tuple[str, str],
                    controllers: Sequence[str]) -> MatchState:
    _relation_target(state, target)
    if any(not isinstance(player, str) or player not in state.players for player in controllers):
        raise BusinessFailure("BUSINESS-001", "controllers must identify players in this match")
    new = tuple(controllers)
    if len(set(new)) != len(new):
        raise BusinessFailure("BUSINESS-001", "controllers must be distinct")
    if state.controllers[target] == new:
        return state
    return replace(state, controllers={**state.controllers, target: new}, movement_data=_changed_control(state, target))


def set_region_space(state: MatchState, region_id: str, space_ref: object | None) -> MatchState:
    """设置区域空间用途；核验空间引用与本局同局。"""
    region = state.region(region_id)
    if space_ref is not None:
        map_ref = getattr(space_ref, "mapRef", None)
        if map_ref is None and isinstance(space_ref, Mapping):
            map_ref = space_ref.get("mapRef")
        if map_ref is not None:
            match_id = getattr(map_ref, "matchId", None)
            if match_id is None and isinstance(map_ref, Mapping):
                match_id = map_ref.get("matchId")
            if match_id is not None and match_id != state.match_id:
                raise BusinessFailure("RUNTIME-003", "space map belongs to another match")
    return state.with_region(replace(region, space_ref=space_ref,
                                     mapping_revision=region.mapping_revision + 1))


def _rebind_space_ref(space_ref: object, old_id: str, new_id: str) -> object:
    """只重绑定属于 old_id 的空间引用；外局引用拒绝，未设置局引用的保持原样。"""
    if space_ref is None:
        return None
    # 数据类 LocationRef 表示
    map_ref = getattr(space_ref, "mapRef", None)
    if map_ref is not None and hasattr(map_ref, "matchId"):
        current = map_ref.matchId
        if current == old_id:
            return replace(space_ref, mapRef=replace(map_ref, matchId=new_id))
        if current is not None:
            raise BusinessFailure("RUNTIME-003", "space map belongs to another match")
        return space_ref
    # JSON mapping 表示
    if isinstance(space_ref, Mapping):
        raw_map = space_ref.get("mapRef")
        if not isinstance(raw_map, Mapping):
            return space_ref
        current = raw_map.get("matchId")
        if current is None:
            return space_ref
        if current != old_id:
            raise BusinessFailure("RUNTIME-003", "space map belongs to another match")
        updated_map = dict(raw_map)
        updated_map["matchId"] = new_id
        updated_space = dict(space_ref)
        updated_space["mapRef"] = updated_map
        return updated_space
    return space_ref


def rebind_match_id(state: MatchState, match_id: str) -> MatchState:
    """R10-03a：把对局状态及其区域、区域空间引用统一绑定到新 matchId。

    覆盖顶层 match_id、每个 RegionState.match_id 与 space_ref 里的 LocationRef.mapRef.matchId
    （数据类与 JSON mapping 两种表示）。只重绑定原状态所属局的引用，外局引用拒绝；
    复制被修改的已知嵌套结构，传入初态保持不变。
    """
    if not match_id:
        raise BusinessFailure("BUSINESS-001", "match_id required")
    old_id = state.match_id
    regions = {}
    for region_id, region in state.regions.items():
        space_ref = _rebind_space_ref(region.space_ref, old_id, match_id) \
            if region.space_ref is not None else None
        regions[region_id] = replace(region, match_id=match_id, space_ref=space_ref)
    return replace(state, match_id=match_id, regions=regions)


__all__ = ["create_region", "insert_unplaced", "transfer_members", "exchange",
           "flip_batch", "arrange_seats", "set_participation", "set_owner", "set_controllers",
           "set_region_space", "rebind_match_id"]
