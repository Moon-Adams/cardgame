"""开局物料附着校验和显式区域计容。"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from rules_v1.domain.attach import attach
from rules_v1.domain.errors import BusinessFailure
from rules_v1.domain.match_options import definition_choices, opening_member_kinds

VERSION = "attached-capacity/1"
PATH = "initialSetup.attachedCapacity"
Issue = tuple[str, str]


def _attr(definition: object, name: str) -> Any:
    return definition.get(name) if isinstance(definition, Mapping) else getattr(definition, name, None)


def opening_attachment_choices(definitions: Iterable[object], setup: Mapping) -> tuple[
        set[str], set[str], set[str]]:
    """返回开局标记实例、可作为宿主的物料实例和区域标识。"""
    definitions = tuple(definitions)
    regions, _, _ = definition_choices(definitions)
    non_cards = opening_member_kinds(definitions, {"materials": setup.get("materials")})
    cards = opening_member_kinds(definitions, {"cards": setup.get("cards")})
    markers = {identifier for identifier, kind in non_cards.items() if kind == "marker"}
    hosts = {identifier for identifier, kind in non_cards.items() if kind != "card"}
    hosts.update(identifier for identifier, kind in cards.items() if kind == "card")
    return markers, hosts, regions


def _opening_region_members(setup: Mapping) -> dict[str, list[str]]:
    members: dict[str, list[str]] = defaultdict(list)
    placements = setup.get("placements")
    if isinstance(placements, (list, tuple)):
        for row in placements:
            if isinstance(row, Mapping):
                region, member = row.get("region"), row.get("member")
                if isinstance(region, str) and isinstance(member, str):
                    members[region].append(member)
    return members


def count_capacity_members(direct_members: Sequence[str],
                           attachments: Mapping[str, str] | None = None) -> int:
    """按身份计数。显式传入的、已校验的附着关系会展开所有后代。"""
    if attachments is None:
        return len(direct_members)
    children: dict[str, list[str]] = defaultdict(list)
    for child, host in attachments.items():
        children[host].append(child)
    seen = set(direct_members)
    pending = list(seen)
    while pending:
        for child in children.get(pending.pop(), ()):
            if child not in seen:
                seen.add(child)
                pending.append(child)
    return len(seen)


def _check_opening_limits(definitions: tuple[object, ...], setup: Mapping,
                          members: Mapping[str, list[str]], regions: Sequence[str],
                          hosts: Mapping[str, str]) -> list[Issue]:
    region_bodies = {_attr(item, "id"): _attr(item, "body") for item in definitions
                     if _attr(item, "kind") == "region"}
    options = setup.get("matchOptions")
    policies = options.get("regions") if isinstance(options, Mapping) else None
    issues = []
    for index, region in enumerate(regions):
        path = f"{PATH}.includeIn[{index}]"
        count = count_capacity_members(members.get(region, ()), hosts)
        body = region_bodies.get(region)
        capacities = body.get("capacities") if isinstance(body, Mapping) else None
        member_limit = capacities.get("members") if isinstance(capacities, Mapping) else None
        if type(member_limit) is int and member_limit >= 0 and count > member_limit:
            issues.append((path, f"区域 {region} 的开局成员及附着件共 {count} 个，超过成员容量 {member_limit}"))
        policy = policies.get(region) if isinstance(policies, Mapping) else None
        combined = policy.get("combinedCapacity") if isinstance(policy, Mapping) else None
        if isinstance(combined, Mapping):
            limit, weight = combined.get("limit"), combined.get("members", 0)
            if type(limit) is int and type(weight) is int and limit >= 0 and weight >= 0:
                if count * weight > limit:
                    issues.append((path, f"区域 {region} 的开局成员及附着件超过共同容量 {limit}"))
    return issues


def check_attached_capacity(version: str, setup: Mapping, definitions: Iterable[object],
                            *, semantic_version: str | None = None) -> list[Issue]:
    """核验配置的版本、开局实例、单宿主关系及选定区域的初始容量。"""
    if "attachedCapacity" not in setup:
        return []
    if version not in ("0.2.11", "0.2.12") or (semantic_version is not None and semantic_version != version):
        return [(PATH, "附着计容需要 0.2.11 规则和语义版本")]
    options = setup["attachedCapacity"]
    if not isinstance(options, Mapping) or set(options) != {"version", "hosts", "includeIn"}:
        return [(PATH, "请提供 version、hosts 与 includeIn")]
    issues: list[Issue] = []
    if options["version"] != VERSION:
        issues.append((f"{PATH}.version", f"扩展版本必须是 {VERSION}"))
    if not isinstance(options["hosts"], Mapping):
        issues.append((f"{PATH}.hosts", "附着关系必须是标记实例到宿主实例的对象"))
    if not isinstance(options["includeIn"], list):
        issues.append((f"{PATH}.includeIn", "计容区域必须是数组"))
    if issues:
        return issues

    definitions = tuple(definitions)
    markers, live_hosts, regions = opening_attachment_choices(definitions, setup)
    members = _opening_region_members(setup)
    placed = {identifier for group in members.values() for identifier in group}
    hosts: dict[str, str] = {}
    for child, host in options["hosts"].items():
        path = f"{PATH}.hosts.{child}"
        if not isinstance(child, str) or child not in markers:
            issues.append((path, "附着件必须引用已声明的非卡标记实例"))
        elif not isinstance(host, str) or host not in live_hosts:
            issues.append((path, "宿主必须引用已声明的物料实例"))
        elif child in placed:
            issues.append((path, f"标记 {child} 已直接摆放，请先移除该摆放"))
        else:
            try:
                hosts = attach(hosts, child, host)
            except BusinessFailure:
                issues.append((path, "标记不能附着于自身或形成环"))
    seen = set()
    for index, region in enumerate(options["includeIn"]):
        path = f"{PATH}.includeIn[{index}]"
        if not isinstance(region, str) or region not in regions:
            issues.append((path, "请选择已声明的区域"))
        elif region in seen:
            issues.append((path, "计容区域不能重复"))
        else:
            seen.add(region)
    if issues:
        return issues
    return _check_opening_limits(definitions, setup, members, options["includeIn"], hosts)
