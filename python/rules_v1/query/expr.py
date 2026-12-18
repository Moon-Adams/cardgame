"""有类型表达式与定点运算（P1）。

定点数保存整数值及比例（scale）；加减要求相同 scale（单位一致），乘法 scale 相加，
向下取整到整数。除零、scale 不一致产生 BusinessFailure。
"""
from __future__ import annotations

from dataclasses import dataclass

from rules_v1.domain.errors import BusinessFailure


@dataclass(frozen=True)
class FixedValue:
    """定点值：raw / 10**scale。"""
    raw: int
    scale: int


def _check_scale(a: FixedValue, b: FixedValue) -> None:
    if a.scale != b.scale:
        raise BusinessFailure("BUSINESS-001", f"scale mismatch: {a.scale} vs {b.scale}")


def fixed_add(a: FixedValue, b: FixedValue) -> FixedValue:
    _check_scale(a, b)
    return FixedValue(a.raw + b.raw, a.scale)


def fixed_sub(a: FixedValue, b: FixedValue) -> FixedValue:
    _check_scale(a, b)
    return FixedValue(a.raw - b.raw, a.scale)


def fixed_mul(a: FixedValue, b: FixedValue) -> FixedValue:
    return FixedValue(a.raw * b.raw, a.scale + b.scale)


def fixed_floor(a: FixedValue) -> int:
    """向下取整到整数。"""
    if a.scale == 0:
        return a.raw
    return a.raw // (10 ** a.scale)


def fixed_div(a: FixedValue, b: FixedValue) -> FixedValue:
    """定点除法向下取整，结果 scale 取 a.scale；除零/精度不一致报 BusinessFailure。"""
    _check_scale(a, b)
    if b.raw == 0:
        raise BusinessFailure("RUNTIME-004", "division by zero")
    # (a.raw / b.raw) * 10^a.scale 向下取整
    return FixedValue((a.raw * (10 ** a.scale)) // b.raw, a.scale)


__all__ = ["FixedValue", "fixed_add", "fixed_sub", "fixed_mul", "fixed_floor", "fixed_div"]
