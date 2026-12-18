"""S01 有类型值（Python 端只读数据类）。

与 packages/contracts/schema/rules-v1/0.1.0/value.schema.json 对应；定点数保存
整数值及比例（scale）。
"""
from __future__ import annotations

from dataclasses import dataclass, field

VALUE_TYPES = frozenset({"bool", "integer", "fixed", "text", "enum", "ref", "bounded_set"})


@dataclass(frozen=True)
class ValueTypeDecl:
    type: str
    unit: str | None = None
    scale: int | None = None
    enumValues: tuple[str, ...] = field(default_factory=tuple)
    refKind: str | None = None
    itemType: str | None = None
    minCount: int | None = None
    maxCount: int | None = None
    integerMin: int | None = None
    integerMax: int | None = None


@dataclass(frozen=True)
class TypedValue:
    type: str
    value: object
    scale: int | None = None
