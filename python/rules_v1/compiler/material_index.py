"""0.2.9 物料定义与开局实例的登记、校验，以及产物 `materialIndex` 的构造。

## 数据归属（契约第 1、2 条）

- **定义**仍是 `kind: "material"`；非卡的物料类别写在 `body.materialKind`，
  取值 `map/pawn/site_piece/die/marker/resource`。
- **牌**沿用 `body.cardAttributes` 且不写 `materialKind`，其声明仍进 `cardIndex`。
- **开局实例**：牌在 `initialSetup.cards`，其余物料在 `initialSetup.materials`
  （各写 `id` 与 `definitionId`）。
- **地图地点**：`body.map.locations` 有序、唯一、非空；`isRing` 缺省 false。

## 产物形状（与 `material-index-example.json` 一致）

    "materialIndex": {
      "definitions": {定义ID: {"kind": <materialKind>, "map": {"locations": [...], "isRing": false}}},
      "instances":   {实例ID: 定义ID}
    }

**实例 ID 不能与定义 ID 混用**，且跨牌与物料**不得重复**——作者用稳定 ID 指代实例，
运行器负责补本局身份。
"""

from __future__ import annotations

from typing import Any, Mapping

from rules_v1.model.identity import NON_CARD_MATERIAL_KINDS as NON_CARD_KINDS


def _def_attr(one: object, name: str) -> object:
    if isinstance(one, Mapping):
        return one.get(name)
    return getattr(one, name, None)


def body_of(definition: object) -> Mapping:
    body = _def_attr(definition, "body")
    return body if isinstance(body, Mapping) else {}


def material_kind_of(definition: object) -> str | None:
    """非卡物料的类别；牌返回 `"card"`；两者都不是返回 None。"""
    body = body_of(definition)
    declared = body.get("materialKind")
    if isinstance(declared, str) and declared:
        return declared
    if isinstance(body.get("cardAttributes"), Mapping):
        return "card"
    return None


def _locations_problem(locations: object) -> str | None:
    if not isinstance(locations, list) or not locations:
        return "body.map.locations 必须是**非空**的地点 ID 数组"
    if any(not isinstance(one, str) or not one.strip() for one in locations):
        return "body.map.locations 的每个地点 ID 必须是非空字符串"
    if len(locations) != len(set(locations)):
        return "body.map.locations 的地点 ID 必须唯一（当前有重复）"
    return None


def build_material_index(
    author_package: object,
    report,
) -> dict[str, Any] | None:
    """校验物料声明与开局实例并返回产物形状；非 0.2.9 返回 None。

    `report(code, message, definition_id, field_path)` 由调用方提供，
    用于把问题放到它自己的诊断类型与字段路径上。
    """
    version = str(getattr(author_package, "schemaVersion", "") or "")
    # **C283 / QA-EC87-MATERIAL01**：0.2.11 **继承** 0.2.9 的物料语义。
    # 原来只判 `== "0.2.9"`，于是同一份地图/棋子样例改用 0.2.11 后
    # **没有任何诊断、`materialIndex` 却不出现**（字段被静默丢掉）。
    if version not in ("0.2.9", "0.2.11"):
        return None

    definitions: dict[str, dict[str, Any]] = {}
    card_definitions: set[str] = set()
    kind_by_id: dict[str, str] = {}

    for one in getattr(author_package, "definitions", ()) or ():
        definition_id = _def_attr(one, "id")
        if not isinstance(definition_id, str) or not definition_id:
            continue
        if str(_def_attr(one, "kind") or "") != "material":
            continue
        kind = material_kind_of(one)
        if kind is None:
            report("COMPILE-011",
                   f"定义 {definition_id}（material）必须声明 body.cardAttributes "
                   f"或 body.materialKind（{'/'.join(NON_CARD_KINDS)}）之一",
                   definition_id, "body.materialKind")
            continue
        kind_by_id[definition_id] = kind
        if kind == "card":
            card_definitions.add(definition_id)
            continue
        entry: dict[str, Any] = {"kind": kind}
        body = body_of(one)
        if kind == "map":
            problem = _locations_problem((body.get("map") or {}).get("locations")
                                         if isinstance(body.get("map"), Mapping)
                                         else None)
            if problem is not None:
                report("COMPILE-011", f"定义 {definition_id}（地图）：{problem}",
                       definition_id, "body.map.locations")
                continue
            entry["map"] = {
                "locations": list(body["map"]["locations"]),
                "isRing": bool(body["map"].get("isRing", False)),
            }
        definitions[definition_id] = entry

    # --- 开局实例：牌与物料共用一张 ID 空间 ---
    instances: dict[str, str] = {}
    card_ids: set[str] = set()
    setup = getattr(author_package, "initialSetup", None)
    setup = setup if isinstance(setup, Mapping) else {}

    for one in setup.get("cards") or ():
        if not isinstance(one, Mapping):
            continue
        card_id = one.get("id")
        declaration_id = one.get("definitionId")
        if not isinstance(card_id, str) or not card_id:
            continue
        if isinstance(declaration_id, str) and declaration_id in definitions:
            report("COMPILE-011",
                   f"卡牌实例 {card_id} 的 definitionId {declaration_id!r} 指向的是"
                   f"非卡物料定义（该实例应写在 initialSetup.materials）",
                   card_id, "initialSetup.cards")
        card_ids.add(card_id)
        instances.setdefault(card_id, str(declaration_id or ""))

    for one in setup.get("materials") or ():
        if not isinstance(one, Mapping):
            continue
        instance_id = one.get("id")
        declaration_id = one.get("definitionId")
        if not isinstance(instance_id, str) or not instance_id:
            report("COMPILE-011", "initialSetup.materials 的每个实例必须有非空 id",
                   "", "initialSetup.materials")
            continue
        if not isinstance(declaration_id, str) or not declaration_id:
            report("COMPILE-011",
                   f"物料实例 {instance_id} 必须写 definitionId",
                   instance_id, "initialSetup.materials")
            continue
        if declaration_id in instances:
            report("COMPILE-011",
                   f"物料实例 {instance_id} 的 definitionId {declaration_id!r} "
                   f"是另一个实例的 ID；定义 ID 不能代替实例 ID",
                   instance_id, "initialSetup.materials")
            continue
        if declaration_id not in kind_by_id:
            report("COMPILE-011",
                   f"物料实例 {instance_id} 的 definitionId {declaration_id!r} "
                   f"不是已声明的物料定义",
                   instance_id, "initialSetup.materials")
            continue
        if declaration_id in card_definitions:
            report("COMPILE-011",
                   f"物料实例 {instance_id} 指向牌定义 {declaration_id!r}；"
                   f"牌实例应写在 initialSetup.cards",
                   instance_id, "initialSetup.materials")
            continue
        if instance_id in instances:
            report("COMPILE-011",
                   f"实例 ID {instance_id!r} 重复（牌与物料共用 ID 空间）",
                   instance_id, "initialSetup.materials")
            continue
        instances[instance_id] = declaration_id

    return {"definitions": definitions, "instances": instances}
