"""作者包里与牌、字段、物料有关的**唯一读取入口**（解析器侧的模型层）。

## 这个模块解决什么

此前同一份声明被三处各自解释：`_check_cards` 里按 dict 直取、`card_values` 里按
dict 直取、`material_index` 里再取一遍。缺一个字段就要改三处，且"定义/实例"两套
命名空间在调用点反复用错。

这里把**读取**收成两个类：

- `FieldDecl`：一个字段声明的具名视图（`type`/`ref_kind`/`item_type`/`nullable`/
  `default`/`enum_values`/`bounds`/`source`），调用方不再写 `decl.get("refKind")`。
- `CardModel`：`from_package()` 之后只提供查询方法——定义、字段、开局卡牌实例、
  开局物料实例、物料类别、地图地点。**不含任何校验逻辑**，判定在 `card_values`。

两个类都只读作者包，不改它；构造后结果稳定，可安全复用。
"""

from __future__ import annotations

from typing import Any, Mapping

# 物料类别的唯一来源在模型层（`identity`）；这里只做转发，不另立一份清单。
from rules_v1.model.identity import NON_CARD_MATERIAL_KINDS

#: 牌在模型内部的类别名（牌用 `body.cardAttributes` 表达，不写 `materialKind`）。
CARD_KIND = "card"


def _attr(one: object, name: str) -> object:
    """定义条目既可能是对象、也可能是普通字典。"""
    if isinstance(one, Mapping):
        return one.get(name)
    return getattr(one, name, None)


class FieldDecl:
    """一个字段声明的只读视图。"""

    __slots__ = ("name", "raw")

    def __init__(self, name: str, raw: Mapping[str, Any]) -> None:
        self.name = name
        self.raw = raw

    # ---- 形状 ----
    @property
    def type(self) -> str:
        return str(self.raw.get("type") or "")

    @property
    def ref_kind(self) -> str:
        return str(self.raw.get("refKind") or "")

    @property
    def item_type(self) -> str:
        return str(self.raw.get("itemType") or "")

    @property
    def nullable(self) -> bool:
        return bool(self.raw.get("nullable"))

    @property
    def source(self) -> str:
        return str(self.raw.get("source") or "instance")

    # ---- 取值 ----
    @property
    def default(self) -> object:
        return self.raw.get("default")

    @property
    def enum_values(self) -> tuple[str, ...]:
        declared = self.raw.get("enumValues")
        if not isinstance(declared, list):
            return ()
        return tuple(str(one) for one in declared)

    @property
    def bounds(self) -> tuple[int | None, int | None]:
        low = self.raw.get("integerMin")
        high = self.raw.get("integerMax")
        return (
            int(low) if isinstance(low, int) and not isinstance(low, bool) else None,
            int(high) if isinstance(high, int) and not isinstance(high, bool) else None,
        )

    # ---- 分类 ----
    @property
    def is_ref(self) -> bool:
        return self.type == "ref"

    @property
    def is_set(self) -> bool:
        return self.type == "bounded_set"

    @property
    def is_derived(self) -> bool:
        return self.source == "derived"

    def __repr__(self) -> str:  # 便于断言失败时阅读
        return f"FieldDecl({self.name!r}, type={self.type!r}, refKind={self.ref_kind!r})"


class CardModel:
    """作者包的牌与物料声明视图：**只读**，只回答"是什么"，不做判定。"""

    __slots__ = ("_definitions", "_fields", "_card_instances",
                 "_material_instances", "_material_kind", "_map_locations")

    def __init__(self) -> None:
        self._definitions: dict[str, str] = {}
        self._fields: dict[str, dict[str, FieldDecl]] = {}
        #: **越界**：非 `material` 定义却声明了 `body.cardAttributes`。
        #: `定义 id → 它实际的 kind`。编译器据此给具名诊断。
        self._card_attributes_outside_material: dict[str, str] = {}
        self._card_instances: dict[str, str] = {}
        self._material_instances: dict[str, str] = {}
        self._material_kind: dict[str, str] = {}
        self._map_locations: dict[str, tuple[str, ...]] = {}

    # ---- 构造 ----
    @classmethod
    def from_package(cls, package: object) -> "CardModel":
        model = cls()
        for definition in _attr(package, "definitions") or ():
            definition_id = _attr(definition, "id")
            if not isinstance(definition_id, str) or not definition_id:
                continue
            kind = str(_attr(definition, "kind") or "")
            model._definitions[definition_id] = kind
            body = _attr(definition, "body")
            body = body if isinstance(body, Mapping) else {}
            declared_kind = body.get("materialKind")
            # **`cardAttributes` 只归 `material`**（C225 第 1 条）。
            #
            # 原来这里只看 `body.cardAttributes` 是不是 Mapping、**不看 `kind`** ——
            # 于是一个 `region` 定义只要自己写了 `body.cardAttributes`，
            # 就会被当成牌模板（`fields_of` 给出牌字段），
            # 而 `_check_cards` 又拒绝在它上面建实例：
            # **同一件事两套口径**，作者看到"有字段、却建不了牌"。
            #
            # 现在与 `_check_cards` 用同一个判据（`kind == "material"`），
            # 越界的定义记下来，由编译器给具名诊断。
            owned_by_material = kind == "material"
            if isinstance(declared_kind, str) and declared_kind:
                model._material_kind[definition_id] = declared_kind
            elif isinstance(body.get("cardAttributes"), Mapping) and owned_by_material:
                model._material_kind[definition_id] = CARD_KIND
            if isinstance(declared_kind, str) and declared_kind == "map":
                declared_map = body.get("map")
                declared_map = declared_map if isinstance(declared_map, Mapping) else {}
                locations = declared_map.get("locations")
                if isinstance(locations, list):
                    model._map_locations[definition_id] = tuple(
                        one for one in locations if isinstance(one, str))
            attributes = body.get("cardAttributes")
            if isinstance(attributes, Mapping) and not owned_by_material:
                # 越界：非 `material` 定义却声明了牌字段。记下来给诊断用。
                model._card_attributes_outside_material[definition_id] = kind
            if isinstance(attributes, Mapping) and owned_by_material:
                model._fields[definition_id] = {
                    str(name): FieldDecl(str(name), decl)
                    for name, decl in attributes.items()
                    if isinstance(decl, Mapping)
                }
        setup = _attr(package, "initialSetup")
        setup = setup if isinstance(setup, Mapping) else {}
        for one in setup.get("cards") or ():
            if not isinstance(one, Mapping):
                continue
            instance_id = one.get("id")
            if isinstance(instance_id, str) and instance_id:
                model._card_instances[instance_id] = str(
                    one.get("definitionId") or "")
        for one in setup.get("materials") or ():
            if not isinstance(one, Mapping):
                continue
            instance_id = one.get("id")
            if isinstance(instance_id, str) and instance_id:
                model._material_instances[instance_id] = str(
                    one.get("definitionId") or "")
        return model

    def card_attributes_outside_material(self) -> dict[str, str]:
        """非 `material` 定义却带 `cardAttributes` 的：`定义 id → 实际 kind`。"""
        return dict(self._card_attributes_outside_material)

    # ---- 定义 ----
    def definition_kind(self, definition_id: str) -> str | None:
        """`Definition.kind`（`material`/`region`/`player`…）。"""
        return self._definitions.get(definition_id)

    def has_definition(self, definition_id: str) -> bool:
        return definition_id in self._definitions

    def definition_ids(self) -> tuple[str, ...]:
        return tuple(self._definitions)

    # ---- 物料类别 ----
    def material_kind(self, definition_id: str) -> str | None:
        """`card` 或非卡类别名；两者都不是返回 `None`。"""
        return self._material_kind.get(definition_id)

    def material_definitions(self, kind: str | None = None) -> tuple[str, ...]:
        if kind is None:
            return tuple(self._material_kind)
        return tuple(one for one, value in self._material_kind.items()
                     if value == kind)

    # ---- 字段 ----
    def fields_of(self, definition_id: str) -> Mapping[str, FieldDecl]:
        return self._fields.get(definition_id, {})

    def field(self, definition_id: str, name: str) -> FieldDecl | None:
        return self._fields.get(definition_id, {}).get(name)

    def has_field(self, definition_id: str, name: str) -> bool:
        return self.field(definition_id, name) is not None

    # ---- 开局实例 ----
    def card_definition(self, card_id: str) -> str | None:
        return self._card_instances.get(card_id)

    def card_ids(self) -> tuple[str, ...]:
        return tuple(self._card_instances)

    def material_instance_definition(self, instance_id: str) -> str | None:
        return self._material_instances.get(instance_id)

    def material_instance_ids(self) -> tuple[str, ...]:
        return tuple(self._material_instances)

    def instance_ids(self) -> tuple[str, ...]:
        """牌与物料实例共用一张 id 空间。"""
        return self.card_ids() + self.material_instance_ids()

    # ---- 地图 ----
    def map_locations(self, map_instance_id: str) -> tuple[str, ...]:
        """某张**地图实例**可用的地点（来自它对应的地图定义，保持声明顺序）。"""
        definition_id = self.material_instance_definition(map_instance_id)
        if definition_id is None:
            return ()
        return self._map_locations.get(definition_id, ())

    def definition_locations(self, definition_id: str) -> tuple[str, ...]:
        return self._map_locations.get(definition_id, ())

    def is_map_instance(self, instance_id: str) -> bool:
        definition_id = self.material_instance_definition(instance_id)
        if definition_id is None:
            return False
        return self.material_kind(definition_id) == "map"
