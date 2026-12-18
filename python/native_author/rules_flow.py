"""M025：流程与状态编辑（`document.flows[]`）。

契约依据（**先读后写**，全部引自 `rules-v1/0.2.9`）：

- `FlowDefinition`（`author-package.schema.json` 第 267-291 行）：必填 `id` 与
  `states`；`states` 是**实状态定义 id 序列，首项为入口状态**；
  `additionalProperties: true`（可带扩展键，但本片不发明键）。
- 出口与事件都**按 `flows[].states` 的取值校验**（同一条 `description`）：
  查询出口的 `flow`/`state`/`target`，事件的 `flowId` 与 `binding.state`。
  所以删状态前必须把**所有**引用点找出来，而不是只删数组元素。
- 事件的「等待输入」在 0.2.9 **不是作者声明的字段**：`waitingAt` 由
  `tools/compile_run_driver.py` 在**运行后**报出（第 659-785 行）。因此
  `edit_flow` 的 `input_spec` 参数**没有承载处**：非空即具名拒绝，不自造字段，
  也不假装已配置。验收时"等待输入"靠真跑驱动读 `waitingAt`。

只做模型：不弹窗、不改盘。
"""
from __future__ import annotations

from typing import Any, Iterable, Mapping

from . import material_document as md
from . import rules_document as rd

__all__ = [
    "FLOW_OPERATIONS",
    "edit_flow",
    "read_flows",
    "state_references",
]

# 本片支持的操作
FLOW_OPERATIONS = ("create", "remove", "add_state", "remove_state",
                   "reorder_states", "rename")


def _document(project: Mapping[str, Any]) -> dict:
    document = project.get("document")
    if not isinstance(document, dict):
        raise ValueError("不是原生规则工程：缺 document")
    return document


def read_flows(project: Mapping[str, Any]) -> list[dict]:
    """列出流程：`id`、`states`、`entry`（首项）、以及引用它的事件数。"""
    document = _document(project)
    found = []
    for one in document.get("flows") or []:
        if not isinstance(one, dict):
            continue
        states = [str(value) for value in one.get("states") or []]
        start = (document.get("initialSetup") or {}).get("flowStart") or {}
        entry = start.get("entryState") if start.get("flowId") == one.get("id") else None
        found.append({
            "flowId": one.get("id"),
            "states": states,
            "entry": entry or (states[0] if states else None),
            "events": [event.get("id") for event in document.get("events") or []
                       if isinstance(event, dict)
                       and event.get("flowId") == one.get("id")],
        })
    return found


def _flows(document: Mapping[str, Any]) -> list:
    flows = document.get("flows")
    if not isinstance(flows, list):
        flows = []
        document["flows"] = flows
    return flows


def _index_of(flows: Iterable, flow_id: str) -> int:
    for index, one in enumerate(flows):
        if isinstance(one, dict) and one.get("id") == flow_id:
            return index
    return -1


def _graph_exit_hits(expression: Any, where: str, flow_id: str,
                     state_id: str) -> list[str]:
    """一张图里引用该流程/状态的出口位置（`exits[].state` 与 `.target`）。"""
    hits: list[str] = []
    if not isinstance(expression, Mapping):
        return hits
    for exit_pos, exit_one in enumerate(expression.get("exits") or []):
        if not isinstance(exit_one, Mapping):
            continue
        if exit_one.get("flow") != flow_id:
            continue
        for field in ("state", "target"):
            if exit_one.get(field) == state_id:
                hits.append(f"{where}.exits[{exit_pos}].{field}")
    return hits


def _state_owners(document: Mapping[str, Any], flow_id: str,
                  state_id: str) -> list[str]:
    """**谁引用了这个状态**：逐个给可定位的路径。

    C411 `QA-M025-REF01`：生产消费者读的不止 `queries`——还有**牌型**
    `patterns[].expression`、事件**条件图** `condition.graph`，以及既有的
    `inputRounds[].stateId`。v1 只查查询与两条事件绑定，于是合法引用被当成
    "零引用"，删状态后才由真实编译报 `COMPILE-007`。
    """
    hits: list[str] = []
    start = (document.get("initialSetup") or {}).get("flowStart") or {}
    if start.get("flowId") == flow_id:
        path = "initialSetup.flowStart"
        if start.get("entryState") == state_id:
            hits.append(f"{path}.entryState")
        for index, group in enumerate(start.get("groups") or []):
            if state_id in group.get("states", []):
                hits.append(f"{path}.groups[{index}].states")
        for index, rule in enumerate(start.get("states") or []):
            if rule.get("id") == state_id:
                hits.append(f"{path}.states[{index}].id")
    for position, event in enumerate(document.get("events") or []):
        if not isinstance(event, Mapping) or event.get("flowId") != flow_id:
            continue
        label = f"events[{position}]({event.get('id')})"
        binding = event.get("binding")
        if isinstance(binding, Mapping) and binding.get("state") == state_id:
            hits.append(f"{label}.binding.state")
        control = event.get("control")
        if isinstance(control, Mapping):
            if control.get("transition") == state_id:
                hits.append(f"{label}.control.transition")
            if control.get("target") == state_id:
                hits.append(f"{label}.control.target")
        # 事件条件图：condition.graph.exits[]
        condition = event.get("condition")
        if isinstance(condition, Mapping):
            hits.extend(_graph_exit_hits(condition.get("graph"),
                                         f"{label}.condition.graph",
                                         flow_id, state_id))
    # 输入轮挂在**流程**上（`document.flows[i].inputRounds`），不在事件上（C413）。
    for flow_pos, flow in enumerate(document.get("flows") or []):
        if not isinstance(flow, Mapping) or flow.get("id") != flow_id:
            continue
        for round_pos, round_one in enumerate(flow.get("inputRounds") or []):
            if isinstance(round_one, Mapping) \
                    and round_one.get("stateId") == state_id:
                hits.append(
                    f"flows[{flow_pos}]({flow_id})"
                    f".inputRounds[{round_pos}].stateId")
    # 查询图与牌型图同一形状，一起扫
    for collection, label in (("queries", "queries"),
                              ("patterns", "patterns")):
        for position, one in enumerate(document.get(collection) or []):
            if not isinstance(one, Mapping):
                continue
            hits.extend(_graph_exit_hits(
                one.get("expression"),
                f"{label}[{position}]({one.get('id')})", flow_id, state_id))
    return hits


def state_references(project: Mapping[str, Any], flow_id: str,
                     state_id: str) -> list[str]:
    """公开入口：某流程某状态被哪些位置引用（供窗口提示"在用"）。"""
    return _state_owners(_document(project), flow_id, state_id)


def _fail(project: Mapping[str, Any], code: str, path: str,
          message: str) -> md.EditResult:
    return md.EditResult(dict(project),
                         [{"code": code, "path": path, "message": message}],
                         {"changed": False})


def _graph_ids_for_state(document: Mapping[str, Any], flow_id: str,
                         state_id: str) -> dict[str, list[str]]:
    """引用 `(flow, 源状态)` 的**图身份** → 出口位置列表。

    C411 `QA-M025-BIND01`：旧实现按 `(state, target)` 索引、只扫 `queries`，
    于是「同一源状态、不同图、不同目标」的竞争被当成两条合法出口。
    正确口径是按 `(flow, 源状态)` 分组、跨 `queries` 与 `patterns` 区分**图身份**，
    **不按 target 分组**——同一张图里的多个出口和 `isElse` 兜底都是合法的。

    C413：身份键必须含**集合**与图 ID。`queries` 与 `patterns` 里可以有**同名**的图
    （都叫 `qA`），只按 ID 认会把两张不同的图当成同一张，竞争漏拦。
    诊断里也按 `queries/qA`、`patterns/qA` 显示。
    """
    found: dict[str, list[str]] = {}
    for collection, label in (("queries", "queries"),
                              ("patterns", "patterns")):
        for position, one in enumerate(document.get(collection) or []):
            if not isinstance(one, Mapping):
                continue
            expression = one.get("expression")
            if not isinstance(expression, Mapping):
                continue
            exits = [exit_one for exit_one in expression.get("exits") or []
                     if isinstance(exit_one, Mapping)]
            if not any(exit_one.get("flow") == flow_id
                       and exit_one.get("state") == state_id
                       for exit_one in exits):
                continue
            graph_id = str(one.get("id") or f"{label}[{position}]")
            key = f"{collection}/{graph_id}"     # 集合 + 图 ID
            found.setdefault(key, []).append(
                f"{label}[{position}]({one.get('id')})")
    return found


def _exit_query_collisions(document: Mapping[str, Any],
                           flow_id: str) -> list[dict]:
    """同一流程**同一源状态**只能由**一张图**给出口（C403/C411）。

    同一张图里多个出口与 `isElse` 兜底合法；来自两张不同图才报，并列出双方图 ID。
    """
    problems: list[dict] = []
    for flow in _flows(document):
        if not isinstance(flow, Mapping) or flow.get("id") != flow_id:
            continue
        for state in flow.get("states") or []:
            state_id = (state.get("id") if isinstance(state, Mapping)
                        else state if isinstance(state, str) else None)
            if not isinstance(state_id, str) or not state_id:
                continue
            graphs = _graph_ids_for_state(document, flow_id, state_id)
            if len(graphs) <= 1:
                continue
            names = "、".join(sorted(graphs))
            problems.append({
                "code": "FLOW-010",
                "path": f"flows[{flow_id}].states[{state_id}]",
                "message": f"状态 {state_id} 被多个查询/牌型出口绑定：{names}；"
                           f"同一流程同一源状态只允许**一张图**给出口"
                           f"（同图内多个出口与 isElse 兜底合法）"})
    return problems


def _flow_references(document: Mapping[str, Any],
                     flow_id: str) -> list[str]:
    """**谁引用了这个流程 ID**（入口/出口的 `flow` 字段）。

    C411 `QA-M025-REF01`：删流程或改流程 ID 前要按**流程 ID** 查全量出口——
    查询、牌型、事件条件图都会写 `exits[].flow`。v1 只查事件，于是
    「两个查询的出口引用 `main`」时改名仍被放行，真实编译才指出流程未定义。
    """
    hits: list[str] = []

    if ((document.get("initialSetup") or {}).get("flowStart") or {}).get("flowId") == flow_id:
        hits.append("initialSetup.flowStart.flowId")

    def scan(expression: Any, where: str) -> None:
        if not isinstance(expression, Mapping):
            return
        for exit_pos, exit_one in enumerate(expression.get("exits") or []):
            if isinstance(exit_one, Mapping) \
                    and exit_one.get("flow") == flow_id:
                hits.append(f"{where}.exits[{exit_pos}].flow")

    for collection, label in (("queries", "queries"),
                              ("patterns", "patterns")):
        for position, one in enumerate(document.get(collection) or []):
            if isinstance(one, Mapping):
                scan(one.get("expression"),
                     f"{label}[{position}]({one.get('id')})")
    for position, event in enumerate(document.get("events") or []):
        if not isinstance(event, Mapping):
            continue
        label = f"events[{position}]({event.get('id')})"
        if event.get("flowId") == flow_id:
            hits.append(f"{label}.flowId")
        condition = event.get("condition")
        if isinstance(condition, Mapping):
            scan(condition.get("graph"), f"{label}.condition.graph")
    return hits


def edit_flow(project: Mapping[str, Any], flow_id: str, operation: str,
              states: Iterable[str] | None = None,
              exits: Any = None,
              input_spec: Any = None) -> md.EditResult:
    """流程编辑：`create`/`remove`/`rename`/`add_state`/`remove_state`/`reorder_states`。

    - `states`：`add_state` 传要追加的状态 id 列表（顺序即追加顺序）；
      `reorder_states` 传**完整**的新顺序；`create` 传初始状态序列（首项为入口）；
    - `exits`：本片不在此处写出口（出口归查询图 `rules_query`），非 `None` 即具名拒绝；
    - `input_spec`：0.2.9 **没有**作者侧承载处，非 `None` 即具名拒绝。

    任何诊断都保原工程不变。
    """
    package = md._deep_copy(dict(project))
    document = _document(package)

    if operation not in FLOW_OPERATIONS:
        return _fail(package, "FLOW-000", f"flows[{flow_id}]",
                     f"未知操作 {operation!r}；"
                     f"可选：{'、'.join(FLOW_OPERATIONS)}")
    if exits is not None:
        return _fail(package, "FLOW-001", f"flows[{flow_id}]",
                     "出口写在查询图的 expression.exits 里（归 rules_query），"
                     "本片不在流程上另存 exits")
    if input_spec is not None:
        return _fail(
            package, "FLOW-002", f"flows[{flow_id}]",
            "0.2.9 没有作者侧的输入声明字段；「等待输入」由 "
            "tools/compile_run_driver.py 运行后以 waitingAt 报出，"
            "本片不自造字段也不假装已配置")

    flows = _flows(document)
    index = _index_of(flows, flow_id)
    wanted = [str(one) for one in states or []]

    if operation == "create":
        if index != -1:
            return _fail(package, "FLOW-003", f"flows[{flow_id}]",
                         f"流程 {flow_id} 已存在")
        if not wanted:
            return _fail(package, "FLOW-004", f"flows[{flow_id}].states",
                         "新建流程至少要有一个状态（首项为入口）")
        flows.append({"id": flow_id, "states": wanted})
        return _finish(package)

    if index == -1:
        available = "、".join(str(one.get("id")) for one in flows
                              if isinstance(one, dict)) or "（无）"
        return _fail(package, "FLOW-005", f"flows[{flow_id}]",
                     f"没有流程 {flow_id}；可选：{available}")

    flow = flows[index]
    current = [str(one) for one in flow.get("states") or []]

    if operation == "remove":
        # C411 `QA-M025-REF01`：删流程前要核**全部状态**的引用与**流程 ID** 的引用
        references: list[str] = []
        if current:
            for one in current:
                references.extend(
                    _state_owners(document, flow_id, str(one)))
        references.extend(
            hit for hit in _flow_references(document, flow_id)
            if not hit.endswith(".flowId"))     # 事件绑定由下面单独报
        bound_events = [event.get("id") for event in document.get("events") or []
                        if isinstance(event, Mapping)
                        and event.get("flowId") == flow_id]
        if bound_events:
            return _fail(
                package, "FLOW-006", f"flows[{flow_id}]",
                f"流程 {flow_id} 仍被事件使用（{'、'.join(str(one) for one in bound_events)}）；"
                f"先解绑事件再删流程")
        if references:
            return _fail(package, "FLOW-007", f"flows[{flow_id}]",
                         f"流程 {flow_id} 仍被引用：{'；'.join(references[:3])}")
        flows.pop(index)
        return _finish(package)

    if operation == "rename":
        new_id = wanted[0] if wanted else ""
        if not new_id:
            return _fail(package, "FLOW-004", f"flows[{flow_id}]",
                         "rename 需要新 id（放在 states 的第一项）")
        if _index_of(flows, new_id) != -1:
            return _fail(package, "FLOW-003", f"flows[{new_id}]",
                         f"流程 {new_id} 已存在")
        # C411：改名同样要核全量引用（事件、查询、牌型、条件图的 exits[].flow）
        references = _flow_references(document, flow_id)
        if references:
            return _fail(
                package, "FLOW-008", f"flows[{flow_id}]",
                f"流程 {flow_id} 被引用（{'；'.join(references[:3])}）；"
                f"改名会打断这些绑定，本片不改名")
        flow["id"] = new_id
        return _finish(package)

    if operation == "add_state":
        if not wanted:
            return _fail(package, "FLOW-004", f"flows[{flow_id}].states",
                         "add_state 需要至少一个状态 id")
        duplicates = [one for one in wanted if one in current]
        if duplicates:
            return _fail(package, "FLOW-009", f"flows[{flow_id}].states",
                         f"状态已存在：{'、'.join(sorted(set(duplicates)))}")
        # C413：先查竞争再落状态；冲突时用**原 project** 返回，
        # 不能把刚加的新状态留在结果包里。
        problems = _exit_query_collisions(document, flow_id)
        if problems:
            return _fail_any(dict(project), problems)
        flow["states"] = current + wanted
        return _finish(package)

    if operation == "remove_state":
        if not wanted:
            return _fail(package, "FLOW-004", f"flows[{flow_id}].states",
                         "remove_state 需要指定要删的状态 id")
        missing = [one for one in wanted if one not in current]
        if missing:
            return _fail(package, "FLOW-011", f"flows[{flow_id}].states",
                         f"流程 {flow_id} 没有状态 {'、'.join(missing)}")
        # **在用**的状态不能删：逐个列引用点
        in_use: list[str] = []
        for one in wanted:
            in_use.extend(_state_owners(document, flow_id, one))
        if in_use:
            return _fail(
                package, "FLOW-012", f"flows[{flow_id}].states",
                f"状态仍在用，先解除引用：{'；'.join(in_use[:3])}")
        remaining = [one for one in current if one not in wanted]
        if not remaining:
            return _fail(package, "FLOW-013", f"flows[{flow_id}].states",
                         "不能删除全部状态（流程至少要有一个状态）")
        flow["states"] = remaining
        return _finish(package)

    # reorder_states
    if sorted(wanted) != sorted(current) or len(wanted) != len(current):
        return _fail(package, "FLOW-014", f"flows[{flow_id}].states",
                     f"reorder 要给出完全相同的状态集合；"
                     f"当前 {current}，收到 {wanted}")
    flow["states"] = wanted
    return _finish(package)


def _fail_any(package: dict, problems: list[dict]) -> md.EditResult:
    return md.EditResult(dict(package), problems, {"changed": False})


def _finish(package: dict) -> md.EditResult:
    problems = rd.validate_rules_project(package)
    if problems:
        return md.EditResult(
            dict(package),
            [{"code": "FLOW-900", "path": "document",
              "message": "；".join(str(one) for one in problems[:3])}],
            {"changed": False})
    return md.EditResult(package, [], {"changed": True})
