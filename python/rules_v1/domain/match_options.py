"""开局参数及区域规则扩展的共享校验与运行装配。"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from rules_v1.domain.errors import BusinessFailure
from rules_v1.model.identity import NON_CARD_MATERIAL_KINDS
from rules_v1.model.instance import MatchState, RegionPolicy

VERSION = "match-options/1"
PATH = "initialSetup.matchOptions"
MEMBER_KINDS = ("card", *sorted(NON_CARD_MATERIAL_KINDS))
VISIBILITY_FIELDS = ("existence", "identity", "front", "back", "count", "order")
AUDIENCES = ("public", "owner", "controllers", "hidden")
TYPES = {"integer": int, "boolean": bool, "string": str}
Issue = tuple[str, str]


def _attr(definition: object, name: str) -> Any:
    if isinstance(definition, Mapping):
        return definition.get(name)
    return getattr(definition, name, None)


def _named(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _whole(value: object, minimum: int = 0) -> bool:
    return type(value) is int and value >= minimum


def _fields(value: object, path: str, issues: list[Issue],
            allowed: Iterable[str], required: Iterable[str] = ()) -> bool:
    if not isinstance(value, Mapping):
        issues.append((path, "必须是对象"))
        return False
    for name in required:
        if name not in value:
            issues.append((f"{path}.{name}", "缺少必填字段"))
    for name in value:
        if name not in allowed:
            issues.append((f"{path}.{name}", "不支持此字段"))
    return True


def definition_choices(definitions: Iterable[object]) -> tuple[set[str], set[str], set[str]]:
    """返回区域、资源及物料的实际定义标识。"""
    regions, resources, materials = set(), set(), set()
    for definition in definitions:
        identifier = _attr(definition, "id")
        kind = _attr(definition, "kind")
        if not _named(identifier):
            continue
        if kind == "region":
            regions.add(identifier)
        elif kind == "material":
            materials.add(identifier)
            body = _attr(definition, "body")
            if isinstance(body, Mapping) and body.get("materialKind") == "resource":
                resources.add(identifier)
    return regions, resources, materials


def opening_member_kinds(definitions: Iterable[object],
                         setup: Mapping[str, Any]) -> dict[str, str]:
    declared = {}
    for definition in definitions:
        if _attr(definition, "kind") != "material":
            continue
        body = _attr(definition, "body")
        identifier = _attr(definition, "id")
        if not isinstance(body, Mapping) or not _named(identifier):
            continue
        kind = body.get("materialKind")
        if isinstance(body.get("cardAttributes"), Mapping):
            declared[identifier] = "card"
        elif kind in MEMBER_KINDS:
            declared[identifier] = kind
    kinds = {}
    for category in ("cards", "materials"):
        rows = setup.get(category)
        if not isinstance(rows, (list, tuple)):
            continue
        for row in rows:
            if not isinstance(row, Mapping):
                continue
            member = row.get("id")
            definition_id = row.get("definitionId")
            if _named(member) and _named(definition_id) and definition_id in declared:
                kinds[member] = declared[definition_id]
    return kinds


def _check_count(count: object, number_of_players: int, issues: list[Issue]) -> None:
    path = f"{PATH}.playerCount"
    if not _fields(count, path, issues, ("min", "max"), ("min", "max")):
        return
    for bound in ("min", "max"):
        if bound in count and not _whole(count[bound]):
            issues.append((f"{path}.{bound}", "人数必须是非负整数"))
    low, high = count.get("min"), count.get("max")
    if _whole(low) and _whole(high):
        if low > high:
            issues.append((f"{path}.max", "最多人数不能低于最少人数"))
        elif not low <= number_of_players <= high:
            issues.append((path, f"已声明 {number_of_players} 位玩家，要求 {low} 至 {high} 位"))


def _check_parameters(parameters: object, issues: list[Issue]) -> None:
    path = f"{PATH}.parameters"
    if not isinstance(parameters, Mapping):
        issues.append((path, "参数表必须是对象"))
        return
    for name, row in parameters.items():
        key = f"{path}.{name}"
        if not _named(name):
            issues.append((key, "参数标识必须是非空字符串"))
        if not _fields(row, key, issues, ("type", "filledBy", "default"), ("type", "filledBy")):
            continue
        kind = row.get("type")
        declared = TYPES.get(kind) if isinstance(kind, str) else None
        source = row.get("filledBy")
        if "type" in row and declared is None:
            issues.append((f"{key}.type", "参数类型必须是 integer、boolean 或 string"))
        if "filledBy" in row and source not in ("author", "host"):
            issues.append((f"{key}.filledBy", "填写者必须是 author 或 host"))
        if source == "author" and "default" not in row:
            issues.append((f"{key}.default", "由作者填写的参数必须设定默认值"))
        if "default" in row and declared is not None and type(row["default"]) is not declared:
            issues.append((f"{key}.default", f"默认值必须为 {kind}"))


def _check_choices(value: object, choices: Iterable[str], path: str,
                   issues: list[Issue]) -> None:
    if not isinstance(value, list):
        issues.append((path, "允许项必须是数组"))
        return
    seen: set[str] = set()
    for index, item in enumerate(value):
        field = f"{path}[{index}]"
        if not _named(item) or item not in choices:
            issues.append((field, "请选择已有的类型或定义"))
        elif item in seen:
            issues.append((field, "允许项不能重复"))
        else:
            seen.add(item)


def _check_limits(value: object, choices: set[str], path: str,
                  issues: list[Issue], minimum: int = 0) -> None:
    if not isinstance(value, Mapping):
        issues.append((path, "必须按定义标识设置数值"))
        return
    for identifier, limit in value.items():
        key = f"{path}.{identifier}"
        if identifier not in choices:
            issues.append((key, "必须引用已有定义"))
        if not _whole(limit, minimum):
            issues.append((key, f"必须是大于等于 {minimum} 的整数"))


def _check_combined(value: object, resources: set[str], materials: set[str],
                    path: str, issues: list[Issue]) -> None:
    keys = ("limit", "members", "balances", "stocks")
    if not _fields(value, path, issues, keys, ("limit",)):
        return
    for field, minimum in (("limit", 0), ("members", 1)):
        if field in value and not _whole(value[field], minimum):
            issues.append((f"{path}.{field}", f"必须是大于等于 {minimum} 的整数"))
    for field, choices in (("balances", resources), ("stocks", materials)):
        if field in value:
            _check_limits(value[field], choices, f"{path}.{field}", issues, minimum=1)
    if not any(value.get(field) for field in ("members", "balances", "stocks")):
        issues.append((path, "请至少配置一类共同计容的权重"))


def _check_regions(options: object, definitions: tuple[object, ...],
                   issues: list[Issue]) -> None:
    prefix = f"{PATH}.regions"
    if not isinstance(options, Mapping):
        issues.append((prefix, "区域设置必须是对象"))
        return
    regions, resources, materials = definition_choices(definitions)
    fields = ("ordered", "memberKinds", "balanceKinds", "stockKinds", "balanceCaps",
              "stockCaps", "combinedCapacity", "visibility")
    for identifier, row in options.items():
        path = f"{prefix}.{identifier}"
        if identifier not in regions:
            issues.append((path, "必须引用已有区域"))
        if not _fields(row, path, issues, fields):
            continue
        if "ordered" in row and type(row["ordered"]) is not bool:
            issues.append((f"{path}.ordered", "有序性必须是布尔值"))
        for field, choices in (("memberKinds", MEMBER_KINDS),
                               ("balanceKinds", resources), ("stockKinds", materials)):
            if field in row:
                _check_choices(row[field], choices, f"{path}.{field}", issues)
        for field, choices in (("balanceCaps", resources), ("stockCaps", materials)):
            if field in row:
                _check_limits(row[field], choices, f"{path}.{field}", issues)
        if "combinedCapacity" in row:
            _check_combined(row["combinedCapacity"], resources, materials,
                            f"{path}.combinedCapacity", issues)
        if "visibility" in row and _fields(
                row["visibility"], f"{path}.visibility", issues, VISIBILITY_FIELDS):
            for key, audience in row["visibility"].items():
                if audience not in AUDIENCES:
                    issues.append((f"{path}.visibility.{key}", "请选择可用的观察者范围"))


def _check_placements(setup: Mapping, definitions: tuple[object, ...],
                      policies: Mapping, issues: list[Issue]) -> None:
    capacities = {}
    for definition in definitions:
        if _attr(definition, "kind") != "region":
            continue
        body = _attr(definition, "body")
        if isinstance(body, Mapping) and isinstance(body.get("capacities"), Mapping):
            capacities[_attr(definition, "id")] = body["capacities"].get("members")
    members = opening_member_kinds(definitions, setup)
    placements = setup.get("placements", [])
    if not isinstance(placements, (list, tuple)):
        return
    counts: dict[str, int] = {}
    for index, placement in enumerate(placements):
        if not isinstance(placement, Mapping):
            continue
        region, member = placement.get("region"), placement.get("member")
        if not isinstance(region, str) or not isinstance(member, str):
            continue
        policy = policies.get(region, {})
        allowed = policy.get("memberKinds")
        path = f"initialSetup.placements[{index}]"
        if allowed is not None and members.get(member) not in allowed:
            issues.append((f"{path}.member", f"区域 {region} 不接纳物料 {member} 的类型"))
        count = counts.get(region, 0) + 1
        counts[region] = count
        limit = capacities.get(region)
        if _whole(limit) and count > limit:
            issues.append((f"{path}.region", f"区域 {region} 超过成员容量 {limit}"))
        combined = policy.get("combinedCapacity")
        if combined and combined.get("members", 0) * count > combined["limit"]:
            issues.append((f"{path}.region", f"区域 {region} 超过共同容量 {combined['limit']}"))


def check_match_options(version: str, setup: Mapping[str, Any],
                        definitions: Iterable[object]) -> list[Issue]:
    """定位作者配置、对局人数和初始成员的错误，不分配对局。"""
    if "matchOptions" not in setup:
        return []
    if version not in ("0.2.11", "0.2.12"):
        return [(PATH, "本局参数与区域规则需要规则版本 0.2.11")]
    options = setup["matchOptions"]
    definitions = tuple(definitions)
    problems: list[Issue] = []
    if not _fields(options, PATH, problems,
                   ("version", "playerCount", "parameters", "regions"), ("version",)):
        return problems
    if "version" in options and options["version"] != VERSION:
        problems.append((f"{PATH}.version", f"版本必须为 {VERSION}"))
    if "playerCount" in options:
        players = sum(_attr(definition, "kind") == "player" for definition in definitions)
        _check_count(options["playerCount"], players, problems)
    if "parameters" in options:
        _check_parameters(options["parameters"], problems)
    if "regions" in options:
        _check_regions(options["regions"], definitions, problems)
    if not problems:
        _check_placements(setup, definitions, options.get("regions", {}), problems)
    return problems


def resolve_match_parameters(options: Mapping[str, Any],
                             overrides: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """固定本次初始化的参数值。调用前已经校验作者声明。"""
    if overrides is not None and not isinstance(overrides, Mapping):
        raise BusinessFailure("BUSINESS-001", f"{PATH}.parameters：开局输入必须是对象")
    overrides = {} if overrides is None else overrides
    declared = options.get("parameters", {})
    for name in overrides:
        if name not in declared or declared[name]["filledBy"] != "host":
            raise BusinessFailure("BUSINESS-001", f"{PATH}.parameters.{name}：主持人不能填写此参数")
    resolved = {}
    for name, row in declared.items():
        key = f"{PATH}.parameters.{name}"
        if name in overrides:
            value = overrides[name]
        elif "default" in row:
            value = row["default"]
        else:
            raise BusinessFailure("BUSINESS-001", f"{key}：主持人必须填写此参数")
        if type(value) is not TYPES[row["type"]]:
            raise BusinessFailure("BUSINESS-001", f"{key}：参数值必须为 {row['type']}")
        resolved[name] = value
    return resolved


def make_region_policy(options: Mapping[str, Any]) -> RegionPolicy:
    """从已校验的作者值构造独立的区域策略。"""
    def allowed(field: str) -> tuple[str, ...] | None:
        return tuple(options[field]) if field in options else None

    combined = options.get("combinedCapacity")
    weights = combined or {}
    return RegionPolicy(
        ordered=options.get("ordered"),
        member_kinds=allowed("memberKinds"),
        balance_kinds=allowed("balanceKinds"),
        stock_kinds=allowed("stockKinds"),
        balance_caps=dict(options.get("balanceCaps", {})),
        stock_caps=dict(options.get("stockCaps", {})),
        combined_limit=weights.get("limit"),
        member_weight=weights.get("members", 0),
        balance_weights=dict(weights.get("balances", {})),
        stock_weights=dict(weights.get("stocks", {})),
        visibility=dict(options.get("visibility", {})),
    )


def validate_match_options_state(state: MatchState) -> None:
    """开局补充布置之后重新核验已选玩家、成员、容量。"""
    from rules_v1.domain.region import capacity_member_count, check_member_types, check_region_contents

    if state.player_count is not None:
        low, high = state.player_count
        if not low <= len(state.players) <= high:
            raise BusinessFailure(
                "BUSINESS-001", f"{PATH}.playerCount：本局有 {len(state.players)} 人，要求 {low} 至 {high} 人")
        if len(state.players) != len(set(state.players)):
            raise BusinessFailure("BUSINESS-001", f"{PATH}.playerCount：玩家不能重复")
    for region in state.regions.values():
        limit = region.capacities.get('members')
        if limit is not None and capacity_member_count(region, state.attachments) > limit:
            raise BusinessFailure('BUSINESS-001', f'区域 {region.region_id} 超过成员容量 {limit}')
        check_member_types(state, region, region.members)
        check_region_contents(region, attachments=state.attachments)
