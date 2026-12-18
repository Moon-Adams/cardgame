"""对局内实例登记、首次摆放与已处置区域的移除候选。"""
from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from dataclasses import replace
from typing import Any

from rules_v1.domain import match
from rules_v1.domain.errors import BusinessFailure
from rules_v1.model.identity import ObjectRef
from rules_v1.model.instance import MatchState

_SAFE_NUMBER = 2**53 - 1


def _allocate(state: MatchState) -> tuple[str, int]:
    forbidden = (set(state.reserved_instance_ids) | set(state.retired_region_ids)
                 | state.regions.keys() | state.placements.keys() | state.material_instances.keys()
                 | state.cardValues.keys() | set(state.players))
    number = state.next_instance_number
    while number < _SAFE_NUMBER:
        identifier = f"runtime-{number}"
        if identifier not in forbidden:
            return identifier, number + 1
        number += 1
    raise BusinessFailure("BUSINESS-001", "本局运行实例编号已用尽")


def create_runtime_region(state: MatchState, definition_id: str,
                          overrides: Mapping[str, Any]) -> MatchState:
    template = state.region_templates.get(definition_id)
    if template is None:
        raise BusinessFailure("BUSINESS-001", f"区域定义 {definition_id!r} 未声明")
    capacities = dict(template.capacities)
    for unit, limit in overrides.items():
        if not isinstance(unit, str) or not unit.strip() or type(limit) is not int or limit < 0:
            raise BusinessFailure("BUSINESS-001", "容量必须按非空单位设置非负整数上限")
        if unit in capacities and limit > capacities[unit]:
            raise BusinessFailure("BUSINESS-001", f"{unit} 的容量不能超过定义上限 {capacities[unit]}")
        capacities[unit] = limit
    identifier, next_number = _allocate(state)
    candidate = match.create_region(state, identifier, definition_id, capacities=capacities,
                                    policy=deepcopy(template.policy))
    return replace(candidate, next_instance_number=next_number)


def create_runtime_material(state: MatchState, definition_id: str, kind: str,
                            region_id: str | None, *,
                            card_values: Mapping[str, Any] | None = None,
                            card_form: str | None = None) -> MatchState:
    if region_id is not None and region_id not in state.regions:
        raise BusinessFailure("BUSINESS-001", f"目标区域 {region_id!r} 在本局未登记")
    identifier, next_number = _allocate(state)
    candidate = replace(state, next_instance_number=next_number,
                        material_instances={**state.material_instances, identifier: definition_id},
                        member_kinds={**state.member_kinds, identifier: kind})
    if kind == "card":
        candidate = replace(candidate, cardValues={
            **candidate.cardValues, identifier: deepcopy(card_values) if card_values is not None else {}},
            cardForms=({**candidate.cardForms, identifier: card_form}
                       if card_form is not None else candidate.cardForms))
    if region_id is not None:
        candidate = match.insert_unplaced(candidate, identifier, region_id)
    return candidate


def _region_value(value: object, match_id: str, region_id: str, *, typed: bool) -> bool:
    if isinstance(value, ObjectRef):
        return value.kind == "region" and value.matchId == match_id and value.instanceId == region_id
    if isinstance(value, Mapping):
        return (value.get("kind"), value.get("matchId"), value.get("instanceId")) == (
            "region", match_id, region_id)
    if isinstance(value, (tuple, list)):
        return any(_region_value(item, match_id, region_id, typed=typed) for item in value)
    return typed and value == region_id


def remove_empty_region(state: MatchState, region_id: str,
                        card_index: Mapping[str, Any] | None = None) -> MatchState:
    region = state.regions.get(region_id)
    if region is None or region.match_id != state.match_id:
        raise BusinessFailure("BUSINESS-001", f"区域 {region_id!r} 在本局未登记")
    if (region.members or any(region.balances.values()) or any(region.stocks.values())
            or any(item.region_id == region_id for item in state.placements.values())):
        raise BusinessFailure("BUSINESS-001", f"区域 {region_id} 仍有成员、余额或库存")
    if region.space_ref is not None:
        raise BusinessFailure("BUSINESS-001", f"请先解除区域 {region_id} 的空间映射")
    if region_id in state.attachments or region_id in state.attachments.values():
        raise BusinessFailure("BUSINESS-001", f"请先解除区域 {region_id} 的附着关系")
    target = ("region", region_id)
    if state.owners.get(target) is not None or state.controllers.get(target):
        raise BusinessFailure("BUSINESS-001", f"请先解除区域 {region_id} 的归属和控制")
    definitions = (card_index or {}).get("definitions") or {}
    instances = (card_index or {}).get("instances") or {}
    for card_id, values in state.cardValues.items():
        definition_id = state.material_instances.get(card_id)
        if definition_id is None:
            definition_id = (instances.get(card_id) or {}).get("definitionId")
        fields = definitions.get(definition_id) or {}
        for key, value in values.items():
            decl = fields.get(key) or {}
            if _region_value(value, state.match_id, region_id, typed=decl.get("refKind") == "region"):
                raise BusinessFailure("BUSINESS-001", f"卡牌 {card_id} 的字段 {key} 仍引用区域 {region_id}")

    regions = dict(state.regions)
    regions.pop(region_id)
    owners, controllers = dict(state.owners), dict(state.controllers)
    owners.pop(target, None)
    controllers.pop(target, None)
    return replace(state, regions=regions, retired_region_ids=(*state.retired_region_ids, region_id),
                   owners=owners, controllers=controllers)


def assert_region_removal_references(runtime: Any, region_id: str) -> None:
    """拒绝仍被现有生产宿主或流程抓住的区域。调用方在候选发布前核验。"""
    host = getattr(runtime, "host", None)
    marks = getattr(getattr(host, "marks", None), "by_entity", {})
    escrows = getattr(getattr(host, "escrow", None), "entries", {})
    if marks.get(region_id):
        raise BusinessFailure("BUSINESS-001", f"区域 {region_id} 仍有宿主标记")
    if any(entry.holder == region_id for entry in escrows.values()):
        raise BusinessFailure("BUSINESS-001", f"区域 {region_id} 仍有未释放寄存")

    flows = getattr(getattr(runtime, "compiled", None), "flowIndex", None) or {}
    for flow in flows.values():
        cycle = flow.get("cardCycle") or {}
        used = (cycle.get("deck"), cycle.get("discard"), *(cycle.get("scoreRegions") or ()))
        if region_id in used:
            raise BusinessFailure("BUSINESS-001", f"区域 {region_id} 仍用于发牌或计分流程")
        for row in flow.get("inputRounds") or ():
            regions = (row.get("cardChoice") or {}).get("regionByPlayer") or {}
            if region_id in regions.values():
                raise BusinessFailure("BUSINESS-001", f"区域 {region_id} 仍用于选牌输入")
