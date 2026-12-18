"""Integer operations for versioned author expression graphs.

The graph checker owns unit compatibility. This layer validates the raw values
and reports arithmetic errors through the same path as other predicates.
"""
from __future__ import annotations

import operator
from collections.abc import Callable

from rules_v1.domain.errors import BusinessFailure


TYPED_ARITHMETIC_VERSION = "typed-arithmetic/1"
ARITHMETIC_TOOLS = frozenset({"add", "sub", "mul", "div"})
SAFE_INTEGER_MAX = (1 << 53) - 1

TYPED_TOOL_CATALOG: dict[str, dict[str, object]] = {
    name: {
        "params": params,
        "result": result,
        "status": "implemented",
        "evaluator": "implemented",
        "doc": doc,
    }
    for name, params, result, doc in (
        ("sum", ["values"], "integer", "01 §2.4"),
        ("if", ["cond", "then", "else"], "bool", "01 §2.2"),
        ("present", ["ref", "field"], "bool", "01 §1"),
        ("add", ["a", "b"], "integer", "规则组织/04 scalar"),
        ("sub", ["a", "b"], "integer", "规则组织/04 scalar"),
        ("mul", ["a", "b"], "integer", "规则组织/04 scalar"),
        ("div", ["a", "b"], "integer", "规则组织/04 scalar"),
    )
}
TYPED_TOOL_CATALOG["if"]["resultFrom"] = "then"


def _integer(value: object, name: str) -> int:
    if type(value) is not int:
        raise BusinessFailure("BUSINESS-001", f"{name} must be an integer")
    if abs(value) > SAFE_INTEGER_MAX:
        raise BusinessFailure("RUNTIME-004", f"{name} is outside the safe integer range")
    return value


def _binary(operation: Callable[[int, int], int]) -> Callable[[tuple[object, ...]], int]:
    def evaluate(args: tuple[object, ...]) -> int:
        if len(args) != 2:
            raise BusinessFailure("BUSINESS-001", f"expected two arguments, got {len(args)}")
        a, b = _integer(args[0], "a"), _integer(args[1], "b")
        return _integer(operation(a, b), "result")

    return evaluate


def _divide(a: int, b: int) -> int:
    if b == 0:
        raise BusinessFailure("RUNTIME-004", "division by zero")
    return a // b


def _sum(args: tuple[object, ...]) -> int:
    if len(args) != 1:
        raise BusinessFailure("BUSINESS-001", f"expected one argument, got {len(args)}")
    values = args[0]
    if not isinstance(values, (list, tuple)):
        raise BusinessFailure("BUSINESS-001", "values must be an integer collection")
    total = sum(_integer(value, f"values[{index}]") for index, value in enumerate(values))
    return _integer(total, "result")


# if and present need the current graph and snapshot rather than eagerly evaluated arguments.
TYPED_HANDLERS: dict[str, Callable[[tuple[object, ...]], object]] = {
    "add": _binary(operator.add),
    "sub": _binary(operator.sub),
    "mul": _binary(operator.mul),
    "div": _binary(_divide),
    "sum": _sum,
}

