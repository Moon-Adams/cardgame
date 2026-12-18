"""牌字段值的**共用**校验与判等 —— 默认值、实例覆盖、集合成员服从同一处实现。

## 为什么要单独一处

字段默认值写在定义里，实例覆盖写在 `initialSetup.cards[].values` 里。它们是**同一种值**，
只是入口不同。此前两处各写一份，结果出现「复合键在覆盖里通过、在默认值里被拒」这类分叉。

本模块只负责**值的形状与相等**，不负责产出诊断对象：调用方负责把返回的问题文本
放到自己的字段路径上（默认值指 `...default`，覆盖指 `values.<字段>`）。

## 契约约束（0.2.9）

- **位置引用**是复合键 `{mapId, locationId}`：键集合必须**恰为**这两个，
  两值均为**非空白字符串**。
- **相等**按 `(mapId, locationId)` 二元组判断；JSON 键序不参与判等。
- **标量与集合、默认值与实例覆盖**服从同一套规则；集合**保序**。
- 集合声明 `nullable: true` 时允许**一个** `null` 成员；未声明则拒绝该成员。
- **目标存在性**：`mapId` 必须是已声明的地图**实例**，`locationId` 必须属于该实例
  对应的地图定义的 `locations`。没有物料索引时（旧版本）只核形状，不猜存在性。
"""

from __future__ import annotations

from typing import Any, Mapping

from rules_v1.model.identity import NON_CARD_MATERIAL_KINDS as MATERIAL_KINDS

LOCATION_KEYS = frozenset({"mapId", "locationId"})


def is_blank_text(value: object) -> bool:
    """非空白字符串才算有值。"""
    return not isinstance(value, str) or not value.strip()


def location_pair(value: object) -> tuple[str, str] | None:
    """取位置的规范化二元组；不是合法复合键则返回 None（键序无关）。"""
    if not isinstance(value, Mapping):
        return None
    if set(value.keys()) != LOCATION_KEYS:
        return None
    map_id = value.get("mapId")
    location_id = value.get("locationId")
    if is_blank_text(map_id) or is_blank_text(location_id):
        return None
    return (str(map_id).strip(), str(location_id).strip())


def canonical_element(item_type: str, item: object) -> object:
    """集合成员的判等键。位置按二元组，其余按值本身。"""
    if item_type == "ref":
        pair = location_pair(item)
        if pair is not None:
            return pair
    return item


def duplicate_member(values: list) -> bool:
    """集合成员是否有重复（位置按二元组判等，与键序无关）。"""
    seen: list[object] = []
    for item in values:
        key = canonical_element("ref", item) if isinstance(item, Mapping) else item
        if key in seen:
            return True
        seen.append(key)
    return False


def location_target_problem(value: object, material_index: Mapping | None) -> str | None:
    """位置目标的形状与（有索引时的）存在性。"""
    pair = location_pair(value)
    if pair is None:
        return ("必须是 {mapId, locationId} 复合键，两个值均为非空白字符串，"
                f"且键集合恰为 mapId、locationId；收到 {value!r}")
    if not material_index:
        return None                       # 旧版本没有物料实例，只核形状
    map_id, location_id = pair
    instances = material_index.get("instances") or {}
    definitions = material_index.get("definitions") or {}
    definition_id = instances.get(map_id)
    if definition_id is None:
        return f"的 mapId {map_id!r} 不是已声明的地图实例"
    declared = definitions.get(definition_id) or {}
    if declared.get("kind") != "map":
        return f"的 mapId {map_id!r} 指向的 {definition_id!r} 不是地图定义"
    locations = (declared.get("map") or {}).get("locations") or ()
    if location_id not in locations:
        return (f"的 locationId {location_id!r} 不属于地图实例 {map_id!r}"
                f"（可用地点 {list(locations)}）")
    return None


def material_target_problem(value: object, ref_kind: str,
                            material_index: Mapping | None) -> str | None:
    """非卡物料引用的目标身份：必须是**该种类**的**实例** id。

    契约第 1、3 条：定义 id 不能代替实例 id；一个定义可对应多个实例；
    种类由定义的 `materialKind` 决定，所以"错种"必须拒。
    """
    if not isinstance(value, str) or not value.strip():
        return f"必须是 {ref_kind} 实例 id 字符串，收到 {value!r}"
    if not material_index:
        return None                        # 旧版本没有实例表：只核形状
    instances = material_index.get("instances") or {}
    definitions = material_index.get("definitions") or {}
    definition_id = instances.get(value)
    if definition_id is None:
        return f"= {value!r} 不是已声明的 {ref_kind} 实例"
    declared = definitions.get(definition_id) or {}
    actual = declared.get("kind")
    if actual != ref_kind:
        return (f"= {value!r} 指向的实例种类是 {actual!r}，"
                f"不是 {ref_kind}（实例 {value!r} 源于定义 {definition_id!r}）")
    return None


def ref_target_problem(
    declaration: Mapping,
    value: object,
    *,
    material_index: Mapping | None,
    kind_table: Mapping[str, set[str]] | None,
) -> str | None:
    """单值引用的目标问题；`value` 已确认不是 null。"""
    ref_kind = str(declaration.get("refKind") or "")
    if ref_kind == "location":
        return location_target_problem(value, material_index)
    if ref_kind == "match":
        # 作者字面值 `self` 只在 match 引用里解释为本局；建局后由运行端换成实际 matchId。
        if value != "self":
            return (f"只能是 self（本局），收到 {value!r}；"
                    f"外来局 id 不接受")
        return None
    if ref_kind in MATERIAL_KINDS:
        return material_target_problem(value, ref_kind, material_index)
    if not isinstance(value, str):
        return f"必须是对象 id 字符串或 null，收到 {value!r}"
    table = (kind_table or {}).get(ref_kind)
    if table is not None and value not in table:
        return f"= {value!r} 指向的对象不存在（可用 {sorted(table)}）"
    return None


def set_member_problem(
    declaration: Mapping,
    item: object,
    *,
    material_index: Mapping | None,
    kind_table: Mapping[str, set[str]] | None,
    null_allowed: bool,
) -> str | None:
    """集合成员的问题；默认值与实例覆盖共用。"""
    item_type = str(declaration.get("itemType") or "")
    if item is None:
        return None if null_allowed else "不能是 null（该集合未声明 nullable: true）"
    if item_type == "integer":
        if isinstance(item, bool) or not isinstance(item, int):
            return f"成员 {item!r} 必须是整数"
        return None
    if item_type == "bool":
        if not isinstance(item, bool):
            return f"成员 {item!r} 必须是布尔值"
        return None
    if item_type == "enum":
        choices = declaration.get("enumValues") or []
        if not isinstance(item, str) or item not in choices:
            return f"成员 {item!r} 不在枚举 {list(choices)} 内"
        return None
    if item_type == "ref":
        return ref_target_problem(declaration, item,
                                  material_index=material_index,
                                  kind_table=kind_table)
    return f"itemType {item_type!r} 不受支持"



def scalar_field_problem(
    declaration: Mapping,
    value: object,
    *,
    material_index: Mapping | None = None,
    kind_table: Mapping[str, set[str]] | None = None,
    null_allowed: bool = False,
) -> str | None:
    """**标量字段值**的问题；按声明类型、值域与引用目标判定。

    与 `set_member_problem` 的区别：这里用 `type`（字段声明），并核
    `integerMin` / `integerMax`；与 `ref_target_problem` 的区别：那个只认引用。

    **R267-1**：`cardForms.transitions[].set` 用它校验，`false` 与 `0` 是合法值，
    不能被当作"没给值"跳过。
    """
    raw = _raw(declaration)
    type_name = str(raw.get("type") or "")
    if value is None:
        return None if null_allowed else "不能是 null（该字段未声明 nullable）"
    if type_name == "integer":
        if isinstance(value, bool) or not isinstance(value, int):
            return f"必须是整数，收到 {value!r}"
        low = raw.get("integerMin")
        high = raw.get("integerMax")
        if isinstance(low, int) and not isinstance(low, bool) and value < low:
            return f"{value} 小于声明下限 {low}"
        if isinstance(high, int) and not isinstance(high, bool) and value > high:
            return f"{value} 大于声明上限 {high}"
        return None
    if type_name == "bool":
        if not isinstance(value, bool):
            return f"必须是布尔值，收到 {value!r}"
        return None
    if type_name == "enum":
        choices = raw.get("enumValues") or []
        if not isinstance(value, str) or value not in choices:
            return f"{value!r} 不在枚举 {list(choices)} 内"
        return None
    if type_name == "ref":
        return ref_target_problem(raw, value,
                                  material_index=material_index,
                                  kind_table=kind_table)
    if type_name == "bounded_set":
        if not isinstance(value, (list, tuple)):
            return f"必须是集合（数组），收到 {value!r}"
        return None
    return f"type {type_name!r} 不受支持"


class ValueRules:
    """字段值判定的**对象接口**：把解析上下文绑定一次，调用点不再传字典。

    一个实例对应一次编译（同一个作者包 + 同一张 kind 表）。方法只回答"这个值有
    什么问题"：返回 None 表示通过，返回文本表示原因；诊断落点仍由调用方决定
    （默认值指 `...default`，覆盖指 `values.<字段>`）。

    声明既接受 `FieldDecl`，也接受原始 dict —— 编译器内部用前者，测试可直接传后者。
    """

    __slots__ = ("_kind_table", "_material_index")

    def __init__(self, material_index=None, kind_table=None):
        self._material_index = material_index
        self._kind_table = kind_table

    def with_kind_table(self, kind_table):
        """返回绑定到另一张 kind 表的新实例（kind 表在字段循环之后才建好）。"""
        return ValueRules(self._material_index, kind_table)

    # ---- 位置 ----
    def location_pair(self, value):
        return location_pair(value)

    def location_problem(self, value):
        return location_target_problem(value, self._material_index)

    # ---- 集合 ----
    def has_duplicate(self, values):
        return duplicate_member(values)

    def member_problem(self, declaration, item, *, null_allowed):
        return set_member_problem(
            _raw(declaration), item,
            material_index=self._material_index,
            kind_table=self._kind_table,
            null_allowed=null_allowed)

    # ---- 单值（按字段声明的类型与值域）----
    def field_problem(self, declaration, value, *, null_allowed=False):
        """**R267-1**：`cardForms.transitions[].set` 与字段值共用这一条规则。"""
        return scalar_field_problem(
            declaration, value,
            material_index=self._material_index,
            kind_table=self._kind_table,
            null_allowed=null_allowed)

    # ---- 单值（引用目标）----
    def scalar_problem(self, declaration, value):
        return ref_target_problem(
            _raw(declaration), value,
            material_index=self._material_index,
            kind_table=self._kind_table)


def _raw(declaration):
    """接受 `FieldDecl` 与原始 dict 两种形态。"""
    raw = getattr(declaration, "raw", None)
    if raw is not None:
        return raw
    return declaration if isinstance(declaration, Mapping) else {}
