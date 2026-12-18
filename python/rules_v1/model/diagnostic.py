"""S01 诊断类型（Python 端只读数据类）。

与 packages/contracts/schema/rules-v1/0.1.0/diagnostic.schema.json 对应。
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .identity import DefinitionRef, SourceRef

SEVERITIES = frozenset({"info", "warning", "error"})


@dataclass(frozen=True)
class Diagnostic:
    code: str
    severity: str
    message: str
    source: SourceRef | None = None
    relatedRefs: tuple[DefinitionRef, ...] = field(default_factory=tuple)
