"""S01 身份引用类型（Python 端只读数据类）。

与 packages/contracts/schema/rules-v1/0.1.0/identity.schema.json 对应；本类用于
类型化的程序表示，运行时输入/输出的形状由 schema 校验，两端共用同一夹具。
"""
from __future__ import annotations

from dataclasses import dataclass

NON_CARD_MATERIAL_KINDS = ("map", "pawn", "site_piece", "die", "marker", "resource")

# ObjectRef.kind 枚举（location 用 LocationRef 单独表达，不在此列）。
OBJECT_KINDS = frozenset({
    "match", "player", "region", "flow", "real_state",
    "card", *NON_CARD_MATERIAL_KINDS,
})

# DefinitionRef.kind 枚举；capability 的细分在 TASK-02 方法目录展开。
DEFINITION_KINDS = frozenset({
    "player", "region", "material", "capability",
    "flow", "real_state", "event", "invocation",
    "query", "pattern", "asset", "result_view",
})


@dataclass(frozen=True)
class DefinitionRef:
    kind: str
    definitionId: str


@dataclass(frozen=True)
class ObjectRef:
    matchId: str
    kind: str
    instanceId: str


@dataclass(frozen=True)
class LocationRef:
    mapRef: ObjectRef
    locationId: str


@dataclass(frozen=True)
class HostRef:
    matchId: str
    kind: str
    instanceId: str


@dataclass(frozen=True)
class SlotRef:
    hostRef: HostRef
    localId: str


@dataclass(frozen=True)
class TimerSlotRef:
    hostRef: HostRef
    localId: str
    generation: int


@dataclass(frozen=True)
class RegisterSlotRef:
    hostRef: HostRef
    localId: str
    allocationId: str


@dataclass(frozen=True)
class SourceRef:
    definitionId: str
    fieldPath: str | None = None
    nodePath: str | None = None
