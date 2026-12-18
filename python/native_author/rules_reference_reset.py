"""M005：规则侧读取**引用重置调用**候选（只读）。

`list_reset_candidates(project, definition_id, field) -> list[dict]`

用途：给"引用重置"配置在**配置之前**挑调用。返回每个候选的**稳定标识**：
调用 id、接收实例、流程、事件、所属段。

筛选口径照 `rules_v1/compiler/compile.py` 的 `_card_reset_matches`：

1. 调用 id 在 `invocations` 里**唯一**；
2. `methodBinding.methodId` 为 **`H.WRITE`**；
3. `receiverBinding.kind` 为 **`material`**，且 `instanceId` 经
   `initialSetup.cards` **唯一**解析到目标定义；
4. `parameters.fieldPath` 命中该字段、`parameters.operation` 为 **`reset`**；
5. 同 `eventId` + `flowId` 的事件，其 `segments` 的
   `paymentInvocationIds` / `resultInvocationIds` **确实列出**该调用。

**与编译器的一处有意差别**：`_card_reset_matches` 还要求字段的
`writes["H.WRITE"]` 已含 `reset`。C502 明确「是否已经有 reset 授权另行标明或由
调用方判断，**不能把候选当成已获授权**」——所以这里**不**拿授权当筛选条件，
而是每个候选带 `alreadyAuthorized` 布尔位如实报告。这样候选在配置之前就能选到。

因此「是候选」≠「已获授权」：配置前挑完，是否已有 `reset` 授权看
`alreadyAuthorized`，真正生效仍由编译器按 `writes` 判。

`set` 操作、错宿主、未被任何段列出的同名调用都**不是**候选。

只读：不改工程、不写文件、不把未发布的重置语义接进来。
"""

from __future__ import annotations

from typing import Any, Mapping

__all__ = ["list_reset_candidates", "RESET_METHOD", "RESET_OPERATION"]

#: 卡牌写入方法 id。
RESET_METHOD = "H.WRITE"

#: 重置操作名。
RESET_OPERATION = "reset"

#: 允许列出该调用的两个段。
SEGMENT_KEYS = ("paymentInvocationIds", "resultInvocationIds")

#: 段键的中文说法（显示用）。
SEGMENT_LABELS = {"paymentInvocationIds": "支付段",
                  "resultInvocationIds": "结果段"}


def list_reset_candidates(project: Mapping[str, Any], definition_id: str,
                          field: str) -> list[dict]:
    """列出可作为该字段"引用重置"的调用候选（只读）。

    参数：`definition_id` 是卡牌**定义** id（不是实例），`field` 是
    `body.cardAttributes` 里的字段名。调用方从已选引用提供这两个值。

    返回按 `invocations` 原顺序排列的列表，每项：
    `{invocationId, instanceId, flowId, eventId, segment, segmentLabel,
      alreadyAuthorized}`。

    输入形状不对（工程不是对象、没有 `document`）时返回空列表——
    这是"读候选"而不是"校验工程"，不抛异常、不造诊断。
    """
    document = _document(project)
    if not document:
        return []
    if not isinstance(definition_id, str) or definition_id == "":
        return []
    if not isinstance(field, str) or field == "":
        return []

    definition = _find_definition(project, document, definition_id)
    if definition is None:
        return []
    allowed = _writes_of(definition, field)
    # 「是否已授权」只作**报告位**，不当筛选条件（见模块说明）
    already = RESET_METHOD in allowed and RESET_OPERATION in allowed[RESET_METHOD]

    cards = (document.get("initialSetup") or {}).get("cards")
    if not isinstance(cards, (list, tuple)):
        return []
    events = document.get("events")
    if not isinstance(events, (list, tuple)):
        return []
    invocations = document.get("invocations")
    if not isinstance(invocations, (list, tuple)):
        return []

    found: list[dict] = []
    for call in invocations:
        if not isinstance(call, Mapping):
            continue
        invocation_id = call.get("id")
        if not isinstance(invocation_id, str) or invocation_id == "":
            continue
        # 调用 id 必须**唯一**
        if sum(1 for one in invocations
               if isinstance(one, Mapping)
               and one.get("id") == invocation_id) != 1:
            continue
        method_binding = call.get("methodBinding")
        receiver_binding = call.get("receiverBinding")
        parameters = call.get("parameters")
        if not (isinstance(method_binding, Mapping)
                and isinstance(receiver_binding, Mapping)
                and isinstance(parameters, Mapping)):
            continue
        if method_binding.get("methodId") != RESET_METHOD:
            continue
        if receiver_binding.get("kind") != "material":
            continue
        receiver = receiver_binding.get("instanceId")
        hosts = [card for card in cards
                 if isinstance(card, Mapping) and card.get("id") == receiver]
        # 接收实例必须**唯一**解析到目标定义
        if len(hosts) != 1:
            continue
        if hosts[0].get("definitionId") != definition_id:
            continue
        if parameters.get("operation") != RESET_OPERATION:
            continue
        if parameters.get("fieldPath") != field:
            continue
        segment = _segment_listing(events, call, invocation_id)
        if segment is None:
            continue
        found.append({
            "invocationId": invocation_id,
            "instanceId": str(receiver),
            "flowId": str(call.get("flowId") or ""),
            "eventId": str(call.get("eventId") or ""),
            "segment": segment,
            "segmentLabel": SEGMENT_LABELS.get(segment, segment),
            "alreadyAuthorized": already,
        })
    return found


def _segment_listing(events, call: Mapping[str, Any],
                     invocation_id: str) -> str | None:
    """该调用是否真的列在所属事件的支付/结果段里；返回段键或 `None`。"""
    for event in events:
        if not isinstance(event, Mapping):
            continue
        if (event.get("id"), event.get("flowId")) != (call.get("eventId"),
                                                      call.get("flowId")):
            continue
        segments = event.get("segments")
        if not isinstance(segments, Mapping):
            continue
        for key in SEGMENT_KEYS:
            ids = segments.get(key)
            if isinstance(ids, (list, tuple)) and invocation_id in ids:
                return key
    return None


def _document(project: Mapping[str, Any]) -> Mapping[str, Any]:
    if not isinstance(project, Mapping):
        return {}
    document = project.get("document")
    return document if isinstance(document, Mapping) else {}


def _find_definition(project: Mapping[str, Any], document: Mapping[str, Any],
                     definition_id: str) -> Mapping[str, Any] | None:
    """先查文档定义，再查物料快照（卡定义常来自导入的物料）。"""
    for one in document.get("definitions") or []:
        if isinstance(one, Mapping) and one.get("id") == definition_id:
            return one
    for snapshot in project.get("materialImports") or []:
        if not isinstance(snapshot, Mapping):
            continue
        for one in snapshot.get("materials") or []:
            if isinstance(one, Mapping) and one.get("id") == definition_id:
                return one
    return None


def _writes_of(definition: Mapping[str, Any],
               field: str) -> dict[str, list]:
    """该字段声明的 `writes`（只读取出，缺省给空映射）。"""
    body = definition.get("body")
    if not isinstance(body, Mapping):
        return {}
    attributes = body.get("cardAttributes")
    if not isinstance(attributes, Mapping):
        return {}
    declaration = attributes.get(field)
    if not isinstance(declaration, Mapping):
        return {}
    writes = declaration.get("writes")
    if not isinstance(writes, Mapping):
        return {}
    return {str(key): list(value) if isinstance(value, (list, tuple)) else []
            for key, value in writes.items()}
