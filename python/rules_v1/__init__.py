"""Cardgame R4 权威内核包（rules_v1）。

本包承载 P0—P8 的 model / domain / query / compiler / runtime / application /
projection / adapters 模块；当前为 TASK-00 的最小装载入口，具体子模块在后续
Task 建立。导入根为项目根的 python/，模块名采用 rules_v1.*。
"""
from __future__ import annotations

from ._meta import (
    MACHINE_VERSION,
    ROOT,
    SCHEMA_ROOT,
    SCHEMA_VERSION,
    SEMANTIC_VERSION,
)

__all__ = [
    "MACHINE_VERSION",
    "SCHEMA_VERSION",
    "SEMANTIC_VERSION",
    "ROOT",
    "SCHEMA_ROOT",
]
