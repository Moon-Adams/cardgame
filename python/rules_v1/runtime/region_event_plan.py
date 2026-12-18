"""R170 后置 69：编译绑定到显式事件执行计划。

PLAN 69 的目标：
> 让后续事件调试**使用已有编译产物里的真实接收者/固定参数/末尾控制**，
> **不让调试器另造方法绑定**。
> **本片仍内部接口**；**支付/结果归属由调用方显式列表提供**，
> **作者持久化字段尚未发布，不写冻结 schema 或推断全局 `invocations` 顺序**。

PLAN 69「已核」的实际字段（我已实测确认一致）：
> `CompiledPackage.methodBindings` 保存原 `invocations`，`eventIndex` 保存原 `event`，
> `flowIndex` 含 `states`；调用包含 `flowId`/`eventId`/`receiverBinding.instanceId`/
> `methodBinding.methodId`/`parameters`，旧 `_declared_params` 按 `parameters` **映射顺序
> update 合并**。`event.binding.state` 是源定义，`control.transition` 是已有末尾跳转。
> **读实际这些字段，不用不存在的 `paymentMethods`/`segmentOrder`**。

实测到的形状：
```python
methodBindings = ({"id": "inv1", "flowId": "main", "eventId": "ev1",
                   "receiverBinding": {"instanceId": "table", "kind": "region"},
                   "methodBinding": {"methodId": "Z.ADJUST"},
                   "parameters": [{"kind": "balance"}, {"key": "gold"}, {"delta": 2}]},)
eventIndex = {"ev1": {"id": "ev1", "priority": 1, "flowId": "main",
                      "binding": {"state": "s1"}, "control": {"transition": "s2"}}}
flowIndex = {"main": {"id": "main", "states": ["s1", "s2"]}}
authorDigest = "sha256-…"
```
"""
from __future__ import annotations

import copy

from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from rules_v1.domain.errors import BusinessFailure
from rules_v1.runtime import region_method_plan
from rules_v1.runtime import wiring
from rules_v1.runtime.region_segment_execution import RegionMethodCall

__all__ = ["RegionEventPlan", "build_region_event_plan"]


@dataclass(frozen=True)
class RegionEventPlan:
    """一个**显式事件**的执行计划（R170-69①）。

    - `payment_calls` / `result_calls` 是 67 的 `RegionMethodCall` **元组**，
      **次序就是调用方给的次序**；
    - `source_state` 是**定义**（不是实例身份）——
      **实例身份不在这里生成**，70 的 item 另携精确 `source_instance`；
      **不把二者混成一个字符串**；
    - `author_digest` 记录来源编译产物，供 70 核来源。
    """
    event_id: str
    author_digest: str
    flow_id: str
    source_state: str
    target_state: str
    payment_calls: tuple[RegionMethodCall, ...]
    result_calls: tuple[RegionMethodCall, ...]
    #: **298**：末尾结束控制（`M.END`）。没有就是 `None`。
    #:
    #: 单独标出来，是因为它的语义与普通结果调用不同：普通调用**发布结果**，
    #: 而它**结束本局**（清工作、封存、写终局）。执行段要按这个区分动作。
    #: 它**仍在 `result_calls` 的末位**（执行顺序就是作者保存的顺序，不重排）。
    match_end_call: "RegionMethodCall | None" = None
    flow_control_call: "RegionMethodCall | None" = None


def _one_mapping(value: Any, what: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise BusinessFailure("BUSINESS-001", f"{what} is not a mapping")
    return value


def _find_event(compiled: Any, event_id: str) -> Mapping[str, Any]:
    """找**唯一** `eventIndex[event_id]`（PLAN 69②）。"""
    index = getattr(compiled, "eventIndex", None) or {}
    event = index.get(event_id) if isinstance(index, Mapping) else None
    if not isinstance(event, Mapping):
        raise BusinessFailure("BUSINESS-001", f"unknown event: {event_id}")
    declared_id = event.get("id")
    if declared_id is not None and declared_id != event_id:
        raise BusinessFailure(
            "BUSINESS-001",
            f"event index key {event_id} does not match its id {declared_id}")
    return event


def _declares_match_end(compiled: Any, event: Mapping[str, Any]) -> bool:
    """这个事件的**结果段末项**是不是 `M.END`。

    用事件自己声明的段判，不看调用方传入的序列：调用方可能只跑支付段
    （结果序列为空），拿它判会把"结束事件"误判成"普通事件"。
    """
    segments = event.get("segments")
    if not isinstance(segments, Mapping):
        return False
    result_ids = segments.get("resultInvocationIds")
    if not isinstance(result_ids, list) or not result_ids:
        return False
    return _method_id_of_binding(
        _binding_of(compiled, str(result_ids[-1]))) == "M.END"


def _event_flow_and_states(compiled: Any, event_id: str,
                           event: Mapping[str, Any],
                           *, allow_no_transition: bool = False) -> tuple[str, str, str]:
    """核 `flowId` / `binding.state` / `control.transition` 与 `flowIndex` 的 states。"""
    flow_id = event.get("flowId")
    if not isinstance(flow_id, str) or flow_id == "":
        raise BusinessFailure("BUSINESS-001", f"event {event_id} has no flowId")
    binding = _one_mapping(event.get("binding"), f"event {event_id} binding")
    source_state = binding.get("state")
    if not isinstance(source_state, str) or source_state == "":
        raise BusinessFailure("BUSINESS-001",
                              f"event {event_id} has no binding.state")
    control = event.get("control")
    # **298**：结算事件没有 `control` —— 它的"出口"是**结束本局**。
    # 判据用**事件自己声明的段**（末项是不是 M.END），不用调用方传的序列
    # （那里可能是空列表，会把结束事件误判成普通事件）。
    ends_match = _declares_match_end(compiled, event)
    if ends_match:
        # 结束事件：允许没有 transition；有 transition 则与编译器同样视为互斥
        transition = (control.get("transition")
                      if isinstance(control, Mapping) else None)
        if isinstance(transition, str) and transition != "":
            raise BusinessFailure(
                "BUSINESS-001",
                f"event {event_id} 既有 transition={transition} 又有 M.END；两者互斥")
        target_state = ""
    elif allow_no_transition and (control is None or control == {}):
        target_state = ""
    else:
        if not isinstance(control, Mapping):
            # PLAN 69②：**当前片只支持已有跳转控制**，缺失或其他控制明确拒绝
            raise BusinessFailure(
                "BUSINESS-001",
                f"event {event_id} has no control; only an existing transition is supported")
        target_state = control.get("transition")
        if not isinstance(target_state, str) or target_state == "":
            raise BusinessFailure(
                "BUSINESS-001",
                f"event {event_id} control has no transition; "
                "only an existing transition is supported")

    flow_index = getattr(compiled, "flowIndex", None) or {}
    flow = flow_index.get(flow_id) if isinstance(flow_index, Mapping) else None
    if not isinstance(flow, Mapping):
        raise BusinessFailure("BUSINESS-001", f"unknown flow: {flow_id}")
    states = flow.get("states") or []
    for name, value in (("source", source_state), ("target", target_state)):
        if name == "target" and value == "":
            continue          # **298**：结束事件没有目标状态
        if value not in states:
            raise BusinessFailure(
                "BUSINESS-001",
                f"event {event_id} {name} state {value} is not in flow {flow_id}")
    return flow_id, source_state, target_state



def _is_declared_card_instance(compiled: Any, instance_id: str) -> bool:
    """该 id 是不是产物 `cardIndex.instances` 里的**卡牌实例**（不是模板 id）。"""
    index = getattr(compiled, "cardIndex", None)
    if not isinstance(index, Mapping):
        return False
    instances = index.get("instances")
    if not isinstance(instances, Mapping):
        return False
    one = instances.get(instance_id)
    return isinstance(one, Mapping)

def _declared_params(binding: Mapping[str, Any]) -> dict[str, Any]:
    """按 `parameters` 的**映射顺序** `update` 合并（与 `_declared_params` 同语义）。

    PLAN 69③：**不加请求覆盖、不改 `trim`/类型强转、不加默认 `facing`** ——
    只把这几个映射按原顺序摊平；字段与数值仍由 planner 核。
    """
    # **R269-1**：读取规则只留 `wiring.declared_parameters` 一处。
    declared = wiring.declared_parameters(binding)
    # R172-COPY01：上面只做到**顶层**独立 —— `members` 这类列表和 `target` 这类嵌套映射
    # 仍然是编译产物里的**同一个对象**。改计划就会改到编译产物，而 `authorDigest` 不变。
    # 这里用标准库 `deepcopy` 让本调用持有**自己的参数树**。
    # **不做类型转换、不补默认值**；重复引用两次的话各调用各自复制一份。
    return copy.deepcopy(declared)


def _resolve_call(compiled: Any, invocation_id: str, event_id: str,
                  flow_id: str) -> RegionMethodCall:
    """把一个显式 id 解析成 `RegionMethodCall`，并核全部结构/引用/能力前提。"""
    bindings = getattr(compiled, "methodBindings", None) or ()
    matched = [item for item in bindings
               if isinstance(item, Mapping) and item.get("id") == invocation_id]
    if len(matched) == 0:
        raise BusinessFailure("BUSINESS-001",
                              f"unknown invocation: {invocation_id}")
    if len(matched) > 1:
        # PLAN 69②：「每个引用 id 在 methodBindings **恰有一个**匹配」
        raise BusinessFailure(
            "BUSINESS-001",
            f"invocation {invocation_id} matches {len(matched)} bindings, expected exactly one")
    binding = matched[0]

    if binding.get("eventId") != event_id:
        raise BusinessFailure(
            "BUSINESS-001",
            f"invocation {invocation_id} belongs to event {binding.get('eventId')}, "
            f"not {event_id}")
    if binding.get("flowId") != flow_id:
        raise BusinessFailure(
            "BUSINESS-001",
            f"invocation {invocation_id} belongs to flow {binding.get('flowId')}, "
            f"not {flow_id}")

    receiver = binding.get("receiverBinding")
    if not isinstance(receiver, Mapping):
        raise BusinessFailure("BUSINESS-001",
                              f"invocation {invocation_id} has no receiverBinding")
    instance_id = receiver.get("instanceId")
    if not isinstance(instance_id, str) or instance_id == "":
        raise BusinessFailure(
            "BUSINESS-001",
            f"invocation {invocation_id} has no receiverBinding.instanceId")

    # **R268-1**：接收者类型**从产物解析**，不靠作者自报。
    # `ReceiverBinding` 里 `kind` 是**可省**的（契约只要求 `instanceId`）；
    # 已发布样例写的是 `kind: "material"`（物料父类），而实例是牌。
    # 因此：显式给了 `kind` 就与**已解析类型**核对，省略则按解析结果放行。
    method_for_receiver = (
        (binding.get("methodBinding") or {}).get("methodId")
        if isinstance(binding.get("methodBinding"), Mapping) else None)
    card_instance_method = method_for_receiver in wiring.CARD_INSTANCE_METHODS
    declared_kind = receiver.get("kind")
    # **R269-1 回归修正**：`H.WRITE` 的 `receiverType` 是
    # `match+player+material+region+flow`，只有接收者**确实是卡牌实例**时才走卡牌分支；
    # 否则普通宿主的 `H.WRITE` 会被误判成"不是卡牌实例"而拒绝。
    if method_for_receiver in ("H.TIMER", "H.REGISTER", "T.MOVE", "T.PLACE", "T.RELOCATE", "T.MAP_FIELD", "F.STEP", "T.ROLL", "T.SET_FACE", "H.GRANT", "T.MARKER_COUNT", "T.MARKER_REMOVE", "T.REATTACH", "T.DESTROY") and compiled.schemaVersion == "0.2.12":
        return RegionMethodCall(method_for_receiver, instance_id, _declared_params(binding), invocation_id, declared_kind)
    if method_for_receiver == "T.RECYCLE" and compiled.schemaVersion == "0.2.12" and declared_kind == "material":
        return RegionMethodCall("T.RECYCLE", instance_id, _declared_params(binding), invocation_id, declared_kind)
    if card_instance_method and method_for_receiver == "H.WRITE":
        card_instance_method = (declared_kind in (None, "material", "card") and
                                _is_declared_card_instance(compiled, instance_id))
        if not card_instance_method and compiled.schemaVersion == "0.2.12":
            from .host_fields import fields, key
            params = _declared_params(binding)
            if any(key(row["target"]) == key(receiver) and row["field"] == params.get("fieldPath")
                   for row in fields(compiled).values()):
                return RegionMethodCall("H.WRITE", instance_id, params, invocation_id, declared_kind)
            raise BusinessFailure("BUSINESS-001", "此宿主没有该属性")
    if card_instance_method:
        # 卡牌实例必须在产物 `cardIndex.instances` 里；模板 id 不是实例，直接拒。
        if not _is_declared_card_instance(compiled, instance_id):
            raise BusinessFailure(
                "BUSINESS-001",
                f"invocation {invocation_id} receiver {instance_id} "
                f"is not a declared card instance")
        # 显式 kind 必须与解析结果相容：物料父类 `material` 或 `card` 都算。
        if declared_kind is not None and declared_kind not in ("card", "material"):
            raise BusinessFailure(
                "BUSINESS-001",
                f"invocation {invocation_id} receiver kind {declared_kind!r} "
                f"does not match the resolved card instance {instance_id}")
    elif (method_for_receiver in ("M.END", "M.SEAT", "M.CREATE_Z", "M.CREATE_T") and declared_kind == "match"
          and instance_id == "$match"):
        pass
    elif method_for_receiver == "P.PARTICIPATE" and declared_kind == "player":
        pass
    elif method_for_receiver in wiring.RELATION_METHODS:
        if declared_kind not in ("region", "material"):
            raise BusinessFailure("BUSINESS-001", "请选择已声明关系的区域或物料实例")
    elif method_for_receiver in wiring.PLAYER_STATE_METHODS | wiring.REGISTRATION_METHODS:
        raise BusinessFailure("BUSINESS-001", f"{method_for_receiver} 的接收者无效")
    elif declared_kind is not None and declared_kind != "region":
        raise BusinessFailure(
            "BUSINESS-001",
            f"invocation {invocation_id} receiver is {declared_kind!r}, "
            f"method {method_for_receiver} needs a region receiver")

    method = binding.get("methodBinding")
    if not isinstance(method, Mapping):
        raise BusinessFailure("BUSINESS-001",
                              f"invocation {invocation_id} has no methodBinding")
    method_id = method.get("methodId")
    if (method_id not in region_method_plan.SUPPORTED_METHODS
            and method_id not in wiring.CARD_INSTANCE_METHODS
            and method_id not in wiring.REGISTRATION_METHODS
            and method_id not in wiring.PLAYER_STATE_METHODS
            and method_id not in wiring.RELATION_METHODS
            # **298**：`M.END` 不是区域方法，但它已登记为可执行
            and not (method_id == "M.END" and wiring.is_executable("M.END"))):
        raise BusinessFailure(
            "BUSINESS-001",
            f"method {method_id} of invocation {invocation_id} is not supported by the "
            "region segment entry")

    # **R270-1**：来源用**已匹配的** `binding.id`（产物里的可信标识），
    # 不是作者参数里的任何字段。人工显式调用没有绑定来源时 `invocation_id` 为 None。
    source_id = binding.get("id")
    return RegionMethodCall(method_id=str(method_id), receiver_id=instance_id,
                            params=_declared_params(binding),
                            **({"receiver_kind": declared_kind}
                               if method_id in wiring.RELATION_METHODS else {}),
                            invocation_id=(source_id
                                           if isinstance(source_id, str) else None))


def _binding_of(compiled: Any, invocation_id: str) -> Mapping[str, Any] | None:
    """按 id 找**那一条**方法绑定（与 `_resolve_call` 同一个来源：`methodBindings`）。

    先前这里写成了 `compiled.invocationIndex` —— 那个属性不存在，于是恒为空、
    "是不是 M.END"永远判 False。真实来源只有 `methodBindings` 这一处。
    """
    bindings = getattr(compiled, "methodBindings", None) or ()
    for item in bindings:
        if isinstance(item, Mapping) and item.get("id") == invocation_id:
            return item
    return None


def _method_id_of_binding(binding: Mapping[str, Any] | None) -> str:
    if not isinstance(binding, Mapping):
        return ""
    method = binding.get("methodBinding")
    return str(method.get("methodId") or "") if isinstance(method, Mapping) else ""


def _invocation_method_id(compiled: Any, call: RegionMethodCall) -> str:
    """这条调用绑的是什么方法（从**真实**绑定表读）。"""
    return _method_id_of_binding(
        _binding_of(compiled, getattr(call, "invocation_id", "")))


def build_region_event_plan(
    compiled: Any,
    event_id: str,
    payment_invocation_ids: Sequence[str],
    result_invocation_ids: Sequence[str],
    *,
    allow_no_transition: bool = False,
) -> RegionEventPlan:
    """用一个**真实编译产物**和一个**显式事件**构造执行计划。

    - 参数是**明确序列**，**不收全局默认排序**；**空列表合法**；
    - **列表次序原样保留**；同一 id 在列表**重复表示两次显式调用** ——
      **不擅自去重、不改变顺序**；
    - **所有结构/引用/能力检查先于返回**（未返回则不能开始支付）；
    - **区域实例是否当前存在由 66 运行时校验**，
      **不能拿 `definitionIndex` 冒充实例**。
    """
    event = _find_event(compiled, event_id)
    flow_id, source_state, target_state = _event_flow_and_states(
        compiled, event_id, event, allow_no_transition=allow_no_transition)

    payment_calls = tuple(
        _resolve_call(compiled, str(inv_id), event_id, flow_id)
        for inv_id in payment_invocation_ids)
    result_calls = tuple(
        _resolve_call(compiled, str(inv_id), event_id, flow_id)
        for inv_id in result_invocation_ids)

    # **298**：区分普通结果调用与**末尾结束控制**。
    #
    # 判据用方法 id（`M.END`）而不是"最后一条"：作者可能把一个普通调用放在
    # 末位，那时它**不是**结束控制。两条规则分开：
    # - 有 `M.END` 就必须是**末项**（与编译器同一条，独立入口也要判）；
    # - 末项不是 `M.END` 就照旧只是普通结果调用。
    match_end_call = None
    end_positions = [index for index, call in enumerate(result_calls)
                     if _invocation_method_id(compiled, call) == "M.END"]
    if len(end_positions) > 1:
        raise BusinessFailure(
            "BUSINESS-001",
            f"event {event_id} 的结果段有 {len(end_positions)} 个 M.END；"
            "一轮结束只能有一个末尾结束控制")
    if end_positions:
        position = end_positions[0]
        if position != len(result_calls) - 1:
            raise BusinessFailure(
                "BUSINESS-001",
                f"event {event_id} 的 M.END 是结果段第 {position} 项，不是末项"
                f"（末项是 {result_calls[-1].invocation_id}）")
        match_end_call = result_calls[position]
    # 支付段不许出现结束控制（与编译器同一条）
    for index, call in enumerate(payment_calls):
        if _invocation_method_id(compiled, call) == "M.END":
            raise BusinessFailure(
                "BUSINESS-001",
                f"event {event_id} 的支付段第 {index} 项是 M.END；"
                "结束本局属于结果段，且必须是末项")

    digest = getattr(compiled, "authorDigest", None)
    return RegionEventPlan(
        event_id=event_id,
        author_digest="" if digest is None else str(digest),
        flow_id=flow_id,
        source_state=source_state,
        target_state=target_state,
        payment_calls=payment_calls,
        result_calls=result_calls,
        match_end_call=match_end_call,
    )
