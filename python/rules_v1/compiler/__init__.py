"""compiler 层：I1 编译（AuthorPackage + MethodCatalog + CapabilityProfile → CompiledPackage | Diagnostic[]）。"""
from __future__ import annotations

from .compile import compile_package, CompileError

__all__ = ["compile_package", "CompileError"]
