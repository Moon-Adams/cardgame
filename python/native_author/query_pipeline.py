"""M022：集合、组合及牌型（查询流水线的集合与组合编辑）。

契约依据（**先读后写**，全部引自 `rules-v1/0.2.9`）：

- `expression.schema.json#/$defs/ExpressionGraph` 只允许 `basis`/`nodes`/`exits`，
  且 `additionalProperties: false` —— **没有** `budget`/`batch_binding`/`links` 这些键。
- 因此 `edit_pipeline` 虽然按派工接受 `read_phase`/`budget`/`batch_binding`，
  但落点分别是：
  - `read_phase` → `expression.basis`（枚举 `committed_state`/`locked_input`/
    `history`/`plan_state`，见 `readBasis`）；
  - `links` → 每个工具节点的 `args[].from`（`ArgRef` = `param` + `from` 或 `literal`，
    **不是**独立的链接表——`rules_query` 的模块说明明确「没有额外的 links」）；
  - `budget`/`batch_binding` → **0.2.9 没有承载处**。非空时具名拒绝，不静默丢弃，
    也不塞进图里（那会立刻违反 `additionalProperties: false`）。
- 集合常量的形状来自 `value.schema.json`：`TypedValue = {type, value}`，
  集合的 `type.type = "bounded_set"` 且带 `itemType`。
- 工具必须在 `tool-catalog.json` 里 `status == "implemented"` 才可选（C398：
  「按项目版本从**已实现**目录筛选」）。`sum`/`if`/`present` 是 `declared` +
  `unimplemented`，**不得**出现在候选里。

只做模型：不弹窗、不改盘。判定页控件在 `rules_query_dialog.py`。
"""
from __future__ import annotations

import json
import re
from typing import Any, Iterable, Mapping

from . import material_document as md
from . import rules_document as rd
from . import rules_query as rq

__all__ = [
    "COLLECTION_TOOLS",
    "ITEM_TYPES",
    "READ_PHASES",
    "available_tools",
    "collection_constant",
    "collection_tool_node",
    "edit_pipeline",
    "implemented_tools",
    "parse_collection",
]

# 读阶段 = `expression.basis` 的合法值
READ_PHASES = ("committed_state", "locked_input", "history", "plan_state")

# 集合元素类型（`ValueTypeDecl.itemType` 里与集合搭配有意义的那几种）
ITEM_TYPES = ("integer", "bool", "text")

# C398 点名的七个工具：全部在 0.2.9 目录里 `status == "implemented"`
COLLECTION_TOOLS = ("contains", "all_equal", "all_distinct",
                    "consecutive_numeric", "count", "min", "max")

_CATALOG_PATH = ("rules-v1", "0.2.9", "tool-catalog.json")


def _tool_catalog() -> dict:
    path = rd.document_schema_dir("0.2.9").joinpath("tool-catalog.json")
    return json.loads(path.read_text(encoding="utf-8")).get("tools") or {}


def implemented_tools() -> dict[str, dict]:
    """目录里 `status == "implemented"` 的工具（按 ID 排序的 dict）。"""
    catalog = _tool_catalog()
    return {key: dict(value) for key, value in sorted(catalog.items())
            if isinstance(value, dict) and value.get("status") == "implemented"}


def available_tools(item_type: str | None = None) -> list[str]:
    """当前版本**可选**的集合工具；给 `item_type` 时再按参数可接受性收窄。

    `count`/`min`/`max` 的结果是整数，`contains`/`all_equal`/`all_distinct`/
    `consecutive_numeric` 的结果是布尔。两者都只作用于集合，所以这里不按结果类型筛，
    只保证它们**确实已实现**。
    """
    if item_type is not None and item_type not in ITEM_TYPES:
        raise ValueError(f"未知集合元素类型 {item_type!r}；可选：{'、'.join(ITEM_TYPES)}")
    implemented = implemented_tools()
    return [name for name in COLLECTION_TOOLS if name in implemented]


# ── 集合解析（对照 web/collectionForm 的三个解析器）────────────────────
_INT = re.compile(r"^[+-]?[0-9]+$")


def parse_collection(text: str, item_type: str) -> list:
    """把作者输入的文本解析成集合元素。**空串是空集合**，不是错误。

    对照网页 `collectionForm.ts` 的 `parseIntegerCollection`/
    `parseBooleanCollection`/`parseTextCollection`，接受**两种**写法：

    1. **JSON 数组**（C399 `QA-M022-INPUT01`）：`[5,5]`、`[true,false]`、
       `["A,B"," A ",""]`、`[]` —— 数组里的逗号属于元素本身，按原值保留
       （文本项**不 strip**，「 A 」就是「 A 」）；元素的类型按 `item_type`
       逐个校验，混入别的类型时**指明下标**。
    2. **逗号分隔的旧写法**（保留已交整数输入）：`5,5`。

    两种写法都保留空项/坏项的诊断，不悄悄丢弃。
    """
    if item_type not in ITEM_TYPES:
        raise ValueError(f"未知集合元素类型 {item_type!r}；可选：{'、'.join(ITEM_TYPES)}")
    if not isinstance(text, str):
        raise ValueError("集合输入必须是字符串")
    if text.strip() == "":
        return []
    if text.strip().startswith("["):
        return _parse_json_collection(text, item_type)
    pieces = [one.strip() for one in text.split(",")]
    values: list = []
    for one in pieces:
        if one == "":
            raise ValueError("集合里有空项（多余的逗号）；空集合请留空整行")
        values.append(_coerce_item(one, item_type, None))
    return values


def _parse_json_collection(text: str, item_type: str) -> list:
    """按 JSON 数组解析；元素类型不合时**指明下标**。"""
    try:
        raw = json.loads(text)
    except json.JSONDecodeError as error:
        raise ValueError(
            f"不是合法的 JSON 数组（{error.msg}，位置 {error.pos}）") from error
    if not isinstance(raw, list):
        raise ValueError("JSON 写法必须是数组，例如 [5,5]")
    values: list = []
    for index, one in enumerate(raw):
        values.append(_coerce_json_item(one, item_type, index))
    return values


def _coerce_json_item(one: Any, item_type: str, index: int) -> Any:
    """JSON 元素按 `item_type` 校验；文本元素**按原值保留**（不 strip）。"""
    where = f"第 {index} 项"
    if item_type == "integer":
        if isinstance(one, bool) or not isinstance(one, int):
            raise ValueError(f"{where} {one!r} 不是整数")
        if abs(one) > md.SAFE_INTEGER:
            raise ValueError(f"{where} {one!r} 超出安全整数范围")
        return one
    if item_type == "bool":
        if not isinstance(one, bool):
            raise ValueError(f"{where} {one!r} 不是布尔值（只能是 true/false）")
        return one
    if not isinstance(one, str):
        raise ValueError(f"{where} {one!r} 不是文本（文本集合里混入了非字符串）")
    return one


def _coerce_item(one: str, item_type: str, index: int | None) -> Any:
    """逗号写法里的单个元素（已经 strip 过）。"""
    if item_type == "integer":
        if not _INT.match(one):
            raise ValueError(f"{one!r} 不是十进制整数（不接受小数或科学计数法）")
        number = int(one)
        if abs(number) > md.SAFE_INTEGER:
            raise ValueError(f"{one!r} 超出安全整数范围")
        return number
    if item_type == "bool":
        lowered = one.lower()
        if lowered not in ("true", "false"):
            raise ValueError(f"{one!r} 不是布尔值（只能是 true/false）")
        return lowered == "true"
    return one


def collection_constant(node_id: str, item_type: str,
                        values: Iterable) -> dict:
    """构造一个**集合常量**节点（`kind: "constant"`）。

    C399 `QA-M022-LITERAL01`：`value.schema.json` 里 `literal.type` 是**类型名字符串**，
    集合的名称是 `bounded_set`；元素的类型另由节点的 `type.itemType` 声明。
    v1 把 `literal.type` 写成了 `{"type": "bounded_set", "itemType": ...}` 这个对象，
    查询校验随即报 `literal type {...} != declared bounded_set`。
    """
    if item_type not in ITEM_TYPES:
        raise ValueError(f"未知集合元素类型 {item_type!r}")
    return {
        "id": node_id,
        "kind": "constant",
        "type": {"type": "bounded_set", "itemType": item_type},
        "literal": {"type": "bounded_set", "value": list(values)},
    }


def collection_tool_node(node_id: str, tool: str,
                         args: list[dict]) -> dict:
    """构造一个集合工具节点；`args` 每项是 `{param, from}` 或 `{param, literal}`。"""
    implemented = implemented_tools()
    if tool not in implemented:
        declared = _tool_catalog().get(tool) or {}
        status = declared.get("status")
        if status is None:
            raise ValueError(f"工具 {tool} 不在 0.2.9 目录里")
        raise ValueError(
            f"工具 {tool} 在 0.2.9 里是 {status}（evaluator="
            f"{declared.get('evaluator')}），不能出现在候选里")
    if tool not in COLLECTION_TOOLS:
        raise ValueError(
            f"工具 {tool} 不属于本片的集合/组合范围；"
            f"可选：{'、'.join(COLLECTION_TOOLS)}")
    spec = implemented[tool]
    expected = list(spec.get("params") or [])
    given = [one.get("param") for one in args]
    # **允许先建节点再由 links 填参数**（窗口就是这条路径）：这里只要求
    # 给出的参数名是目录里的、且**相对顺序一致**；是否齐全交给
    # `validate_rules_project`（它会按契约报缺失参数）。
    if len(given) > len(expected):
        raise ValueError(
            f"{tool} 最多 {len(expected)} 个参数（{expected}），收到 {given}")
    for index, name in enumerate(given):
        if name != expected[index]:
            raise ValueError(
                f"{tool} 的参数顺序必须是 {expected}，收到 {given}")
    result = spec.get("result") or "bool"
    return {"id": node_id, "kind": "tool", "type": {"type": result},
            "tool": tool, "args": [dict(one) for one in args]}


# ── 流水线组装 ────────────────────────────────────────────────────────
def _current_expression(project: Mapping[str, Any], query_id: str) -> dict:
    for one in (project.get("document") or {}).get("queries") or []:
        if isinstance(one, dict) and one.get("id") == query_id:
            expression = one.get("expression")
            if not isinstance(expression, dict):
                raise ValueError(f"查询 {query_id} 没有 expression")
            return expression
    raise ValueError(f"工程里没有查询 {query_id}")


def _fail(project: Mapping[str, Any], code: str, path: str,
          message: str) -> md.EditResult:
    return md.EditResult(dict(project),
                         [{"code": code, "path": path, "message": message}],
                         {"changed": False})


def edit_pipeline(project: Mapping[str, Any], query_id: str,
                  nodes: Iterable[Mapping[str, Any]] | None = None,
                  links: Iterable[Mapping[str, Any]] | None = None,
                  read_phase: str | None = None,
                  budget: Any = None,
                  batch_binding: Any = None) -> md.EditResult:
    """组装一份查询流水线候选并返回 `EditResult`。

    - `nodes`：要**追加**的节点（顺序即追加顺序）；已有节点与其顺序原样保留，
      已有出口也不动；
    - `links`：`{tool_node_id, param, from|literal}` 形态的绑定，写进对应工具节点的
      `args`（`ArgRef`）。本片不引入独立链接表；
    - `read_phase`：`expression.basis`；
    - `budget`/`batch_binding`：**0.2.9 无承载处**，非空即具名拒绝。

    任何诊断都**保留原工程**（不改动入参），以便"取消或诊断时保留原工程及未提交输入"。
    """
    package = md._deep_copy(dict(project))
    try:
        expression = _current_expression(package, query_id)
    except ValueError as error:
        return _fail(package, "PIPE-000", f"queries[{query_id}]", str(error))

    if budget is not None or batch_binding is not None:
        return _fail(
            package, "PIPE-001", f"queries[{query_id}].expression",
            "0.2.9 的 ExpressionGraph 只有 basis/nodes/exits（"
            "additionalProperties:false），没有 budget 或 batch_binding 的承载处；"
            "本片不把它们写进图，也不假装已设置")
    if read_phase is not None:
        if read_phase not in READ_PHASES:
            return _fail(package, "PIPE-002", f"queries[{query_id}].expression.basis",
                         f"读阶段 {read_phase!r} 不合法；"
                         f"可选：{'、'.join(READ_PHASES)}")
        expression["basis"] = read_phase

    existing = [one for one in expression.get("nodes") or []
                if isinstance(one, dict)]
    occupied = {one.get("id") for one in existing}

    additions: list[dict] = []
    for one in nodes or []:
        if not isinstance(one, Mapping):
            return _fail(package, "PIPE-003", f"queries[{query_id}].expression.nodes",
                         "节点必须是对象")
        node = dict(one)
        identifier = node.get("id")
        if not isinstance(identifier, str) or not identifier:
            return _fail(package, "PIPE-003", f"queries[{query_id}].expression.nodes",
                         "节点必须带非空 id")
        if identifier in occupied:
            return _fail(package, "PIPE-004", f"queries[{query_id}].expression.nodes",
                         f"节点 id {identifier} 已存在；节点身份不能复用")
        kind = node.get("kind")
        if kind not in rq.NODE_KINDS:
            return _fail(package, "PIPE-005", f"queries[{query_id}].expression.nodes",
                         f"节点 {identifier} 的 kind={kind!r} 不合法；"
                         f"可选：{'、'.join(rq.NODE_KINDS)}")
        occupied.add(identifier)
        additions.append(node)

    # 单键对象数组会吞掉重复键，必须先查重（与作者输入的真实来源一致）
    bindings: list[dict] = []
    for one in links or []:
        if not isinstance(one, Mapping):
            return _fail(package, "PIPE-006", f"queries[{query_id}].expression.nodes",
                         "链接必须是对象")
        missing = [key for key in ("tool_node_id", "param")
                   if not isinstance(one.get(key), str) or not one.get(key)]
        if missing:
            return _fail(package, "PIPE-006", f"queries[{query_id}].expression.nodes",
                         f"链接缺 {'、'.join(missing)}")
        if ("from" in one) == ("literal" in one):
            return _fail(
                package, "PIPE-006", f"queries[{query_id}].expression.nodes",
                f"链接 {one.get('tool_node_id')}.{one.get('param')} 必须且只能给 "
                f"from 或 literal 之一")
        bindings.append(dict(one))

    by_id = {one["id"]: one for one in additions}
    for binding in bindings:
        target = binding["tool_node_id"]
        node = by_id.get(target)
        if node is None:
            # 也可能指向已有节点（对既有工具补绑定）
            node = next((one for one in existing if one.get("id") == target), None)
        if node is None:
            return _fail(package, "PIPE-007", f"queries[{query_id}].expression.nodes",
                         f"链接指向的节点 {target} 不存在")
        if node.get("kind") != "tool":
            return _fail(package, "PIPE-007", f"queries[{query_id}].expression.nodes",
                         f"节点 {target} 不是工具节点，不能有 args")
        args = [dict(one) for one in node.get("args") or []]
        reference = {"param": binding["param"]}
        if "from" in binding:
            source = binding["from"]
            if not isinstance(source, str) or not source:
                return _fail(package, "PIPE-007",
                             f"queries[{query_id}].expression.nodes",
                             "from 必须是非空节点 id")
            reference["from"] = source
        else:
            reference["literal"] = binding["literal"]
        replaced = False
        for index, one in enumerate(args):
            if one.get("param") == binding["param"]:
                args[index] = reference
                replaced = True
                break
        if not replaced:
            args.append(reference)
        node["args"] = args

    expression["nodes"] = existing + additions
    package["document"]["queries"] = list(
        package["document"].get("queries") or [])

    problems = rd.validate_rules_project(package)
    if problems:
        # C399 `QA-M022-LINK01`：失败返回**输入工程**，不回传改了一半的候选
        return _fail(project, "PIPE-900", "document",
                     "；".join(str(one) for one in problems[:3]))
    # links 绑完之后，对**完整候选**再过一遍查询校验（与判定页同一个入口
    # `rules_query._validate_expression`，带工程版本与来源）。少了这一步，
    # 缺 args 的 `same` 和指向不存在节点的 `unknown` 都会静默通过，
    # 直到真实编译才报——而那时作者已经保存了。
    expression_problems = rq._validate_expression(
        expression, query_id, rq._schema_version(package), package)
    if expression_problems:
        return _fail(project, "PIPE-901", query_id,
                     "；".join(str(one) for one in expression_problems[:3]))
    return md.EditResult(package, [], {"changed": bool(additions or bindings
                                                       or read_phase)})
