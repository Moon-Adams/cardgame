"""M021 查询图与节点（`document.queries[]`）。

行文：「拟 `native/rules_query.py edit_query(project,query_id,operation,subject_id,draft)`
→ `EditResult`；`draft` 由节点/出口控件传入来源、字段、节点类型及有序链接。」

契约（依据 `reports/codex/TASK-00-15/20261208-round369/m021.md` 与
`rules-v1/0.2.9/expression.schema.json#/$defs`，**先读后写**）：

- 作者记录在 `document.queries[]`，形状 `{id, expression: {basis, nodes, exits}}`；
- `expression` 是 `ExpressionGraph`：**必填** `basis` 与 `nodes`，`exits` 可选，
  `additionalProperties: false`（多写键就是非法）；
- 节点 `ExprNode`：**必填** `id`/`kind`/`type`，`kind ∈ {constant, read, tool}`：
  - `constant` → 必填 `literal`（TypedValue）
  - `read` → 必填 `readFrom`、`readField`
  - `tool` → 必填 `tool`、`args[]`；0.2.11 的 `ArgRef` 可省略 param，按顺序使用 （`from` 指向本图节点 **或** `literal`）
- 出口 `FlowExit`：**必填** `id`/`flow`/`state`/`condition`/`target`；
  `condition` 指向**本图布尔节点**；`flow`/`state`/`target` 用作者定义身份；
  可选 `isElse`；
- **没有**额外的 `links` 或 `parameter` 节点类型；
- 节点定位**携带图 ID**，两个图可以沿用相同的节点 ID（真实样例就是这样）。

本模块只做模型：不改盘、不弹窗。规则窗接线归 `rules_window.py`
（当前由返修线持有），独立判定页控件可后续单开。
"""
from __future__ import annotations

from typing import Any, Mapping

from . import material_document as md

NODE_KINDS = ("constant", "read", "tool")
QUERY_COLLECTIONS = ("queries", "patterns")
OPERATIONS = ("create", "rename", "remove", "add_node", "remove_node",
              "update_node", "add_exit", "remove_exit", "update_exit",
              "set_basis")


def _diag(path: str, message: str) -> md.Diagnostic:
    return md.Diagnostic(path, message)


def _queries(document: Mapping[str, Any], collection: str) -> list:
    queries = document.get(collection)
    return queries if isinstance(queries, list) else []


def _find(queries: list, query_id: str) -> tuple[int, dict | None]:
    for index, one in enumerate(queries):
        if isinstance(one, Mapping) and one.get("id") == query_id:
            return index, dict(one) if not isinstance(one, dict) else one
    return -1, None


def _expression(query: Mapping[str, Any]) -> Mapping[str, Any]:
    expression = query.get("expression")
    return expression if isinstance(expression, Mapping) else {}


def read_queries(project: Mapping[str, Any], collection: str = "queries") -> list[dict]:
    """列出查询图：ID、basis、节点数、出口数。"""
    document = project.get("document") or {}
    found: list[dict] = []
    for one in _queries(document, collection):
        if not isinstance(one, Mapping):
            continue
        if one.get("kind") in ("pattern-dictionary/1", "collectionPipeline", "host-field/1", "round-score/1"):
            continue
        expression = _expression(one)
        found.append({
            "queryId": one.get("id"),
            "basis": expression.get("basis"),
            "nodeCount": len(expression.get("nodes") or []),
            "exitCount": len(expression.get("exits") or []),
        })
    return found


def read_query(project: Mapping[str, Any], query_id: str,
               collection: str = "queries") -> dict | None:
    """读一张图的完整内容（节点按原顺序，出口按原顺序）。"""
    document = project.get("document") or {}
    _, query = _find(_queries(document, collection), query_id)
    if query is None or query.get("kind") in ("pattern-dictionary/1", "collectionPipeline", "host-field/1", "round-score/1"):
        return None
    expression = _expression(query)
    nodes = [dict(one) for one in expression.get("nodes") or []
             if isinstance(one, Mapping)]
    exits = [dict(one) for one in expression.get("exits") or []
             if isinstance(one, Mapping)]
    return {"queryId": query_id, "basis": expression.get("basis"),
            "nodes": nodes, "exits": exits}


def _typed_value(decimal_value: Any) -> dict | None:
    """把控件给的简单值包成 `TypedValue`（只认整数/布尔/文本/位置引用）。

    真实样例里 `literal` 是 `{"type": "integer", "value": 2}` 这种带类型的形状；
    控件只传"值"时这里按 Python 类型补齐，**不做数值转换猜测**。
    """
    if isinstance(decimal_value, bool):
        return {"type": "bool", "value": decimal_value}
    if isinstance(decimal_value, int):
        return {"type": "integer", "value": decimal_value}
    if isinstance(decimal_value, str):
        return {"type": "string", "value": decimal_value}
    if isinstance(decimal_value, Mapping) and "type" in decimal_value:
        return dict(decimal_value)
    return None


def _check_node(node: Mapping[str, Any], where: str,
                known_ids: set[str], version=None) -> list[md.Diagnostic]:
    """按 `ExprNode` 的契约核一个节点（必填、kind 专属字段、ArgRef 指向）。"""
    problems: list[md.Diagnostic] = []
    for key in ("id", "kind", "type"):
        if key not in node:
            problems.append(_diag(f"{where}.{key}", f"节点缺少必填字段 {key}"))
    kind = node.get("kind")
    if kind not in NODE_KINDS:
        problems.append(_diag(
            f"{where}.kind", f"节点类型必须是 {NODE_KINDS} 之一，收到 {kind!r}"))
        return problems
    if kind == "constant":
        if "literal" not in node:
            problems.append(_diag(f"{where}.literal", "常量节点缺少 literal"))
    if kind == "read":
        for key in ("readFrom", "readField"):
            if key not in node:
                problems.append(_diag(f"{where}.{key}", f"读取节点缺少 {key}"))
    if kind == "tool":
        if "tool" not in node:
            problems.append(_diag(f"{where}.tool", "逻辑节点缺少 tool"))
        args = node.get("args")
        if not isinstance(args, list) or not args:
            problems.append(_diag(f"{where}.args", "逻辑节点必须带有序 args"))
        else:
            for position, argument in enumerate(args):
                spot = f"{where}.args[{position}]"
                if not isinstance(argument, Mapping):
                    problems.append(_diag(spot, "ArgRef 必须是对象"))
                    continue
                if "param" not in argument and version not in ("0.2.11", "0.2.12"):
                    problems.append(_diag(f"{spot}.param", "ArgRef 缺少 param"))
                if ("from" in argument) == ("literal" in argument):
                    problems.append(_diag(
                        spot, "ArgRef 必须**恰好**给 from 或 literal 之一"))
                elif "from" in argument:
                    source = argument.get("from")
                    if not isinstance(source, str) or source not in known_ids:
                        problems.append(_diag(
                            f"{spot}.from",
                            f"参数指向的节点 {source!r} 不在本图里"
                            f"（按顺序只许引用前序节点）"))
    return problems


def _check_exit(exit_record: Mapping[str, Any], where: str,
                boolean_ids: set[str]) -> list[md.Diagnostic]:
    problems: list[md.Diagnostic] = []
    for key in ("id", "flow", "state", "condition", "target"):
        if key not in exit_record:
            problems.append(_diag(f"{where}.{key}",
                                  f"出口缺少必填字段 {key}"))
    condition = exit_record.get("condition")
    if isinstance(condition, str) and condition not in boolean_ids:
        problems.append(_diag(
            f"{where}.condition",
            f"出口条件 {condition!r} 必须是本图里的布尔节点"))
    return problems


def _schema_version(project: Mapping[str, Any]) -> str:
    """该工程的业务规则版本（决定表达式工具目录）。"""
    document = project.get("document")
    if isinstance(document, Mapping):
        version = document.get("schemaVersion")
        if isinstance(version, str):
            return version
    return ""


def _own_fields(definition: Mapping[str, Any]) -> set[str]:
    """定义**自身**的 `fields` 声明（读定义时只看这一份）。"""
    return {f for f in (definition.get("fields") or [])
            if isinstance(f, str)}


def _card_attribute_fields(definition: Mapping[str, Any]) -> set[str]:
    """卡模板 `body.cardAttributes` 的键（读**卡实例**时看这一份）。"""
    body = definition.get("body")
    attributes = body.get("cardAttributes") if isinstance(body, Mapping) else None
    if isinstance(attributes, Mapping):
        return {str(key) for key in attributes}
    return set()


def _project_context(project: Mapping[str, Any], expression=None) -> dict:
    """按编译器的口径取「当前工程」的引用上下文（C378/C380 `QA-M021-AUTHOR-REF01`）。

    - `definitions`：定义 id → **定义自身**的字段（只认 `fields`）；
    - `card_instances`：卡实例 id → definitionId；`card_fields`：卡实例 id → 该模板的
      `body.cardAttributes` 键；
    - `flows`：流程 id → 实状态集合。

    C380：v1 把 `fields` 与 `body.cardAttributes` **合并成一张表**，于是
    "读快照卡模板本身"（`black.cost`）也被放行——而编译器对**定义读取**只查本定义的
    `fields`，只有**卡实例读取**才从有效模板取 `cardAttributes`。两张表必须分开。
    模板按**全来源**取（`rules_assembly._definition_suppliers`，与装配同一套精确 ID 口径）。
    """
    from . import rules_assembly as ra

    definitions: dict[str, set[str]] = {}
    attributes: dict[str, set[str]] = {}
    document = project.get("document")
    document = document if isinstance(document, Mapping) else {}
    for one in document.get("definitions") or []:
        if not isinstance(one, Mapping):
            continue
        identifier = one.get("id")
        if isinstance(identifier, str) and identifier:
            definitions[identifier] = _own_fields(one)
            card_attrs = _card_attribute_fields(one)
            if card_attrs:
                attributes[identifier] = card_attrs
    # material 种类按**全来源**补（含物料快照里的卡模板）
    for identifier, suppliers in ra._definition_suppliers(project).items():
        for _label, definition in suppliers:
            own = _own_fields(definition)
            card_attrs = _card_attribute_fields(definition)
            if own or card_attrs:
                definitions.setdefault(identifier, own)
                if card_attrs:
                    attributes.setdefault(identifier, card_attrs)
                break
    card_instances: dict[str, str] = {}
    card_fields: dict[str, set[str]] = {}
    setup = document.get("initialSetup")
    if isinstance(setup, Mapping):
        for one in setup.get("cards") or []:
            if not isinstance(one, Mapping):
                continue
            identifier = one.get("id")
            template = one.get("definitionId")
            if isinstance(identifier, str) and isinstance(template, str):
                card_instances[identifier] = template
                # 卡实例读的是**模板的 cardAttributes**，不是定义自身的 fields
                card_fields[identifier] = attributes.get(template, set())
    flows: dict[str, set[str]] = {}
    for one in document.get("flows") or []:
        if not isinstance(one, Mapping):
            continue
        identifier = one.get("id")
        if not isinstance(identifier, str):
            continue
        states = one.get("states")
        names: set[str] = set()
        for state in states or []:
            if isinstance(state, Mapping) and isinstance(state.get("id"), str):
                names.add(state["id"])
            elif isinstance(state, str):
                names.add(state)
        flows[identifier] = names
    choices = set()
    owner = next((event for event in document.get("events", [])
                  if (event.get("condition") or {}).get("graph") is expression), None)
    if owner:
        for flow in document.get("flows", []):
            if flow.get("id") != owner["flowId"]:
                continue
            for row in flow.get("inputRounds", []):
                if row.get("stateId") == owner["binding"]["state"]:
                    choice = row.get("cardChoice") or {}
                    choices.update((p, choice.get("inputField")) for p in row.get("participantRefs", []))
    return {"choices": choices, "definitions": definitions, "card_instances": card_instances,
            "card_fields": card_fields, "flows": flows}


def _author_reference_problems(expression: Mapping[str, Any], where: str,
                               context: Mapping[str, Any]) -> list[md.Diagnostic]:
    """按**实际工程**核读取节点的对象/字段与出口的目标状态。"""
    problems: list[md.Diagnostic] = []
    definitions = context.get("definitions") or {}
    card_instances = context.get("card_instances") or {}
    card_fields = context.get("card_fields") or {}
    flows = context.get("flows") or {}
    for position, node in enumerate(expression.get("nodes") or []):
        if not isinstance(node, Mapping) or node.get("kind") != "read":
            continue
        spot = f"{where}.nodes[{position}]"
        source = node.get("readFrom")
        if isinstance(source, Mapping):
            if (set(source) != {"selectedCardOf", "inputField"}
                    or not all(isinstance(v, str) and v for v in source.values())
                    or (source["selectedCardOf"], source["inputField"]) not in context["choices"]):
                problems.append(_diag(spot + ".readFrom", "请填写本状态的选牌玩家和输入字段。"))
            if not any(node.get("readField") in attrs for attrs in card_fields.values()):
                problems.append(_diag(spot + ".readField", "请填写开局卡牌已声明的属性。"))
            continue
        target = str(node.get("readFrom") or "")
        field = str(node.get("readField") or "")
        if target in definitions:
            if field and field not in definitions[target]:
                problems.append(_diag(
                    f"{spot}.readField",
                    f"读取未声明字段 {target}.{field}（该定义只声明 "
                    f"{sorted(definitions[target])[:6]}）"))
            continue
        if target in card_instances:
            if field and field not in card_fields.get(target, set()):
                problems.append(_diag(
                    f"{spot}.readField",
                    f"读取实例 {target} 未声明字段 {field}"))
            continue
        problems.append(_diag(
            f"{spot}.readFrom",
            f"读取对象 {target!r} 不是本工程已声明的定义或卡实例"))
    for position, exit_record in enumerate(expression.get("exits") or []):
        if not isinstance(exit_record, Mapping):
            continue
        spot = f"{where}.exits[{position}]"
        flow_id = str(exit_record.get("flow") or "")
        states = flows.get(flow_id)
        if states is None:
            problems.append(_diag(
                f"{spot}.flow", f"出口的流程 {flow_id!r} 未在本工程声明"))
            continue
        for label in ("state", "target"):
            value = exit_record.get(label)
            if value and str(value) not in states:
                problems.append(_diag(
                    f"{spot}.{label}",
                    f"出口的 {label} {value} 不属于流程 {flow_id} 的已声明实状态"
                    f"（可用 {sorted(states)[:6]}）"))
    return problems


def _compiler_problems(expression: Mapping[str, Any], where: str,
                       schema_version: Any,
                       project: Mapping[str, Any] | None = None) -> list[md.Diagnostic]:
    """复用**编译器自己的**表达式校验（C373 `QA-M021-VALIDATE01`）。

    v1 只做结构检查（必填、ArgRef 指向），于是独立页能采用正式编译必拒的配置：
    未知工具、工具参数个数不足、操作数类型不匹配、`type.type` 非法枚举。
    这里按包自己的 `schemaVersion` 取工具目录，用 `rules_v1.model.expression`
    的 `from_dict` + `validate`，与 `compiler._check_expressions` 同一套判据；
    问题定位到图/节点，便于对话框指位。
    """
    from rules_v1.compiler.compile import _tools_for
    from rules_v1.model import expression as expression_model

    version = schema_version if isinstance(schema_version, str) else ""
    problems: list[md.Diagnostic] = []
    try:
        graph = expression_model.from_dict(dict(expression))
    except (KeyError, TypeError, ValueError) as failure:
        return [_diag(f"{where}", f"判定配置无法按正式图结构解析：{failure}")]
    try:
        tools = _tools_for(version, ((project or {}).get("document") or {}).get("initialSetup"))
    except Exception:                        # noqa: BLE001
        tools = expression_model.TOOLS
    for problem in expression_model.validate(graph, tools=tools):
        problems.append(_diag(where, str(problem)))
    if project is not None and not problems:
        # 局部图校验通过后再按**实际工程**核作者引用（C378 `QA-M021-AUTHOR-REF01`）：
        # 读取节点的对象/字段、出口的目标状态都属于工程上下文，局部校验看不到。
        problems.extend(_author_reference_problems(
            expression, where, _project_context(project, expression)))
        from rules_v1.compiler.compile import presence_problems
        doc = project.get("document") or {}
        for issue in presence_problems(graph, doc.get("definitions") or (),
                                       doc.get("initialSetup"), doc.get("flows") or (), version=version):
            problems.append(_diag(where, issue))
    return problems


def _validate_expression(expression: Mapping[str, Any],
                         where: str,
                         schema_version: Any = None,
                         project: Mapping[str, Any] | None = None
                         ) -> list[md.Diagnostic]:
    problems: list[md.Diagnostic] = []
    if "basis" not in expression:
        problems.append(_diag(f"{where}.basis", "图缺少必填字段 basis"))
    nodes = expression.get("nodes")
    if not isinstance(nodes, list) or not nodes:
        problems.append(_diag(f"{where}.nodes", "图至少要有一个节点"))
        return problems
    allowed = {"id", "kind", "type", "tool", "args", "literal", "readFrom",
               "readField", "source"}
    known: set[str] = set()
    boolean_ids: set[str] = set()
    for position, node in enumerate(nodes):
        spot = f"{where}.nodes[{position}]"
        if not isinstance(node, Mapping):
            problems.append(_diag(spot, "节点必须是对象"))
            continue
        extra = set(node) - allowed
        if extra:
            problems.append(_diag(
                spot, f"节点出现契约外字段：{sorted(extra)}"
                      f"（ExprNode 是 additionalProperties:false）"))
        problems.extend(_check_node(node, spot, known, schema_version))
        identifier = node.get("id")
        if isinstance(identifier, str):
            if identifier in known:
                problems.append(_diag(f"{spot}.id", f"节点 ID 重复：{identifier}"))
            known.add(identifier)
            if (node.get("type") or {}).get("type") == "bool" \
                    if isinstance(node.get("type"), Mapping) else False:
                boolean_ids.add(identifier)
    exits = expression.get("exits")
    if exits is not None and not isinstance(exits, list):
        problems.append(_diag(f"{where}.exits", "exits 必须是数组"))
        return problems
    seen_exit_ids: set[str] = set()
    for position, exit_record in enumerate(exits or []):
        spot = f"{where}.exits[{position}]"
        if not isinstance(exit_record, Mapping):
            problems.append(_diag(spot, "出口必须是对象"))
            continue
        problems.extend(_check_exit(exit_record, spot, boolean_ids))
        identifier = exit_record.get("id")
        if isinstance(identifier, str):
            if identifier in seen_exit_ids:
                problems.append(_diag(f"{spot}.id",
                                      f"出口 ID 重复：{identifier}"))
            seen_exit_ids.add(identifier)
    # 无论结构检查是否报错都走一遍编译器的同一套图校验：两类问题不同
    # （结构缺字段 vs 工具/参数/类型不被接受），只报前者会漏掉后者。
    problems.extend(_compiler_problems(expression, where, schema_version, project))
    return problems


def _finish(candidate: dict, detail: dict) -> md.EditResult:
    from . import rules_document as rd
    problems = [one for one in rd.validate_rules_project(candidate)]
    if problems:
        return md.EditResult(None, problems[:8])
    return md.EditResult(candidate, [], detail)


def update_expression_node(expression: dict, node_id: str,
                           replacement: Mapping[str, Any]) -> md.Diagnostic | None:
    """就地更新候选图，保持节点顺序并在改名时同步图内引用。"""
    nodes = expression.get("nodes") or []
    index, current = _find(nodes, node_id)
    if current is None:
        return _diag("$.nodeId", f"本图没有节点 {node_id}")
    new_id = replacement.get("id")
    if not isinstance(new_id, str) or not new_id.strip():
        return _diag("$.node.id", "节点 ID 必填")
    new_id = new_id.strip()
    if new_id != node_id and _find(nodes, new_id)[1] is not None:
        return _diag("$.node.id", f"本图已有节点 {new_id}")
    nodes[index] = md._deep_copy(dict(replacement))
    nodes[index]["id"] = new_id
    if new_id != node_id:
        for node in nodes:
            arguments = node.get("args")
            for argument in arguments if isinstance(arguments, list) else []:
                if isinstance(argument, dict) and argument.get("from") == node_id:
                    argument["from"] = new_id
        for exit_record in expression.get("exits") or []:
            if exit_record.get("condition") == node_id:
                exit_record["condition"] = new_id
    return None


def edit_query(project: Mapping[str, Any], query_id: str,
               operation: str, draft: Mapping[str, Any] | None = None,
               *, collection: str = "queries") -> md.EditResult:
    """编辑普通查询或牌型，成功后返回通过校验的候选。"""
    if collection not in QUERY_COLLECTIONS:
        return md.EditResult(None, [_diag("$.collection", "只可编辑查询或牌型")])
    if operation not in OPERATIONS:
        return md.EditResult(None, [_diag(
            "$.operation", f"operation 必须是 {OPERATIONS} 之一")])
    document = project.get("document")
    if not isinstance(document, Mapping):
        return md.EditResult(None, [_diag("$.document",
                                          "工程里没有可用的 document")])
    if not isinstance(query_id, str) or not query_id.strip():
        return md.EditResult(None, [_diag("$.queryId", "图 ID 必填")])
    query_id = query_id.strip()
    candidate = md._deep_copy(dict(project))
    queries = candidate["document"].setdefault(collection, [])
    where = f"$.{collection}"
    if not isinstance(queries, list):
        return md.EditResult(None, [_diag("$.document.queries",
                                          "queries 不是数组")])
    _, existing = _find(queries, query_id)

    if operation == "create":
        if existing is not None:
            return md.EditResult(None, [_diag(
                "$.queryId", f"已经有图 {query_id}；新建要用没占用的 ID")])
        body = dict(draft or {})
        nodes = body.get("nodes") or [{
            "id": "allow", "kind": "constant", "type": {"type": "bool"},
            "literal": {"type": "bool", "value": True}}]
        expression = {"basis": body.get("basis") or "committed_state",
                      "nodes": nodes}
        if body.get("exits") is not None:
            expression["exits"] = body["exits"]
        problems = _validate_expression(expression, where, _schema_version(project), project)
        if problems:
            return md.EditResult(None, problems[:8])
        queries.append({"id": query_id, "expression": expression})
        return _finish(candidate, {"queryId": query_id})

    if existing is None:
        return md.EditResult(None, [_diag(
            "$.queryId", f"没有这张查询图：{query_id}")])
    if existing.get("kind") in ("pattern-dictionary/1", "collectionPipeline", "host-field/1", "round-score/1"):
        return md.EditResult(None, [_diag(where, "该条目需从对应的牌型或集合面板编辑")])
    expression = existing.get("expression")
    if not isinstance(expression, dict):
        expression = {"basis": "committed_state", "nodes": []}
        existing["expression"] = expression

    if operation == "rename":
        new_id = (draft or {}).get("toId")
        if not isinstance(new_id, str) or not new_id.strip():
            return md.EditResult(None, [_diag("$.draft.toId", "新图 ID 必填")])
        new_id = new_id.strip()
        if _find(queries, new_id)[1] is not None:
            return md.EditResult(None, [_diag(
                "$.draft.toId", f"已经有图 {new_id}")])
        existing["id"] = new_id
        return _finish(candidate, {"queryId": new_id})

    if operation == "remove":
        consumers = _query_consumers(candidate["document"], query_id)
        if consumers:
            return md.EditResult(None, [_diag(
                "$.queryId",
                f"图 {query_id} 仍被引用（{'、'.join(consumers)}）；"
                f"先解除这些引用再删")])
        queries[:] = [one for one in queries
                      if not (isinstance(one, Mapping) and one.get("id") == query_id)]
        return _finish(candidate, {"queryId": query_id})

    body = dict(draft or {})
    if operation in ("update_node", "update_exit", "set_basis"):
        if operation == "update_node":
            replacement = body.get("node")
            if not isinstance(replacement, Mapping):
                return md.EditResult(None, [_diag("$.draft.node", "节点必须是对象")])
            problem = update_expression_node(expression, body.get("nodeId"), replacement)
            if problem:
                return md.EditResult(None, [problem])
        elif operation == "update_exit":
            exits = expression.get("exits") or []
            index, previous = _find(exits, body.get("exitId"))
            fields = body.get("exit")
            if previous is None or not isinstance(fields, Mapping) or not fields:
                return md.EditResult(None, [_diag("$.draft.exit", "请选择已有出口并填写条件与目标")])
            if any(key not in ("condition", "target") or not isinstance(value, str)
                   or not value.strip() for key, value in fields.items()):
                return md.EditResult(None, [_diag("$.draft.exit", "只可填写非空的条件与目标")])
            exits[index] = {**previous, **fields}
        else:
            expression["basis"] = body.get("basis")
        problems = _validate_expression(expression, where, _schema_version(project), project)
        if problems:
            return md.EditResult(None, problems[:8])
        return _finish(candidate, {"queryId": query_id})

    if operation == "add_node":
        node = body.get("node") or {}
        nodes = expression.setdefault("nodes", [])
        if not isinstance(node, Mapping):
            return md.EditResult(None, [_diag("$.draft.node", "节点必须是对象")])
        if any(isinstance(one, Mapping) and one.get("id") == node.get("id")
               for one in nodes):
            return md.EditResult(None, [_diag(
                "$.draft.node.id",
                f"本图已有节点 {node.get('id')}；同图内节点 ID 必须唯一"
                f"（不同图之间可以复用）")])
        nodes.append(dict(node))
        problems = _validate_expression(expression, where, _schema_version(project), project)
        if problems:
            return md.EditResult(None, problems[:8])
        return _finish(candidate, {"queryId": query_id,
                                   "nodeId": node.get("id")})

    if operation == "remove_node":
        wanted = body.get("nodeId")
        nodes = expression.get("nodes") or []
        if not any(isinstance(one, Mapping) and one.get("id") == wanted
                   for one in nodes):
            return md.EditResult(None, [_diag(
                "$.draft.nodeId", f"本图没有节点 {wanted}")])
        # 被别的节点 args 或出口 condition 用着 → 定位到具体消费处
        used: list[str] = []
        for position, one in enumerate(nodes):
            if not isinstance(one, Mapping):
                continue
            for spot, argument in enumerate(one.get("args") or []):
                if isinstance(argument, Mapping) and argument.get("from") == wanted:
                    used.append(f"$.queries.nodes[{position}].args[{spot}]")
        for position, exit_record in enumerate(expression.get("exits") or []):
            if isinstance(exit_record, Mapping) and \
                    exit_record.get("condition") == wanted:
                used.append(f"$.queries.exits[{position}].condition")
        if used:
            return md.EditResult(None, [_diag(
                "$.draft.nodeId",
                f"节点 {wanted} 仍被引用（{'、'.join(used)}）；"
                f"先解除这些引用再删")])
        expression["nodes"] = [one for one in nodes
                               if not (isinstance(one, Mapping)
                                       and one.get("id") == wanted)]
        problems = _validate_expression(expression, where, _schema_version(project), project)
        if problems:
            return md.EditResult(None, problems[:8])
        return _finish(candidate, {"queryId": query_id, "nodeId": wanted})

    if operation == "add_exit":
        exit_record = body.get("exit") or {}
        if not isinstance(exit_record, Mapping):
            return md.EditResult(None, [_diag("$.draft.exit",
                                              "出口必须是对象")])
        exits = expression.setdefault("exits", [])
        exits.append(dict(exit_record))
        problems = _validate_expression(expression, where, _schema_version(project), project)
        if problems:
            return md.EditResult(None, problems[:8])
        return _finish(candidate, {"queryId": query_id,
                                   "exitId": exit_record.get("id")})

    # remove_exit
    wanted = body.get("exitId")
    exits = expression.get("exits") or []
    if not any(isinstance(one, Mapping) and one.get("id") == wanted
               for one in exits):
        return md.EditResult(None, [_diag(
            "$.draft.exitId", f"本图没有出口 {wanted}")])
    expression["exits"] = [one for one in exits
                           if not (isinstance(one, Mapping)
                                   and one.get("id") == wanted)]
    problems = _validate_expression(expression, where, _schema_version(project), project)
    if problems:
        return md.EditResult(None, problems[:8])
    return _finish(candidate, {"queryId": query_id, "exitId": wanted})


def _query_consumers(document: Mapping[str, Any], query_id: str) -> list[str]:
    """找出引用了这张图的作者位置（流程状态、事件条件等）。"""
    found: list[str] = []
    for position, flow in enumerate(document.get("flows") or []):
        if not isinstance(flow, Mapping):
            continue
        for step, state in enumerate(flow.get("states") or []):
            if not isinstance(state, Mapping):
                continue
            if state.get("queryId") == query_id or \
                    state.get("query") == query_id:
                found.append(f"$.document.flows[{position}].states[{step}]")
    return found
