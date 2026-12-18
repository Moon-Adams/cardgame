"""EC-04 条件出口求值（正常出口的单一判定事项）。

语义依据 `新规则书/编辑器能力/02-流程编排与执行语义.md` §3 与
`01-判定与查询工具.md` §1/§2：

- 一次正常出口判定针对**同一个实状态实例**、**同一个已声明判定事项**，
  在**同一批快照**上计算**全部**正常出口；
- 恰有一个为 true → 形成该出口的**候选**（优先级固定为 5），后续仍参与既定竞争；
- 全部为 false → 保持当前位置；
- **多个为 true → 冲突**，暂停本次出口处理，**不按声明先后或画布位置取第一个**；
- 任一出口求值错误 → 本次出口判定**失败**并给出节点诊断，
  **不能忽略错误后选择另一条真出口**；
- `is_else` 表示"本次其余普通出口条件均正常为 false"，它**没有隐式优先权**，
  且其他出口出错时 else 也不成立。

本模块只做求值与裁决，**不**修改状态、不扣费、不跳转：形成候选不等于已跳转。
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

from rules_v1.model.expression import ArgRef, ExprNode, ExpressionGraph, FlowExit
from rules_v1.query.predicates import EvalError, evaluate

CANDIDATE_PRIORITY = 5


def selected_bucket_key(player: str, input_field: str) -> str:
    """选牌来源在 `Snapshot.values` 里的**确定键**。

    与 `{selectedCardOf, inputField}` 一一对应，造这个键的地方只有
    `MatchRuntime`（物化）—— 两边共用这一个函数，不各写一份格式。
    """
    return f"selected:{player}:{input_field}"


@dataclass(frozen=True)
class Snapshot:
    """一批判定依据的只读快照：对象字段读取都走这里。"""

    values: dict[str, dict[str, object]] = field(default_factory=dict)

    locked_values: Mapping[str, Mapping[str, object]] = field(default_factory=dict)

    def read(self, obj: object, name: str) -> object:
        """读一个对象的字段。

        `obj` 通常是**对象 id 字符串**；但选牌来源是
        `{"selectedCardOf": 玩家, "inputField": 字段}` 这样的**对象** ——
        这时改查**确定键** `selected:{玩家}:{字段}` 的桶。
        那个桶由 `MatchRuntime` 在求值前按**已封口**的牌实例物化，
        所以"读自己选的牌"与"读一张已知 id 的牌"走**同一条**值来源。
        """
        key = obj
        if isinstance(obj, Mapping):
            player = obj.get("selectedCardOf")
            field_name = obj.get("inputField")
            if not isinstance(player, str) or not isinstance(field_name, str):
                raise KeyError(
                    f"unsupported read source: {dict(obj)!r}")
            key = selected_bucket_key(player, field_name)
        bucket = self.values.get(str(key))
        if bucket is None or name not in bucket:
            raise KeyError(f"field not readable: {key}.{name}")
        return bucket[name]


@dataclass(frozen=True)
class ExitCandidate:
    exit_id: str
    target: str
    priority: int = CANDIDATE_PRIORITY


@dataclass(frozen=True)
class ExitOutcome:
    """一次正常出口判定的结果。"""

    kind: str                          # candidate / hold / conflict / error
    candidate: ExitCandidate | None = None
    conflicted: tuple[str, ...] = ()
    diagnostics: tuple[str, ...] = ()


_ORDERED_TOOLS = frozenset({"lt", "le", "gt", "ge"})


def _arg_declaration(node: ExprNode, graph: ExpressionGraph,
                     arg: ArgRef) -> object | None:
    """取得参数的**声明类型**，让图求值不再丢失枚举次序与单位（EC-01b/EC-02a-R3）。"""
    if arg.literal is not None:
        for candidate in graph.nodes:
            if candidate.literal is arg.literal:
                return candidate.type
        return None
    if arg.from_node:
        target = graph.node(arg.from_node)
        if target is not None:
            return target.type
    return None


def _enum_order(node: ExprNode, graph: ExpressionGraph) -> tuple[str, ...]:
    """若该比较的两个操作数都按同一枚举次序声明，返回该次序；否则空元组。"""
    if (node.tool or "") not in _ORDERED_TOOLS or len(node.args) != 2:
        return ()
    left = _arg_declaration(node, graph, node.args[0])
    right = _arg_declaration(node, graph, node.args[1])
    if left is None or right is None:
        return ()
    if getattr(left, "type", None) != "enum" or getattr(right, "type", None) != "enum":
        return ()
    left_order = tuple(getattr(left, "enumValues", ()) or ())
    right_order = tuple(getattr(right, "enumValues", ()) or ())
    return left_order if left_order == right_order else ()


def _node_value(node: ExprNode, graph: ExpressionGraph, snapshot: Snapshot,
                cache: dict[str, object]) -> object:
    if node.id in cache:
        return cache[node.id]
    if node.kind == "constant":
        if node.literal is None:
            raise KeyError(f"node {node.id}: constant without literal")
        value: object = node.literal.value
    elif node.kind == "read":
        if not node.read_from or not node.read_field:
            raise KeyError(f"node {node.id}: read without source")
        value = snapshot.read(node.read_from, node.read_field)
        from ..model.expression import value_problem
        # 旧成员引用列表在区域快照中按本局标识传送。
        decl = node.type
        if (node.read_field == "members" and decl.type == "bounded_set"
                and decl.itemType in ("ref", "objectRef") and isinstance(value, list)
                and all(isinstance(item, str) and item for item in value)):
            from dataclasses import replace
            decl = replace(decl, itemType="text")
        problem = value_problem(decl, value)
        if problem:
            raise _EvalFailure(f"{node.id}: 读取值与声明不符，{problem}")
    elif node.kind == "tool":
        tool = node.tool or ""
        # 有序比较按**声明次序**判定；声明不完整就走普通分派，由分派报类型错误
        order = _enum_order(node, graph)
        if tool == "present":
            from ..query.field_presence import evaluate_presence
            outcome = evaluate_presence(graph, node, snapshot)
        elif tool == "if":
            if len(node.args) != 3:
                raise _EvalFailure(f"{node.id}: if 要求条件、真分支和假分支")
            condition = _arg_value(node.args[0], graph, snapshot, cache)
            if type(condition) is not bool:
                raise _EvalFailure(f"{node.id}: if 条件必须为布尔值")
            outcome = _arg_value(node.args[1 if condition else 2], graph, snapshot, cache)
            from ..model.expression import value_problem
            problem = value_problem(node.type, outcome)
            if problem:
                raise _EvalFailure(f"{node.id}: if 分支不符合声明，{problem}")
        elif order and tool in _ORDERED_TOOLS:
            outcome = _enum_compare(tool, node, graph, snapshot, cache, order)
        elif tool in _LAZY_LOGIC and _is_subcondition_form(graph, node):
            # 有序子条件：按**声明顺序**求值并在判定确定时短路（01 §2.2）
            # 单个布尔也属此形式（R26-01），与静态检查保持一致
            outcome = _short_circuit(tool, node, graph, snapshot, cache)
        else:
            args = tuple(_arg_value(arg, graph, snapshot, cache) for arg in node.args)
            outcome = evaluate(tool, args)
        if isinstance(outcome, EvalError):
            raise _EvalFailure(f"{node.id}: {outcome}")
        value = outcome
    else:
        raise KeyError(f"node {node.id}: unknown kind {node.kind}")
    cache[node.id] = value
    return value


_LAZY_LOGIC = frozenset({"all", "any"})


def _is_subcondition_form(graph: ExpressionGraph, node: ExprNode) -> bool:
    """判定该逻辑工具走**子条件**形式还是**集合**形式。

    单个参数时按声明类型区分：`bool` 是子条件，集合是集合形式。
    """
    if len(node.args) != 1:
        return True
    arg = node.args[0]
    kind = None
    if arg.literal is not None:
        kind = arg.literal.type
    elif arg.from_node:
        target = graph.node(arg.from_node)
        if target is not None:
            kind = target.type.type
    return kind != "bounded_set"


def _short_circuit(tool: str, node: ExprNode, graph: ExpressionGraph,
                   snapshot: Snapshot, cache: dict[str, object]) -> object:
    """按声明顺序逐项求值；判定确定即停止，**未执行的子式不产生运行错误**。

    `all`：遇到第一项 false 即为 false；`any`：遇到第一项 true 即为 true。
    已执行子式报错立即传播——所以交换两项可能改变是否报错，作者不能依赖重排。
    """
    decisive = False if tool == "all" else True
    for index, arg in enumerate(node.args):
        try:
            item = _arg_value(arg, graph, snapshot, cache)
        except _EvalFailure as failure:
            return EvalError(tool=tool, reason=f"input {index}: {failure}")
        if not isinstance(item, bool):
            return EvalError(
                tool=tool,
                reason=f"input {index} is not a boolean: {type(item).__name__}")
        if item is decisive:
            return decisive
    return not decisive


def _enum_compare(tool: str, node: ExprNode, graph: ExpressionGraph,
                  snapshot: Snapshot, cache: dict[str, object],
                  order: tuple[str, ...]) -> object:
    """枚举按声明次序比较；未知枚举值仍是错误。"""
    left = _arg_value(node.args[0], graph, snapshot, cache)
    right = _arg_value(node.args[1], graph, snapshot, cache)
    if left not in order:
        return EvalError(tool=tool, reason=f"unknown enum value: {left}")
    if right not in order:
        return EvalError(tool=tool, reason=f"unknown enum value: {right}")
    pos_left, pos_right = order.index(left), order.index(right)
    if tool == "lt":
        return pos_left < pos_right
    if tool == "le":
        return pos_left <= pos_right
    if tool == "gt":
        return pos_left > pos_right
    return pos_left >= pos_right


class _EvalFailure(Exception):
    """内部：把 predicates 的 EvalError 带出递归。"""


def _arg_value(arg: ArgRef, graph: ExpressionGraph, snapshot: Snapshot,
               cache: dict[str, object]) -> object:
    if arg.literal is not None:
        return arg.literal.value
    if arg.from_node is None:
        raise KeyError("argument has neither source nor literal")
    node = graph.node(arg.from_node)
    if node is None:
        raise KeyError(f"argument references unknown node {arg.from_node}")
    return _node_value(node, graph, snapshot, cache)


def evaluate_exits(graph: ExpressionGraph, snapshot: Snapshot) -> ExitOutcome:
    """在同一快照上计算全部正常出口并裁决。"""
    if not graph.exits:
        return ExitOutcome(kind="hold")

    true_exits: list[FlowExit] = []
    diagnostics: list[str] = []

    # 先算出**全部**普通出口的真假；任何一个出错都在此收集，不做短路选择
    results: dict[str, bool | None] = {}
    for exit_ in graph.exits:
        if exit_.is_else:
            continue
        try:
            cache: dict[str, object] = {}
            condition = graph.node(exit_.condition)
            if condition is None:
                diagnostics.append(f"exit {exit_.id}: condition node {exit_.condition} not found")
                results[exit_.id] = None
                continue
            value = _node_value(condition, graph, snapshot, cache)
            if not isinstance(value, bool):
                diagnostics.append(
                    f"exit {exit_.id}: condition node {exit_.condition} is not boolean")
                results[exit_.id] = None
                continue
            results[exit_.id] = value
            if value:
                true_exits.append(exit_)
        except _EvalFailure as failure:
            diagnostics.append(f"exit {exit_.id}: {failure}")
            results[exit_.id] = None
        except KeyError as failure:
            diagnostics.append(f"exit {exit_.id}: {failure.args[0]}")
            results[exit_.id] = None

    if diagnostics:
        # 任一出口求值错误 → 本次判定失败，不能忽略错误去选另一条真出口
        return ExitOutcome(kind="error", diagnostics=tuple(diagnostics))

    # else 表示"其余普通出口均为正常 false"，无隐式优先权
    for exit_ in graph.exits:
        if not exit_.is_else:
            continue
        others_false = all(value is False for value in results.values())
        if others_false:
            true_exits.append(exit_)

    if not true_exits:
        return ExitOutcome(kind="hold")
    if len(true_exits) > 1:
        return ExitOutcome(kind="conflict",
                           conflicted=tuple(item.id for item in true_exits))
    chosen = true_exits[0]
    return ExitOutcome(kind="candidate",
                       candidate=ExitCandidate(exit_id=chosen.id, target=chosen.target))
