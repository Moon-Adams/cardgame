"""M005：规则工程的**引用候选**读取 + **引用写入**模型。

四件事：

- `read_reference_source(text)` —— 读作者**明确选取**的已保存规则工程 UTF-8 文本，
  返回既有 `material_document.ReadResult`（**不另造结果类型**）；
- `reference_candidates(project, ref_kind)` —— 按引用类型枚举**可保存**的候选；
- `reference_index(project)` —— 把上一项按 refKind 打成一个索引，供当前工程使用；
- `edit_reference(...)` —— 把**单值引用**或**引用集合**写进物料的卡牌属性。

候选口径**照抄**编辑器既有实现
`packages/editor/src/rules-v1/cardForm.ts` 的 `listCardSetReferenceIds`，
不另立一套：

| refKind | 来源 | 取值 |
| --- | --- | --- |
| `player` / `region` | `document.definitions` | `kind == refKind` 的 `id` |
| `flow` | `document.flows` | `id` |
| `card` | `document.initialSetup.cards` | `id` |
| `match` | 恒为自身 | `["self"]` |
| `real_state` | —— | **空**（运行态，不列入可保存候选） |
| `location` | 地图**实例** | `{"mapId", "locationId"}`（见下） |
| `map` / `pawn` / `site_piece` / `die` / `marker` / `resource` | `initialSetup.materials` | `definition.body.materialKind == refKind` 的**实例** `id` |

两条容易搞错的地方，都在这里显式处理：

1. **`location` 不是标量**。TS 的 `listCardSetReferenceIds` 对 `location` 返回
   空数组，位置候选由别的入口给。本模块按 C491 第 3 条改成：
   `rules_locations.map_instance_ids(project)` 逐实例
   `location_candidates(project, mapId)`，返回 `{"mapId","locationId"}`。
   `boardA` 与 `boardB` 同用 `route` 定义、地名完全相同，**必须靠 `mapId` 区分**；
   `route` 是定义 ID，`boardA` 才是实例 ID，定义 ID 不作为候选。
2. **缺项不造候选**。样例工程没有 `player` 定义、没有 `site_piece` 实例，
   对应候选就是**空列表**——不补占位、不猜。

写入这一侧（C492）另有三条**不改全局**的边界：

- `material_document.WRITABLE_REF_KINDS` 仍是 `("match",)`，**不动**。
  `validate_typed_default` 对引用只接受 `match`/`self` 的既有范围**保持不变**；
  位置等引用由本模块按**候选实际值**判归属（`edit_reference` 自带校验）。
- 只改副本上的 `body.cardAttributes[field]`，最后走
  `material_document.validate_material_package` 按版本校验，返回**新包**。
- 失败一律 `package=None` + `diagnostics`，输入包、索引、草稿都不变。

只读保证（读取侧）：`read_reference_source` 只解析文本；`reference_candidates`
与 `reference_index` 只读传入的工程映射，不改它、不写文件、不连接在用窗口。
"""

from __future__ import annotations

import copy
import re
from typing import Any, Mapping, Sequence


from . import material_document as md
from . import rules_document as rd
from . import rules_locations as rl

__all__ = [
    "read_reference_source",
    "reference_candidates",
    "reference_index",
    "edit_reference",
    "clear_reference",
    "set_reference_nullable",
    "SCALAR_REF_KINDS",
    "MATERIAL_REF_KINDS",
    "NON_PERSISTABLE_REF_KINDS",
    "WRITABLE_TYPES",
]

#: 与 `cardForm.ts` 的 `CARD_FIELD_REF_KINDS` 同口径（契约的 13 种）。
SCALAR_REF_KINDS = ("match", "player", "region", "flow", "real_state", "card",
                    "map", "pawn", "site_piece", "die", "marker", "resource",
                    "location")

#: 走 `initialSetup.materials` + `body.materialKind` 的几种（返回**实例** id）。
MATERIAL_REF_KINDS = ("map", "pawn", "site_piece", "die", "marker", "resource")

#: **不列入**可保存候选的类型：运行态不落盘。
NON_PERSISTABLE_REF_KINDS = ("real_state",)

#: `edit_reference` 接的两种属性类型（单值引用、引用集合）。
WRITABLE_TYPES = ("ref", "bounded_set")

#: 属性名规则与 `apply_card_field_changes` 一致（复用同一口径，不另立一套）。
_FIELD_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")



# ── 读取已保存工程（只读）───────────────────────────────────────────

def read_reference_source(text: str) -> md.ReadResult:
    """读一份作者的已保存规则工程文本，返回既有 `ReadResult`。

    完全委托 `rules_document.read_rules_project`：失败时它的
    `diagnostics` 原样保留，成功时 `package`/`text` 原样给出。
    **不写回文件、不打开窗口、不碰运行中的会话。**
    """
    if not isinstance(text, str):
        # 形状先行：非文本直接给出诊断，不让下游抛原始异常。
        # 路径沿用本模块既有约定（JSON 指针），这里指"整份来源文本"。
        return md.ReadResult(
            package=None,
            diagnostics=[md.Diagnostic(
                "$", f"来源必须是规则工程文本（str），收到 "
                     f"{type(text).__name__}")],
            text="")
    return rd.read_rules_project(text)


# ── 枚举候选（只读）─────────────────────────────────────────────────

def reference_candidates(project: Mapping[str, Any],
                         ref_kind: str) -> list[str | dict]:
    """按引用类型列出**可保存**的候选，保持来源顺序。

    - 标量类型返回 `list[str]`；
    - `location` 返回 `[{"mapId","locationId"}, ...]`；
    - 未知类型、以及 `real_state`，返回空列表（不造候选）。
    """
    if not isinstance(ref_kind, str):
        return []
    kind = ref_kind
    if kind in NON_PERSISTABLE_REF_KINDS:
        return []
    if kind == "location":
        return _location_candidates(project)

    document = _document(project)
    if kind in ("player", "region"):
        return _definition_ids(document, kind)
    if kind == "flow":
        return _ids(document.get("flows"))
    if kind == "card":
        return _ids((document.get("initialSetup") or {}).get("cards"))
    if kind == "match":
        # 对局恒为自身：这是**唯一**不来自工程的候选。
        return ["self"]
    if kind in MATERIAL_REF_KINDS:
        return _material_instance_ids(document, kind)
    return []


def _location_candidates(project: Mapping[str, Any]) -> list[dict]:
    """每个地图**实例**各自给候选，保留 `mapId` 与 `locationId`。

    同名地点在两个实例上得到两条 `mapId` 不同的引用 —— 这是有意的：
    引用必须记住**哪张地图**，否则重开后就分不清作者意图。
    """
    found: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for map_id in rl.map_instance_ids(project):
        for one in rl.location_candidates(project, map_id):
            key = (str(one.get("mapId")), str(one.get("locationId")))
            if key in seen:
                continue
            seen.add(key)
            found.append({"mapId": key[0], "locationId": key[1]})
    return found


def _material_instance_ids(document: Mapping[str, Any],
                           material_kind: str) -> list[str]:
    """`materialKind` 命中的**实例** id；定义（模板）id 不算候选。"""
    material_kinds: dict[str, str] = {}
    for one in document.get("definitions") or []:
        if not isinstance(one, Mapping):
            continue
        identifier = one.get("id")
        if not isinstance(identifier, str) or identifier == "":
            continue
        body = one.get("body") or {}
        material_kinds[identifier] = str(
            body.get("materialKind") if isinstance(body, Mapping) else "")
    found: list[str] = []
    setup = document.get("initialSetup") or {}
    for one in setup.get("materials") or []:
        if not isinstance(one, Mapping):
            continue
        identifier = one.get("id")
        definition_id = one.get("definitionId")
        if not isinstance(identifier, str) or identifier == "":
            continue
        if not isinstance(definition_id, str) or definition_id == "":
            continue
        if material_kinds.get(definition_id) == material_kind:
            found.append(identifier)
    return found


def _definition_ids(document: Mapping[str, Any], kind: str) -> list[str]:
    found: list[str] = []
    for one in document.get("definitions") or []:
        if not isinstance(one, Mapping):
            continue
        if str(one.get("kind") or "") != kind:
            continue
        identifier = one.get("id")
        if isinstance(identifier, str) and identifier:
            found.append(identifier)
    return found


def _ids(nodes: Any) -> list[str]:
    """按来源顺序取 `id`，空/非字符串跳过（与 TS 的 `ids()` 同口径）。"""
    if not isinstance(nodes, Sequence) or isinstance(nodes, (str, bytes)):
        return []
    found: list[str] = []
    for one in nodes:
        if not isinstance(one, Mapping):
            continue
        identifier = one.get("id")
        if isinstance(identifier, str) and identifier != "":
            found.append(identifier)
    return found


def _document(project: Mapping[str, Any]) -> Mapping[str, Any]:
    """工程里那份 `document`；形状不对时给空映射（只读，不抛）。"""
    if not isinstance(project, Mapping):
        return {}
    document = project.get("document")
    return document if isinstance(document, Mapping) else {}


# ── 候选索引（C492 第 1 条）─────────────────────────────────────────

def reference_index(project: Mapping[str, Any]) -> dict[str, list]:
    """把当前工程的**全部** refKind 候选打成一个索引。

    输入是 `read_reference_source` 成功后的 `package`。每个 refKind 调一次
    `reference_candidates`，所以口径与单查完全一致（不另算一遍）。

    - **不同工程要重新计算**：索引反映的是传入的这份工程，调用者负责传当前索引；
    - **索引不入物料包**：它是编辑期的查询结果，不写进任何待存文件。
    """
    return {kind: reference_candidates(project, kind)
            for kind in SCALAR_REF_KINDS}


# ── 引用写入（C492 第 2、3 条）──────────────────────────────────────

def edit_reference(package: Mapping[str, Any], material_id: str, field: str,
                   declaration: Mapping[str, Any],
                   candidate_index: Mapping[str, Any]) -> md.EditResult:
    """把单值引用或引用集合写进物料的 `body.cardAttributes[field]`。

    参数按 C492 第 2 条：`declaration` 提交 `type`、`refKind`、`default`；
    集合另有 `itemType=ref`、`maxCount`，`minCount` 可选。

    行为：

    - 字段**不存在时新建**；已存在时**只改同类同 `refKind`** 的引用，
      保留原 `source`、`nullable` 等权限位、`label`/`unit` 等扩展，以及
      未被本次声明显式改动的容量键；
    - 归属以**候选实际值**判断：地点同时核 `mapId` 与 `locationId`，
      单值与集合共用同一套判断；
    - 集合按现行声明核容量、成员类型、唯一性，并**保留输入顺序**；
    - 成功只在副本上改目标属性，随后走 `validate_material_package` 按版本校验，
      返回**新包**；失败 `package=None` + `diagnostics`，输入包/索引/草稿不变。

    本片**不做**：显式 `null` 的新建与清空、权限（`nullable`）编辑——
    按 C492 第 2 条留后片，这里明确拒绝而不是悄悄忽略。
    """
    # ---- ① 形状 ----
    if not isinstance(package, Mapping):
        return _references_fail("$.package", "物料包必须是对象")
    if not isinstance(material_id, str) or material_id == "":
        return _references_fail("$.materialId", "materialId 必须是非空字符串")
    if not isinstance(field, str) or field == "":
        return _references_fail("$.cardAttributes", "字段名必填")
    if not _FIELD_NAME.fullmatch(field):
        return _references_fail(
            f"$.cardAttributes.{field}",
            "字段名只能用字母/数字/下划线且不以数字开头")
    if not isinstance(declaration, Mapping):
        return _references_fail(f"$.cardAttributes.{field}.declaration",
                                "declaration 必须是对象")
    if not isinstance(candidate_index, Mapping):
        return _references_fail("$.candidateIndex", "候选索引必须是对象")

    field_type = declaration.get("type")
    if field_type not in WRITABLE_TYPES:
        return _references_fail(
            f"$.cardAttributes.{field}.type",
            f"本入口只写 {WRITABLE_TYPES[0]}/{WRITABLE_TYPES[1]}，"
            f"收到 {field_type!r}")
    is_set = field_type == "bounded_set"

    # ---- ② refKind 门 ----
    ref_kind = declaration.get("refKind")
    if not isinstance(ref_kind, str) or ref_kind == "":
        return _references_fail(f"$.cardAttributes.{field}.refKind",
                                "引用必须声明 refKind（引用哪类对象）")
    if ref_kind not in SCALAR_REF_KINDS:
        return _references_fail(
            f"$.cardAttributes.{field}.refKind",
            f"未知 refKind {ref_kind!r}；允许 {list(SCALAR_REF_KINDS)}")
    if ref_kind in NON_PERSISTABLE_REF_KINDS:
        return _references_fail(
            f"$.cardAttributes.{field}.refKind",
            f"refKind={ref_kind!r} 是运行态，不能写进物料模板")

    # ---- ③ 物料与既有声明 ----
    material = md.find_material(package, material_id)
    if material is None:
        return _references_fail("$.materials",
                                f"没有物料 {material_id!r}")
    body = material.get("body")
    if body is not None and not isinstance(body, Mapping):
        return _references_fail(f"$.materials.{material_id}.body",
                                "body 不是对象")
    attributes = (body or {}).get("cardAttributes")
    if attributes is not None and not isinstance(attributes, Mapping):
        return _references_fail(
            f"$.materials.{material_id}.cardAttributes",
            "cardAttributes 不是对象")
    existing = (attributes or {}).get(field)
    path = f"$.materials.{material_id}.cardAttributes.{field}"

    if isinstance(existing, Mapping):
        existing_type = str(existing.get("type") or "")
        existing_source = str(existing.get("source") or "")
        if existing_type == "derived" or existing_source == "derived":
            return _references_fail(path, "derived 属性只读（本入口不改派生来源）")
        if existing_type != field_type:
            return _references_fail(
                path,
                f"已有属性类型是 {existing_type!r}，本入口只改同类"
                f"（{field_type!r}），不覆盖其他类型")
        existing_kind = str(existing.get("refKind") or "")
        if existing_kind != ref_kind:
            return _references_fail(
                path,
                f"已有属性 refKind 是 {existing_kind!r}，本入口只改同 refKind"
                f"（{ref_kind!r}）")
    elif existing is not None:
        return _references_fail(
            path, f"已有属性不是对象（{type(existing).__name__}），不能按引用改写")

    # ---- ④ 候选 ----
    candidates = candidate_index.get(ref_kind)
    if not isinstance(candidates, Sequence) or isinstance(candidates, (str, bytes)):
        return _references_fail(
            f"$.candidateIndex.{ref_kind}",
            f"索引里没有 {ref_kind} 的候选列表（换工程后要重新计算索引）")
    if not candidates:
        return _references_fail(
            f"$.candidateIndex.{ref_kind}",
            f"当前工程没有 {ref_kind} 候选，无法写入引用")

    # ---- ⑤ 声明与值 ----
    if "default" not in declaration:
        return _references_fail(f"{path}.default",
                                "必须给出 default（本片不做清空）")
    value = declaration.get("default")
    if value is None:
        return _references_fail(
            f"{path}.default",
            "显式 null 的新建与清空留后片（本片只写真实候选值）")

    if not is_set:
        problem = _member_problem(value, ref_kind, candidates)
        if problem:
            return _references_fail(f"{path}.default", problem)
        count = 1
    else:
        if str(declaration.get("itemType") or "") != "ref":
            return _references_fail(f"{path}.itemType",
                                    "引用集合必须声明 itemType=ref")
        if not isinstance(value, list):
            return _references_fail(f"{path}.default",
                                    "引用集合的 default 必须是数组")
        max_count = declaration.get("maxCount")
        if not _is_count(max_count):
            return _references_fail(f"{path}.maxCount",
                                    "引用集合必须声明非负整数 maxCount")
        # C494：**按有效声明验证**。显式给出的下限优先；没显式给就继承同字段
        # 现有的 minCount（合并那一步本来就会留着它）；两者都没有才按 0。
        # 旧实现这里一律 `declaration.get("minCount", 0)`，验证用 0、合并却保留
        # 旧值 2，于是「一项」也能通过并把 minCount=2 一起写回去。
        if "minCount" in declaration:
            min_count = declaration.get("minCount")
        elif isinstance(existing, Mapping) and "minCount" in existing:
            min_count = existing.get("minCount")
        else:
            min_count = 0
        if not _is_count(min_count):
            return _references_fail(f"{path}.minCount",
                                    "minCount 必须是非负整数")
        if min_count > max_count:
            return _references_fail(
                f"{path}.minCount",
                f"minCount（{min_count}）不能大于 maxCount（{max_count}）")
        if len(value) > max_count:
            return _references_fail(
                f"{path}.default",
                f"成员 {len(value)} 项超过 maxCount {max_count}")
        if len(value) < min_count:
            return _references_fail(
                f"{path}.default",
                f"成员 {len(value)} 项少于 minCount {min_count}")
        seen: set[tuple] = set()
        for position, member in enumerate(value):
            problem = _member_problem(member, ref_kind, candidates)
            if problem:
                return _references_fail(f"{path}.default[{position}]", problem)
            key = _member_key(member, ref_kind)
            if key in seen:
                return _references_fail(
                    f"{path}.default[{position}]",
                    f"重复成员：{_show(member)}（同一引用不能出现两次）")
            seen.add(key)
        count = len(value)

    # ---- ⑥ 合并声明（保留既有元数据）----
    merged: dict[str, Any] = dict(existing) if isinstance(existing, Mapping) else {}
    merged["type"] = field_type
    merged["refKind"] = ref_kind
    merged["default"] = copy.deepcopy(value)
    if is_set:
        merged["itemType"] = "ref"
        merged["maxCount"] = declaration.get("maxCount")
        # C494：写回的必须是**刚才验证用的那个**有效下限，不能「验证按 0、
        # 合并留旧值」。`min_count` 在上面已经算好（显式 → 既有 → 0）。
        merged["minCount"] = min_count

    # ---- ⑦ 只在副本上落地，再按版本校验 ----
    candidate = copy.deepcopy(dict(package))
    target = md.find_material(candidate, material_id)
    target_body = target.setdefault("body", {})
    bucket = target_body.get("cardAttributes")
    if not isinstance(bucket, dict):
        bucket = {}
        target_body["cardAttributes"] = bucket
    bucket[field] = merged

    problems = md.validate_material_package(candidate)
    if problems:
        return md.EditResult(None, problems)
    return md.EditResult(candidate, [],
                         {"field": field, "type": field_type,
                          "refKind": ref_kind, "count": count,
                          "created": not isinstance(existing, Mapping)})


def _member_problem(member: Any, ref_kind: str,
                    candidates: Sequence[Any]) -> str:
    """一个引用成员是否落在候选里；返回 `""` 表示通过。"""
    if ref_kind == "location":
        if not isinstance(member, Mapping):
            return f"地点引用必须是 {{mapId, locationId}} 对象，收到 {type(member).__name__}"
        map_id = member.get("mapId")
        location_id = member.get("locationId")
        if not isinstance(map_id, str) or map_id == "":
            return "地点引用的 mapId 必填（字符串）"
        if not isinstance(location_id, str) or location_id == "":
            return "地点引用的 locationId 必填（字符串）"
        stray = set(member) - {"mapId", "locationId"}
        if stray:
            return f"地点引用只接受 mapId/locationId，多了 {sorted(stray)}"
        for one in candidates:
            if (isinstance(one, Mapping)
                    and one.get("mapId") == map_id
                    and one.get("locationId") == location_id):
                return ""
        return (f"地点 {map_id}/{location_id} 不在当前工程的候选里"
                "（错属，或用了定义 ID 当 mapId）")
    if not isinstance(member, str) or member == "":
        return f"{ref_kind} 引用必须是候选字符串 id，收到 {type(member).__name__}"
    if member not in candidates:
        return f"{ref_kind} 引用 {member!r} 不在当前工程的候选里（候选已失效）"
    return ""


def _member_key(member: Any, ref_kind: str) -> tuple:
    """唯一性判等用的规范键：地点按 mapId+locationId，其余按值。"""
    if ref_kind == "location" and isinstance(member, Mapping):
        return (str(member.get("mapId")), str(member.get("locationId")))
    return (member,)


def _show(value: Any) -> str:
    if isinstance(value, Mapping):
        return f"{value.get('mapId')}/{value.get('locationId')}"
    return repr(value)


def _is_count(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _references_fail(path: str, message: str) -> md.EditResult:
    """引用写入的具名拒绝：`package=None` + 一条定位诊断。"""
    return md.EditResult(None, [md.Diagnostic(path, message)])


# ── 已有可空单值的主动清空（C497 第 1、2 条）─────────────────────────

def clear_reference(package: Mapping[str, Any], material_id: str,
                    field: str) -> md.EditResult:
    """把**已有**可空单值引用显式清空为 `null`（作者主动操作）。

    契约依据（`author-package.schema.json` 的 `CardField.allOf`）：

    - `type=ref` 且 `nullable=true` → `default` **可以是** `null`；
    - `type=ref` 但没声明 `nullable` → `default` **不得**为 `null`；
    - `bounded_set` 的 `default` **永远是数组**，空列表 `[]` 与 `null`
      **含义不同** —— 所以集合不走这个入口（要清成员应改集合本身）。

    因此本函数只在下面**全部**成立时才动手：

    1. 该字段已存在，且 `type == "ref"`（集合拒绝）；
    2. 不是派生（`type`/`source` 都不是 `derived`）；
    3. `nullable` 是**布尔真**（`"true"` 这种字符串不算）；
    4. `refKind` 仍在现行限制内（`real_state` 等运行态仍拒绝）。

    成功只在**副本**上把目标 `default` 写成 `None`，保留 `nullable`、`source`、
    其他元数据与同卡其他字段；随后按版本走 `validate_material_package`。
    拒绝时返回定位诊断，**输入包与草稿都不变**。

    清空**不需要**候选值：这里不查 `candidate_index`，也不虚构一个地点。
    """
    # ---- ① 形状 ----
    if not isinstance(package, Mapping):
        return _references_fail("$.package", "物料包必须是对象")
    if not isinstance(material_id, str) or material_id == "":
        return _references_fail("$.materialId", "materialId 必须是非空字符串")
    if not isinstance(field, str) or field == "":
        return _references_fail("$.cardAttributes", "字段名必填")
    if not _FIELD_NAME.fullmatch(field):
        return _references_fail(
            f"$.cardAttributes.{field}",
            "字段名只能用字母/数字/下划线且不以数字开头")

    # ---- ② 定位物料与字段（与写入共用同一套定位/诊断口径）----
    material = md.find_material(package, material_id)
    if material is None:
        return _references_fail("$.materials", f"没有物料 {material_id!r}")
    body = material.get("body")
    if body is not None and not isinstance(body, Mapping):
        return _references_fail(f"$.materials.{material_id}.body",
                                "body 不是对象")
    attributes = (body or {}).get("cardAttributes")
    if attributes is not None and not isinstance(attributes, Mapping):
        return _references_fail(
            f"$.materials.{material_id}.cardAttributes",
            "cardAttributes 不是对象")
    path = f"$.materials.{material_id}.cardAttributes.{field}"
    existing = (attributes or {}).get(field)
    if not isinstance(existing, Mapping):
        return _references_fail(
            path, f"没有可清空的引用字段 {field!r}（本入口只清已有的）")

    # ---- ③ 只清"已有可空单值引用" ----
    field_type = str(existing.get("type") or "")
    source = str(existing.get("source") or "")
    if field_type == "derived" or source == "derived":
        return _references_fail(path, "derived 属性只读（本入口不改派生来源）")
    if field_type == "bounded_set":
        return _references_fail(
            path,
            "集合的清空是**空数组**，与 null 含义不同；本入口只清单值引用")
    if field_type != "ref":
        return _references_fail(
            path, f"{field_type!r} 属性不是单值引用，不能清空成 null")
    nullable = existing.get("nullable")
    if not (isinstance(nullable, bool) and nullable is True):
        return _references_fail(
            path,
            "该字段没有声明 nullable=true，清空成 null 会被契约拒绝"
            "（要允许为空须先改声明，另片）")
    ref_kind = str(existing.get("refKind") or "")
    if ref_kind == "":
        return _references_fail(f"{path}.refKind", "引用缺少 refKind")
    if ref_kind not in SCALAR_REF_KINDS:
        return _references_fail(
            f"{path}.refKind",
            f"未知 refKind {ref_kind!r}；允许 {list(SCALAR_REF_KINDS)}")
    if ref_kind in NON_PERSISTABLE_REF_KINDS:
        return _references_fail(
            f"{path}.refKind",
            f"refKind={ref_kind!r} 是运行态，不写进物料模板")

    # ---- ④ 只在副本上清空，再按版本校验 ----
    candidate = copy.deepcopy(dict(package))
    target = md.find_material(candidate, material_id)
    bucket = target.setdefault("body", {}).setdefault("cardAttributes", {})
    if not isinstance(bucket, dict):
        return _references_fail(
            f"$.materials.{material_id}.cardAttributes",
            "cardAttributes 不是对象")
    cleared = dict(bucket[field])
    cleared["default"] = None
    bucket[field] = cleared

    problems = md.validate_material_package(candidate)
    if problems:
        return md.EditResult(None, problems)
    return md.EditResult(candidate, [],
                         {"field": field, "type": field_type,
                          "refKind": ref_kind, "cleared": True,
                          "was": existing.get("default")})


# ── 单值引用的"允许为空"声明（C498 补单 M005-NULL-FLAG）───────────────

def set_reference_nullable(package: Mapping[str, Any], material_id: str,
                           field: str, enabled: bool) -> md.EditResult:
    """把**已有**单值引用的 `nullable` 声明改成 `enabled`。

    只改**声明**，不动当前值：允许为空时保留原 `default`（作者的地点是作者
    选的，不能因为放开许可就被清掉）。

    只对下面**全部**成立的字段生效（与 `clear_reference` 同一接受面）：

    1. 字段已存在，且 `type == "ref"`（**集合不开放**：集合的 `nullable`
       管的是成员能不能为 null，与单值不是一件事）；
    2. 不是派生（`type`/`source` 都不是 `derived`）；
    3. `refKind` 仍在持久化限制内（`real_state` 等运行态不写进模板）。

    关闭（`enabled=False`）时另有一条硬门：**当前 `default` 已经是 `null`
    就拒绝**——编译器（`compile.py` 的 `COMPILE-011`）要求"显式为 null 必须
    同时声明 nullable: true"，先关许可会直接产出编不过的工程。
    提示先选一个目标地点，而不是替作者清掉或保留一个非法组合。

    成功只在副本上改 `nullable`，随后按版本走 `validate_material_package`；
    拒绝返回定位诊断且输入包不变。
    """
    # ---- ① 形状 ----
    if not isinstance(package, Mapping):
        return _references_fail("$.package", "物料包必须是对象")
    if not isinstance(material_id, str) or material_id == "":
        return _references_fail("$.materialId", "materialId 必须是非空字符串")
    if not isinstance(field, str) or field == "":
        return _references_fail("$.cardAttributes", "字段名必填")
    if not _FIELD_NAME.fullmatch(field):
        return _references_fail(
            f"$.cardAttributes.{field}",
            "字段名只能用字母/数字/下划线且不以数字开头")
    if not isinstance(enabled, bool):
        return _references_fail(
            f"$.cardAttributes.{field}.nullable",
            f"enabled 必须是布尔，收到 {type(enabled).__name__}")

    # ---- ② 定位（与 clear_reference 同一套口径）----
    material = md.find_material(package, material_id)
    if material is None:
        return _references_fail("$.materials", f"没有物料 {material_id!r}")
    body = material.get("body")
    if body is not None and not isinstance(body, Mapping):
        return _references_fail(f"$.materials.{material_id}.body",
                                "body 不是对象")
    attributes = (body or {}).get("cardAttributes")
    if attributes is not None and not isinstance(attributes, Mapping):
        return _references_fail(
            f"$.materials.{material_id}.cardAttributes",
            "cardAttributes 不是对象")
    path = f"$.materials.{material_id}.cardAttributes.{field}"
    existing = (attributes or {}).get(field)
    if not isinstance(existing, Mapping):
        return _references_fail(
            path, f"没有可改的引用字段 {field!r}（本入口只改已有的）")

    # ---- ③ 只改"已有可持久化单值引用" ----
    field_type = str(existing.get("type") or "")
    source = str(existing.get("source") or "")
    if field_type == "derived" or source == "derived":
        return _references_fail(path, "derived 属性只读（本入口不改派生来源）")
    if field_type == "bounded_set":
        return _references_fail(
            path, "集合的 nullable 管的是成员，与单值不是一件事；本入口只改单值")
    if field_type != "ref":
        return _references_fail(
            path, f"{field_type!r} 属性不是引用，没有 nullable 可改")
    ref_kind = str(existing.get("refKind") or "")
    if ref_kind == "":
        return _references_fail(f"{path}.refKind", "引用缺少 refKind")
    if ref_kind not in SCALAR_REF_KINDS:
        return _references_fail(
            f"{path}.refKind",
            f"未知 refKind {ref_kind!r}；允许 {list(SCALAR_REF_KINDS)}")
    if ref_kind in NON_PERSISTABLE_REF_KINDS:
        return _references_fail(
            f"{path}.refKind",
            f"refKind={ref_kind!r} 是运行态，不写进物料模板")

    # ---- ④ 关闭许可时：当前为显式 null 就拒绝（否则编不过）----
    if not enabled and "default" in existing and existing.get("default") is None:
        return _references_fail(
            path,
            "当前 default 是显式 null，不能关闭「允许为空」"
            "（编译器要求显式 null 必须声明 nullable: true）；"
            "请先选一个目标地点，再关闭")

    # ---- ⑤ 只在副本上改声明，再按版本校验 ----
    candidate = copy.deepcopy(dict(package))
    target = md.find_material(candidate, material_id)
    bucket = target.setdefault("body", {}).setdefault("cardAttributes", {})
    if not isinstance(bucket, dict):
        return _references_fail(
            f"$.materials.{material_id}.cardAttributes",
            "cardAttributes 不是对象")
    changed = dict(bucket[field])
    changed["nullable"] = enabled
    bucket[field] = changed

    problems = md.validate_material_package(candidate)
    if problems:
        return md.EditResult(None, problems)
    return md.EditResult(candidate, [],
                         {"field": field, "refKind": ref_kind,
                          "nullable": enabled,
                          "default": changed.get("default")})

