"""Start configured runtime work and locate the first formal player window."""
from __future__ import annotations

from ..runtime import turn_policy

from dataclasses import dataclass
from uuid import uuid4

from ..domain.errors import BusinessFailure
from ..model import expression
from ..runtime.card_cycle import start_cycle
from ..runtime.input_collection import role_phase
from ..runtime.exit_eval import Snapshot, evaluate_exits
from ..runtime.match_runtime import MatchRuntime
from ..runtime.region_occurrence import RegionRecordContext
from ..runtime.region_scheduler import limit_of
from ..runtime.region_segment_execution import RegionFlowControl, execute_region_segments
from ..runtime.response_windows import pending, ready, rule as response_rule
from ..runtime.saved_region_event_plan import build_saved_region_event_plan


@dataclass(frozen=True)
class PlayerCursor:
    phase: str
    flow_id: str
    state_id: str
    source_instance: str
    window_id: str
    eligible_players: tuple[str, ...]
    handoff_id: str


def _failure(message: str) -> BusinessFailure:
    return BusinessFailure("BUSINESS-001", message)


def _bound_events(runtime: MatchRuntime, flow_id: str, state_id: str):
    for event_id, event in (runtime.compiled.eventIndex or {}).items():
        if (event.get("flowId") == flow_id and (event.get("binding") or {}).get("state") == state_id
                and not runtime.is_flow_start_event(event_id) and not event.get("trigger")):
            yield event_id, event


def _condition_allows(runtime: MatchRuntime, event: dict) -> bool:
    condition = event.get("condition")
    if not condition:
        return True
    graph = expression.from_dict(condition["graph"])
    outcome = evaluate_exits(graph, Snapshot(values=runtime.condition_values()))
    if outcome.kind not in ("candidate", "hold"):
        raise _failure("开局事件条件未能完成求值")
    return outcome.kind == "candidate"


def _run_automatic(runtime: MatchRuntime, event_id: str, flow_id: str,
                   instance_id: str, attempt: int) -> None:
    if response_rule(runtime, event_id):
        raise _failure("自动开局事件需要响应窗口")
    plan = build_saved_region_event_plan(runtime.compiled, event_id, allow_no_transition=True)
    action = plan.flow_control_call
    control = None
    if action:
        control = RegionFlowControl(flow_id, instance_id, "", action)
    elif plan.target_state and not plan.match_end_call:
        control = RegionFlowControl(flow_id, instance_id, plan.target_state)
    context = RegionRecordContext(
        runtime.state.match_id, plan.author_digest,
        f"{runtime.state.match_id}:opening:{instance_id}:{attempt}", event_id, flow_id, instance_id,
    )
    result = execute_region_segments(
        runtime, plan.payment_calls, tuple(call for call in plan.result_calls if call.method_id != "M.END"),
        result_control=control,
        match_end_call=plan.match_end_call, record_context=context,
    )
    if result.diagnostic:
        raise _failure(result.diagnostic["reason"])


def private_rotation(runtime):
    """Free-role stages use one visit per seat. Legacy fixed stages retain actor-only turns."""
    phase = role_phase(runtime)
    if phase and phase["profile"].get("version") == "free-roles/1":
        return phase
    return None


def eligible_actors(runtime: MatchRuntime, flow_id: str) -> tuple[str, ...]:
    if turn_policy.rule(runtime, flow_id):
        actor = turn_policy.actor(runtime)
        return (actor,) if runtime.can_accept_flow_input(flow_id, actor) else ()
    from ..runtime import movement_turn
    rule = movement_turn.rule(runtime, flow_id, runtime.flow_states.get(flow_id))
    actors = (movement_turn.current(runtime.state, rule),) if rule else runtime.state.players
    return tuple(player for player in actors if runtime.can_accept_flow_input(flow_id, player))


def _idle(runtime, flow_id):
    state = runtime.flow_states.get(flow_id)
    if not state or not runtime.is_active_flow(flow_id):
        return False
    return (not turn_policy.rule(runtime, flow_id) and not any(_bound_events(runtime, flow_id, state))
            and not runtime._input_declaration(flow_id, state))


def waiting_cursor(runtime: MatchRuntime, flow_id: str, handoff_id: str) -> PlayerCursor:
    """Derive both live and resumed handoffs from the committed flow and input round."""
    if failure := runtime.responses.get("formalFailure"):
        source = runtime.flow_instance(flow_id) or ""
        state = runtime.flow_states.get(flow_id, "")
        if (failure["flowId"] != flow_id or failure["stateId"] != state
                or failure["stateInstance"] != source or not failure["receiptRef"]):
            raise _failure("结果失败记录与流程状态不一致")
        return PlayerCursor("idle", flow_id, state, source, f"{runtime.state.match_id}:{source}:idle",
                            tuple(runtime.state.players), handoff_id)
    if response := pending(runtime):
        players = tuple(p for p in response["players"]
                        if runtime.state.participation.get(p, "playing") == "playing")
        if (response["phase"] != "collect" or ready(response, players)
                or flow_id != response["child"] or runtime.flow_instance(flow_id) != response["childInstance"]
                or runtime.flow_instance(response["parent"]) != response["sourceInstance"]):
            raise _failure("响应窗口已过期")
        return PlayerCursor("response", flow_id, runtime.flow_states[flow_id], response["childInstance"],
                            response["windowId"], players, handoff_id)
    if runtime.state.lifecycle == "ended":
        phase, players = "ended", tuple(runtime.state.players)
    elif _idle(runtime, flow_id):
        phase, players = "idle", tuple(runtime.state.players)
    else:
        players = eligible_actors(runtime, flow_id)
        phase = "action"
        # Plain input rounds also wait for people even without a collection binding.
        batch = runtime.input_round
        if batch is not None and not runtime.input_sealed:
            binding = runtime.input_binding or {}
            if (binding.get("flowId") != flow_id or binding.get("instanceId") != runtime.flow_instance(flow_id)
                    or binding.get("stateId") != runtime.flow_states[flow_id] or binding.get("roundId") != batch.round_id):
                raise _failure("当前输入轮与流程状态不一致")
            phase = "input"
            phase_rule = private_rotation(runtime)
            if phase_rule:
                # A whole-table handoff order must not identify a secret actor.
                players = tuple(phase_rule["profile"]["seats"])
            else:
                players = tuple(player for player in batch.eligible_players() if player in players)
            if batch.locked or (batch.is_complete() and not phase_rule):
                raise _failure("输入轮已经结束")
        if not players:
            raise _failure("当前没有可接手的参与者")
    source = runtime.flow_instance(flow_id) or ""
    state = runtime.flow_states.get(flow_id, "")
    window = runtime.input_round.round_id if phase == "input" else f"{runtime.state.match_id}:{source}:{phase}"
    if phase == "action" and (runtime.state.movement_data.get("turn") or turn_policy.rule(runtime, flow_id)):
        window += f":{runtime.revision}"
    return PlayerCursor(phase, flow_id, state, source, window, players, handoff_id)


def open_player_runtime(runtime: MatchRuntime, entry_flow_id: str) -> PlayerCursor:
    progress = runtime.start_flow(f"{runtime.state.match_id}:start")
    if progress.phase not in ("ready", "ended"):
        raise _failure(progress.diagnostic or "配置的开局尚未完成")
    if progress.phase == "ready":
        start_cycle(runtime, entry_flow_id)

    return advance_to_wait(runtime, entry_flow_id, opening=True)


def advance_to_wait(runtime: MatchRuntime, flow_id: str, *, opening: bool = False) -> PlayerCursor:
    """Resume dispatch from the current state without replaying opening work."""
    budget = limit_of(runtime.compiled)
    rules = {row["id"]: row for row in runtime.flow_start["states"]}
    for attempt in range(budget + 1):
        if runtime.state.lifecycle == "ended":
            from .player_results import finish_pending
            finish_pending(runtime)
            return waiting_cursor(runtime, flow_id, uuid4().hex)
        stack = runtime.snapshot_flow_control()[3].active
        if stack:
            flow_id = stack[-1].definition
        state_id = runtime.flow_states.get(flow_id)
        source = runtime.flow_instance(flow_id)
        if not state_id or not source or not runtime.is_active_flow(flow_id):
            raise _failure("开局后没有可用的流程状态")

        if policy := turn_policy.rule(runtime, flow_id):
            turn_policy.enter(runtime, policy)
            return waiting_cursor(runtime, flow_id, uuid4().hex)
        if not opening and _idle(runtime, flow_id):
            return waiting_cursor(runtime, flow_id, uuid4().hex)
        players = eligible_actors(runtime, flow_id)
        events = tuple(_bound_events(runtime, flow_id, state_id))
        if players:
            batch = runtime.input_round if runtime.awaits_input_lock() else runtime.bind_input_round(flow_id)
            if batch and (phase := private_rotation(runtime)):
                # No target means no protection decision. The author debugger can
                # still inspect the unsimplified input round before it is sealed.
                if phase.get("effect") == "protect" and runtime.state.role_data.get("pendingElimination") is None:
                    from dataclasses import replace
                    batch.participants = {key: replace(part, eligible=False)
                                          for key, part in batch.participants.items()}
                    runtime.input_binding["participantRefs"] = ()
                if not batch.eligible_players():
                    runtime.seal_input_round()
                    if not batch.locked or attempt >= budget:
                        raise _failure("空行动轮未能锁定")
                    _run_automatic(runtime, phase["eventId"], flow_id, source, attempt + 1)
                    continue
            if batch or events:
                return waiting_cursor(runtime, flow_id, uuid4().hex)
            raise _failure("开局状态没有可由玩家操作的事件")

        leaf = rules.get(state_id, {}) if flow_id == runtime.flow_start["flowId"] else {}
        if leaf.get("input") != "locked" or leaf.get("actors"):
            raise _failure("开局状态没有可接手的席位")
        candidates = [event_id for event_id, event in events if _condition_allows(runtime, event)]
        if len(candidates) != 1:
            raise _failure("锁定的开局状态需要唯一可自动执行的事件")
        if attempt >= budget:
            raise _failure("开局自动处理达到步数上限")
        _run_automatic(runtime, candidates[0], flow_id, source, attempt + 1)
        if (runtime.state.lifecycle != "ended" and not runtime.awaits_input_lock()
                and runtime.is_active_flow(flow_id) and runtime.flow_instance(flow_id) == source):
            raise _failure("自动开局事件没有进入下一流程状态")

    raise _failure("开局自动处理达到步数上限")
