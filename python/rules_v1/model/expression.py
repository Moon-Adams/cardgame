"""EC-01 最小判定表达式与正常出口配置（Python 端）。

对应机器契约 0.2.0 的 `expression.schema.json`。本切片只发布**本轮需要**的三类节点
（常量 / 读取 / 工具调用）与正常出口；不设计任意脚本、动态插件或通用递归语言。

语义依据 `新规则书/编辑器能力/01-判定与查询工具.md` 与 `02-流程编排与执行语义.md`：

- 每个节点声明**稳定 id、语义工具标识、参数（含来源）、类型与来源位置**；
- 出口绑定一个布尔条件节点、所属 Flow 与目标状态；
- 正常与错误分开：不可执行配置在发布期拒绝并定位到节点，草稿可保留缺项。
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from rules_v1.domain.errors import BusinessFailure
from rules_v1.model.value import VALUE_TYPES, TypedValue, ValueTypeDecl

NODE_KINDS = frozenset({"constant", "read", "tool"})
READ_BASES = frozenset({"committed_state", "locked_input", "history", "plan_state"})

# 工具目录的**唯一来源**是契约文件 tool-catalog.json（0.2.0）。
# status="implemented" 表示运行端已能消费；"declared" 表示语义已定义但运行端尚未接入，
# 编译器必须给出"未接入"诊断，不能只写进摘要。
SCHEMA_ROOT = Path(__file__).resolve().parents[3] / "packages/contracts/schema/rules-v1"

# 缺省版本：既有行为不变（0.2.0 仍是默认）
DEFAULT_VERSION = "0.2.0"

CATALOG_PATH = SCHEMA_ROOT / DEFAULT_VERSION / "tool-catalog.json"

# 支持按包版本取目录的版本集合（EC-NEXT-07 07-2）
# E01a：与 I1 支持的 0.2.x 包逐版对应。0.1.x 沿用默认表达式目录。
SUPPORTED_TOOL_VERSIONS: frozenset[str] = frozenset(
    {"0.2.0", "0.2.1", "0.2.2", "0.2.3", "0.2.4", "0.2.5", "0.2.6", "0.2.9", "0.2.11", "0.2.12"})


def catalog_path_for(version: str = DEFAULT_VERSION) -> Path:
    """按版本给出 tool-catalog.json 路径。

    未知版本**明确报错**，不静默回退到 0.2.0——否则新工具可能被旧目录"放行"。
    """
    if version not in SUPPORTED_TOOL_VERSIONS:
        raise ValueError(
            f"unsupported tool catalog version: {version};"
            f" supported: {sorted(SUPPORTED_TOOL_VERSIONS)}")
    return SCHEMA_ROOT / version / "tool-catalog.json"


def load_tools(version: str = DEFAULT_VERSION, *, arithmetic: bool = False) -> dict[str, dict[str, object]]:
    """按版本载入工具目录。

    **不改全局 `TOOLS`**：调用方拿到自己的映射，既有默认路径保持原样。
    """
    payload = json.loads(catalog_path_for(version).read_text(encoding="utf-8"))
    if version in ("0.2.11", "0.2.12"):
        from ..query.typed_operations import TYPED_TOOL_CATALOG, ARITHMETIC_TOOLS
        payload["tools"].update({key: entry for key, entry in TYPED_TOOL_CATALOG.items()
                                 if arithmetic or key not in ARITHMETIC_TOOLS})
    return _normalize_tools(payload)


def _normalize_tools(payload: dict[str, object]) -> dict[str, dict[str, object]]:
    return {
        name: {"params": tuple(meta["params"]), "result": meta["result"],
               "status": meta["status"], "variadic": bool(meta.get("variadic")),
               **({"resultFrom": meta["resultFrom"]} if "resultFrom" in meta else {})}
        for name, meta in payload["tools"].items()
    }


def _load_tools() -> dict[str, dict[str, object]]:
    payload = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
    return {
        name: {"params": tuple(meta["params"]), "result": meta["result"],
               "status": meta["status"], "variadic": bool(meta.get("variadic")),
               **({"resultFrom": meta["resultFrom"]} if "resultFrom" in meta else {})}
        for name, meta in payload["tools"].items()
    }


TOOLS: dict[str, dict[str, object]] = _load_tools()

# EC-NEXT-06 06-0：需要**整数元素**的极值工具。
#
# **按语义限定，不按「结果 integer」推导：**
# `count` 统计元素数量，任何合法有类型集合都能计数
# （`count([true,false,true]) = 3` 是合法行为，**不是**布尔转整数），
# 所以它**不在**这个集合里。`min`/`max` 需要有序整数载荷，才需要整数元素校验。
INTEGER_ELEMENT_TOOLS: frozenset[str] = frozenset({"min", "max"})

# `count` 只要求入参是**集合**（元素类型不限）。
COUNT_TOOLS: frozenset[str] = frozenset({"count"})

def _fail(code: str, message: str) -> BusinessFailure:
    return BusinessFailure(code, message)


@dataclass(frozen=True)
class SourceLocation:
    """作者配置的来源位置，用于诊断定位。"""

    document: str | None = None
    line: int | None = None
    column: int | None = None


@dataclass(frozen=True)
class ArgRef:
    """工具参数来源：既可以是前序节点，也可以是内联常量。"""

    from_node: str | None = None
    literal: TypedValue | None = None
    param: str | None = None       # 读取节点的对象/字段名


@dataclass(frozen=True)
class ExprNode:
    """一个判定节点。"""

    id: str
    kind: str
    type: ValueTypeDecl
    tool: str | None = None
    args: tuple[ArgRef, ...] = ()
    literal: TypedValue | None = None
    read_from: str | None = None
    read_field: str | None = None
    source: SourceLocation = field(default_factory=SourceLocation)


@dataclass(frozen=True)
class FlowExit:
    """正常出口：把布尔条件绑定到目标状态。"""

    id: str
    flow: str
    state: str
    condition: str
    target: str
    is_else: bool = False
    source: SourceLocation = field(default_factory=SourceLocation)


@dataclass(frozen=True)
class ExpressionGraph:
    """一份判定依据下的有限无环节点图 + 正常出口。"""

    basis: str
    nodes: tuple[ExprNode, ...] = ()
    exits: tuple[FlowExit, ...] = ()

    # ---- 查询 ----
    def node(self, node_id: str) -> ExprNode | None:
        for item in self.nodes:
            if item.id == node_id:
                return item
        return None

    def dependents(self) -> dict[str, tuple[str, ...]]:
        edges: dict[str, list[str]] = {item.id: [] for item in self.nodes}
        for item in self.nodes:
            for arg in item.args:
                if arg.from_node and arg.from_node in edges:
                    edges[arg.from_node].append(item.id)
        return {key: tuple(value) for key, value in edges.items()}


def validate(graph: ExpressionGraph, *, publish: bool = True,
             tools: dict[str, dict[str, object]] | None = None) -> list[str]:
    """检查一份判定配置；`publish=True` 时按可执行发布标准检查。

    返回诊断消息列表（空表示通过）。草稿（`publish=False`）允许缺项，
    但**未知工具**与**类型不符**仍然拒绝：它们不是"还没填完"，而是配置错误。
    """
    # EC-NEXT-07 07-2：本次校验使用的工具目录。**缺省即全局 `TOOLS`**——
    # 既有调用方行为不变；按包版本时由 compiler 显式传入。
    active_tools = TOOLS if tools is None else tools
    problems: list[str] = []
    if graph.basis not in READ_BASES:
        problems.append(f"unknown read basis: {graph.basis}")

    seen: set[str] = set()
    for node in graph.nodes:
        where = _where(node.source, node.id)
        if node.id in seen:
            problems.append(f"duplicate node id: {node.id}")
        seen.add(node.id)
        if node.kind not in NODE_KINDS:
            problems.append(f"{where}: unknown node kind: {node.kind}")
            continue
        if node.type.type not in VALUE_TYPES:
            problems.append(f"{where}: unknown value type: {node.type.type}")
        if node.kind == "tool":
            problems.extend(_check_tool(graph, node, where, publish, active_tools))
            problems.extend(_check_operands(graph, node, where))
        elif node.kind == "constant":
            problems.extend(_check_constant(node, where, publish))
        else:
            problems.extend(_check_read(node, where, publish))

    # 引用完整性 + 无环
    problems.extend(_check_edges(graph))
    problems.extend(_check_exits(graph, publish))
    return problems


def _where(source: SourceLocation, node_id: str) -> str:
    if source.document is None and source.line is None:
        return f"node {node_id}"
    parts = [source.document or "<config>"]
    if source.line is not None:
        parts.append(str(source.line))
        if source.column is not None:
            parts[-1] = f"{parts[-1]}:{source.column}"
    return f"node {node_id} at {'/'.join(parts)}"


def _check_tool(graph: ExpressionGraph, node: ExprNode, where: str,
                publish: bool,
                tools: dict[str, dict[str, object]] | None = None) -> list[str]:
    catalog = TOOLS if tools is None else tools
    meta = catalog.get(node.tool or "")
    if meta is None:
        # 未知工具不是"未填完"，草稿期也要拒绝
        return [f"{where}: unknown tool: {node.tool}"]
    problems: list[str] = []
    branch_result = node.tool == "if" and meta.get("resultFrom") == "then"
    if not branch_result and node.type.type != meta["result"]:
        problems.append(
            f"{where}: tool {node.tool} returns {meta['result']}, declared {node.type.type}")
    problems.extend(_check_inline_payloads(node, where))
    if meta.get("variadic"):
        problems.extend(_check_variadic(graph, node, where))
    # EC-NEXT-06 06-0：**按语义分工具检查**，不按「结果 integer」统一收窄入参
    if node.tool in ("if", "add", "sub", "mul", "div", "sum") and meta["status"] == "implemented":
        if any(arg.param is not None for arg in node.args) and tuple(arg.param for arg in node.args) != tuple(meta["params"]):
            problems.append(f"{where}: {node.tool} 参数顺序应为 {meta['params']}")
        declarations = [_operand_type(graph, arg) for arg in node.args]
        required = {"if": "bool", "sum": "bounded_set"}.get(node.tool, "integer")
        if branch_result:
            if declarations and declarations[0] and declarations[0].type != "bool":
                problems.append(f"{where}: if 条件必须是布尔值")
            if any(arg is not None and arg != node.type for arg in declarations[1:]):
                problems.append(f"{where}: if 的两个分支与输出必须使用相同类型、单位和取值范围")
        elif any(arg is not None and arg.type != required for arg in declarations):
            problems.append(f"{where}: {node.tool} requires {required} arguments")
        if node.tool in ("mul", "div"):
            if node.type.unit is not None or any(arg and arg.unit is not None for arg in declarations):
                problems.append(f"{where}: {node.tool} 仅支持无单位整数")
        elif node.tool != "if" and any(arg and arg.unit != node.type.unit for arg in declarations):
            problems.append(f"{where}: {node.tool} 的输入和结果应使用相同单位")
    if node.tool in INTEGER_ELEMENT_TOOLS or (node.tool == "sum" and meta["status"] == "implemented"):
        for arg in node.args:
            problems.extend(
                _check_integer_collection(graph, arg, where, node.tool))
    elif node.tool in COUNT_TOOLS:
        for arg in node.args:
            problems.extend(
                _check_count_collection(graph, arg, where, node.tool))
    elif node.tool == NUMERIC_CONSECUTIVE_TOOL:
        # EC-NEXT-07：values 是整数集合；step 是正整数。
        # 按**形参名**定位，不假设参数顺序。
        for arg in node.args:
            if arg.param == "values":
                problems.extend(
                    _check_integer_collection(graph, arg, where, node.tool))
            elif arg.param == "step":
                problems.extend(
                    _check_positive_step(graph, arg, where, node.tool))
    if publish:
        # 省略与空 args 都规范为零个参数，再按工具签名核对数量
        expected = len(tuple(meta["params"]))
        if not meta.get("variadic") and len(node.args) != expected:
            problems.append(
                f"{where}: tool {node.tool} expects {expected} args, got {len(node.args)}")
        problems.extend(_check_arg_sources(node, where))
        if meta["status"] != "implemented":
            problems.append(
                f"{where}: tool {node.tool} is declared but not wired into the runtime")
    return problems


def _check_variadic(graph: ExpressionGraph, node: ExprNode,
                    where: str) -> list[str]:
    """变长逻辑工具的**静态**输入检查（01 §2.2 / R26-01）。

    按**声明类型**区分两种形式，与运行端分派一致：

    - **布尔子条件序列**（每个参数 `bool`）——含**单个布尔**也走此路径；
    - **单份布尔集合**（恰一个参数，类型是集合）——元素类型必须是 `bool`。

    未执行的子式不产生运行错误，但仍须通过静态检查。
    """
    if not node.args:
        return [f"{where}: tool {node.tool} needs at least one input"]
    if len(node.args) == 1:
        kind = _arg_declared_kind(graph, node.args[0])
        if kind == "bool":
            return []                      # 单个布尔也是子条件形式
        if kind is None:
            return []                      # 引用未解析由别处报告
        if kind != "bounded_set":
            return [f"{where}: tool {node.tool} single input must be a boolean "
                    f"or a collection, got {kind}"]
        # 集合形式：元素类型必须是布尔
        return _check_bool_collection(graph, node.args[0], where, node.tool)
    problems: list[str] = []
    for index, arg in enumerate(node.args):
        kind = _arg_declared_kind(graph, arg)
        if kind is not None and kind != "bool":
            problems.append(
                f"{where}: tool {node.tool} ordered input {index} must be a "
                f"boolean sub-condition, got {kind}")
    return problems


def _check_bool_collection(graph: ExpressionGraph, arg: ArgRef, where: str,
                           tool: str | None) -> list[str]:
    """集合形式的元素类型检查：声明 `itemType` 与内联元素都必须是布尔。"""
    declared = None
    if arg.from_node:
        node = graph.node(arg.from_node)
        if node is not None:
            declared = node.type
    if declared is not None:
        item = getattr(declared, "itemType", None)
        if item is not None and item != "bool":
            return [f"{where}: tool {tool} collection items must be bool, got {item}"]
    if arg.literal is not None and isinstance(arg.literal.value, list):
        for index, item in enumerate(arg.literal.value):
            if not isinstance(item, bool):
                return [f"{where}: tool {tool} collection item {index} is not a "
                        f"boolean: {type(item).__name__}"]
    return []


def _arg_declared_kind(graph: ExpressionGraph, arg: ArgRef) -> str | None:
    """参数的声明类型名：内联取字面量类型，引用取被引用节点的声明。"""
    if arg.literal is not None:
        return arg.literal.type
    if arg.from_node:
        node = graph.node(arg.from_node)
        if node is not None:
            return node.type.type
    return None


def _check_integer_collection(graph: ExpressionGraph, arg: ArgRef, where: str,
                              tool: str | None) -> list[str]:
    """整数聚合的集合元素类型检查：声明 `itemType` 与内联元素都必须是整数。

    EC-NEXT-06 06-4：`count`/`min`/`max` 吃的是**整数集合**；
    布尔集合不能被当成整数集合（**不做隐式转换**）。
    `bool` 是 `int` 的子类，所以内联元素必须**显式排除 bool**。
    """
    declared = None
    if arg.from_node:
        node = graph.node(arg.from_node)
        if node is not None:
            declared = node.type
    if declared is not None:
        item = getattr(declared, "itemType", None)
        # 只有集合声明才谈元素类型；非集合由 `_check_operands`/运行端另行报告
        if getattr(declared, "type", None) == "bounded_set" and item is not None:
            if item != "integer":
                return [
                    f"{where}: tool {tool} collection items must be integer,"
                    f" got {item}"]
    # **实际载荷**也要查：仅有 `itemType: integer` 声明不足以放行 `[true]`
    payload = None
    if arg.literal is not None:
        payload = arg.literal.value
    elif arg.from_node:
        src = graph.node(arg.from_node)
        # 引用常量时看它的 literal；别的种类没有可查载荷
        if src is not None and getattr(src, "literal", None) is not None:
            payload = src.literal.value
    if isinstance(payload, list):
        for index, item in enumerate(payload):
            # bool 是 int 的子类，必须显式排除
            if isinstance(item, bool) or not isinstance(item, int):
                return [
                    f"{where}: tool {tool} collection item {index} is not an"
                    f" integer: {type(item).__name__}"]
    return []


# EC-NEXT-07 07-2：数值连续工具。values 必须是整数集合，step 必须是正整数。
NUMERIC_CONSECUTIVE_TOOL = "consecutive_numeric"


def _check_positive_step(graph: ExpressionGraph, arg: ArgRef, where: str,
                         tool: str) -> list[str]:
    """`step` 必须是**正整数**（字面量或引用常量的实际载荷）。

    引用非恒量节点时只核声明类型——值要等运行期，静态不能假装知道。
    """
    payload = None
    declared = None
    if arg.from_node:
        node = graph.node(arg.from_node)
        if node is not None:
            declared = getattr(node.type, "type", None)
            if getattr(node, "literal", None) is not None:
                payload = node.literal.value
    if arg.literal is not None:
        payload = arg.literal.value

    if declared is not None and declared != "integer":
        return [f"{where}: tool {tool} step must be an integer, got {declared}"]
    if isinstance(payload, bool) or (payload is not None
                                     and not isinstance(payload, int)):
        # bool 是 int 子类，必须显式排除
        return [f"{where}: tool {tool} step must be an integer,"
                f" got {type(payload).__name__}"]
    if isinstance(payload, int) and payload < 1:
        return [f"{where}: tool {tool} step must be positive, got {payload}"]
    return []


def _check_count_collection(graph: ExpressionGraph, arg: ArgRef, where: str,
                            tool: str | None) -> list[str]:
    """`count` 只要求入参是**集合**；元素类型不限（01 §2.4）。

    这条只在**能确定标量**时拒绝——明确写成非集合的声明是节点类型错，
    不能靠只负责比较工具的 `_check_operands` 兜底。
    """
    declared = None
    if arg.from_node:
        node = graph.node(arg.from_node)
        if node is not None:
            declared = node.type
    if declared is not None:
        kind = getattr(declared, "type", None)
        # bounded_set 合法；其它已声明类型是标量 → 报节点类型错
        if kind is not None and kind != "bounded_set":
            return [
                f"{where}: tool {tool} expects a collection, got {kind}"]
    if arg.literal is not None and not isinstance(arg.literal.value, list):
        return [
            f"{where}: tool {tool} expects a collection, got"
            f" {type(arg.literal.value).__name__}"]
    return []


def _check_arg_sources(node: ExprNode, where: str) -> list[str]:
    """发布期：每个参数**恰有一个**来源，且来源非空。"""
    problems: list[str] = []
    for index, arg in enumerate(node.args):
        has_from = arg.from_node is not None
        has_literal = arg.literal is not None
        if has_from and has_literal:
            problems.append(f"{where}: argument {index} has two sources")
            continue
        if not has_from and not has_literal:
            problems.append(f"{where}: argument {index} has no source")
            continue
        # 空引用/空字段名按"未提供"处理，不能因为空串而跳过检查
        if has_from and not str(arg.from_node).strip():
            problems.append(f"{where}: argument {index} has an empty reference")
    return problems


def _check_inline_payloads(node, where):
    """内联字面量的**载荷**必须符合声明类型（与常量节点同一检查）。

    这属于"值不符合声明"，不是"还没填完"，因此草稿期也要拒绝。
    """
    problems = []
    for index, arg in enumerate(node.args):
        if arg.literal is None:
            continue
        problem = _literal_payload_ok(arg.literal)
        if problem is not None:
            problems.append(
                f"{where}: argument {index} {problem} (declared {arg.literal.type})")
    return problems


ORDERED_TOOLS = frozenset({"lt", "le", "gt", "ge"})
EQUALITY_TOOLS = frozenset({"eq", "ne"})
_ORDERABLE = frozenset({"integer", "fixed", "enum"})


def _operand_type(graph: ExpressionGraph, arg: ArgRef) -> ValueTypeDecl | None:
    """取得参数的**完整**类型声明（EC-01b）。

    内联字面量只携带 `type`/`scale`：JSON 往返不保留对象身份，**不能**用身份
    回查常量节点来推断单位或枚举归属。需要单位/枚举次序时，作者必须用 `from`
    引用一个**声明了**这些元数据的节点——这也是正文要求的显式来源。
    """
    if arg.literal is not None:
        return ValueTypeDecl(type=arg.literal.type, scale=arg.literal.scale)
    if arg.from_node:
        node = graph.node(arg.from_node)
        if node is not None:
            return node.type
    return None


def _literal_payload_ok(value: TypedValue) -> str | None:
    """检查**载荷**是否符合其声明类型；返回错误说明或 None。

    `0` / `False` / 空列表都是**合法的显式值**，不能当成"没填"。
    """
    kind = value.type
    payload = value.value
    if kind == "bool":
        return None if isinstance(payload, bool) else "payload is not a boolean"
    if kind in ("integer", "fixed"):
        if isinstance(payload, bool) or not isinstance(payload, int):
            return "payload is not an integer"
        if kind == "fixed" and value.scale is None:
            return "fixed value needs scale"
        return None
    if kind in ("text", "enum"):
        return None if isinstance(payload, str) else "payload is not a string"
    if kind == "bounded_set":
        return None if isinstance(payload, list) else "payload is not a list"
    if kind == "ref":
        return None if isinstance(payload, dict) else "payload is not an object reference"
    return f"unknown value type: {kind}"


def _check_operands(graph: ExpressionGraph, node: ExprNode,
                    where: str) -> list[str]:
    """已知标量比较要求操作数**完整类型**兼容（01 §2.1 / EC-01b）。

    - `eq`/`ne`：两侧同类型（含单位、精度、枚举次序）；
    - `lt/le/gt/ge`：两侧都必须有序类型且同类型；
    - 数值：`unit` 必须一致（`points` 与 `coins` 不可比）；
    - `fixed`：`unit` 与 `scale` 都必须一致；
    - `enum`：两侧的**次序声明**必须相同（`[A,B]` 与 `[B,A]` 不是同一序）。
    """
    tool = node.tool or ""
    if tool not in ORDERED_TOOLS | EQUALITY_TOOLS:
        return []
    if len(node.args) != 2:
        return []
    left, right = node.args
    left_type = _operand_type(graph, left)
    right_type = _operand_type(graph, right)
    if left_type is None or right_type is None:
        return []
    problems: list[str] = []
    if left_type.type != right_type.type:
        problems.append(
            f"{where}: {tool} operands differ in type: "
            f"{left_type.type} vs {right_type.type}")
        return problems
    kind = left_type.type
    if kind in ("integer", "fixed") and left_type.unit != right_type.unit:
        problems.append(
            f"{where}: {tool} numeric operands need the same unit: "
            f"{left_type.unit} vs {right_type.unit}")
    if kind == "fixed" and left_type.scale != right_type.scale:
        problems.append(
            f"{where}: {tool} fixed operands need the same scale: "
            f"{left_type.scale} vs {right_type.scale}")
    # 枚举必须来自**同一**枚举定义：eq/ne 与有序比较共用这条检查
    if kind == "enum":
        left_order = tuple(left_type.enumValues or ())
        right_order = tuple(right_type.enumValues or ())
        if not left_order or not right_order:
            problems.append(f"{where}: {tool} enum operands need a declared domain")
        elif left_order != right_order:
            problems.append(f"{where}: {tool} enum operands need the same declared domain")
    if tool in ORDERED_TOOLS and kind not in _ORDERABLE:
        problems.append(f"{where}: {tool} needs an ordered operand, got {kind}")
    return problems


def value_problem(decl: ValueTypeDecl, payload: object) -> str | None:
    """检查表达式产生的值，保留 False、0 和空集合。"""
    issue = _literal_payload_ok(TypedValue(decl.type, payload, decl.scale))
    if issue:
        return issue
    if decl.type == "enum" and decl.enumValues and payload not in decl.enumValues:
        return "值不在枚举选项中"
    if decl.type == "ref" and not all(
            isinstance(payload.get(name), str) and payload[name]
            for name in ("matchId", "kind", "instanceId")):
        return "对象引用缺少对局、类型或实例"
    if decl.type == "ref" and decl.refKind and payload.get("kind") != decl.refKind:
        return "对象类型与声明不符"
    if decl.type == "integer":
        if ((decl.integerMin is not None and payload < decl.integerMin)
                or (decl.integerMax is not None and payload > decl.integerMax)):
            return "整数超出范围"
    if decl.type == "bounded_set":
        if ((decl.minCount is not None and len(payload) < decl.minCount)
                or (decl.maxCount is not None and len(payload) > decl.maxCount)):
            return "集合数量超出范围"
        if decl.itemType:
            item = ValueTypeDecl(type=decl.itemType, scale=decl.scale,
                                 enumValues=decl.enumValues, refKind=decl.refKind)
            for index, element in enumerate(payload):
                problem = value_problem(item, element)
                if problem:
                    return f"第 {index + 1} 项：{problem}"
    return None


def _check_constant(node: ExprNode, where: str, publish: bool) -> list[str]:
    if node.literal is None:
        return [f"{where}: constant node needs a literal value"] if publish else []
    if node.literal.type != node.type.type:
        return [f"{where}: literal type {node.literal.type} != declared {node.type.type}"]
    payload_problem = _literal_payload_ok(node.literal) or value_problem(node.type, node.literal.value)
    if payload_problem is not None:
        return [f"{where}: {payload_problem} (declared {node.type.type})"]
    # EC-01b：精度必须与**节点声明**一致，不能只校验载荷本身
    if node.type.type == "fixed" and node.literal.scale != node.type.scale:
        return [f"{where}: literal scale {node.literal.scale} != declared {node.type.scale}"]
    return []


def _check_read(node: ExprNode, where: str, publish: bool) -> list[str]:
    problems: list[str] = []
    if not node.read_from:
        problems.append(f"{where}: read node needs a source object")
    if not node.read_field:
        problems.append(f"{where}: read node needs a field name")
    # 草稿允许留缺项：缺来源/缺字段属"还没填完"，不是配置错误
    return problems if publish else []


def _check_edges(graph: ExpressionGraph) -> list[str]:
    problems: list[str] = []
    ids = {node.id for node in graph.nodes}
    for node in graph.nodes:
        for arg in node.args:
            if arg.from_node is None:
                continue
            if arg.from_node not in ids:
                problems.append(f"node {node.id}: argument from unknown node {arg.from_node}")
    problems.extend(_cycle_check(graph))
    return problems


def _cycle_check(graph: ExpressionGraph) -> list[str]:
    state: dict[str, int] = {}

    def visit(node_id: str) -> bool:
        mark = state.get(node_id, 0)
        if mark == 1:
            return True
        if mark == 2:
            return False
        state[node_id] = 1
        node = graph.node(node_id)
        if node is not None:
            for arg in node.args:
                if arg.from_node and visit(arg.from_node):
                    return True
        state[node_id] = 2
        return False

    for node in graph.nodes:
        if visit(node.id):
            return [f"node {node.id}: expression graph has a cycle"]
    return []


def _check_exits(graph: ExpressionGraph, publish: bool) -> list[str]:
    problems: list[str] = []
    for exit_ in graph.exits:
        where = f"exit {exit_.id}"
        condition = graph.node(exit_.condition)
        if condition is None:
            if publish:
                problems.append(f"{where}: condition node {exit_.condition} not found")
            continue
        if condition.type.type != "bool":
            # 四值牌型关系不能直接接布尔出口（01 §4）
            problems.append(
                f"{where}: exit condition must be bool, got {condition.type.type}")
        if not exit_.target:
            if publish:
                problems.append(f"{where}: exit needs a target state")
        if not exit_.flow or not exit_.state:
            if publish:
                problems.append(f"{where}: exit needs owning flow and state")
    return problems


def to_dict(graph: ExpressionGraph) -> dict[str, object]:
    """序列化为契约形状（可往返）。"""
    return {
        "basis": graph.basis,
        "nodes": [_node_to_dict(node) for node in graph.nodes],
        "exits": [
            {
                "id": exit_.id,
                "flow": exit_.flow,
                "state": exit_.state,
                "condition": exit_.condition,
                "target": exit_.target,
                "isElse": exit_.is_else,
                "source": _source_to_dict(exit_.source),
            }
            for exit_ in graph.exits
        ],
    }


def _node_to_dict(node: ExprNode) -> dict[str, object]:
    data: dict[str, object] = {
        "id": node.id,
        "kind": node.kind,
        "type": _type_to_dict(node.type),
        "source": _source_to_dict(node.source),
    }
    if node.tool is not None:
        data["tool"] = node.tool
    if node.args:
        data["args"] = [
            {
                key: value
                for key, value in (
                    ("param", arg.param),
                    ("from", arg.from_node),
                    ("literal", _literal_to_dict(arg.literal) if arg.literal else None),
                )
                if value is not None
            }
            for arg in node.args
        ]
    if node.literal is not None:
        data["literal"] = _literal_to_dict(node.literal)
    if node.read_from is not None:
        data["readFrom"] = node.read_from
    if node.read_field is not None:
        data["readField"] = node.read_field
    return data


def _type_to_dict(decl: ValueTypeDecl) -> dict[str, object]:
    data: dict[str, object] = {"type": decl.type}
    for key, value in (
        ("unit", decl.unit), ("scale", decl.scale), ("refKind", decl.refKind),
        ("itemType", decl.itemType), ("minCount", decl.minCount),
        ("maxCount", decl.maxCount), ("integerMin", decl.integerMin),
        ("integerMax", decl.integerMax),
    ):
        if value is not None:
            data[key] = value
    if decl.enumValues:
        data["enumValues"] = list(decl.enumValues)
    return data


def _literal_to_dict(value: TypedValue) -> dict[str, object]:
    data: dict[str, object] = {"type": value.type, "value": value.value}
    if value.scale is not None:
        data["scale"] = value.scale
    return data


def _source_to_dict(source: SourceLocation) -> dict[str, object]:
    data: dict[str, object] = {}
    if source.document is not None:
        data["document"] = source.document
    if source.line is not None:
        data["line"] = source.line
    if source.column is not None:
        data["column"] = source.column
    return data


def from_dict(payload: dict[str, object]) -> ExpressionGraph:
    """从契约形状反向构造（与 `to_dict` 往返一致）。"""
    nodes = tuple(_node_from_dict(item) for item in payload.get("nodes", []))
    exits = tuple(_exit_from_dict(item) for item in payload.get("exits", []))
    return ExpressionGraph(basis=str(payload.get("basis", "")), nodes=nodes, exits=exits)


def _node_from_dict(data: dict[str, object]) -> ExprNode:
    return ExprNode(
        id=str(data["id"]),
        kind=str(data["kind"]),
        type=_type_from_dict(data.get("type", {})),
        tool=data.get("tool"),
        args=tuple(_arg_from_dict(item) for item in data.get("args", [])),
        literal=_literal_from_dict(data["literal"]) if "literal" in data else None,
        read_from=data.get("readFrom"),
        read_field=data.get("readField"),
        source=_source_from_dict(data.get("source", {})),
    )


def _arg_from_dict(data: dict[str, object]) -> ArgRef:
    literal = data.get("literal")
    return ArgRef(
        from_node=data.get("from"),
        literal=_literal_from_dict(literal) if isinstance(literal, dict) else None,
        param=data.get("param"),
    )


def _exit_from_dict(data: dict[str, object]) -> FlowExit:
    return FlowExit(
        id=str(data["id"]),
        flow=str(data.get("flow", "")),
        state=str(data.get("state", "")),
        condition=str(data.get("condition", "")),
        target=str(data.get("target", "")),
        is_else=bool(data.get("isElse", False)),
        source=_source_from_dict(data.get("source", {})),
    )


def _type_from_dict(data: dict[str, object]) -> ValueTypeDecl:
    def opt(name: str) -> object | None:
        return data.get(name)

    return ValueTypeDecl(
        type=str(data.get("type", "")),
        unit=opt("unit"), scale=opt("scale"), refKind=opt("refKind"),
        enumValues=tuple(data.get("enumValues", ()) or ()),
        itemType=opt("itemType"), minCount=opt("minCount"), maxCount=opt("maxCount"),
        integerMin=opt("integerMin"), integerMax=opt("integerMax"),
    )


def _literal_from_dict(data: dict[str, object]) -> TypedValue:
    return TypedValue(type=str(data.get("type", "")), value=data.get("value"),
                      scale=data.get("scale"))


def _source_from_dict(data: dict[str, object]) -> SourceLocation:
    return SourceLocation(document=data.get("document"), line=data.get("line"),
                          column=data.get("column"))
