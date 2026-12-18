"""M026：事件模型（`document.events[]` 的增改删、出口条件与两段顺序）。

契约依据（**先读后写**，全部引自 `rules-v1/0.2.9`）：

- `author-package.schema.json` 的 `events` = `EventWithSegments`（`additionalProperties:
  true`，可选 `quota`/`segments`/`trigger`）；
- `EventSegments` 必填 **`paymentInvocationIds`** 与 **`resultInvocationIds`**，
  `additionalProperties: false`；
- 样例事件形状：
  `{"id","priority","flowId","binding":{"state"},"control":{"transition"},`
  `"segments":{"paymentInvocationIds":[],"resultInvocationIds":["qaFaceOp"]}}`；
- 编译期会核「段里引用的调用必须**属于该事件**」（`COMPILE-004`），
  所以改 `payment`/`result` 时只写 ID，不替作者补归属。

**段顺序**：`paymentInvocationIds`/`resultInvocationIds` 的顺序**就是执行顺序**，
本模块只做追加/替换/清空，**不重排**作者给的顺序。

签名按 M026 排期行给的形状：
`edit_event(project, event_id, operation, trigger, eligibility, payment, result)`。
其中：

- `operation` ∈ `create` / `rename` / `remove` / `copy_condition` / `clear_condition`；
- `trigger`：新建时给 `{flowId, binding, control, priority}`；
  **`rename` 时用 `{"id": "<新 id>"}`**（签名里没有独立的新 id 参数，这里固定口径）；
- `eligibility`：本片不接受（0.2.9 没有作者侧的"资格"字段），非空即具名拒绝；
- `payment` / `result`：调用 ID 列表（或 `{"invocationIds": [...]}`）；
- **出口条件**即 `control.transition`，`copy_condition` 从 `sourceCondition`
  （`trigger["from"]`）复制，`clear_condition` 清掉。

只做模型：不弹窗、不改盘。事件页首次接线另列。
"""
from __future__ import annotations

from typing import Any, Iterable, Mapping

from . import material_document as md
from . import rules_document as rd
from . import rules_query as rq

__all__ = [
    "EVENT_OPERATIONS",
    "edit_event",
    "read_events",
]

EVENT_OPERATIONS = ("create", "rename", "remove", "copy_condition",
                    "clear_condition", "update_segments", "update_definition", "update_condition_node")

_SEGMENT_KEYS = ("paymentInvocationIds", "resultInvocationIds")


def _document(project: Mapping[str, Any]) -> dict:
    document = project.get("document")
    if not isinstance(document, dict):
        raise ValueError("不是原生规则工程：缺 document")
    return document


def _events(document: Mapping[str, Any]) -> list:
    events = document.get("events")
    if not isinstance(events, list):
        events = []
        document["events"] = events
    return events


def _index_of(events: Iterable, event_id: str) -> int:
    for index, one in enumerate(events):
        if isinstance(one, dict) and one.get("id") == event_id:
            return index
    return -1


def _fail(project: Mapping[str, Any], problems: list[dict]) -> md.EditResult:
    return md.EditResult(dict(project), problems, {"changed": False})


def _as_ids(raw: Any) -> list[str] | None:
    """段列表：接受列表或 `{"invocationIds": [...]}`；其他形态返回 None。"""
    if isinstance(raw, Mapping):
        raw = raw.get("invocationIds")
    if raw is None:
        return None
    if not isinstance(raw, (list, tuple)):
        return None
    return [str(one) for one in raw if str(one).strip()]


def read_events(project: Mapping[str, Any]) -> list[dict]:
    """列出事件：id、流程/状态绑定、**末尾目标**、**资格条件图**与两段。

    C421 `QA-M026-CONDITION01`：`control.transition` 是**末尾目标**（走到哪个状态），
    `condition.graph` 才是**资格条件**（满不满足才触发）。v1 把前者当成 `condition`
    返回，两者混成一个字段，调用方（事件页、复制/清空条件）就分不清。
    现在分开展示：`transition`（末尾目标）与 `condition`（条件图）。
    """
    document = _document(project)
    found: list[dict] = []
    for one in document.get("events") or []:
        if not isinstance(one, dict):
            continue
        binding = one.get("binding") if isinstance(one.get("binding"), dict) else {}
        control = one.get("control") if isinstance(one.get("control"), dict) else {}
        segments = one.get("segments") if isinstance(one.get("segments"), dict) else {}
        condition = one.get("condition")
        graph = (condition.get("graph")
                 if isinstance(condition, dict) else None)
        found.append({
            "eventId": one.get("id"),
            "flowId": one.get("flowId"),
            "state": binding.get("state"),
            "priority": one.get("priority"),
            # **末尾目标**（不是条件）
            "transition": control.get("transition"),
            "target": control.get("target"),
            # **资格条件图**（可为空）
            "condition": md._deep_copy(graph) if graph is not None else None,
            "payment": list(segments.get("paymentInvocationIds") or []),
            "result": list(segments.get("resultInvocationIds") or []),
        })
    return found


def _ordered(existing: list, wanted: list[str]) -> list[str]:
    """**按原序保留重复 ID**（C421 `QA-M026-ORDER01`）。

    `eventSegmentsForm.ts` 的段是**有序调用列表**，同一个调用 ID 可以在同一段里
    出现多次（例如"同一张牌连续翻两次"）。v1 用 `seen` 集合去重，把第二次静默吃掉，
    于是"同一 `qaFaceOp` 两次"保存重开只剩一项。

    这里不再去重：作者给什么顺序就写什么顺序，重复照留。
    """
    return [str(one) for one in wanted]


def _condition_from_graph(document: Mapping[str, Any],
                          spec: Mapping[str, Any],
                          event: Mapping[str, Any] | None = None
                          ) -> dict | None:
    """从**查询或牌型**的出口里取出唯一一张图，深复制并只保留所选出口。

    判据照 `eventConditionForm.ts::applyEventConditionFromQuery`（C423 收紧版）：

    - `spec` 给 `collection`（默认 `queries`）、`queryId`、`exitId`；
    - 在**该集合**里按 `queryId` 找唯一那张图（跨集合同名不算）；
    - 按 `exitId` 确认**只有一个**出口且**非** `isElse`；
    - 取 `condition` 所指节点，**唯一匹配**且 `type.type` 为 `bool`；
    - 逐一比较 `flow`/`state`/`target` 与目标事件的 `flowId`/`binding.state`/
      `control.transition`，**错属要写明字段**；
    - 深复制整张图，只保留所选出口。

    出错时返回 `{"__problem__": {...}}`，由调用方转成 `EditResult`。
    """
    collection = str(spec.get("collection") or "queries").strip()
    query_id = str(spec.get("queryId") or spec.get("from") or "").strip()
    exit_id = str(spec.get("exitId") or "").strip()

    def problem(code: str, message: str) -> dict:
        return {"__problem__": {"code": code, "path": "events.condition",
                                "message": message}}

    if collection not in ("queries", "patterns"):
        return problem("EVENT-020",
                       f"collection 只接受 queries 或 patterns，收到 {collection!r}")
    if not query_id:
        return problem("EVENT-021",
                       "copy_condition 要给出处的图："
                       "{\"collection\", \"queryId\", \"exitId\"}")
    holders = [one for one in document.get(collection) or []
               if isinstance(one, Mapping) and one.get("id") == query_id]
    if not holders:
        other = "patterns" if collection == "queries" else "queries"
        others = "、".join(str(one.get("id")) for one in
                           document.get(other) or []
                           if isinstance(one, Mapping)) or "（无）"
        return problem("EVENT-022",
                       f"{collection} 里没有 {query_id!r}；另一个集合有：{others}")
    if len(holders) > 1:
        return problem("EVENT-023",
                       f"{collection} 里叫 {query_id!r} 的图不止一张；"
                       f"无法确定用哪一张")
    expression = holders[0].get("expression")
    exits = [one for one in (expression.get("exits")
                             if isinstance(expression, Mapping) else None) or []
             if isinstance(one, Mapping)]
    if not exit_id:
        ordinary = [one for one in exits if not one.get("isElse")]
        if len(ordinary) != 1:
            names = "、".join(str(one.get("id")) for one in ordinary) or "（无）"
            return problem("EVENT-024",
                           f"{query_id} 有 {len(ordinary)} 个普通出口"
                           f"（{names}）；要给 exitId 指定用哪一个")
        exit_id = str(ordinary[0].get("id"))
    # 按 exitId 确认：**恰好一个**出口且**非** isElse
    matched = [one for one in exits if one.get("id") == exit_id]
    if len(matched) != 1:
        return problem("EVENT-025",
                       f"{query_id} 里 exitId={exit_id!r} 命中 {len(matched)} 个出口；"
                       f"必须恰好一个")
    chosen = matched[0]
    if chosen.get("isElse"):
        return problem("EVENT-025",
                       f"{query_id} 的出口 {exit_id!r} 是 isElse 兜底；"
                       f"不能当条件")
    basis = expression.get("basis") if isinstance(expression, Mapping) else None
    if basis != "committed_state":
        return problem("EVENT-026",
                       f"{query_id} 的 basis 是 {basis!r}，条件图要 committed_state")
    for field in ("flow", "state", "target"):
        if not chosen.get(field):
            return problem("EVENT-027",
                           f"出口 {exit_id!r} 缺 {field}；"
                           f"条件图要 flow/state/target 三件齐全")

    # `condition` 所指的节点必须**唯一匹配**且是布尔。
    # C423：`condition` 挂在**出口**上（`exits[].condition`），指向图里的节点 ID；
    # 也允许从 `spec["condition"]` 显式给（表单上手动选的情形）。
    wanted = str(spec.get("condition")
                 or chosen.get("condition") or "").strip()
    nodes = [one for one in expression.get("nodes") or []
             if isinstance(one, Mapping)]
    if wanted:
        nodes = [one for one in nodes if one.get("id") == wanted]
        if len(nodes) != 1:
            return problem("EVENT-028",
                           f"{query_id} 的出口 {exit_id!r} 指定的 condition="
                           f"{wanted!r} 在节点里命中 {len(nodes)} 个；必须唯一")
    if len(nodes) != 1:
        return problem("EVENT-028",
                       f"{query_id} 有 {len(nodes)} 个节点；"
                       f"要给 condition 指定唯一那个")
    node = nodes[0]
    declared = node.get("type")
    node_type = declared.get("type") if isinstance(declared, Mapping) else None
    if node_type != "bool":
        return problem("EVENT-029",
                       f"{query_id} 的节点 {node.get('id')!r} 类型是 "
                       f"{node_type!r}；条件节点要 bool")

    # 跨字段比对：出口的 flow/state/target 要**属**目标事件
    if event is not None:
        binding = (event.get("binding")
                   if isinstance(event.get("binding"), Mapping) else {})
        control = (event.get("control")
                   if isinstance(event.get("control"), Mapping) else {})
        expected = {
            "flow": event.get("flowId"),
            "state": binding.get("state"),
            "target": control.get("transition"),
        }
        for field, want in expected.items():
            got = chosen.get(field)
            if want is not None and got != want:
                return problem(
                    "EVENT-031",
                    f"出口 {exit_id!r} 的 {field}={got!r} 与目标事件不符"
                    f"（事件要求 {field}={want!r}）；这条图的出口不属于该事件")

    graph = md._deep_copy(dict(expression))
    graph["exits"] = [md._deep_copy(dict(chosen))]
    return graph


def _event_references(document: Mapping[str, Any],
                      event_id: str) -> list[str]:
    """**谁引用了这个事件**：调用上的 `eventId` 与事件订阅的 `trigger.eventId`。

    C423 `QA-M026-REF01`：除了 `invocations[].eventId` 与 `flows[].inputRounds[]`，
    事件之间还能**订阅**——`events[].trigger.eventId` 指向来源事件。改名要同步这些
    订阅，删除有订阅的来源事件要**拒绝并定位订阅方**，不能级联删除。
    """
    hits: list[str] = []
    for position, one in enumerate(document.get("invocations") or []):
        if isinstance(one, Mapping) and one.get("eventId") == event_id:
            hits.append(f"invocations[{position}]({one.get('id')}).eventId")
    for position, flow in enumerate(document.get("flows") or []):
        if not isinstance(flow, Mapping):
            continue
        for at, round_one in enumerate(flow.get("inputRounds") or []):
            if isinstance(round_one, Mapping) \
                    and round_one.get("eventId") == event_id:
                hits.append(f"flows[{position}].inputRounds[{at}].eventId")
    for position, one in enumerate(document.get("events") or []):
        if not isinstance(one, Mapping) or one.get("id") == event_id:
            continue
        trigger = one.get("trigger")
        if isinstance(trigger, Mapping) and trigger.get("eventId") == event_id:
            hits.append(
                f"events[{position}]({one.get('id')}).trigger.eventId")
    return hits


def _sync_event_references(document: Mapping[str, Any], old_id: str,
                           new_id: str) -> list[str]:
    """把指向 `old_id` 的**全部**引用改到 `new_id`，返回改过的路径。

    C423：改名时调用、输入轮与**订阅**要在**同一个候选**里一起同步，
    保持段与其他订阅不变。
    """
    synced: list[str] = []
    start = (document.get("initialSetup") or {}).get("flowStart") or {}
    chains = [("startEvents", start.get("startEvents", []))]
    chains.extend((f"states[{i}].enterEvents", state["enterEvents"])
                  for i, state in enumerate(start.get("states", [])))
    for field, chain in chains:
        for i, event_id in enumerate(chain):
            if event_id == old_id:
                chain[i] = new_id
                synced.append(f"initialSetup.flowStart.{field}[{i}]")
    for position, one in enumerate(document.get("invocations") or []):
        if isinstance(one, dict) and one.get("eventId") == old_id:
            one["eventId"] = new_id
            synced.append(f"invocations[{position}]({one.get('id')}).eventId")
    for position, flow in enumerate(document.get("flows") or []):
        if not isinstance(flow, dict):
            continue
        for at, round_one in enumerate(flow.get("inputRounds") or []):
            if isinstance(round_one, dict) and round_one.get("eventId") == old_id:
                round_one["eventId"] = new_id
                synced.append(
                    f"flows[{position}].inputRounds[{at}].eventId")
    for position, one in enumerate(document.get("events") or []):
        if not isinstance(one, dict) or one.get("id") == old_id:
            continue
        trigger = one.get("trigger")
        if isinstance(trigger, dict) and trigger.get("eventId") == old_id:
            trigger["eventId"] = new_id
            synced.append(f"events[{position}]({one.get('id')})"
                          f".trigger.eventId")
    return synced


def _update_definition(document, event, spec):
    """更新已有声明，保留事件身份以及不受影响的绑定资料。"""
    binding = spec.get("binding")
    control = spec.get("control")
    if not isinstance(binding, Mapping) or not isinstance(control, Mapping):
        return {"path": "events", "message": "声明须包含绑定及末尾目标"}
    flow_id = spec.get("flowId")
    source = binding.get("state")
    target = control.get("transition")
    flows = [one for one in document.get("flows") or [] if one.get("id") == flow_id]
    if len(flows) != 1:
        return {"path": "events.flowId", "message": f"流程 {flow_id!r} 须唯一存在"}
    states = flows[0].get("states") or []
    if source not in states:
        return {"path": "events.binding.state", "message": f"源状态 {source!r} 不属于 {flow_id}"}
    if target is not None and target not in states:
        return {"path": "events.control.transition", "message": f"目标 {target!r} 不属于 {flow_id}"}
    priority = spec.get("priority")
    if priority is not None and (type(priority) is not int or abs(priority) > 2**53 - 1):
        return {"path": "events.priority", "message": "优先级必须为安全整数"}
    if priority is None and document.get("schemaVersion") == "0.2.12":
        return {"path": "events.priority", "message": "请填写事件优先级，默认值为 5"}
    if target and priority is None:
        return {"path": "events.priority", "message": "事件有末尾转移，请填写优先级"}

    old_flow = event.get("flowId")
    old_source = (event.get("binding") or {}).get("state")
    old_control = event.get("control") or {}
    changed = {"flow": (old_flow, flow_id), "state": (old_source, source),
               "target": (old_control.get("transition"), target)}
    condition = (event.get("condition") or {}).get("graph")
    if isinstance(condition, Mapping) and any(old != new for old, new in changed.values()):
        exits = condition.get("exits")
        if not isinstance(exits, list):
            return {"path": "events.condition.graph", "message": "请先处理没有可辨认出口的条件图"}
        for index, exit_record in enumerate(exits):
            for name, (old, new) in changed.items():
                if old != new and exit_record.get(name) != new:
                    return {"path": f"events.condition.graph.exits[{index}].{name}",
                            "message": f"变更会与条件出口的 {name} 失配，请先调整或清除条件"}
    if (flow_id, source) != (old_flow, old_source):
        references = [ref for ref in _event_references(document, event["id"])
                      if "trigger.eventId" not in ref]
        if references:
            return {"path": "events.binding.state",
                    "message": "请先解除事件调用或输入轮引用：" + "；".join(references)}

    event["flowId"] = flow_id
    event.setdefault("binding", {})["state"] = source
    if target is None:
        old_control.pop("transition", None)
    else:
        old_control["transition"] = target
    if old_control:
        event["control"] = old_control
    else:
        event.pop("control", None)
    if priority is None:
        event.pop("priority", None)
    else:
        event["priority"] = priority
    return None


def edit_event(project: Mapping[str, Any], event_id: str, operation: str,
               trigger: Mapping[str, Any] | None = None,
               eligibility: Any = None,
               payment: Any = None,
               result: Any = None) -> md.EditResult:
    """编辑事件声明、有序方法段或资格条件。失败时原工程不变。"""
    package = md._deep_copy(dict(project))
    document = _document(package)
    problems: list[dict] = []

    identity = str(event_id or "").strip()
    if not identity:
        return _fail(package, [{"code": "EVENT-001", "path": "events.id",
                                "message": "事件 id 不能为空"}])
    if operation not in EVENT_OPERATIONS:
        return _fail(package, [{"code": "EVENT-002", "path": "events",
                                "message": f"未知操作 {operation!r}；"
                                           f"可选：{'、'.join(EVENT_OPERATIONS)}"}])
    if eligibility is not None:
        return _fail(package, [{
            "code": "EVENT-003", "path": "events.eligibility",
            "message": "0.2.9 没有作者侧的资格（eligibility）字段；"
                       "本片不自造，也不假装已配置"}])

    events = _events(document)
    index = _index_of(events, identity)
    spec = dict(trigger or {})

    groups = {call["id"] for call in document.get("invocations") or ()
              if isinstance(call, Mapping) and call.get("id") and "expansionBinding" in call}
    if groups:
        previous = (events[index].get("segments") or {}) if index >= 0 else {}
        for side, draft in (("payment", payment), ("result", result)):
            if draft is None:
                continue
            name = side + "InvocationIds"
            mounts = [key for key in previous.get(name, ()) if key in groups]
            if mounts != [key for key in _as_ids(draft) or () if key in groups]:
                return _fail(package, [{"code": "EVENT-031", "path": f"events.segments.{name}",
                                       "message": "要添加、移除或换段，请打开「组合与专属动作」。"}])

    if operation == "create":
        if index != -1:
            return _fail(package, [{"code": "EVENT-004", "path": "events.id",
                                    "message": f"事件 {identity} 已存在"}])
        flow_id = str(spec.get("flowId") or "").strip()
        state = str((spec.get("binding") or {}).get("state") or "").strip() \
            if isinstance(spec.get("binding"), Mapping) else ""
        if not flow_id:
            problems.append({"code": "EVENT-005", "path": "events.flowId",
                             "message": "新建事件要给 flowId"})
        if not state:
            problems.append({"code": "EVENT-006", "path": "events.binding.state",
                             "message": "新建事件要给绑定状态 binding.state"})
        if problems:
            return _fail(package, problems)
        payment_ids = _as_ids(payment)
        result_ids = _as_ids(result)
        if payment is not None and payment_ids is None:
            problems.append({"code": "EVENT-007", "path": "events.segments.paymentInvocationIds",
                             "message": "payment 要给调用 ID 列表"})
        if result is not None and result_ids is None:
            problems.append({"code": "EVENT-008", "path": "events.segments.resultInvocationIds",
                             "message": "result 要给调用 ID 列表"})
        if problems:
            return _fail(package, problems)
        event: dict[str, Any] = {
            "id": identity,
            "flowId": flow_id,
            "binding": {"state": state},
            "segments": {
                "paymentInvocationIds": _ordered([], payment_ids or []),
                "resultInvocationIds": _ordered([], result_ids or []),
            },
        }
        control = spec.get("control")
        if isinstance(control, Mapping) and control.get("transition"):
            event["control"] = {"transition": str(control["transition"])}
        if spec.get("priority") is not None:
            event["priority"] = spec["priority"]
        elif document.get("schemaVersion") == "0.2.12":
            event["priority"] = 5
        if isinstance(spec.get("quota"), Mapping):
            event["quota"] = md._deep_copy(dict(spec["quota"]))
        events.append(event)
        return _finish(package, identity)

    if index == -1:
        available = "、".join(str(one.get("id")) for one in events
                              if isinstance(one, dict)) or "（无）"
        return _fail(package, [{"code": "EVENT-009", "path": "events.id",
                                "message": f"工程里没有事件 {identity}；"
                                           f"可选：{available}"}])
    event = events[index]

    if operation == "update_definition":
        problem = _update_definition(document, event, spec)
        return _fail(package, [problem]) if problem else _finish(package, identity)

    if operation == "update_condition_node":
        graph = (event.get("condition") or {}).get("graph")
        node = spec.get("node")
        if not isinstance(graph, dict) or not isinstance(node, Mapping):
            return _fail(package, [{"path": "events.condition.graph",
                                    "message": "请先复制一个资格条件，再编辑节点"}])
        problem = rq.update_expression_node(graph, spec.get("nodeId"), node)
        problems = [problem] if problem else rq._validate_expression(
            graph, "events.condition.graph", rq._schema_version(package), package)
        if problems:
            return _fail(package, [{"path": "events.condition.graph",
                                    "message": str(one)} for one in problems[:3]])
        return _finish(package, identity)

    if operation == "remove":
        # C421 `QA-M026-REF01`：被引用的事件不能删——要**列出引用**并拒绝，
        # 保留原工程。v1 只查 inputRounds，漏了调用上的 `eventId`，
        # 于是删完留下悬空事件 ID（编译报 COMPILE-001）。
        references = _event_references(document, identity)
        flows_hit = [one for one in references if "inputRounds" in one]
        if flows_hit:
            return _fail(package, [{
                "code": "EVENT-010", "path": f"events[{identity}]",
                "message": f"事件仍被引用：{'；'.join(flows_hit)}；先解除"}])
        calls = [one for one in references if "invocations[" in one]
        if calls:
            return _fail(package, [{
                "code": "EVENT-017", "path": f"events[{identity}]",
                "message": f"事件仍被调用引用：{'；'.join(calls)}；"
                           f"删除会留下悬空事件 ID，先解除这些调用的 eventId"}])
        # C423：有**订阅**时也要拒，并定位订阅方与 `trigger.eventId`，不级联删除
        subscribers = [one for one in references if "trigger.eventId" in one]
        if subscribers:
            return _fail(package, [{
                "code": "EVENT-018", "path": f"events[{identity}]",
                "message": f"事件仍被订阅：{'；'.join(subscribers)}；"
                           f"删除会留下悬空的 trigger.eventId，"
                           f"先解除这些订阅（不级联删除订阅方）"}])
        events.pop(index)
        return _finish(package, identity)

    if operation == "rename":
        new_id = str(spec.get("id") or "").strip()
        if not new_id:
            return _fail(package, [{
                "code": "EVENT-011", "path": "events.rename",
                "message": "rename 要通过 trigger 给 {\"id\": \"<新 id>\"}"}])
        if new_id == identity:
            return _fail(package, [{"code": "EVENT-012", "path": "events.id",
                                    "message": "新 id 与旧 id 相同"}])
        if _index_of(events, new_id) != -1:
            return _fail(package, [{"code": "EVENT-013", "path": "events.id",
                                    "message": f"事件 {new_id} 已存在"}])
        # C421 `QA-M026-REF01`：名字是**引用锚**，改名必须同步所有引用它的地方，
        # 否则保存重开后留下悬空事件 ID（v1 只改 events[].id，调用仍写旧名）。
        event["id"] = new_id
        # C421/C423：名字是**引用锚**，改名必须在同一个候选里同步所有引用
        # （调用、输入轮、事件订阅），否则保存重开后留下悬空事件 ID。
        synced = _sync_event_references(document, identity, new_id)
        return _finish(package, new_id, synced=synced)

    # ── 条件图：copy_condition / clear_condition 只动 `condition.graph` ──
    # C421 `QA-M026-CONDITION01`：`control.transition` 是**末尾目标**，
    # `condition.graph` 才是**资格条件**。v1 把两者混成一个字段，
    # 于是"复制条件"复制的是目标、"清空条件"删的也是目标。
    if operation == "update_segments":
        # C421 `QA-M026-ORDER01`：**独立**的段更新操作——只替换给出的段，
        # 不清条件、不动 control。以前"只改段"要借 `copy_condition` 当空操作，
        # 而它顺手改末尾目标/条件，副作用说不清。
        if payment is None and result is None:
            return _fail(package, [{
                "code": "EVENT-030", "path": "events.segments",
                "message": "update_segments 至少要给 payment 或 result 一项"}])
        for key, raw in (("paymentInvocationIds", payment),
                         ("resultInvocationIds", result)):
            if raw is None:
                continue
            ids = _as_ids(raw)
            if ids is None:
                return _fail(package, [{
                    "code": "EVENT-017", "path": f"events.segments.{key}",
                    "message": f"{key} 要给调用 ID 列表"}])
            segments = event.get("segments")
            if not isinstance(segments, dict):
                segments = {}
            segments[key] = _ordered(list(segments.get(key) or []), ids)
            event["segments"] = segments
        return _finish(package, identity)

    if operation == "clear_condition":
        # C423：只删 `graph`；`condition` 变空才整个删掉，
        # 其他元数据（如 `qaNote`）与 `control` 原样保留。
        condition = event.get("condition")
        if isinstance(condition, dict):
            condition.pop("graph", None)
            if not condition:
                event.pop("condition", None)
        # **不 early return**：清条件同时可以改段，段替换在下面统一处理
    else:
        picked = _condition_from_graph(document, spec, event)
        if isinstance(picked, dict) and picked.get("__problem__"):
            return _fail(package, [picked["__problem__"]])
        condition = event.get("condition")
        if not isinstance(condition, dict):
            condition = {}
        # 只换 `graph`，`condition` 上的其他键（元数据）保留
        condition["graph"] = picked
        event["condition"] = condition

    # 段的替换（若有给）——保持顺序
    for key, raw in (("paymentInvocationIds", payment),
                     ("resultInvocationIds", result)):
        if raw is None:
            continue
        ids = _as_ids(raw)
        if ids is None:
            return _fail(package, [{
                "code": "EVENT-017", "path": f"events.segments.{key}",
                "message": f"{key} 要给调用 ID 列表"}])
        segments = event.get("segments")
        if not isinstance(segments, dict):
            segments = {}
        segments[key] = _ordered(list(segments.get(key) or []), ids)
        event["segments"] = segments
    return _finish(package, identity)


def _finish(package: dict, event_id: str,
            synced: list[str] | None = None) -> md.EditResult:
    validation = rd.validate_rules_project(package)
    if validation:
        return md.EditResult(
            dict(package),
            [{"code": "EVENT-900", "path": "document",
              "message": "；".join(str(one) for one in validation[:3])}],
            {"changed": False})
    summary = {"changed": True, "eventId": event_id}
    if synced:
        # C421 `QA-M026-REF01`：改名顺带同步了哪些引用，逐条给出便于复验
        summary["syncedReferences"] = list(synced)
    return md.EditResult(package, [], summary)
