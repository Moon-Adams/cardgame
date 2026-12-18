"""R196-83：**发生订阅的记录只读匹配**。

`region_occurrence_match_region_records(...)` 回答一个问题：
**已有的区域段提交记录，会被哪些已配置 `trigger` 的事件接收？**

三条边界（B 的 next83.md 第 3 步）：

1. **只读**：不改记录、不改 revision/seq/queue/trace/命令缓存；重复调用结果稳定。
2. **身份先核**：record 必须是**同一局**（`matchId`）、**同一个作者包**
   （`authorDigest`）、**同一个 kind**；不符就是**明确错误**，不能默默当"无匹配"。
3. **不猜**：不从字符串前缀猜流程、不把 `globalSubscriptionOpen` 当送达许可、
   同名状态重入**不复用**旧实例。

条件求值属 84 —— 本模块**不做条件判定**，也不因为"可能成立"就标 `matched`。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Sequence

RECORD_KIND = "region_segment_committed"

# 记录里**必须存在且非空**的字符串身份字段（QA-EC83-RECORDSHAPE01）。
_REQUIRED_RECORD_FIELDS = ("id", "eventId", "flowId", "matchId", "authorDigest")

# 记录段的合法取值（与模板契约一致）。
_RECORD_SEGMENTS = ("payment", "result")


@dataclass(frozen=True)
class MatchHit:
    """一条「记录 × 事件」的判定。"""

    recordId: str
    eventId: str
    segment: str
    matched: bool
    deliveryClosed: bool
    targetInstance: str
    reason: str


@dataclass(frozen=True)
class EventMatchReport:
    """按事件汇总。"""

    eventId: str
    flowId: str
    hits: tuple[MatchHit, ...]
    matchedRecordIds: tuple[str, ...]


@dataclass(frozen=True)
class RegionRecordMatchReport:
    """一次匹配的完整结果（**只读快照**）。"""

    ok: bool
    matchId: str
    authorDigest: str
    recordCount: int
    # 每个事件一份（**按事件定义顺序**）
    events: tuple[EventMatchReport, ...]
    # 没有配置 `trigger` 的事件数 —— **单独计数，不伪造成 matched**
    unconfiguredEventCount: int
    diagnostics: tuple[dict[str, str], ...]


def _trigger_of(event: Any) -> Mapping[str, Any] | None:
    """取事件上的 `trigger`；没有或不合法都返回 None（不猜）。"""
    if isinstance(event, Mapping):
        raw = event.get("trigger")
    else:
        raw = getattr(event, "trigger", None)
    return raw if isinstance(raw, Mapping) else None


def _event_field(event: Any, name: str) -> str:
    if isinstance(event, Mapping):
        value = event.get(name)
    else:
        value = getattr(event, name, None)
    return value if isinstance(value, str) else ""


def _event_binding_state(event: Any) -> str:
    """`binding.state`（接收范围的来源）。"""
    if isinstance(event, Mapping):
        binding = event.get("binding")
    else:
        binding = getattr(event, "binding", None)
    if isinstance(binding, Mapping):
        state = binding.get("state")
    else:
        state = getattr(binding, "state", None)
    return state if isinstance(state, str) else ""


def _record_field(record: Any, name: str, default: Any = None) -> Any:
    if isinstance(record, Mapping):
        return record.get(name, default)
    return getattr(record, name, default)


def match_region_records(
    compiled: Any,
    records: Sequence[Any],
    flow_states: Mapping[str, str],
    flow_instances: Mapping[str, str],
    match_id: str,
    *,
    author_digest: str | None = None,
) -> RegionRecordMatchReport:
    """把**已提交的记录**与**已配置的 trigger**对上（只读）。

    `flow_states` 是 `flowId -> 当前状态名`；`flow_instances` 是
    `flowId -> 当前活实例`。两者都取**运行时真实值**，不从记录里猜。
    """
    diagnostics: list[dict[str, str]] = []

    def fail(code: str, message: str, where: str = "records") -> RegionRecordMatchReport:
        diagnostics.append({"where": where, "code": code, "message": message})
        return RegionRecordMatchReport(
            ok=False, matchId=str(match_id), authorDigest=str(author_digest or ""),
            recordCount=len(records), events=(), unconfiguredEventCount=0,
            diagnostics=tuple(diagnostics))

    # ① 作者包摘要：**先定一个真值**，逐条核记录与它一致
    package_digest = author_digest
    if package_digest is None:
        value = getattr(compiled, "authorDigest", None)
        package_digest = value if isinstance(value, str) else ""
    # 元组而非集合：`in` 不需要哈希，坏类型也不会因 unhashable 抛异常。
    expected_kinds = (RECORD_KIND,)

    # ② **记录形状**：缺关键字段/类型错要**具名拒绝**，不能默默当"无匹配"
    #
    # QA-EC83-RECORDSHAPE01：原实现删掉 id/eventId/deliveryInstances 后，
    # 依次变成「空 recordId 匹配」「静默无命中」「伪关闭」，而 report.ok 仍为 true。
    # 这里在**身份核验之前**先核必需字段（兼容 dataclass 与序列化字典）。
    records = tuple(records)
    for index, record in enumerate(records):
        for field_name in _REQUIRED_RECORD_FIELDS:
            value = _record_field(record, field_name, None)
            if not isinstance(value, str) or value == "":
                return fail("BUSINESS-001",
                            f"第 {index + 1} 份记录缺 {field_name}"
                            f"（必须是非空字符串，实得 {value!r}）",
                            where=f"records[{index}].{field_name}")
        # **先核可接受类型，再做枚举比较**
        #
        # R199（RECORDSHAPE01 局部补齐）：`kind_value not in expected_kinds` 是**集合**成员
        # 运算，`kind=[]` 会抛 `TypeError: unhashable type: 'list'` —— 那等于
        # **用异常代替了约定的具名错误**。所以先 `isinstance(str)`，且集合换成元组。
        kind_value = _record_field(record, "kind", None)
        if not isinstance(kind_value, str):
            return fail("BUSINESS-001",
                        f"第 {index + 1} 份记录的 kind 必须是字符串，"
                        f"实得 {type(kind_value).__name__}",
                        where=f"records[{index}].kind")
        if kind_value not in expected_kinds:
            return fail("BUSINESS-001",
                        f"第 {index + 1} 份记录的 kind={kind_value!r} 不是 "
                        f"{RECORD_KIND!r}", where=f"records[{index}].kind")
        segment_value = _record_field(record, "segment", None)
        if not isinstance(segment_value, str):
            return fail("BUSINESS-001",
                        f"第 {index + 1} 份记录的 segment 必须是字符串，"
                        f"实得 {type(segment_value).__name__}",
                        where=f"records[{index}].segment")
        if segment_value not in _RECORD_SEGMENTS:
            return fail("BUSINESS-001",
                        f"第 {index + 1} 份记录的 segment={segment_value!r} "
                        f"不是 {'/'.join(_RECORD_SEGMENTS)}",
                        where=f"records[{index}].segment")
        deliveries = _record_field(record, "deliveryInstances", None)
        if deliveries is None:
            return fail("BUSINESS-001",
                        f"第 {index + 1} 份记录缺 deliveryInstances",
                        where=f"records[{index}].deliveryInstances")
        if isinstance(deliveries, (str, bytes)) or not isinstance(
                deliveries, (list, tuple)):
            return fail("BUSINESS-001",
                        f"第 {index + 1} 份记录的 deliveryInstances 应是列表，"
                        f"实得 {type(deliveries).__name__}",
                        where=f"records[{index}].deliveryInstances")
        if len(deliveries) != 1 or not isinstance(deliveries[0], str) \
                or deliveries[0] == "":
            return fail("BUSINESS-001",
                        f"第 {index + 1} 份记录的 deliveryInstances 应是"
                        f"**单个非空实例**，实得 {list(deliveries)!r}",
                        where=f"records[{index}].deliveryInstances")

    # ③ 逐条核**记录身份**：同局、同包。不符就整份失败（不默默跳过）
    for index, record in enumerate(records):
        record_match = _record_field(record, "matchId", "")
        if str(record_match) != str(match_id):
            return fail("BUSINESS-001",
                        f"第 {index + 1} 份记录的 matchId={record_match!r} "
                        f"不属于当前局 {match_id!r}", where="records")
        record_digest = _record_field(record, "authorDigest", "")
        if package_digest and str(record_digest) != package_digest:
            return fail("BUSINESS-001",
                        f"第 {index + 1} 份记录的 authorDigest={record_digest!r} "
                        f"与当前包 {package_digest!r} 不一致", where="records")

    # ③ 收集事件定义（**按定义顺序**，不改顺序）
    events = getattr(compiled, "eventIndex", None)
    if not isinstance(events, Mapping):
        events = {}
    ordered_ids = list(events.keys())

    reports: list[EventMatchReport] = []
    unconfigured = 0
    for event_id in ordered_ids:
        event = events[event_id]
        trigger = _trigger_of(event)
        if trigger is None:
            unconfigured += 1
            continue
        source_event_id = str(trigger.get("eventId", ""))
        segment = str(trigger.get("segment", ""))
        flow_id = _event_field(event, "flowId")
        hits: list[MatchHit] = []
        matched_ids: list[str] = []

        # ④ 接收范围：事件自己的 flow 必须与记录同 flow；
        #    当前状态与**精确活实例**必须相符；实例须在 deliveryInstances 里。
        current_state = flow_states.get(flow_id, "")
        binding_state = _event_binding_state(event)

        for record in records:
            record_id = str(_record_field(record, "id", ""))
            record_event = str(_record_field(record, "eventId", ""))
            record_segment = str(_record_field(record, "segment", ""))
            record_flow = str(_record_field(record, "flowId", ""))
            deliveries = _record_field(record, "deliveryInstances", ()) or ()

            # 只关心**被订阅的那个来源事件的那一段**
            if record_event != source_event_id or record_segment != segment:
                continue

            target_instance = ""
            matched = False
            delivery_closed = False
            # **QA-EC83-MATCH01**：`targetInstance` 是**本次送达的身份**，
            # 取自 `record.deliveryInstances`；当前活实例只用来判"是否仍活"。
            # 关闭项**保留原身份**，绝不把新实例填进旧记录。
            delivered = tuple(str(one) for one in deliveries)
            original_instance = delivered[0] if delivered else ""
            if (getattr(compiled, "schemaVersion", None) == "0.2.12"
                    and _event_field(event, "subscriptionScope") == "match"):
                targets = _record_field(record, "global_targets", ())
                target_instance = next((instance for flow, state, instance in targets
                                        if flow == flow_id and state == binding_state), "")
                if _record_field(record, "globalSubscriptionOpen") is not True or not target_instance:
                    reason = "记录提交时没有开放本局订阅或没有适用的目标状态"
                elif target_instance != flow_instances.get(flow_id) or current_state != binding_state:
                    delivery_closed = True
                    reason = "记录提交时的目标状态已结束"
                else:
                    matched = True
                    reason = "本局订阅命中，事件依赖仍生效"
            elif record_flow != flow_id:
                # **不从字符串前缀猜流程**：记录声明的 flow 与事件不同就是不接收
                reason = (f"记录属于流程 {record_flow}，事件在流程 {flow_id}，"
                          f"不构成接收")
            else:
                live_instance = str(flow_instances.get(flow_id, ""))
                target_instance = original_instance
                if live_instance == "":
                    # **无活实例也归关闭**（实例不在了）
                    reason = f"流程没有活实例；本次送达 {original_instance!r} 已关闭"
                    delivery_closed = True
                elif live_instance != original_instance:
                    reason = (f"本次送达实例 {original_instance!r} 已关闭，"
                              f"当前活实例是 {live_instance!r}"
                              f"（跳转或同名状态重入都会分配新实例）")
                    delivery_closed = True
                elif binding_state == "" or current_state != binding_state:
                    # 实例还在，但事件绑定的状态已经不是流程当前状态
                    reason = (f"事件绑定状态是 {binding_state!r}，"
                              f"流程当前在 {current_state!r}")
                else:
                    matched = True
                    reason = f"送达实例 {original_instance!r} 仍在、状态相符"
            hits.append(MatchHit(
                recordId=record_id, eventId=event_id, segment=segment,
                matched=matched, deliveryClosed=delivery_closed,
                targetInstance=target_instance, reason=reason))
            if matched:
                matched_ids.append(record_id)

        reports.append(EventMatchReport(
            eventId=event_id, flowId=flow_id, hits=tuple(hits),
            matchedRecordIds=tuple(matched_ids)))

    return RegionRecordMatchReport(
        ok=True, matchId=str(match_id), authorDigest=str(package_digest or ""),
        recordCount=len(records), events=tuple(reports),
        unconfiguredEventCount=unconfigured, diagnostics=())


def report_to_json(report: RegionRecordMatchReport) -> dict[str, Any]:
    """给端口/页面的可读副本（**深复制**，改它不会反写）。"""
    import copy
    return copy.deepcopy({
        "ok": report.ok,
        "matchId": report.matchId,
        "authorDigest": report.authorDigest,
        "recordCount": report.recordCount,
        "unconfiguredEventCount": report.unconfiguredEventCount,
        "diagnostics": [dict(one) for one in report.diagnostics],
        "events": [
            {
                "eventId": one.eventId,
                "flowId": one.flowId,
                "matchedRecordIds": list(one.matchedRecordIds),
                "hits": [
                    {
                        "recordId": hit.recordId,
                        "eventId": hit.eventId,
                        "segment": hit.segment,
                        "matched": hit.matched,
                        "deliveryClosed": hit.deliveryClosed,
                        "targetInstance": hit.targetInstance,
                        "reason": hit.reason,
                    }
                    for hit in one.hits
                ],
            }
            for one in report.events
        ],
    })
