"""Segment-local flow and input controls for the active execution path."""
from __future__ import annotations

from collections.abc import Mapping
from copy import copy, deepcopy
from dataclasses import dataclass, field, replace
from typing import Any, NoReturn

from rules_v1.domain.errors import BusinessFailure

FLOW_PARAMETERS = {
    "F.ENTER": {"stateId"},
    "F.TRANSITION": {"targetState"},
    "F.START_CHILD": {"childFlow", "params"},
    "F.FINISH": set(),
    "F.INPUT": {"invocationSpecId", "params"},
    "F.LOCK": {"batchId"},
}
FLOW_METHODS = frozenset(FLOW_PARAMETERS)


@dataclass(frozen=True)
class FlowExecution:
    definition: str
    instance: str
    parent: str | None
    params: Mapping[str, Any] = field(default_factory=dict)
    paused_input: tuple | None = None


@dataclass(frozen=True)
class FlowControls:
    active: tuple[FlowExecution, ...] = ()
    sequence: int = 0
    batch_sequence: int = 0
    root_finished: bool = False
    input_locks: frozenset[str] = frozenset()
    input_openings: frozenset[str] = frozenset()


def fail(message: str) -> NoReturn:
    raise BusinessFailure("BUSINESS-001", message)


def input_snapshot(runtime: Any) -> tuple:
    return (runtime.input_round, runtime.input_binding, runtime.input_sealed, runtime.sealed_values)


def restore_input(runtime: Any, snapshot: tuple | None) -> None:
    if snapshot is None:
        runtime.input_round, runtime.input_binding, runtime.input_sealed, runtime.sealed_values = (
            None, None, False, {})
    else:
        runtime.input_round, runtime.input_binding, runtime.input_sealed, runtime.sealed_values = snapshot


def stage_flow_runtime(runtime: Any) -> Any:
    staged = copy(runtime)
    staged.restore_flow_control(runtime.snapshot_flow_control())
    source = runtime.rng
    staged.rng = deepcopy(source) if callable(getattr(source, "getstate", None)) else source
    staged.draw_records = list(runtime.draw_records)
    staged.observer_state = deepcopy(runtime.observer_state)
    staged.input_history = list(runtime.input_history)
    return staged


def publish_flow_runtime(runtime: Any, staged: Any, *,
                         committed_revision: int | None = None) -> None:
    if staged.rng is not runtime.rng:
        runtime.rng.setstate(staged.rng.getstate())
    if committed_revision is not None:
        previous_count = len(runtime.draw_records)
        staged.draw_records[previous_count:] = [
            {**record, "revision": committed_revision}
            for record in staged.draw_records[previous_count:]
        ]
    runtime.draw_records = staged.draw_records
    runtime.observer_state = staged.observer_state
    runtime.input_history = staged.input_history
    runtime.state = staged.state
    runtime.restore_flow_control(staged.snapshot_flow_control())


def register_flow(runtime: Any, definition: str, params: Mapping | None = None) -> FlowExecution:
    controls = runtime._flow_controls
    sequence = controls.sequence + 1
    parent = controls.active[-1].instance if controls.active else None
    flow = FlowExecution(definition, f"{runtime.state.match_id}:flow:{sequence}", parent,
                         deepcopy(dict(params or {})))
    runtime._flow_controls = replace(controls, active=(*controls.active, flow), sequence=sequence)
    return flow


def _drop_input(runtime: Any, source_instance: str) -> None:
    if (runtime.input_binding or {}).get("instanceId") == source_instance:
        restore_input(runtime, None)
    controls = runtime._flow_controls
    runtime._flow_controls = replace(
        controls, input_locks=controls.input_locks - {source_instance},
        input_openings=controls.input_openings - {source_instance})


def _begin_child(runtime: Any, flow: FlowExecution, params: Mapping) -> dict:
    child = params.get("childFlow")
    args = params.get("params", {})
    if not isinstance(child, str) or not isinstance(args, Mapping):
        fail("子流程需要已声明的流程标识和参数对象")
    definition = (runtime.compiled.flowIndex or {}).get(child)
    states = (definition or {}).get("states") or ()
    if not states or child in runtime.flow_states:
        fail("子流程须有实状态入口，且其定义当前没有存活实例")
    paused = replace(flow, paused_input=input_snapshot(runtime))
    controls = runtime._flow_controls
    runtime._flow_controls = replace(controls, active=(*controls.active[:-1], paused))
    restore_input(runtime, None)
    child_flow = register_flow(runtime, child, args)
    runtime.flow_states[child] = states[0]
    instance = runtime._mint_instance(child)
    return {"childFlowId": child, "childFlowInstanceId": child_flow.instance,
            "targetState": states[0], "targetInstance": instance}


def _finish(runtime: Any, flow: FlowExecution, source_instance: str) -> dict:
    _drop_input(runtime, source_instance)
    del runtime.flow_states[flow.definition]
    del runtime.flow_instance_ids[flow.definition]
    controls = runtime._flow_controls
    active = controls.active[:-1]
    if not active:
        runtime._flow_controls = replace(controls, active=(), root_finished=True)
        return {"finishedFlowInstanceId": flow.instance}
    parent = active[-1]
    restore_input(runtime, parent.paused_input)
    runtime._flow_controls = replace(controls, active=(*active[:-1], replace(parent, paused_input=None)))
    return {"finishedFlowInstanceId": flow.instance, "resumedFlowId": parent.definition,
            "resumedFlowInstanceId": parent.instance,
            "targetState": runtime.flow_states[parent.definition],
            "targetInstance": runtime.flow_instance(parent.definition)}


def _open_input(runtime: Any, flow: FlowExecution, source_instance: str, params: Mapping) -> dict:
    invocation_id = params.get("invocationSpecId")
    payload = params.get("params", {})
    invocation = runtime._find_invocation(invocation_id) if isinstance(invocation_id, str) else None
    event = (runtime.compiled.eventIndex or {}).get(invocation.get("eventId")) if invocation else None
    state = runtime.flow_states[flow.definition]
    if (not invocation or invocation.get("flowId") != flow.definition or not event
            or (event.get("binding") or {}).get("state") != state
            or runtime.is_flow_start_event(invocation.get("eventId"))):
        fail("开放输入需要指向当前实状态的普通调用")
    if not isinstance(payload, Mapping) or not runtime._input_declaration(flow.definition, state):
        fail("开放输入需要参数对象和当前实状态的输入轮声明")
    declared = runtime._declared_params(invocation)
    if any(key not in declared or declared[key] != value for key, value in payload.items()):
        fail("开放输入的参数须与调用固定参数一致")
    binding = runtime.input_binding or {}
    round_ = runtime.input_round
    if binding.get("instanceId") == source_instance and round_ is not None and not round_.locked:
        fail("当前实状态已有开放输入批次")
    controls = runtime._flow_controls
    sequence = controls.batch_sequence + 1
    runtime._flow_controls = replace(
        controls, batch_sequence=sequence, input_openings=controls.input_openings | {source_instance},
        input_locks=controls.input_locks - {source_instance})
    batch = runtime.bind_input_round(flow.definition, sequence=sequence)
    if batch is None:
        fail("当前实状态无法建立输入批次")
    runtime.input_binding = {
        **runtime.input_binding, "invocationSpecId": invocation_id, "params": deepcopy(dict(payload)),
    }
    return {"batchId": batch.round_id, "invocationSpecId": invocation_id}


def _lock_input(runtime: Any, flow: FlowExecution, source_instance: str, params: Mapping) -> dict:
    binding = runtime.input_binding or {}
    round_ = runtime.input_round
    batch_id = params.get("batchId")
    if (not isinstance(batch_id, str) or binding.get("roundId") != batch_id
            or binding.get("instanceId") != source_instance or round_ is None):
        fail("当前实状态没有匹配的输入批次")
    if round_.locked or not round_.is_complete():
        fail("输入批次已经锁定或尚未收齐")
    runtime.input_round = deepcopy(round_)
    runtime.seal_input_round()
    if not runtime.input_sealed:
        fail("输入资格复核失败，不能锁定该批次")
    controls = runtime._flow_controls
    runtime._flow_controls = replace(controls, input_locks=controls.input_locks | {source_instance})
    return {"batchId": batch_id, "roundGeneration": runtime.input_round.view_generation}


def apply_flow_control(runtime: Any, method_id: str, flow_id: str,
                       source_instance: str, params: Mapping) -> dict:
    """Validate and plan on a copy, then install once under the caller's segment boundary."""
    if (method_id not in FLOW_METHODS or not isinstance(params, Mapping)
            or set(params) - FLOW_PARAMETERS[method_id]):
        fail("未知流程方法或参数形状不合法")
    if (getattr(runtime.state, "lifecycle", None) != "active"
            or not runtime.is_active_flow(flow_id)
            or not source_instance or runtime.flow_instance(flow_id) != source_instance):
        fail("流程或源实状态实例已经失效")
    if runtime.flow_start is not None:
        progress = runtime.flow_start_progress
        if progress is None or progress.phase != "ready":
            fail("流程开局尚未完成")

    staged = stage_flow_runtime(runtime)
    controls = staged._flow_controls
    flow = controls.active[-1] if controls.active else register_flow(staged, flow_id)
    source_state = staged.flow_states[flow_id]
    if method_id in ("F.ENTER", "F.TRANSITION"):
        key = "stateId" if method_id == "F.ENTER" else "targetState"
        target = params.get(key)
        states = (staged.compiled.flowIndex.get(flow_id) or {}).get("states") or ()
        if not isinstance(target, str) or target not in states:
            fail("目标必须是该流程内的实状态")
        instance = staged.enter_state(flow_id, target)
        _drop_input(staged, source_instance)
        detail = {"targetState": target, "targetInstance": instance}
    elif method_id == "F.START_CHILD":
        detail = _begin_child(staged, flow, params)
    elif method_id == "F.FINISH":
        detail = _finish(staged, flow, source_instance)
    elif method_id == "F.INPUT":
        detail = _open_input(staged, flow, source_instance, params)
    else:
        detail = _lock_input(staged, flow, source_instance, params)

    publish_flow_runtime(runtime, staged)
    return {"methodId": method_id, "flowId": flow_id, "flowInstanceId": flow.instance,
            "sourceState": source_state, "sourceInstance": source_instance, **detail}
