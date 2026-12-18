"""EC-02a 固定基础判定的求值实现。

语义依据 `新规则书/编辑器能力/01-判定与查询工具.md`（EC-2026-11-21-v1）§2。
本模块只做**纯函数求值**：不修改任何状态，不读对象，只按传入值计算。

关键语义（与正文逐条对应）：

- 正常结果与**求值错误分开**：判定正常返回 `True/False`；参数类型不符、未知枚举值、
  除零、空集上取 min/max、未知工具等返回 `EvalError`，**不变成 False**。
- `all`/`any` 按给定顺序**短路**；已执行子式报错立即传播，未执行子式不产生运行错误。
- `all_equal`/`all_distinct` 保留重复项，不去重后再检查；零项或一项为 true。
- `consecutive(values, order, step)`：先按次序映射为序位，排序后要求**原列表互异**
  且相邻差恒为 `step`；不环绕、不补缺。
- `contains(value, allowed)`：允许集合为空返回 false。
"""
from __future__ import annotations

from dataclasses import dataclass

from rules_v1.domain.errors import BusinessFailure


@dataclass(frozen=True)
class EvalError:
    """求值错误：与"判定为假"严格区分。"""

    tool: str
    reason: str

    def __str__(self) -> str:
        return f"{self.tool}: {self.reason}"


def _err(tool: str, reason: str) -> EvalError:
    return EvalError(tool=tool, reason=reason)


# ---------- 相等与有序比较 ----------

def eq(a: object, b: object) -> bool | EvalError:
    if type(a) is not type(b):
        return _err("eq", f"operands differ in type: {type(a).__name__} vs {type(b).__name__}")
    return a == b


def ne(a: object, b: object) -> bool | EvalError:
    result = eq(a, b)
    return result if isinstance(result, EvalError) else not result


def _ordered(tool: str, a: object, b: object) -> int | EvalError:
    """按类型给出比较结果 -1/0/1；不可比时返回错误。"""
    if isinstance(a, bool) or isinstance(b, bool):
        return _err(tool, "boolean is not an ordered value")
    if type(a) is not type(b):
        return _err(tool, f"operands differ in type: {type(a).__name__} vs {type(b).__name__}")
    if isinstance(a, (int, float)):
        return (a > b) - (a < b)
    return _err(tool, f"type {type(a).__name__} has no declared order")


def lt(a: object, b: object) -> bool | EvalError:
    outcome = _ordered("lt", a, b)
    return outcome if isinstance(outcome, EvalError) else outcome < 0


def le(a: object, b: object) -> bool | EvalError:
    outcome = _ordered("le", a, b)
    return outcome if isinstance(outcome, EvalError) else outcome <= 0


def gt(a: object, b: object) -> bool | EvalError:
    outcome = _ordered("gt", a, b)
    return outcome if isinstance(outcome, EvalError) else outcome > 0


def ge(a: object, b: object) -> bool | EvalError:
    outcome = _ordered("ge", a, b)
    return outcome if isinstance(outcome, EvalError) else outcome >= 0


def lt_enum(a: str, b: str, order: tuple[str, ...]) -> bool | EvalError:
    """枚举按作者指定的有限次序比较（正文 §2.1）。"""
    if a not in order:
        return _err("lt", f"unknown enum value: {a}")
    if b not in order:
        return _err("lt", f"unknown enum value: {b}")
    return order.index(a) < order.index(b)


def contains(value: object, allowed: object) -> bool | EvalError:
    """**同类型**成员判定；空允许集合返回 false（01 §2.1）。

    不做 Python 隐式相等：`contains(True, [1])` 是类型错误，不是 True。
    """
    if isinstance(allowed, (str, bytes)) or not isinstance(allowed, (list, tuple)):
        return _err("contains", f"allowed must be a collection, got {type(allowed).__name__}")
    if not allowed:
        return False
    if isinstance(value, bool):
        if any(not isinstance(item, bool) for item in allowed):
            return _err("contains", "boolean cannot be matched against non-boolean values")
    elif isinstance(value, int):
        if any(isinstance(item, bool) or not isinstance(item, int) for item in allowed):
            return _err("contains", "integer collection cannot be matched against booleans")
    for item in allowed:
        if type(item) is type(value) and item == value:
            return True
    return False


# ---------- 逻辑与条件取值 ----------

def _bool_sequence(tool: str, value: object) -> tuple[bool, ...] | EvalError:
    """取成布尔序列；非序列或含非布尔元素都是**错误**，不做隐式转换。"""
    if isinstance(value, bool) or not isinstance(value, (list, tuple)):
        return _err(tool, f"expects a boolean collection, got {type(value).__name__}")
    items = tuple(value)
    for index, item in enumerate(items):
        if not isinstance(item, bool):
            return _err(tool, f"element {index} is not a boolean: {type(item).__name__}")
    return items


def all_true(values: object) -> bool | EvalError:
    """全部为真才真；**空列表为 true**（01 §2.2）。"""
    items = _bool_sequence("all", values)
    return items if isinstance(items, EvalError) else all(items)


def any_true(values: object) -> bool | EvalError:
    """任一为真则真；**空列表为 false**。"""
    items = _bool_sequence("any", values)
    return items if isinstance(items, EvalError) else any(items)


def logical_not(value: object) -> bool | EvalError:
    """逻辑取反；非布尔是**类型错误**，不做隐式真值转换。"""
    if not isinstance(value, bool):
        return _err("not", f"expects a boolean, got {type(value).__name__}")
    return not value


# ---------- 同值、互异与连续 ----------

def all_equal(values: tuple[object, ...]) -> bool:
    """各项相等；零项或一项为 true。保留重复项影响。"""
    if not values:
        return True
    first = values[0]
    return all(value == first for value in values)


def all_distinct(values: tuple[object, ...]) -> bool:
    """两两不同；零项或一项为 true。**不去重后检查**，直接比较原值。"""
    for index, value in enumerate(values):
        for other in values[index + 1:]:
            if value == other:
                return False
    return True


def consecutive(values: tuple[str, ...], order: tuple[str, ...],
                step: int = 1) -> bool | EvalError:
    """按次序映射序位后排序，要求原值互异且相邻差恒为正步长。

    不环绕、不补缺；未知枚举值是**错误**，已知但不满足条件返回 false。
    """
    if isinstance(step, bool) or not isinstance(step, int):
        return _err("consecutive", f"step must be an integer, got {type(step).__name__}")
    if step < 1:
        return _err("consecutive", f"step must be positive, got {step}")
    if not values:
        return True
    positions: list[int] = []
    for value in values:
        if value not in order:
            return _err("consecutive", f"unknown enum value: {value}")
        positions.append(order.index(value))
    if len(set(positions)) != len(positions):
        return False                     # 原列表必须互异
    positions.sort()
    for previous, current in zip(positions, positions[1:]):
        if current - previous != step:
            return False
    return True


def consecutive_numeric(values: tuple[object, ...], step: object = 1
                        ) -> bool | EvalError:
    """**数值**连续：按数值排序后相邻差恒为正步长。

    EC-NEXT-07 独立准备（尚未发布）：与 `consecutive` 的**序位**语义不同——
    `[3,5,7]` 在本函数 step=1 为 **false**（数值差 2），step=2 为 **true**；
    而序位模式在同一 `values/step` 下结论相反。

    契约要点：
    - 原值必须**互异**（重复 → false，不用去重后的结果冒充）；
    - 空集合 / 单项 → true；
    - 缺口 → false；
    - 非整数载荷（**含 `bool`**，`int` 子类须显式排除）→ 错误；
    - `step` 必须是**正安全整数**；否则错误。

    排序只用副本，不改调用方传入的序列。
    """
    if isinstance(step, bool) or not isinstance(step, int):
        return _err("consecutive_numeric",
                    f"step must be an integer, got {type(step).__name__}")
    if step < 1:
        return _err("consecutive_numeric", f"step must be positive, got {step}")
    if not isinstance(values, (list, tuple)):
        return _err("consecutive_numeric", "expects a collection of values")
    if not values:
        return True

    numbers: list[int] = []
    for value in values:
        # bool 是 int 的子类，必须显式排除——否则 True 会被当成 1
        if isinstance(value, bool) or not isinstance(value, int):
            return _err("consecutive_numeric",
                        f"values must be integers, got {type(value).__name__}")
        numbers.append(value)

    if len(set(numbers)) != len(numbers):
        return False                     # 原列表必须互异

    ordered = sorted(numbers)            # 排序用副本，不改入参
    for previous, current in zip(ordered, ordered[1:]):
        if current - previous != step:
            return False
    return True


# ---------- 数量与聚合 ----------

def count(values: tuple[object, ...]) -> int:
    """按实例个数计数，保留重复项影响。"""
    return len(values)


def maximum(values: tuple[object, ...]) -> object | EvalError:
    """空集合报错，由显式 if 分支处理。"""
    if not values:
        return _err("max", "empty collection has no maximum")
    return max(values)


def minimum(values: tuple[object, ...]) -> object | EvalError:
    if not values:
        return _err("min", "empty collection has no minimum")
    return min(values)


# ---------- 统一入口 ----------

def evaluate(tool: str, args: tuple[object, ...]) -> object | EvalError:
    """按工具标识求值；未知工具返回错误而不是静默通过。"""
    handler = _HANDLERS.get(tool)
    if handler is None:
        return _err(tool, "unknown tool")
    try:
        return handler(args)
    except BusinessFailure as failure:          # 领域层拒绝转成求值错误
        return _err(tool, str(failure))


def _binary(tool: str, func):
    def handler(args: tuple[object, ...]) -> object:
        if len(args) != 2:
            return _err(tool, f"expects two arguments, got {len(args)}")
        return func(*args)
    return handler


def _collection(tool: str, func):
    """集合类工具：先取成序列，再交给纯函数。"""
    def handler(args: tuple[object, ...]) -> object:
        if len(args) != 1:
            return _err(tool, f"expects one argument, got {len(args)}")
        payload = args[0]
        if isinstance(payload, (list, tuple)):
            return func(tuple(payload))
        return _err(tool, f"expects a collection, got {type(payload).__name__}")
    return handler


def _consecutive_handler(args: tuple[object, ...]) -> object:
    if len(args) not in (2, 3):
        return _err("consecutive", f"expects 2 or 3 arguments, got {len(args)}")
    values, order = args[0], args[1]
    if not isinstance(values, (list, tuple)):
        return _err("consecutive", "expects a collection of values")
    if not isinstance(order, (list, tuple)):
        return _err("consecutive", "order must be a declared sequence")
    step = args[2] if len(args) > 2 else 1
    return consecutive(tuple(values), tuple(order), step)


def _consecutive_numeric_handler(args: tuple[object, ...]) -> object:
    """`consecutive_numeric(values, step)` 的内部入口。

    EC-NEXT-07 07-3：**已注册到 `_HANDLERS`**（仅 0.2.1 目录声明该工具，
    0.2.0 编译期仍报 unknown tool，所以旧包行为不变）。

    round82 建议已采纳：**不在这里 `tuple(values)`** ——
    纯函数自己会检查"是不是集合"并给出诊断；先转 `tuple` 会让 `None`
    在转换处抛 `TypeError`，绕过那条诊断。
    """
    if len(args) != 2:
        return _err("consecutive_numeric",
                    f"expects 2 arguments, got {len(args)}")
    values, step = args
    return consecutive_numeric(values, step)


def _unary(tool: str, func):
    def handler(args: tuple[object, ...]) -> object:
        if len(args) != 1:
            return _err(tool, f"expects one argument, got {len(args)}")
        return func(args[0])
    return handler


from .typed_operations import TYPED_HANDLERS

_HANDLERS = {
    **TYPED_HANDLERS,
    "eq": _binary("eq", eq),
    "ne": _binary("ne", ne),
    "lt": _binary("lt", lt),
    "le": _binary("le", le),
    "gt": _binary("gt", gt),
    "ge": _binary("ge", ge),
    "contains": _binary("contains", contains),
    "all": _unary("all", all_true),
    "any": _unary("any", any_true),
    "not": _unary("not", logical_not),
    "all_equal": _collection("all_equal", all_equal),
    "all_distinct": _collection("all_distinct", all_distinct),
    "consecutive": _consecutive_handler,
    "consecutive_numeric": _consecutive_numeric_handler,
    "count": _collection("count", count),
    "max": _collection("max", maximum),
    "min": _collection("min", minimum),
}
