"""R175 后置73 第 5 步：运行端消费**保存的事件段配置**。

PLAN：
> 新 `build_saved_region_event_plan(compiled, event_id) -> RegionEventPlan`，
> 从 `compiled.eventIndex` **唯一事件** `segments` 取两数组，**缺失具名「尚未配置」**，
> **委托已有 `build_region_event_plan`**，**不复制 planner**。
> `RegionEventSessionManager.open` 工具 v1 增加 `payload.planSource`，
> **缺省 `experiment` 保 72**；显式 `author` **只接 `entries[{eventId}]`**，
> 该模式若夹带 `paymentInvocationIds`/`resultInvocationIds` 则**拒绝**，
> 避免客户端覆盖规则；**未知 mode 拒绝**。
> `author` 模式要求 **0.2.2** 并使用 saved builder，`setup` 仍是本次调试输入、
> 方法参数仍编译权威。`snapshot` 返回 `planSource` 用于来源标签。
"""
from __future__ import annotations

import copy
from typing import Any, Mapping

from rules_v1.runtime.region_event_plan import (
    RegionEventPlan,
    build_region_event_plan,
)
from rules_v1.domain.errors import BusinessFailure

#: 保存事件段所要求的作者包版本（候选契约）。
SEGMENTS_SCHEMA_VERSION = "0.2.2"

# **R196-83**：能承载事件段的版本集合。
#
# 0.2.3 只多出可选 `event.trigger`，事件段语义完全不变 —— 所以它同样能承载段。
# `require_segments_version` 与 `RegionEventSessionManager.open` **共用这个集合**，
# 避免"编译能过、会话却拒"的双重标准（C 实测过这个缺口）。
#
# `SEGMENTS_SCHEMA_VERSION` 仍保持 `0.2.2`：
# 它表示**既有升级入口的目标版本**，把单常量改成 0.2.3 会反过来拒掉 0.2.2。
# **R272-3**：0.2.9 **继承** 0.2.5/0.2.6 的事件段形状（见
# `compile._SUPPORTED_VERSIONS` 的说明：0.2.9 只多出 materialKind、
# map.locations、initialSetup.materials 与产物 materialIndex），
# 段语义完全不变，因此同样能承载段。
# 不加会重演注释里记的那个缺口：**编译能过、会话却被拒**。
#: 能承载**事件段**的版本（会话的 planSource: author 之门也用它）。
#: **87 / 0.2.11**：0.2.11 继承 0.2.9 的事件段能力 —— 漏掉会让
#: 「0.2.11 工程编译能过、作者会话却打不开」（实测过：报
#: planSource 'author' needs schemaVersion …; package is '0.2.11'）。
SUPPORTED_SEGMENTS_SCHEMA_VERSIONS = ("0.2.2", "0.2.3", "0.2.4", "0.2.5",
                                      "0.2.6", "0.2.9", "0.2.11", "0.2.12")


def _event_entry(compiled: Any, event_id: str) -> Mapping[str, Any]:
    """从 `compiled.eventIndex` 取**唯一**事件条目。"""
    index = getattr(compiled, "eventIndex", None)
    if index is None:
        index = (getattr(compiled, "document", None) or {}).get("eventIndex")
    if not isinstance(index, Mapping):
        raise BusinessFailure("BUSINESS-001", "compiled package has no eventIndex")
    entry = index.get(event_id)
    if entry is None:
        raise BusinessFailure("BUSINESS-001", f"unknown event {event_id}")
    if not isinstance(entry, Mapping):
        raise BusinessFailure("BUSINESS-001",
                              f"event {event_id} entry is not an object")
    return entry


def saved_segments(compiled: Any, event_id: str) -> tuple[list[str], list[str]]:
    """读出一个事件**已保存**的两段；**缺失用具名错误**，不猜排列。"""
    entry = _event_entry(compiled, event_id)
    if "segments" not in entry:
        raise BusinessFailure(
            "BUSINESS-001",
            f"event {event_id} has no saved segments yet (尚未配置)")
    segments = entry["segments"]
    if not isinstance(segments, Mapping):
        raise BusinessFailure(
            "BUSINESS-001", f"event {event_id} segments is not an object")
    out: list[list[str]] = []
    for key in ("paymentInvocationIds", "resultInvocationIds"):
        if key not in segments:
            raise BusinessFailure("BUSINESS-001",
                                  f"event {event_id} segments.{key} is missing")
        raw = segments[key]
        if not isinstance(raw, (list, tuple)):
            raise BusinessFailure("BUSINESS-001",
                                  f"event {event_id} segments.{key} must be a list")
        ids: list[str] = []
        for one in raw:
            if not isinstance(one, str) or one == "":
                raise BusinessFailure(
                    "BUSINESS-001",
                    f"event {event_id} segments.{key} has a non-string entry")
            ids.append(one)          # **原字符串、保序、保重复**
        out.append(ids)
    return out[0], out[1]


def build_saved_region_event_plan(compiled: Any, event_id: str, *,
                                  allow_no_transition: bool = False) -> RegionEventPlan:
    """用**保存的**两段构造计划；实际装配**委托**既有 planner。"""
    payment_ids, result_ids = saved_segments(compiled, event_id)
    from dataclasses import replace
    from . import wiring
    from .region_segment_execution import RegionMethodCall

    controls = [row for row in compiled.methodBindings if isinstance(row, Mapping)
                and row.get("id") in payment_ids + result_ids
                and (row.get("methodBinding") or {}).get("methodId") in wiring.FLOW_RESULT_METHODS]
    if controls:
        item = controls[0]
        key = item["id"]
        if (len(controls) != 1 or not result_ids or result_ids[-1] != key
                or key in payment_ids + result_ids[:-1] or item.get("eventId") != event_id
                or item.get("receiverBinding") != {"kind": "flow", "instanceId": "$flow"}):
            raise BusinessFailure("BUSINESS-001", "流程动作只能绑定当前流程，在结果最后执行一次")
        plan = build_region_event_plan(compiled, event_id, payment_ids, result_ids[:-1],
                                       allow_no_transition=True)
        if plan.target_state or plan.match_end_call or item.get("flowId") != plan.flow_id:
            raise BusinessFailure("BUSINESS-001", "请检查流程动作的所属事件和跳转目标")
        call = RegionMethodCall(item["methodBinding"]["methodId"], "$flow",
                                copy.deepcopy(wiring.declared_parameters(item)),
                                invocation_id=key, receiver_kind="flow")
        return replace(plan, flow_control_call=call)
    # 不复制 planner：形状校验、方法支持、目标区域检查全在既有实现里
    return build_region_event_plan(compiled, event_id, payment_ids, result_ids,
                                   allow_no_transition=allow_no_transition)


def require_segments_version(author_package: Mapping[str, Any]) -> None:
    """`author` 模式要求作者包能承载事件段（0.2.2 / 0.2.3 / 0.2.4）。"""
    version = author_package.get("schemaVersion")
    if version not in SUPPORTED_SEGMENTS_SCHEMA_VERSIONS:
        raise BusinessFailure(
            "BUSINESS-001",
            f"planSource=author needs schemaVersion "
            f"{'/'.join(SUPPORTED_SEGMENTS_SCHEMA_VERSIONS)}; "
            f"package is {version!r}")
