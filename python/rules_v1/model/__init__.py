"""rules_v1.model 基础类型。

承载 P0.1 的身份引用、有类型值和诊断；schema 校验与夹具装载见 loader。
"""
from __future__ import annotations

from .diagnostic import Diagnostic
from .identity import (
    DEFINITION_KINDS,
    OBJECT_KINDS,
    DefinitionRef,
    HostRef,
    LocationRef,
    ObjectRef,
    RegisterSlotRef,
    SlotRef,
    SourceRef,
    TimerSlotRef,
)
from .value import TypedValue, ValueTypeDecl
from .representations import (
    Asset,
    AuthorPackage,
    CompiledPackage,
    Definition,
    Element,
    MatchSnapshot,
    PlayerView,
    Presentation,
    RuntimeRecord,
)

__all__ = [
    "OBJECT_KINDS",
    "DEFINITION_KINDS",
    "DefinitionRef",
    "ObjectRef",
    "LocationRef",
    "HostRef",
    "SlotRef",
    "TimerSlotRef",
    "RegisterSlotRef",
    "SourceRef",
    "ValueTypeDecl",
    "TypedValue",
    "Diagnostic",
    "Definition",
    "Asset",
    "Element",
    "Presentation",
    "AuthorPackage",
    "CompiledPackage",
    "MatchSnapshot",
    "RuntimeRecord",
    "PlayerView",
]
