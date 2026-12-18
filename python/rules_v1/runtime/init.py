"""对局初始化编排（P4，TASK-11）：按作者定义与 initialSetup 构造并核验初态。

语义：先对定义、放置引用与容量做**全量核验**，全部通过后才构造状态；任一失败抛
BusinessFailure 且不返回部分状态（不可变值对象使部分状态无法外泄）。成功后生命周期
由 preparing 进入 active，并发出首个宿主实例身份 `inst-1`。

范围边界：只处理本轮 L0/通用初始放置，不展开规则特定的初始化脚本、不调用事件队列；
初始化期间的挂起/恢复与外部通知继续由 host_runtime 承担。
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, replace
from typing import Any, Mapping, Sequence

from rules_v1.domain import match as match_domain
from rules_v1.domain.errors import BusinessFailure
from rules_v1.domain.match_options import (
    check_match_options, make_region_policy, opening_member_kinds,
    resolve_match_parameters, validate_match_options_state,
)
from rules_v1.domain.table_setup import check_table_setup
from rules_v1.model.instance import MatchState, RegionTemplate
from rules_v1.model.identity import LocationRef, NON_CARD_MATERIAL_KINDS, ObjectRef
from rules_v1.model.representations import AuthorPackage
from rules_v1.runtime.host_runtime import HostLifecycle


@dataclass(frozen=True)
class InitializationResult:
    """初始化产物：已激活的对局状态与宿主生命周期。"""
    state: MatchState
    host: HostLifecycle


# 0.2.9 里由 `materialIndex` 表达的非卡物料种类；这些引用在建局时绑定成本局 `ObjectRef`。



def _def_attr(one: object, name: str) -> object:
    """定义条目既可能是对象、也可能是**普通字典**（作者 JSON 原样传入）。

    编译器一直按这两种形态取值；建局与读值必须一致，否则同一份作者文件
    在编译端能过、在运行端报 "definition without id"。
    """
    if isinstance(one, Mapping):
        return one.get(name)
    return getattr(one, name, None)


def _region_capacities(definition: Any) -> Mapping[str, int] | None:
    body = _def_attr(definition, "body")
    if not isinstance(body, Mapping):
        return None
    capacities = body.get("capacities")
    if not isinstance(capacities, Mapping):
        return None
    return {str(k): int(v) for k, v in capacities.items()}


class _IndexWrapper:
    """把**原始 `cardIndex` 字典**包成 `initialize_card_values` 认的形状。

    那个函数读的是编译产物对象的 `.cardIndex` 属性；而这里调用方可能直接传
    `cardIndex` 那份字典，所以用一个极小的适配器，不复制数据。
    """

    __slots__ = ("cardIndex",)

    def __init__(self, card_index: Mapping[str, Any]) -> None:
        self.cardIndex = card_index


class DerivedFieldUnavailable(BusinessFailure):
    """**R269 / C 244 工单第 3 条**：`derived` 字段的**求值尚未实现**。

    契约要求「实现**只读字段入口**，按实例和同一已提交快照绑定 self；
    共用 `exit_eval` 的节点运算，每次求值独立缓存」。**求值这一层还没接** ——
    所以读 `derived` 字段时**明确抛出这个异常**，而不是让它退化成
    `KeyError`（那种错会让人以为是字段没声明，难以定位）。
    """


def evaluate_derive(derive: Mapping[str, object],
                    read_field) -> object:
    """**R270 / C 244 工单第 3 条**：对 `derive` 求值（只读、按节点依赖顺序）。

    - `constant` 节点 → 返回它的 `literal`；
    - `read` 节点 → 用调用方给的 `read_field(fieldName)` 取当前已提交快照里的值；
    - `tool` 节点 → 复用 `exit_eval` 同一套节点运算（`query.predicates.evaluate`），
      **不另写一套**（工单原话「共用 `exit_eval` 的节点运算」）。

    **每次调用独立缓存**（工单原话「每次求值独立缓存」）—— 缓存只活在本函数内，
    不跨调用共享，所以不会读到上一次求值的陈旧值。

    未知工具 / 求值错误 → 抛 `DerivedFieldUnavailable`（带具体原因），
    不静默返回 None。
    """
    from rules_v1.query.predicates import EvalError, evaluate

    nodes = derive.get("nodes")
    result_id = derive.get("result")
    if not isinstance(nodes, Sequence) or isinstance(nodes, (str, bytes)):
        raise DerivedFieldUnavailable(
            "derived_field_unavailable", "derive.nodes 不是数组")
    by_id: dict[str, Mapping[str, object]] = {}
    for n in nodes:
        if isinstance(n, Mapping) and isinstance(n.get("id"), str):
            by_id[str(n["id"])] = n
    if not isinstance(result_id, str) or result_id not in by_id:
        raise DerivedFieldUnavailable(
            "derived_field_unavailable",
            f"derive.result {result_id!r} 没有对应节点")

    cache: dict[str, object] = {}

    def value_of(node_id: str) -> object:
        if node_id in cache:
            return cache[node_id]
        node = by_id.get(node_id)
        if node is None:
            raise DerivedFieldUnavailable(
                "derived_field_unavailable", f"引用了未知节点 {node_id!r}")
        kind = str(node.get("kind"))
        if kind == "constant":
            # **R272**：正式 literal 是 TypedValue（{type, value}），要取 value；
            # 也接受旧的裸值。
            lit = node.get("literal")
            if isinstance(lit, Mapping) and "value" in lit:
                lit = lit.get("value")
            cache[node_id] = lit
            return cache[node_id]
        if kind == "read":
            read_name = node.get("readField")
            if not isinstance(read_name, str):
                raise DerivedFieldUnavailable(
                    "derived_field_unavailable",
                    f"read 节点 {node_id!r} 缺 readField")
            val = read_field(read_name)
            cache[node_id] = val
            return val
        if kind == "tool":
            tool = node.get("tool")
            vals = []
            for arg in (node.get("args") or ()):
                if not isinstance(arg, Mapping):
                    continue
                if "from" in arg:
                    vals.append(value_of(str(arg["from"])))
                elif "literal" in arg:
                    vals.append(arg["literal"])
            out = evaluate(str(tool), tuple(vals))
            if isinstance(out, EvalError):
                raise DerivedFieldUnavailable(
                    "derived_field_unavailable",
                    f"节点 {node_id!r} 的工具 {tool!r} 求值失败：{out}")
            cache[node_id] = out
            return out
        raise DerivedFieldUnavailable(
            "derived_field_unavailable", f"节点 {node_id!r} 的 kind {kind!r} 不支持")

    return value_of(result_id)


def card_field(state: MatchState, card_id: str, field: str,
               definitions: Mapping[str, object] | None = None,
               card_index: Mapping[str, object] | None = None) -> object:
    """**只读字段入口**（C 244 工单第 3 条）：按 `source` 分发读一张牌的字段值。

    - `instance`（缺省）：读本局已提交的 `state.cardValues`；
    - `fixed`：读**定义里的 default**（不随实例变化，也不接受开局覆盖）；
    - `derived`：**求值尚未实现** → 抛 `DerivedFieldUnavailable`（不静默返回 None）。

    这样"字段没声明"（KeyError）与"派生值还读不出来"（本异常）**可区分**，
    正是工单要求的「按实例和同一已提交快照绑定 self」的前置一步。
    """
    values = (state.cardValues or {}).get(str(card_id))
    if not isinstance(values, Mapping):
        raise KeyError(f"卡牌实例 {card_id!r} 没有本局值")
    # **R271 / C 249**：「**读取两类牌同名固定字段会取到第一类的值**」——
    # 原来这里遍历 definitions 取**第一个**含该字段的定义，于是 A/B 两类牌
    # 都有 `suit` 时，B 类牌会读到 A 类的默认值。必须按**这张牌自己的
    # definitionId** 去取。
    declared = None
    if isinstance(definitions, Mapping):
        decl_id = state.material_instances.get(card_id)
        if decl_id is None and isinstance(card_index, Mapping):
            instances = card_index.get("instances")
            if isinstance(instances, Mapping):
                one = instances.get(str(card_id))
                if isinstance(one, Mapping):
                    decl_id = one.get("definitionId")
        if isinstance(decl_id, str) and decl_id in definitions:
            fields_here = definitions[decl_id]
            if isinstance(fields_here, Mapping):
                declared = fields_here.get(str(field))
        if declared is None:
            # **R274 / C 250**：「**黑牌还能读到仅在红牌声明的字段**」——
            # 我 608 在这里留了"唯一命中就用"的兜底，于是**只在一个定义里声明**的
            # 字段会被**所有牌**读到。这是错的：字段必须属于**这张牌自己的定义**。
            # 拿不到 definitionId 就**不再跨定义猜**，一律要求调用方传 `card_index`。
            if not isinstance(card_index, Mapping):
                raise DerivedFieldUnavailable(
                    "card_field_needs_card_index",
                    f"无法确定卡牌 {card_id!r} 的定义：请传入 card_index"
                    f"（不能再跨定义猜字段 {field!r}）")
            # 定义里没有该字段 = 字段**未声明** → 保持 KeyError 语义
            # （与派生值读不出来那种结构性缺口区分开）。
            raise KeyError(
                f"卡牌 {card_id!r} 的定义里没有声明字段 {field!r}")
    source = (str(declared.get("source") or "instance")
              if isinstance(declared, Mapping) else "instance")
    if source == "derived":
        # **R276 / C 250**：产物里带的是 **deriveJson（JSON 字符串）** ——
        # 不可变、可哈希、可序列化；这里反序列化还原成节点图。
        derive = (declared.get("derive")
                  if isinstance(declared, Mapping) else None)
        if derive is None and isinstance(declared, Mapping):
            raw_derive = declared.get("deriveJson")
            if isinstance(raw_derive, str) and raw_derive:
                import json as _json
                try:
                    derive = _json.loads(raw_derive)
                except ValueError:
                    derive = None
        if not isinstance(derive, Mapping):
            raise DerivedFieldUnavailable(
                "derived_field_unavailable",
                f"字段 {field!r} 是 derived，但定义里没有 derive 对象")
        # 按实例与**同一已提交快照**绑定 self：读字段先看本局 cardValues。
        # **R285 / C 252**：「**二级派生读取**」—— 派生字段**不在** `cardValues` 里
        # （它不落库，是算出来的），所以一级派生读二级派生的 `readField` 会找不到值。
        # 这里在 `values` 里没有时，**递归**求同一张牌定义里的派生字段。
        # 环已在编译期被拒（节点级/字段级都拒），所以递归不会无限下去；
        # 仍加一层 `_stack` 兜底，避免把栈打爆。
        _stack: list[str] = []

        def _read(name: str) -> object:
            key0 = str(name)
            if key0 in values:
                return values[key0]
            # 本定义里的派生字段 → 递归求值
            if isinstance(fields_here, Mapping):
                sub = fields_here.get(key0)
                if (isinstance(sub, Mapping)
                        and str(sub.get("source") or "") == "derived"):
                    if key0 in _stack:
                        raise DerivedFieldUnavailable(
                            "derived_field_unavailable",
                            f"派生字段互读成环：{' -> '.join(_stack + [key0])}")
                    _stack.append(key0)
                    try:
                        return card_field(state, card_id, key0, definitions,
                                          card_index=card_index)
                    finally:
                        _stack.pop()
            raise DerivedFieldUnavailable(
                "derived_field_unavailable",
                f"read 节点要读的字段 {name!r} 在本局没有值")
        return evaluate_derive(derive, _read)
    if source == "fixed":
        if isinstance(declared, Mapping) and "default" in declared:
            return declared["default"]
        if str(field) in values:
            return values[str(field)]
        raise KeyError(f"fixed 字段 {field!r} 在定义里没有 default")
    if str(field) in values:
        return values[str(field)]
    raise KeyError(f"卡牌 {card_id!r} 没有字段 {field!r} 的本局值")


def initialize_card_values(compiled: Any) -> dict[str, dict[str, object]]:
    """从编译产物的 `cardIndex.initialValues` **拷贝**出本局的卡牌初值。

    **R224/89**：每张牌的值独立拷贝（`dict(...)`），这样：
    - 两张牌（同定义）各自的覆盖值互不干扰；
    - 两局之间也互不干扰（不复用同一份可变对象）。

    **R242 / 89 第 4 项**：0.2.6 的字段可以是 `bool` 与 `enum`（字符串），
    所以**不能再按 `int` 过滤**。原来这里有
    `if not isinstance(value, bool) and isinstance(value, int)` ——
    它会把 bool 和 enum 值**全部丢掉**，于是运行时读不到 `high`/`suit`
    （测试直接 `KeyError`）。现在只排除明显不可用的值（`None`/容器），
    整数、布尔、字符串照原样保留。

    没有 `cardIndex`（旧包）→ 返回空 dict，行为完全不变。
    """
    index = getattr(compiled, "cardIndex", None)
    if not isinstance(index, Mapping):
        return {}
    instances = index.get("instances")
    if not isinstance(instances, Mapping):
        return {}
    definitions = index.get("definitions")
    if not isinstance(definitions, Mapping):
        definitions = {}
    out: dict[str, dict[str, object]] = {}
    for card_id, one in instances.items():
        if not isinstance(one, Mapping):
            continue
        initial = one.get("initialValues")
        if not isinstance(initial, Mapping):
            continue
        fields: dict[str, object] = {}
        for name, value in initial.items():
            # **R253 / C 243**：「**已编译的集合默认值在建局时丢失**」——
            # 原来这里把 list 也当"不可用值"跳过，于是 bounded_set 开局就没值。
            # 现在**只跳过 Mapping/tuple**，数组照原样（复制一份）保留。
            # **R281 / 可空 `ref` 的运行期读取**：`None` **不再跳过** ——
            # 可空 `ref` 的默认值就是 `null`，跳过它会让"读这个字段"变成
            # `KeyError`（缺键），而不是返回 `None`。非空字段的 `null` 默认值
            # 在编译期已被拒（0.2.6 要求 nullable + ref），所以把 `None`
            # 当作**显式值**存下来是对的。
            # **R304 / C 255**：「**开局仍丢位置**」。
            # 这里原来把 `Mapping` 一起跳过 —— 但 `refKind: "location"` 的合法值
            # 就是**复合键** `{mapId, locationId}`（一个 Mapping），
            # 于是位置初值在开局时被**静默丢掉**（实测 `cardValues` 里没有该字段）。
            # 复合键是**显式值**，要留下来（拷贝一份，避免和产物共享同一对象）。
            if isinstance(value, Mapping):
                fields[str(name)] = {str(k): v for k, v in value.items()}
                continue
            if isinstance(value, tuple):
                continue
            # **89 · QA-EC89-CARDREAD01**：集合里的**位置字典**必须逐元素拷贝。
            # 原来只 `list(value)`，元素仍与产物（及另一局）**共享同一个 dict** ——
            # 于是改一局的位置会串到另一局（C257 实测 0.2.6 出现该现象）。
            if isinstance(value, list):
                fields[str(name)] = [
                    {str(k): v for k, v in one.items()}
                    if isinstance(one, Mapping) else one
                    for one in value]
            else:
                fields[str(name)] = value
        # `fixed` 字段**不进 `initialValues`**（它不是实例字段），所以运行时要
        # 从**本牌定义的 default** 补进来 —— 否则读一张牌时 `fixed` 字段直接缺失。
        definition_id = str(one.get("definitionId") or "")
        declared = definitions.get(definition_id)
        if isinstance(declared, Mapping):
            for name, decl in declared.items():
                if not isinstance(decl, Mapping):
                    continue
                if str(decl.get("source") or "instance") != "fixed":
                    continue
                value = decl.get("default")
                if isinstance(value, (Mapping, list, tuple)):
                    continue
                fields[str(name)] = value
        out[str(card_id)] = fields
    return out


def _bind_location_refs(values: dict[str, dict[str, Any]],
                        card_index: Mapping[str, Any],
                        match_id: str,
                        material_index: Mapping[str, Any] | None = None
                        ) -> dict[str, dict[str, Any]]:
    """把作者写的**稳定引用**解析成本局身份（不可变对象/本局 id）。

    依据**字段的真实声明**（`cardIndex.definitions` 里该字段的 `refKind`）：

    | 声明 | 解析结果 |
    | --- | --- |
    | `location` | `LocationRef(mapRef=ObjectRef(本局, "map", 地图实例), locationId)` |
    | `map` / `pawn` / `site_piece` / `die` / `marker` / `resource` | `ObjectRef(本局, 该种类, 实例 id)` |
    | `match` 且值为 `self` | 本局 `matchId` |
    | `card` 及其它 | 原样保留（牌由 `cardIndex` 表达，值就是实例 id） |

    单值与集合走同一套（集合逐个成员，`null` 成员保留）。
    `mapRef.matchId` 用本局 id —— 同一份作者包另开一局时两局引用互不相等。
    解不出来的值原样保留（不猜、不填错值）。
    """
    definitions = card_index.get("definitions")
    instances = card_index.get("instances")
    if not isinstance(definitions, Mapping) or not isinstance(instances, Mapping):
        return values

    material_defs = ((material_index or {}).get("definitions") or {})
    material_instances = ((material_index or {}).get("instances") or {})

    def one_location(value: object) -> object:
        if not isinstance(value, Mapping):
            return value
        map_id = value.get("mapId")
        location_id = value.get("locationId")
        if not isinstance(map_id, str) or not isinstance(location_id, str):
            return value
        return LocationRef(mapRef=ObjectRef(matchId=match_id, kind="map",
                                           instanceId=map_id),
                          locationId=location_id)

    def one_value(decl: Mapping, value: object) -> object:
        if value is None:
            return None
        kind = str(decl.get("refKind") or "")
        if kind == "location":
            return one_location(value)
        if kind == "match":
            return match_id if value == "self" else value
        if kind in NON_CARD_MATERIAL_KINDS:
            if not isinstance(value, str):
                return value
            definition_id = material_instances.get(value)
            declared_kind = (material_defs.get(definition_id) or {}).get("kind") \
                if definition_id is not None else None
            # 种类不符时不动它：编译期已按 materialIndex 拦下，运行期不猜。
            if declared_kind != kind:
                return value
            return ObjectRef(matchId=match_id, kind=kind, instanceId=value)
        return value

    out: dict[str, dict[str, Any]] = {}
    for card_id, fields in values.items():
        copied = dict(fields)
        out[card_id] = copied
        instance = instances.get(card_id)
        definition_id = (str(instance.get("definitionId") or "")
                         if isinstance(instance, Mapping) else "")
        declared = definitions.get(definition_id)
        if not isinstance(declared, Mapping):
            continue
        for name, decl in declared.items():
            if not isinstance(decl, Mapping) or name not in copied:
                continue
            if str(decl.get("type") or "") != "ref":
                # 集合声明的 `refKind` 在字段级，键为 `itemType`/`refKind`。
                if "itemType" not in decl:
                    continue
            current = copied[name]
            if isinstance(current, list):
                copied[name] = [one_value(decl, one) for one in current]
            else:
                copied[name] = one_value(decl, current)
    return out



def initialize_card_forms(compiled: Any) -> dict[str, str]:
    """从编译产物的 `cardIndex.instances[].initialForm` 取本局**当前形态**初值。

    **R267-2（选项 A）**：与 `initialize_card_values` 同一位置、同一写法。
    没有 `cardIndex` 或实例没有 `initialForm` → 该实例**不出现在表里**；
    旧包（无形态）得到空 dict，行为完全不变。
    """
    index = getattr(compiled, "cardIndex", None)
    if not isinstance(index, Mapping):
        return {}
    instances = index.get("instances")
    if not isinstance(instances, Mapping):
        return {}
    out: dict[str, str] = {}
    for card_id, one in instances.items():
        if not isinstance(one, Mapping):
            continue
        form_id = one.get("initialForm")
        if isinstance(form_id, str) and form_id != "":
            out[str(card_id)] = form_id
    return out

def registered_card_defaults(card_index: Mapping[str, Any], definition_id: str, match_id: str,
                             material_index: Mapping[str, Any] | None
                             ) -> tuple[dict[str, Any], str | None]:
    """以模板默认值初始化动态卡牌，引用绑定到创建时的实际对局。"""
    definitions = card_index["definitions"]
    fields = definitions[definition_id]
    values = {name: deepcopy(decl["default"]) for name, decl in fields.items()
              if decl.get("source", "instance") in ("instance", "fixed") and "default" in decl}
    template = {"definitions": definitions, "instances": {"new": {"definitionId": definition_id}}}
    bound = _bind_location_refs({"new": values}, template, match_id, material_index)
    form = ((card_index.get("formRules") or {}).get(definition_id) or {}).get("initial")
    return bound["new"], form


def initialize_match(author_package: AuthorPackage, match_id: str = "seed",
                     card_index: Mapping[str, Any] | None = None,
                     material_index: Mapping[str, Any] | None = None,
                     *, match_parameters: Mapping[str, Any] | None = None,
                     ) -> InitializationResult:
    """按 definitions + initialSetup 构造初态；失败不留部分状态。

    **R224/89**：`card_index` 可选传入编译产物的 `cardIndex`。传了它时：
    - 开局卡牌实例（`initialSetup.cards`）被登记为**成员**，于是摆放可以引用它们；
    - 每张牌的开局值**独立拷贝**进 `MatchState.cardValues`。
    **不传它时行为与以前完全一致**（旧调用方不受影响）。
    """
    regions: dict[str, Mapping[str, int] | None] = {}
    members: set[str] = set()
    players: list[str] = []
    for definition in author_package.definitions:
        kind = _def_attr(definition, "kind")
        identifier = _def_attr(definition, "id")
        if not identifier:
            raise BusinessFailure("BUSINESS-001", "definition without id")
        if kind == "region":
            regions[identifier] = _region_capacities(definition)
        elif kind == "player":
            players.append(identifier)
        else:
            members.add(identifier)

    setup = author_package.initialSetup or {}
    table_issues = check_table_setup(author_package.schemaVersion, setup, players, regions)
    if table_issues:
        path, reason = table_issues[0]
        raise BusinessFailure("BUSINESS-001", f"{path}：{reason}")
    table = setup.get("tableSetup")
    latest = author_package.schemaVersion == author_package.semanticVersion in ("0.2.11", "0.2.12")
    region_removal = "regionRemoval" in setup
    if region_removal and (not latest or setup["regionRemoval"] != {"version": "region-removal/1"}):
        raise BusinessFailure("BUSINESS-001", "initialSetup.regionRemoval：需要 0.2.11/0.2.11 的 region-removal/1")
    relation_actions = "relationActions" in setup
    if relation_actions and (
            not latest
            or setup["relationActions"] != {"version": "relation-actions/1"}):
        raise BusinessFailure("BUSINESS-001", "initialSetup.relationActions：需要 0.2.11/0.2.11 的 relation-actions/1")
    attached = {}
    if "attachedCapacity" in setup:
        from rules_v1.domain.attached_capacity import check_attached_capacity

        attached_issues = check_attached_capacity(
            author_package.schemaVersion, setup, author_package.definitions,
            semantic_version=author_package.semanticVersion)
        if attached_issues:
            path, reason = attached_issues[0]
            raise BusinessFailure("BUSINESS-001", f"{path}：{reason}")
        attached = setup["attachedCapacity"]
    included_regions = set(attached.get("includeIn", ()))

    option_issues = check_match_options(author_package.schemaVersion, setup, author_package.definitions)
    if option_issues:
        path, reason = option_issues[0]
        raise BusinessFailure("BUSINESS-001", f"{path}：{reason}")
    options = setup.get("matchOptions", {})
    parameter_values = resolve_match_parameters(options, match_parameters)
    player_range = options.get("playerCount")
    policies = options.get("regions", {})
    placements = setup.get("placements") or []
    if not isinstance(placements, (list, tuple)):
        raise BusinessFailure("BUSINESS-001", "initialSetup.placements must be a list")

    # **R224/89**：开局卡牌实例登记为**成员**（摆放要能引用它们）。
    # 只登记 `initialSetup.cards` 里真出现的实例 id；定义 id 仍按上面的规则进 members。
    card_values: dict[str, dict[str, int]] = {}
    raw_cards = setup.get("cards") if isinstance(setup, Mapping) else None
    if isinstance(raw_cards, (list, tuple)):
        for one in raw_cards:
            if not isinstance(one, Mapping):
                continue
            card_id = one.get("id")
            if isinstance(card_id, str) and card_id != "":
                members.add(card_id)
    if card_index is not None:
        # 从产物取**完整开局值**（定义初值叠加本牌覆盖），逐张深拷贝。
        card_values = {
            card_id: dict(fields)
            for card_id, fields in initialize_card_values(
                _IndexWrapper(card_index)).items()
        }
    # **89 / 0.2.9**：把作者写的位置地址（`{mapId, locationId}`）解析成**本局**的
    # `LocationRef`。`mapRef.matchId` 用本局 id，所以两局天然互不影响；
    # `LocationRef` 不可变，运行端要改集合只能换成员，不能原地改写。
    if material_index is not None and card_index is not None:
        card_values = _bind_location_refs(card_values, card_index, match_id,
                                          material_index)
    # **R267-2（选项 A）**：本局当前形态初值，与上面 card_values 同一处构造。
    card_forms: dict[str, str] = {}
    if card_index is not None:
        card_forms = initialize_card_forms(_IndexWrapper(card_index))

    # **R342 / QA-DS668-MATERIAL-INIT01**：**非卡物料实例**也要登记为成员。
    #
    # 原来 `members` 只来自"非 player/region 定义 ID"与 `initialSetup.cards` 的实例 ID；
    # 作者在物料区登记 `pawnA -> token` 并摆放 `pawnA` 后，真实建局会在这里
    # 判 `unknown member pawnA`（BUSINESS-001）—— 因为 `pawnA` 是**实例**，
    # 不是定义 ID，也从没被登记。
    #
    # 判定只用**已经编译过的** `material_index`：
    # - `instances` 是 `{实例ID: 定义ID}`，值**不是**实例，不能直接塞进 members；
    # - 只有当该实例的定义在 `definitions` 里解析出**非卡** `kind` 时才登记；
    # - 牌实例仍在 `initialSetup.cards` 那条原路径登记，这里不碰（`materialIndex.instances`
    #   同时含牌，必须靠 kind 过滤，不能整表照收）；
    # - 不传 `material_index` 的旧调用**行为不变**（不凭 raw materials 猜身份）。
    if material_index is not None:
        index_definitions = material_index.get("definitions")
        index_instances = material_index.get("instances")
        if isinstance(index_definitions, Mapping) and isinstance(index_instances, Mapping):
            for instance_id, definition_id in index_instances.items():
                if not isinstance(instance_id, str) or instance_id == "":
                    continue
                if not isinstance(definition_id, str):
                    continue
                definition = index_definitions.get(definition_id)
                kind = definition.get("kind") if isinstance(definition, Mapping) else None
                if isinstance(kind, str) and kind in NON_CARD_MATERIAL_KINDS:
                    members.add(instance_id)

    # 1) 全量核验：引用、类型、重复
    seen: set[str] = set()
    for placement in placements:
        if not isinstance(placement, Mapping):
            raise BusinessFailure("BUSINESS-001", "placement must be an object")
        member = placement.get("member")
        region = placement.get("region")
        if not isinstance(member, str) or not isinstance(region, str):
            raise BusinessFailure("BUSINESS-001", "placement requires member and region")
        if member in seen:
            raise BusinessFailure("BUSINESS-001", f"duplicate placement for {member}")
        seen.add(member)
        if member in regions:
            raise BusinessFailure("BUSINESS-001", f"region {member} cannot be placed")
        if member not in members:
            raise BusinessFailure("BUSINESS-001", f"unknown member {member}")
        if region not in regions:
            raise BusinessFailure("BUSINESS-001", f"unknown region {region}")

    # 2) 构造：状态先处于 preparing，全部放置成功后才激活
    member_kinds = (opening_member_kinds(author_package.definitions, setup)
                    if latest or policies or relation_actions else {})
    region_templates = {
        region_id: RegionTemplate(dict(capacities or {}), make_region_policy(policies.get(region_id, {})))
        for region_id, capacities in regions.items()
    } if latest else {}
    material_instances = {
        row["id"]: row["definitionId"]
        for group in ("cards", "materials")
        for row in setup.get(group) or ()
        if isinstance(row, Mapping) and isinstance(row.get("id"), str) and row["id"] in member_kinds
    } if latest else {}
    state = MatchState(match_id=match_id,
                       package_ref=author_package.packageId,
                       semantic_version=author_package.semanticVersion,
                       players=tuple(players),
                       # **R224/89**：本局卡牌值（空 dict 时不改变旧行为）
                       cardValues=card_values,
                       # **R267-2（选项 A）**：本局每张牌的当前形态初值
                       cardForms=card_forms,
                       match_parameters=parameter_values,
                       player_count=(player_range["min"], player_range["max"]) if player_range else None,
                       member_kinds=member_kinds,
                       relation_actions=relation_actions,
                       registration_enabled=latest,
                       region_removal_enabled=region_removal,
                       reserved_instance_ids=(tuple(sorted(members | regions.keys() | set(players)))
                                              if latest else ()),
                       material_instances=material_instances,
                       region_templates=region_templates,
                       attachments=dict(attached.get("hosts", {})))
    for region_id, capacities in regions.items():
        policy = make_region_policy(policies[region_id]) if region_id in policies else None
        state = match_domain.create_region(state, region_id, region_id if latest else "region",
                                           capacities=capacities, policy=policy)
        if region_id in included_regions:
            state = state.with_region(replace(state.region(region_id), include_attached_capacity=True))
    for placement in placements:
        # **R236**：C 报「**反面筹码开局变正面**」—— 这里原来调
        # `insert_unplaced(state, member, region)` **不传 `facing`**，
        # 于是文档里写的 `facing: "face_down"` 被丢掉、一律按默认 `face_up` 建局。
        # 作者文件写什么，开局就该是什么。
        state = match_domain.insert_unplaced(
            state, placement["member"], placement["region"],
            facing=str(placement.get("facing") or "face_up"))
    if "resourceRules" in setup:
        if author_package.schemaVersion != "0.2.12" or author_package.semanticVersion != "0.2.12":
            raise BusinessFailure("BUSINESS-001", "资源初值需要 0.2.12")
        from ..domain.resource_rules import initialize
        state = initialize(state, setup["resourceRules"])
    if table is not None:
        state = match_domain.arrange_seats(state, table["seats"])
        owners = {}
        controllers = {}
        for relation in table["relations"]:
            key = (relation["kind"], relation["id"])
            owners[key] = relation["owner"]
            controllers[key] = tuple(relation["controllers"])
        state = replace(state, owners=owners, controllers=controllers)
    if options:
        validate_match_options_state(state)
    state = replace(state, lifecycle="active")
    return InitializationResult(
        state=state,
        host=HostLifecycle(match_id=match_id, lifecycle="active", instance_id="inst-1"),
    )


__all__ = ["InitializationResult", "initialize_card_forms",
           "initialize_match", "initialize_card_values"]
