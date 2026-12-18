"""校验 0.2.11 作者开局的席位、归属和控制关系。"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any


_PATH = "initialSetup.tableSetup"


def _is_id(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _check_fields(
    value: Mapping[object, object],
    fields: tuple[str, ...],
    path: str,
    issues: list[tuple[str, str]],
) -> None:
    for field in fields:
        if field not in value:
            issues.append((f"{path}.{field}", "缺少必填字段"))
    for field in value:
        if field not in fields:
            issues.append((f"{path}.{field}", "不支持此字段"))


def _instance_ids(setup: Mapping[str, Any]) -> set[str]:
    ids: set[str] = set()
    for field in ("cards", "materials"):
        entries = setup.get(field)
        if isinstance(entries, (list, tuple)):
            for entry in entries:
                if isinstance(entry, Mapping) and isinstance(entry.get("id"), str):
                    ids.add(entry["id"])
    return ids


def _check_seats(
    seats: object, players: set[str], issues: list[tuple[str, str]]
) -> None:
    path = f"{_PATH}.seats"
    if not isinstance(seats, Mapping):
        issues.append((path, "席位表必须是对象"))
        return
    occupied: set[str] = set()
    for player, seat in seats.items():
        field = f"{path}.{player}"
        if not _is_id(player) or player not in players:
            issues.append((field, "席位只能分配给本局已声明的玩家"))
        if not _is_id(seat):
            issues.append((field, "席位标识必须是非空且非纯空白的字符串"))
        elif seat in occupied:
            issues.append((field, "该席位已分配给其他玩家"))
        else:
            occupied.add(seat)


def _check_relations(
    relations: object,
    players: set[str],
    targets: Mapping[str, set[str]],
    issues: list[tuple[str, str]],
) -> None:
    path = f"{_PATH}.relations"
    if not isinstance(relations, list):
        issues.append((path, "关系表必须是数组"))
        return
    seen: set[tuple[str, str]] = set()
    for index, relation in enumerate(relations):
        row = f"{path}[{index}]"
        if not isinstance(relation, Mapping):
            issues.append((row, "关系条目必须是对象"))
            continue
        _check_fields(relation, ("kind", "id", "owner", "controllers"), row, issues)
        kind = relation.get("kind")
        target_id = relation.get("id")
        valid_kind = isinstance(kind, str) and kind in targets
        if "kind" in relation and not valid_kind:
            issues.append((f"{row}.kind", "目标类型必须是 region 或 material"))
        if "id" in relation:
            if not _is_id(target_id):
                issues.append((f"{row}.id", "目标标识必须是非空且非纯空白的字符串"))
            elif valid_kind:
                key = (kind, target_id)
                if target_id not in targets[kind]:
                    label = "区域定义" if kind == "region" else "开局物料实例"
                    issues.append((f"{row}.id", f"必须引用已声明的{label}"))
                elif key in seen:
                    issues.append((f"{row}.id", "同一类型和标识的目标只能设置一次关系"))
                seen.add(key)
        owner = relation.get("owner")
        if owner is not None and (not _is_id(owner) or owner not in players):
            issues.append((f"{row}.owner", "归属必须引用已声明的玩家或设为空"))
        if "controllers" in relation:
            _check_controllers(relation["controllers"], f"{row}.controllers", players, issues)


def _check_controllers(
    controllers: object, path: str, players: set[str], issues: list[tuple[str, str]]
) -> None:
    if not isinstance(controllers, list):
        issues.append((path, "控制者必须是玩家标识数组"))
        return
    seen: set[str] = set()
    for index, player in enumerate(controllers):
        field = f"{path}[{index}]"
        if not _is_id(player) or player not in players:
            issues.append((field, "控制者必须引用已声明的玩家"))
        elif player in seen:
            issues.append((field, "控制者不能重复"))
        else:
            seen.add(player)


def check_table_setup(
    version: str,
    setup: Mapping[str, Any],
    players: Iterable[str],
    regions: Iterable[str],
) -> list[tuple[str, str]]:
    """返回开局关系扩展的字段路径和中文错误，供作者、编译及运行共用。"""
    if "tableSetup" not in setup:
        return []
    if version not in ("0.2.11", "0.2.12"):
        return [(_PATH, "开局席位与关系需要规则版本 0.2.11")]
    table = setup["tableSetup"]
    if not isinstance(table, Mapping):
        return [(_PATH, "开局席位与关系必须是对象")]
    issues: list[tuple[str, str]] = []
    _check_fields(table, ("version", "seats", "relations"), _PATH, issues)
    if "version" in table and table["version"] != "table-setup/1":
        issues.append((f"{_PATH}.version", "开局席位与关系版本必须为 table-setup/1"))
    player_ids = set(players)
    if "seats" in table:
        _check_seats(table["seats"], player_ids, issues)
    if "relations" in table:
        targets = {"region": set(regions), "material": _instance_ids(setup)}
        _check_relations(table["relations"], player_ids, targets, issues)
    return issues
