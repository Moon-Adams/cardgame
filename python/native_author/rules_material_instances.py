"""M016 非卡物料实例（开局 `initialSetup.materials[]`）。

行文：「拟 `native/rules_material_instances.py edit_instances(project, definition_id,
instance_ids, operation)` → `EditResult`；规则窗非卡实例页接线。
对照 `web/materialForm.ts applyMaterialInstances/appendMaterialInstances`。」

契约（读 `m016.md` 与已验输入后确认）：
- 非卡实例在 `initialSetup.materials[]`，形状 `{id, definitionId}`；
- **候选定义要同时看 `document.definitions` 与已导入快照的 `materials`**
  （样例里 `token` 只在快照里，`route`/`otherRoute` 在原文里）；
- 卡模板归 M017，本模块**拒绝**并把作者指向那张工单；
- 0.2.9 的开局非卡集合接受 `map`/`pawn`/`site_piece`/`die`/`marker`/`resource`；
- 批内重名、与开局牌或其他实例撞 ID、空项、模板不存在 → **整批保旧**；
- 删除前按**实际位置**查引用（已有摆放的实例要指到对应 `placement`）。

本模块只做模型：不改盘、不弹窗。规则窗接线归 `rules_window.py`，
该文件当前由返修线持有，本轮不越界。
"""
from __future__ import annotations

import json
from typing import Any, Mapping

from . import material_document as md

NON_CARD_KINDS = ("map", "pawn", "site_piece", "die", "marker", "resource")
OPERATIONS = ("append", "remove")


def _diag(path: str, message: str) -> md.Diagnostic:
    return md.Diagnostic(path, message)


def _setup(document: Mapping[str, Any]) -> Mapping[str, Any]:
    setup = document.get("initialSetup")
    return setup if isinstance(setup, Mapping) else {}


def _material_definitions(project: Mapping[str, Any]) -> dict[str, dict]:
    """原文 + 已导入快照里的**全部**定义，按精确 id 合并（快照优先）。"""
    found: dict[str, dict] = {}
    document = project.get("document") or {}
    for one in document.get("definitions") or []:
        if isinstance(one, Mapping) and isinstance(one.get("id"), str):
            found[one["id"]] = dict(one)
    for slot in project.get("materialImports") or []:
        if not isinstance(slot, Mapping):
            continue
        for one in slot.get("materials") or []:
            if isinstance(one, Mapping) and isinstance(one.get("id"), str):
                found[one["id"]] = {"kind": "material", "id": one["id"],
                                    "body": dict(one.get("body") or {})}
    return found


def definition_conflicts(project: Mapping[str, Any]) -> dict[str, list[tuple[str, str]]]:
    """同一 ID 在**不同来源**声明成不同内容时的冲突表。

    C381 只比种类，C383 加了 body 深比较；C384 指出还差两处：
    1. **合法顶层属性**（如 `name`、`fields`）没参与比较——原文加个 `name` 就与快照
       不等值了，装配会拒，编辑器却照旧放行；
    2. 只要 ID 里出现 `card` 就**整组跳过**——卡与非卡混合来源的真实冲突被漏掉。

    现在按装配端的口径：快照物料投影成 `{"kind": "material", "id", "body"}`、
    原文保留**整条**，两边用 `rules_assembly._definitions_equal` 做整条等值判定。
    纯卡模板本身仍由 M017 处理（不进非卡候选）；但只要这个 ID 上有非卡来源，
    它的卡/非卡混合冲突就要报出来。

    返回 `{id: [(来源, 说明), ...]}`，只列出**至少两来源且整条定义不等值**的 ID。
    """
    from . import rules_assembly as ra

    gathered: dict[str, list[tuple[str, dict]]] = {}
    document = project.get("document") or {}
    for one in document.get("definitions") or []:
        if isinstance(one, Mapping) and isinstance(one.get("id"), str):
            # 原文**整条**保留：顶层 name / fields 等都要参与等值判定
            gathered.setdefault(one["id"], []).append(
                ("原文", md._deep_copy(dict(one))))
    for index, slot in enumerate(project.get("materialImports") or []):
        if not isinstance(slot, Mapping):
            continue
        label = f"$.materialImports[{index}]"
        for one in slot.get("materials") or []:
            if not isinstance(one, Mapping) or not isinstance(one.get("id"), str):
                continue
            # 与 `assemble_project` 完全相同的快照投影
            gathered.setdefault(one["id"], []).append(
                (label, {"kind": "material", "id": one["id"],
                         "body": md._deep_copy(dict(one.get("body") or {}))}))
    conflicts: dict[str, list[tuple[str, str]]] = {}
    for identifier, entries in gathered.items():
        if len(entries) < 2:
            continue
        categories = {_category(definition) for _source, definition in entries}
        # 全部来源都是卡模板 -> 交给 M017，不算非卡冲突
        if categories == {"card"}:
            continue
        first = entries[0][1]
        if all(ra._definitions_equal(first, other)
               for _source, other in entries[1:]):
            continue
        description: list[tuple[str, str]] = []
        same_kind = len(categories) == 1
        for source, definition in entries:
            kind = _category(definition) or "未声明种类"
            label = f"{kind}（内容或扩展字段不同）" if same_kind else kind
            description.append((source, label))
        conflicts[identifier] = description
    return conflicts


def _category(definition: Mapping[str, Any] | None) -> str:
    """这个定义登记实例时算哪一类。卡走 M017。"""
    if not isinstance(definition, Mapping):
        return ""
    body = definition.get("body")
    if not isinstance(body, Mapping):
        return "card" if definition.get("kind") == "material" else ""
    material_kind = body.get("materialKind")
    if isinstance(material_kind, str) and material_kind in NON_CARD_KINDS:
        return material_kind
    if "cardAttributes" in body:
        return "card"
    return ""


def read_instances(project: Mapping[str, Any]) -> list[dict]:
    """列出开局非卡实例：ID、模板、真实类别、摆放位置。"""
    definitions = _material_definitions(project)
    placements: dict[str, list[dict]] = {}
    for one in _setup(project.get("document") or {}).get("placements") or []:
        if isinstance(one, Mapping) and isinstance(one.get("member"), str):
            placements.setdefault(one["member"], []).append(dict(one))
    found = []
    for one in _setup(project.get("document") or {}).get("materials") or []:
        if not isinstance(one, Mapping):
            continue
        identifier = one.get("id")
        template = one.get("definitionId")
        found.append({
            "instanceId": identifier,
            "definitionId": template,
            "category": _category(definitions.get(template)),
            "placements": placements.get(identifier, []),
        })
    return found


def _occupied_ids(document: Mapping[str, Any]) -> dict[str, str]:
    """开局里已被占用的成员 ID → 它是什么（牌 / 非卡实例）。"""
    taken: dict[str, str] = {}
    setup = _setup(document)
    for one in setup.get("cards") or []:
        if isinstance(one, Mapping) and isinstance(one.get("id"), str):
            taken[one["id"]] = "开局牌"
    for one in setup.get("materials") or []:
        if isinstance(one, Mapping) and isinstance(one.get("id"), str):
            taken[one["id"]] = "开局非卡实例"
    return taken


def _definition_ids(project: Mapping[str, Any]) -> dict[str, str]:
    """**整份工程**的定义 ID（原文 + 导入快照）→ 它的种类说明。

    QA-M016-ID01：占用集合必须涵盖定义 ID，否则新实例会和定义同名，
    之后按 ID 查找会撞在一起。
    """
    taken: dict[str, str] = {}
    for identifier, definition in _material_definitions(project).items():
        kind = definition.get("kind")
        if kind and kind != "material":
            taken[identifier] = f"{kind} 定义"
            continue
        body = definition.get("body")
        material_kind = body.get("materialKind") if isinstance(body, Mapping) else None
        taken[identifier] = (f"{material_kind} 物料定义"
                             if isinstance(material_kind, str) else "物料定义")
    return taken


def _map_references(project: Mapping[str, Any]) -> list[dict]:
    """列出工程里**有类型的** map/location 引用（含集合项）。

    只看 `type=ref` 且 `refKind=location` 的值（以及 `bounded_set` 里的
    `itemType=ref` + `refKind=location` 成员）。**普通文字恰好同名不算引用。**

    C372 `QA-M016-MAP-REFERENCE`：v2 按**每张牌**遍历，实例有覆盖时用 `elif`
    跳过模板默认值。于是两张牌都显式覆盖 `home` 后，`black.body.cardAttributes
    .home.default` 指向的 `boardA` 就没人看了，删除 `boardA` 被放行、候选重编译
    才报 `COMPILE-011`。现在改成两趟**互相独立**：
    ① 每个有效定义的有类型字段**默认值各收一次**；
    ② 再独立遍历实例的显式覆盖。
    """
    found: list[dict] = []
    definitions = _material_definitions(project)
    document = project.get("document") or {}
    setup = _setup(document)

    def collect(value, where: str) -> None:
        if isinstance(value, Mapping):
            map_id = value.get("mapId")
            if isinstance(map_id, str):
                found.append({"mapId": map_id,
                              "locationId": value.get("locationId"),
                              "where": where})
            return
        if isinstance(value, (list, tuple)):
            for position, one in enumerate(value):
                collect(one, f"{where}[{position}]")

    # ① 定义默认值：与实例是否覆盖无关，每个定义收一次
    for definition_id, template in sorted(definitions.items()):
        body = template.get("body") if isinstance(template, Mapping) else None
        attributes = body.get("cardAttributes") if isinstance(body, Mapping) else None
        if not isinstance(attributes, Mapping):
            continue
        for field, declaration in attributes.items():
            if not isinstance(declaration, Mapping):
                continue
            if not _is_location_field(declaration):
                continue
            if "default" in declaration:
                collect(declaration["default"],
                        f"定义 {definition_id}.{field} 的默认值")

    # ② 实例显式覆盖：独立一趟
    for card in setup.get("cards") or []:
        if not isinstance(card, Mapping):
            continue
        own = card.get("values")
        if not isinstance(own, Mapping):
            continue
        template = definitions.get(card.get("definitionId"))
        body = template.get("body") if isinstance(template, Mapping) else None
        attributes = body.get("cardAttributes") if isinstance(body, Mapping) else None
        if not isinstance(attributes, Mapping):
            continue
        for field, declaration in attributes.items():
            if not isinstance(declaration, Mapping):
                continue
            if not _is_location_field(declaration):
                continue
            if field in own:
                collect(own[field],
                        f"$.document.initialSetup.cards[{card.get('id')}]"
                        f".values.{field}（显式覆盖）")
    return found


def _is_location_field(declaration: Mapping[str, Any]) -> bool:
    """这个字段是不是有类型的 map/location（值或集合成员）。"""
    if declaration.get("type") == "ref" and \
            declaration.get("refKind") == "location":
        return True
    return (declaration.get("type") == "bounded_set"
            and declaration.get("itemType") == "ref"
            and declaration.get("refKind") == "location")


def edit_instances(project: Mapping[str, Any], definition_id: str,
                   instance_ids: list[str], operation: str = "append",
                   ) -> md.EditResult:
    """按定义**逐个或批量**登记/删除开局非卡实例。失败整批保旧。"""
    if operation not in OPERATIONS:
        return md.EditResult(None, [_diag(
            "$.operation", f"operation 必须是 {OPERATIONS} 之一")])
    document = project.get("document")
    if not isinstance(document, Mapping):
        return md.EditResult(None, [_diag("$.document", "工程里没有可用的 document")])
    if not isinstance(instance_ids, (list, tuple)) or not instance_ids:
        return md.EditResult(None, [_diag("$.instanceIds", "至少写一个实例 ID")])
    ids = list(instance_ids)
    problems: list[md.Diagnostic] = []
    for position, one in enumerate(ids):
        if not isinstance(one, str) or not one.strip():
            problems.append(_diag(
                f"$.instanceIds[{position}]", "实例 ID 不能是空行"))
    if problems:
        return md.EditResult(None, problems)
    ids = [one.strip() for one in ids]

    definitions = _material_definitions(project)
    template = definitions.get(definition_id)
    if template is None:
        return md.EditResult(None, [_diag(
            "$.definitionId",
            f"没有这个物料定义：{definition_id}（原文与已导入快照里都没找到）")])
    # C381 `QA-M016-UI-DEFINITION01`：同一 ID 被不同来源声明成不同种类时**先拦**。
    # 装配端会按来源分别解析，编辑器不能凭"原文覆盖快照"就当成单一有效定义。
    conflict = definition_conflicts(project).get(definition_id)
    if conflict:
        detail = "；".join(f"{source} 是 {kind}" for source, kind in conflict)
        return md.EditResult(None, [_diag(
            "$.definitionId",
            f"{definition_id} 在多个来源里的定义不等值（{detail}）；"
            f"先在工程里消除这条同名冲突再登记实例")])
    category = _category(template)
    if category == "card":
        return md.EditResult(None, [_diag(
            "$.definitionId",
            f"{definition_id} 是卡模板；卡的实例请在 M017 的实例/覆盖页登记")])
    if category not in NON_CARD_KINDS:
        return md.EditResult(None, [_diag(
            "$.definitionId",
            f"{definition_id} 不是可登记实例的非卡物料"
            f"（只接受 {NON_CARD_KINDS}）")])

    candidate = md._deep_copy(dict(project))
    setup = candidate["document"].setdefault("initialSetup", {})
    instances = setup.setdefault("materials", [])
    if not isinstance(instances, list):
        return md.EditResult(None, [_diag(
            "$.document.initialSetup.materials", "materials 不是数组")])

    if operation == "append":
        return _append(candidate, instances, definition_id, ids)
    return _remove(candidate, instances, definition_id, ids)


def _append(candidate: dict, instances: list, definition_id: str,
            ids: list[str]) -> md.EditResult:
    problems: list[md.Diagnostic] = []
    seen: dict[str, int] = {}
    for position, identifier in enumerate(ids):
        if identifier in seen:
            problems.append(_diag(
                f"$.instanceIds[{position}]",
                f"批内重名：{identifier}（同批第 {seen[identifier]} 项已用过）"))
            continue
        seen[identifier] = position
    taken = _occupied_ids(candidate["document"])
    for position, identifier in enumerate(ids):
        if identifier in taken:
            problems.append(_diag(
                f"$.instanceIds[{position}]",
                f"ID {identifier} 已被{taken[identifier]}占用"))
    # QA-M016-ID01：定义 ID 也算占用（原文 + 导入快照里的物料都在内）
    definition_ids = _definition_ids(candidate)
    for position, identifier in enumerate(ids):
        if identifier in definition_ids:
            problems.append(_diag(
                f"$.instanceIds[{position}]",
                f"ID {identifier} 已是{definition_ids[identifier]}；"
                f"实例 ID 不能和定义 ID 同名"))
    if problems:
        return md.EditResult(None, problems)
    for identifier in ids:
        instances.append({"id": identifier, "definitionId": definition_id})
    problems = _validate(candidate)
    if problems:
        return md.EditResult(None, problems)
    return md.EditResult(candidate, [],
                         {"definitionId": definition_id, "instanceIds": ids})


def _remove(candidate: dict, instances: list, definition_id: str,
            ids: list[str]) -> md.EditResult:
    problems: list[md.Diagnostic] = []
    for position, identifier in enumerate(ids):
        found = next((one for one in instances
                      if isinstance(one, dict) and one.get("id") == identifier),
                     None)
        if found is None:
            problems.append(_diag(
                f"$.instanceIds[{position}]",
                f"开局里没有实例 {identifier}"))
            continue
        if found.get("definitionId") != definition_id:
            problems.append(_diag(
                f"$.instanceIds[{position}]",
                f"实例 {identifier} 的模板是 {found.get('definitionId')}，"
                f"不是 {definition_id}"))
            continue
        # 删除前按**实际位置**查引用：已有摆放的要指到那条 placement
        for index, placement in enumerate(
                candidate["document"]["initialSetup"].get("placements") or []):
            if isinstance(placement, dict) and \
                    placement.get("member") == identifier:
                problems.append(_diag(
                    f"$.document.initialSetup.placements[{index}].member",
                    f"实例 {identifier} 已被摆放（区域 {placement.get('region')}，"
                    f"朝向 {placement.get('facing')}）；先移除那条摆放再删实例"))
                break
    if problems:
        return md.EditResult(None, problems)
    # QA-M016-MAP01：地图实例还要按**有类型的** map/location 引用反查
    # （定义默认值 + 开局牌的单张覆盖；普通文字恰好同名不算）。
    definitions = _material_definitions(candidate)
    template = definitions.get(definition_id)
    if _category(template) == "map":
        references = _map_references(candidate)
        for position, identifier in enumerate(ids):
            hits = [one for one in references if one["mapId"] == identifier]
            for hit in hits:
                problems.append(_diag(
                    f"$.instanceIds[{position}]",
                    f"地图实例 {identifier} 仍被引用（{hit['where']}，"
                    f"地点 {hit['locationId']}）；先解除那条引用再删"))
    if problems:
        return md.EditResult(None, problems)
    keep = [one for one in instances
            if not (isinstance(one, dict) and one.get("id") in set(ids))]
    candidate["document"]["initialSetup"]["materials"] = keep
    problems = _validate(candidate)
    if problems:
        return md.EditResult(None, problems)
    return md.EditResult(candidate, [],
                         {"definitionId": definition_id, "instanceIds": ids})


def _validate(candidate: dict) -> list[md.Diagnostic]:
    from . import rules_document as rd
    problems = list(rd.validate_rules_project(candidate))[:8]
    return problems
