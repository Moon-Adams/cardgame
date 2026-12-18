"""M018：地图实例的地点引用（`location` 类型字段的候选与写入）。

契约依据（**先读契约再写校验**）：

- 作者工程的 location 引用形状是 `{"mapId": ..., "locationId": ...}`：
  两者都必填、`additionalProperties: false`、`pattern: "^\\S+$"`
  （`packages/contracts/schema/rules-v1/0.2.9/author-package.schema.json` 第 820-838 行）。
- 运行时形状是 `LocationRef{mapRef{matchId,kind:"map",instanceId}, locationId}`
  （`identity.schema.json` 第 80-116 行），**不是**作者要填的东西，本片不产生它。
- 地点表的来源是**地图定义的实例**，不是定义本身：`body.materialKind == "map"`
  的定义带 `body.map.locations[]`（字符串数组）。同一个定义可以被**多个实例**复用
  （样例里 `boardA`/`boardB` 都用 `route`），所以「哪些地点可选」必须按
  **实例所引用的定义**去查，而 `mapId` 记的是**实例**。

两个容易搞混的点，这里明确行为：

1. **同名地点**：`boardA` 与 `boardB` 同定义，地点名必然相同。候选是
   `{mapId: boardA, locationId: camp}` 与 `{mapId: boardB, locationId: camp}`
   两条**不同**的引用——所以 `location_candidates` 必须按传入的实例给，不能把
   两个实例的地点并成一个集合。
2. **传模板 ID**：`route` 是定义 ID、不是实例 ID。用它当 `mapId` 会被具名拒绝，
   而不是悄悄当成一个"地图"。
"""
from __future__ import annotations

from typing import Any, Mapping

from . import material_document as md
from . import rules_document as rd

__all__ = [
    "LOCATION_REF_KIND",
    "location_candidates",
    "location_fields",
    "set_location",
]

# 引用类型字段的 `refKind` 值（只处理地点引用；其它 refKind 不归本片）
LOCATION_REF_KIND = "location"

# 单键对象数组（`bounded_set`/`set` 型 ref 集合）与单对象（`ref` 型）两种承载形状
_SET_TYPES = ("set", "bounded_set")


def _document(project: Mapping[str, Any]) -> dict:
    document = project.get("document")
    if not isinstance(document, dict):
        raise ValueError("不是原生规则工程：缺 document")
    return document


def _definitions_by_id(document: Mapping[str, Any],
                       project: Mapping[str, Any] | None = None) -> dict:
    """定义表：**两处都收**（`document.definitions` 与 `materialImports` 快照）。

    行内口径与 `rules_cards._template_ids` 一致：模板/地图定义可能已经移进物料快照，
    只看 `document.definitions` 会把样例里的 `black`、`route` 判成"不存在"
    （实测踩到：`left`/`right` 的模板 `black` 就只存在于快照里）。
    """
    table = {}

    def consider(one: Any) -> None:
        if isinstance(one, dict) and isinstance(one.get("id"), str):
            table.setdefault(one["id"], one)

    for one in document.get("definitions") or []:
        consider(one)
    for snapshot in (project or {}).get("materialImports") or []:
        if not isinstance(snapshot, dict):
            continue
        for one in snapshot.get("materials") or []:
            if isinstance(one, dict):
                consider({"kind": "material", "id": one.get("id"),
                          "body": one.get("body")})
    return table


def _materials_by_id(document: Mapping[str, Any]) -> dict:
    setup = document.get("initialSetup") or {}
    table = {}
    for one in setup.get("materials") or []:
        if isinstance(one, dict) and isinstance(one.get("id"), str):
            table[one["id"]] = one
    return table


def map_instance_ids(project: Mapping[str, Any]) -> list[str]:
    """工程里所有**地图实例**的 ID（按 initialSetup.materials 顺序）。"""
    document = _document(project)
    definitions = _definitions_by_id(document, project)
    found = []
    for instance_id, one in _materials_by_id(document).items():
        definition = definitions.get(one.get("definitionId"))
        body = (definition or {}).get("body") or {}
        if body.get("materialKind") == "map":
            found.append(instance_id)
    return found


def _map_definition(project: Mapping[str, Any], map_instance_id: str) -> dict:
    """按**实例**取它的地图定义；错属/传模板 ID 都在这里具名拒绝。"""
    document = _document(project)
    definitions = _definitions_by_id(document, project)
    materials = _materials_by_id(document)

    if isinstance(map_instance_id, str) and map_instance_id in definitions:
        # 传的是定义 ID（模板），不是实例：明确拒绝并指出正确形状
        raise ValueError(
            f"{map_instance_id} 是定义 ID（模板），不是地图实例 ID；"
            f"mapId 必须是 initialSetup.materials 里的某个实例")
    instance = materials.get(map_instance_id)
    if instance is None:
        raise ValueError(f"工程里没有地图实例 {map_instance_id}")
    definition = definitions.get(instance.get("definitionId"))
    if definition is None:
        raise ValueError(
            f"地图实例 {map_instance_id} 引用的定义 "
            f"{instance.get('definitionId')} 不存在")
    body = definition.get("body") or {}
    if body.get("materialKind") != "map":
        raise ValueError(
            f"实例 {map_instance_id} 不是地图（materialKind="
            f"{body.get('materialKind')!r}）")
    return definition


def location_candidates(project: Mapping[str, Any],
                        map_instance_id: str) -> list[dict]:
    """给**指定地图实例**的地点候选：`[{"mapId", "locationId"}, ...]`。

    同名地点在两个实例上会得到两条 mapId 不同的引用——这是有意的：
    引用必须记住**哪张地图**，否则重开后就分不清作者的意图。
    """
    definition = _map_definition(project, map_instance_id)
    locations = ((definition.get("body") or {}).get("map") or {}).get("locations")
    if not isinstance(locations, list):
        raise ValueError(
            f"地图实例 {map_instance_id} 的定义没有 body.map.locations")
    candidates = []
    for one in locations:
        if not isinstance(one, str) or not one or any(ch.isspace() for ch in one):
            # 契约 pattern 是 ^\S+$：带空白的名字不能作为 locationId 交出去
            raise ValueError(
                f"地图实例 {map_instance_id} 的地点名不合法：{one!r}")
        candidates.append({"mapId": map_instance_id, "locationId": one})
    return candidates


def _card_definition(project: Mapping[str, Any], card_id: str) -> dict:
    document = _document(project)
    definitions = _definitions_by_id(document, project)
    for one in (document.get("initialSetup") or {}).get("cards") or []:
        if isinstance(one, dict) and one.get("id") == card_id:
            definition = definitions.get(one.get("definitionId"))
            if definition is None:
                raise ValueError(
                    f"卡实例 {card_id} 引用的定义 "
                    f"{one.get('definitionId')} 不存在")
            return definition
    raise ValueError(f"工程里没有卡实例 {card_id}")


def location_fields(project: Mapping[str, Any], card_id: str) -> list[dict]:
    """该卡**可填地点**的字段：`[{"field", "kind", "nullable", "layout"}]`。

    `kind` 是 `ref`／`set`／`bounded_set`；`layout` 说明值怎么放
    （`"object"` 单对象，或 `"object_array"` 单键对象数组）。作者侧不猜形状。
    """
    definition = _card_definition(project, card_id)
    attributes = (definition.get("body") or {}).get("cardAttributes") or {}
    found = []
    for name in sorted(attributes):
        spec = attributes[name]
        if not isinstance(spec, dict):
            continue
        if spec.get("refKind") != LOCATION_REF_KIND:
            continue
        if spec.get("itemType") == "ref" or spec.get("type") in _SET_TYPES:
            layout = "object_array"
        else:
            layout = "object"
        found.append({
            "field": name,
            "kind": spec.get("type"),
            "nullable": bool(spec.get("nullable")),
            "layout": layout,
        })
    return found


def _check_reference(map_instance_id: Any, location_id: Any) -> None:
    r"""按契约校验一条引用（`^\S+$`，两个键都必填）。"""
    for name, value in (("mapId", map_instance_id),
                        ("locationId", location_id)):
        if not isinstance(value, str) or not value:
            raise ValueError(f"{name} 必须是非空字符串")
        if any(ch.isspace() for ch in value):
            raise ValueError(f"{name} 不能含空白：{value!r}")


COLLECTION_OPERATIONS = ("append", "replace", "remove")


def set_location(project: Mapping[str, Any], card_id: str, field: str,
                 map_instance_id: str, location_id: str,
                 operation: str | None = None,
                 target: Mapping[str, Any] | None = None) -> md.EditResult:
    """设置某张卡的地点字段。失败保旧。

    单值字段（`layout != "object_array"`，例如样例的 `home`）沿用**原五参调用**，
    写成 `{mapId, locationId}`。

    集合字段（`object_array`，例如 `berth`）必须显式给 `operation` ——
    C395 `QA-M018-SET-MEMBER01`：v1 无论原有几项都写成**单元素列表**，
    于是"把第二项改成 boardA/post"会把第一项 boardB/camp 直接丢掉。

    - `append`：把 `{mapId, locationId}` 追加到末尾；
    - `replace`：用 `target`（原成员的 `(mapId, locationId)`）定位后**就地替换**，顺序不变；
    - `remove`：按 `target` 移除该成员，其余顺序不变。

    重复、超限、目标失效一律拒并保旧；最终候选再走 `rules_cards.edit_override`
    的整份校验（与单字段覆盖同一口径）。
    """
    from . import rules_cards as rc

    package = md._deep_copy(dict(project))
    diagnostics: list[dict] = []

    def fail(code: str, path: str, message: str) -> md.EditResult:
        diagnostics.append({"code": code, "path": path, "message": message})
        return md.EditResult(dict(project), diagnostics, {"changed": False})

    try:
        fields = {one["field"]: one
                  for one in location_fields(package, card_id)}
        if field not in fields:
            available = "、".join(sorted(fields)) or "（无）"
            return fail(
                "LOC-001", f"initialSetup.cards[{card_id}].values.{field}",
                f"{card_id} 没有地点字段 {field}；可选：{available}")
        spec = fields[field]
        _check_reference(map_instance_id, location_id)
        # 地点必须真的存在于**这个实例**引用的地图定义里
        allowed = {one["locationId"]
                   for one in location_candidates(package, map_instance_id)}
        if location_id not in allowed:
            return fail(
                "LOC-002", f"initialSetup.cards[{card_id}].values.{field}",
                f"地图实例 {map_instance_id} 没有地点 {location_id}；"
                f"可选：{'、'.join(sorted(allowed))}")
    except ValueError as error:
        return fail("LOC-001", f"initialSetup.cards[{card_id}]", str(error))

    document = _document(package)
    reference = {"mapId": map_instance_id, "locationId": location_id}
    is_collection = spec["layout"] == "object_array"

    if not is_collection:
        # 单值：保持原五参行为
        value = dict(reference)
    else:
        if operation is None:
            return fail(
                "LOC-004", f"initialSetup.cards[{card_id}].values.{field}",
                f"{field} 是集合字段，必须指定操作（{'/'.join(COLLECTION_OPERATIONS)}）；"
                f"直接写入会丢掉其余成员")
        if operation not in COLLECTION_OPERATIONS:
            return fail(
                "LOC-004", f"initialSetup.cards[{card_id}].values.{field}",
                f"操作必须是 {'/'.join(COLLECTION_OPERATIONS)} 之一，收到 {operation!r}")
        existing = _current_members(package, card_id, field)
        if operation in ("replace", "remove"):
            located = _member_index(existing, target)
            if located is None:
                return fail(
                    "LOC-005", f"initialSetup.cards[{card_id}].values.{field}",
                    f"要{('替换' if operation == 'replace' else '移除')}的成员不在当前集合里："
                    f"{sorted(existing, key=_member_key) or '（空）'}；"
                    f"target 需要 (mapId, locationId)")
            index = located
        if operation == "append":
            if _member_index(existing, reference) is not None:
                return fail(
                    "LOC-006", f"initialSetup.cards[{card_id}].values.{field}",
                    f"{field} 里已经有 {map_instance_id}/{location_id}，不能重复追加")
            members = [dict(one) for one in existing] + [reference]
        elif operation == "replace":
            if _member_index(existing, reference) is not None and \
                    _member_index(existing, reference) != index:
                return fail(
                    "LOC-006", f"initialSetup.cards[{card_id}].values.{field}",
                    f"{field} 里已经有 {map_instance_id}/{location_id}，替换会造成重复")
            members = [dict(one) for one in existing]
            members[index] = dict(reference)
        else:                                   # remove
            members = [dict(one) for one in existing
                       if _member_key(one) != _member_key(target or {})]
        value = members

    for one in (document.get("initialSetup") or {}).get("cards") or []:
        if isinstance(one, dict) and one.get("id") == card_id:
            values = one.get("values")
            if not isinstance(values, dict):
                values = {}
                one["values"] = values
            values[field] = value
            break

    # 复用单字段覆盖的校验入口：整份候选（含模板声明与集合成员类型）一起核
    accepted = rc.edit_override(package, card_id, field, "set", value)
    if not accepted.ok:
        message = "；".join(str(one) for one in accepted.diagnostics[:3])
        return fail("LOC-003", f"initialSetup.cards[{card_id}].values.{field}",
                    message)
    final = accepted.package if accepted.package is not None else package
    problems = rd.validate_rules_project(final)
    if problems:
        return fail("LOC-003", "document", "；".join(
            str(one) for one in problems[:3]))
    return md.EditResult(final, [], {"changed": True,
                                     "operation": operation if is_collection else None})


def _member_key(one: Mapping[str, Any] | None) -> tuple[str, str]:
    if not isinstance(one, Mapping):
        return ("", "")
    return (str(one.get("mapId") or ""), str(one.get("locationId") or ""))


def current_members(project: Mapping[str, Any], card_id: str,
                    field: str) -> list[dict]:
    """**有效**集合成员的公开入口（模型与窗口共用同一份）。

    C396 要求窗口与 `set_location` 用同一来源，否则窗口显示的和实际生效的会不一致。
    """
    return _current_members(project, card_id, field)


def _current_members(project: Mapping[str, Any], card_id: str,
                     field: str) -> list[dict]:
    """当前**有效**集合成员（按原顺序）。

    C396 `QA-M018-INHERITED-SET01`：v1 只读开局覆值、缺失即当空集合，于是
    `left.berth` 这种**没覆盖**的卡（实际继承模板默认 `[boardB/port]`）在追加时
    会被写成一个只含新项的单元素列表——继承来的成员丢掉。

    现在按作者覆盖的三态取值（与 `rules_cards.read_override` 同一口径）：
    - `inherit`：从模板 `body.cardAttributes[field].default` 复制成员；
    - `null`：显式空值 -> 没有成员（不是"回模板默认"）；
    - `set`：用显式值（空数组就是空数组）。
    """
    from . import rules_cards as rc

    state = rc.read_override(project, card_id, field) or {}
    mode = state.get("mode")
    if mode == "null":
        return []
    if mode == "set":
        value = state.get("value")
        return _members_of(value)
    # inherit（或读不到状态）：用模板声明的默认值
    document = _document(project)
    template_id = None
    for one in (document.get("initialSetup") or {}).get("cards") or []:
        if isinstance(one, Mapping) and one.get("id") == card_id:
            template_id = one.get("definitionId")
            break
    if not isinstance(template_id, str):
        return []
    attributes = rc._card_attributes(document, project, template_id) or {}
    declaration = attributes.get(field)
    if isinstance(declaration, Mapping):
        return _members_of(declaration.get("default"))
    return []


def _members_of(value: Any) -> list[dict]:
    """把一次覆盖值读成成员列表（非列表/坏项一律忽略）。"""
    if isinstance(value, Mapping):
        return [dict(value)]                 # 单值写成集合时的容错
    if isinstance(value, list):
        return [dict(item) for item in value if isinstance(item, Mapping)]
    return []


def _member_index(members: list[dict],
                  target: Mapping[str, Any] | None) -> int | None:
    """按二元素身份 `(mapId, locationId)` 找下标。"""
    if not isinstance(target, Mapping):
        return None
    wanted = _member_key(target)
    if wanted == ("", ""):
        return None
    for index, one in enumerate(members):
        if _member_key(one) == wanted:
            return index
    return None
