"""rules_v1 包版本与契约目录元数据。

版本字段与 packages/contracts/schema/rules-v1 的版本入口保持一致；首版候选
目录为 0.1.0，实际字段、类型和夹具在 TASK-01/02 发布并冻结。TASK-00 只提供
最小装载入口，供 tools/rules_v1_checks.py 和测试发现核验导入根与版本。
"""
from __future__ import annotations

from pathlib import Path

# 机器契约版本（当前版本目录）；历史 0.1.0—0.1.8 保持原字节。
MACHINE_VERSION = "0.1.9"
# schemaVersion 与 semanticVersion 与当前版本目录一致。
SCHEMA_VERSION = "0.1.9"
SEMANTIC_VERSION = "0.1.9"

# 项目根与冻结契约根，供后续模块定位 schema 与夹具。
ROOT = Path(__file__).resolve().parents[2]
SCHEMA_ROOT = ROOT / "packages" / "contracts" / "schema" / "rules-v1"

__all__ = [
    "MACHINE_VERSION",
    "SCHEMA_VERSION",
    "SEMANTIC_VERSION",
    "ROOT",
    "SCHEMA_ROOT",
]
