"""Run a validated formal action on the host's unpublished match candidate."""
from __future__ import annotations

from ..runtime import turn_policy

from dataclasses import replace
from types import SimpleNamespace
from uuid import uuid4

from ..domain.errors import BusinessFailure, ExecutionError
from ..model.identity import ObjectRef
from ..runtime import board_movement, response_windows
from .player_schedule import settle_pending
from ..runtime.argument_sources import bind_plan
from ..runtime.event_condition import preview_runtime_event_condition
from ..runtime.host_lifecycle import synchronize
from ..runtime.match_runtime import InvocationRequest
from ..runtime.region_event_debug import RegionEventDebugPort, RegionEventItem
from ..runtime.saved_region_event_plan import build_saved_region_event_plan
from .player_actions import SeatAction
from .player_input import parse_arguments, submit_input
from .player_opening import advance_to_wait, waiting_cursor
from .player_service import ActiveMatch, PlayerServiceError


class PlayerExecutionError(PlayerServiceError):
    """A failed command whose already committed stages must be journalled."""

    def __init__(self, error: PlayerServiceError, receipt_ref: str) -> None:
        super().__init__(error.code, error.path, error.message)
        self.commit_required = True
        self.receipt_ref = receipt_ref


def _failed() -> PlayerServiceError:
    return PlayerServiceError("EXECUTION_FAILED", "/actionId", "动作未能执行完成")


def _port(runtime):
    return RegionEventDebugPort.attach(runtime, runtime.responses.get("formalPending", ()))


def _save_pending(runtime, port):
    if port.queue.pending:
        runtime.responses["formalPending"] = tuple(port.item(key) for key in port.queue.pending)
    else:
        runtime.responses.pop("formalPending", None)


def _advance(match, flow_id):
    runtime = match.runtime
    settle_pending(runtime)
    if row := response_windows.pending(runtime):
        match.cursor = waiting_cursor(runtime, row["child"], uuid4().hex)
    else:
        match.cursor = advance_to_wait(runtime, flow_id)


def _step(runtime, port, *, cancellation_allowed=False):
    trace = port.step()
    _save_pending(runtime, port)
    if trace.phase == "completed":
        return
    if trace.phase == "held" and response_windows.pending(runtime):
        return
    if cancellation_allowed and runtime.responses.get("released", {}).get(trace.instance_id) == "cancel":
        return
    raise _failed()


def _invocation(match, seat, action, values, request_id):
    runtime = match.runtime
    context = action.runtime_context
    request = InvocationRequest(
        requestId=request_id, matchId=match.match_id, stateInstance=context["stateInstance"],
        invocationSpecId=action.invocation_spec_id, batchId=context.get("batchId"),
        inputVersion=context["inputVersion"], viewGeneration=context["viewGeneration"],
        params=values, roundId=context.get("roundId"), roundGeneration=context.get("roundGeneration"),
        playerId=seat.instanceId,
    )
    if not response_windows.rule(runtime, action.event_id):
        if runtime.submit_invocation(request).status != "accepted":
            raise _failed()
    else:
        port = _port(runtime)
        if runtime.defer_action(port, request).status != "accepted":
            raise _failed()
        _step(runtime, port)
    _advance(match, action.flow_id)


def _settlement_plan(runtime, action, actor):
    flow = action.flow_id
    leaf = runtime.flow_states[flow]
    events = ([action.event_id] if action.event_id else
              [key for key, event in runtime.compiled.eventIndex.items()
               if event.get("flowId") == flow and (event.get("binding") or {}).get("state") == leaf
               and not runtime.is_flow_start_event(key) and not event.get("trigger")])
    plans = []
    for event_id in events:
        condition = preview_runtime_event_condition(runtime, event_id)["outcome"]
        if condition["kind"] not in ("not_configured", "candidate"):
            continue
        plan = build_saved_region_event_plan(runtime.compiled, event_id, allow_no_transition=True)
        if not plan.target_state and not plan.flow_control_call and not plan.match_end_call and condition["target"]:
            plan = replace(plan, target_state=condition["target"])
        plans.append(plan)
    if len(plans) != 1:
        raise PlayerServiceError("ROUND_RESULT_UNAVAILABLE", "/actionId", "找不到唯一可执行的本轮结算")
    return bind_plan(runtime, plans[0], actor)


def _input(match, seat, action, values, choices, request_id):
    runtime = match.runtime
    batch = runtime.input_round
    from .player_opening import private_rotation
    role = private_rotation(runtime)
    if action.kind != "pass-seat":
        submit_input(match, seat, action, values, choices, request_id)
    if role:
        runtime.input_binding["visited"] = runtime.input_binding.get("visited", 0) + 1
    # A collected input changes the committed view even before any segment executes.
    runtime.revision += 1
    if role and runtime.input_binding["visited"] < len(match.cursor.eligible_players):
        return
    if not batch.is_complete():
        match.cursor = waiting_cursor(runtime, action.flow_id, uuid4().hex)
        return
    runtime.seal_input_round()
    if not batch.locked:
        match.cursor = waiting_cursor(runtime, action.flow_id, uuid4().hex)
        return
    source = action.runtime_context["sourceInstance"]
    if runtime.flow_instance(action.flow_id) == source and not runtime.responses.get("formalPending"):
        if role:
            action = replace(action, event_id=role["eventId"])
        plan = _settlement_plan(runtime, action, seat.instanceId)
        occurrence_id = f"{match.match_id}:input:{request_id}"
        item = RegionEventItem(occurrence_id, match.match_id, source, plan, actor_id=seat.instanceId)
        _step(runtime, RegionEventDebugPort.attach(runtime, (item,)))
    _advance(match, action.flow_id)


def _respond(match, seat, action, values):
    runtime = match.runtime
    current = response_windows.pending(runtime)
    if not current:
        raise _failed()
    parent = current["parent"]
    actors = [player for player in current["players"]
              if runtime.state.participation.get(player, "playing") == "playing"]
    port = _port(runtime)
    session = SimpleNamespace(runtime=runtime, port=port, schedule=None)
    request = {"windowId": action.window_id, "player": seat.instanceId, "eventId": values["eventId"]}
    response_windows.command(session, "submit", request)
    if not response_windows.ready(current, actors):
        _advance(match, parent)
        return
    response_windows.command(session, "resolve", request)
    if response_windows.pending(runtime):
        raise _failed()
    if port.queue.pending:
        _step(runtime, port, cancellation_allowed=True)
    else:
        _save_pending(runtime, port)
    _advance(match, parent)


def _hold_failure(match, request_id, receipt_ref):
    runtime = match.runtime
    flow = runtime._entry_flow_id() or match.cursor.flow_id
    runtime.responses["formalFailure"] = {
        "flowId": flow, "stateId": runtime.flow_states.get(flow, ""),
        "stateInstance": runtime.flow_instance(flow) or "", "requestId": request_id,
        "receiptRef": receipt_ref,
    }
    match.cursor = waiting_cursor(runtime, flow, uuid4().hex)


def execute_action(match: ActiveMatch, seat: ObjectRef, action: SeatAction,
                   arguments: dict, request_id: str) -> None:
    """Apply an already authorized action. The caller owns publication and retries."""
    runtime = match.runtime
    if action.runtime_context["inputVersion"] != runtime.revision or action.window_id != match.cursor.window_id:
        raise PlayerServiceError("STALE_VIEW", "/windowId", "当前操作窗口已更新")
    values, choices = parse_arguments(runtime, seat, action, arguments)
    revision, recorded = runtime.revision, len(runtime.region_records)
    try:
        if action.kind == "invocation":
            _invocation(match, seat, action, values, request_id)
        elif action.kind in ("input", "observer-input", "pass-seat"):
            _input(match, seat, action, values, choices, request_id)
        elif action.kind == "policy":
            turn_policy.apply(runtime, turn_policy.rule(runtime, action.flow_id), seat.instanceId,
                              action.invocation_spec_id, values, request_id)
            _advance(match, action.flow_id)
        elif action.kind == "retry-end":
            from .player_results import finish_pending
            finish_pending(runtime, retry=True)
            match.cursor = waiting_cursor(runtime, action.flow_id, uuid4().hex)
        elif action.kind == "step":
            runtime.state = board_movement.advance_piece(runtime, action.runtime_context["piece"])
            runtime.revision += 1
            _advance(match, action.flow_id)
        elif action.kind == "event":
            plan = _settlement_plan(runtime, action, seat.instanceId)
            item = RegionEventItem(f"{match.match_id}:event:{request_id}", match.match_id,
                                   action.runtime_context["sourceInstance"], plan, actor_id=seat.instanceId)
            _step(runtime, RegionEventDebugPort.attach(runtime, (item,)))
            _advance(match, action.flow_id)
        elif action.kind == "response":
            _respond(match, seat, action, values)
        else:
            raise _failed()
        if runtime.revision == revision:
            runtime.revision += 1
        synchronize(runtime)
    except (BusinessFailure, ExecutionError, PlayerServiceError) as exc:
        error = exc if isinstance(exc, PlayerServiceError) else _failed()
        if len(runtime.region_records) > recorded:
            receipt = runtime.submission_results.get(request_id) or runtime.receipts.get(request_id)
            receipt_ref = receipt.executionRef if receipt and receipt.executionRef else f"exec-{request_id}"
            _hold_failure(match, request_id, receipt_ref)
            synchronize(runtime)
            raise PlayerExecutionError(error, receipt_ref) from exc
        if error is exc:
            raise
        raise error from exc
