"""Run the LG1 derived-event scheduler on an unpublished formal match candidate."""
from __future__ import annotations

from copy import deepcopy
from types import SimpleNamespace

from ..domain.errors import BusinessFailure
from ..runtime import board_movement, host_lifecycle, quota_resolution, region_checkpoint, region_scheduler
from ..runtime.region_event_debug import RegionEventDebugPort, RegionEventItem
from ..runtime.region_event_install import append_items, sync_status
from ..runtime.response_windows import pending

_SCHEDULE = "formalSchedule"
_PENDING = "formalPending"


def _fail(message):
    return BusinessFailure("BUSINESS-001", message)


def _round_instances(runtime):
    binding = runtime.input_binding or {}
    flow = binding.get("flowId")
    leaf = binding.get("stateId")
    batch = runtime.input_round
    if (not batch or not flow or not leaf or batch.round_id != binding.get("roundId")
            or runtime.flow_instance(flow) != binding.get("instanceId")
            or runtime.flow_states.get(flow) != leaf):
        return ()
    key = (runtime._input_declaration(flow, leaf) or {}).get("id")
    return (((flow, key), batch.round_id),) if key else ()


def _flow_lifetimes(runtime):
    return tuple((flow.definition, flow.instance) for flow in runtime._flow_controls.active) or None


class _Dispatch:
    """The scheduler's checkpoint and arbitration callbacks for one match."""

    plan_source = "author"
    closed = False

    def __init__(self, runtime):
        self.runtime = runtime
        self.match_id = runtime.state.match_id
        self.session_id = f"player:{self.match_id}"
        self.port = RegionEventDebugPort.attach(runtime, runtime.responses.get(_PENDING, ()))
        saved = runtime.responses.get(_SCHEDULE, {})
        self.registered_keys = set(saved.get("registeredKeys", ()))
        self.quota_used = dict(saved.get("quotaUsed", {}))
        self.arbitrations = dict(saved.get("arbitrations", {}))
        self.checkpoint_seq = saved.get("checkpointSeq", 0)
        self.checkpoints = {}
        self.port.trace.extend(saved.get("locationTrace", ()))
        previous = saved.get("state")
        if previous is not None and previous.phase in ("response", "input"):
            self.state = deepcopy(previous)
            self.state.phase = region_scheduler.PHASE_READY
            if saved.get("pausedItem") and saved["pausedItem"] not in self.port.queue.pending:
                self.state.attempted += 1
        else:
            self.state = region_scheduler.RegionSchedulerState(
                f"{self.match_id}:schedule:{runtime.revision}", region_scheduler.limit_of(runtime.compiled),
            )

    def freeze_region_checkpoint(self, session_id, command_id):
        prepared = region_checkpoint.prepare_region_checkpoint(
            self.runtime, self.port, self.registered_keys, session_id=session_id,
            plan_source=self.plan_source,
        )
        if prepared.status == region_checkpoint.REJECTED:
            diagnostic = next(iter(prepared.diagnostics), {})
            raise _fail(str(diagnostic.get("message") or "无法冻结派生事件"))
        if prepared.status == region_checkpoint.NO_NEW_MATCHES:
            return {"ok": True, "status": "no_new_matches"}
        seq = self.checkpoint_seq + 1
        checkpoint_id = f"{self.session_id}:checkpoint:{seq}"
        checkpoint = region_checkpoint.RegionCheckpoint(
            region_checkpoint.CHECKPOINT_PROTOCOL_VERSION, checkpoint_id, seq,
            session_id, prepared.match_id, prepared.author_digest, prepared.revision,
            prepared.flow_states, prepared.flow_instances, prepared.record_order,
            prepared.entries, prepared.candidates, flow_lifetimes=_flow_lifetimes(self.runtime),
            round_instances=_round_instances(self.runtime), players=tuple(self.runtime.state.players),
        )
        self.checkpoint_seq = seq
        self.registered_keys.update(prepared.keys)
        if checkpoint.candidates:
            self.checkpoints[checkpoint_id] = checkpoint
        return {"ok": True, "status": "frozen"}

    def arbitrate_region_checkpoint(self, session_id, command_id, checkpoint_id):
        checkpoint = self.checkpoints[checkpoint_id]
        runtime = self.runtime
        if (checkpoint.session_id != session_id or checkpoint.match_id != runtime.state.match_id
                or checkpoint.author_digest != runtime.compiled.authorDigest
                or checkpoint.revision != runtime.revision
                or checkpoint.round_instances != _round_instances(runtime)
                or checkpoint.flow_lifetimes != _flow_lifetimes(runtime)
                or any(runtime.flow_instance(c.flow_id) != c.source_instance for c in checkpoint.candidates)):
            raise _fail("派生事件检查点已经失效")
        events = runtime.compiled.eventIndex or {}

        def owners(candidate):
            event = events[candidate.key[1]]
            kind, _ = quota_resolution.owner_kinds(event.get("quota"))
            return (candidate.actor_id,) if kind == "actor" and candidate.actor_id else ()

        resolutions, problems = quota_resolution.resolve_quotas(
            checkpoint=checkpoint, event_index=events, match_id=checkpoint.match_id, owner_of=owners,
            valid_players=checkpoint.players, round_instances=dict(checkpoint.round_instances),
            flow_lifetimes=dict(checkpoint.flow_lifetimes) if checkpoint.flow_lifetimes else None,
        )
        if problems:
            raise _fail(problems[0])
        rng = deepcopy(runtime.rng)
        awards = quota_resolution.arbitrate(checkpoint=checkpoint, resolutions=resolutions,
                                            used=self.quota_used, draw_source=SimpleNamespace(randbelow=rng.randrange))
        candidates = {value.candidate_id: value for value in checkpoint.candidates}
        edges, items = [], []
        for award in awards.items:
            if award.status != "picked":
                continue
            source = candidates[award.candidate_id]
            item_id = f"{checkpoint_id}:{source.candidate_id}"
            items.append(RegionEventItem(item_id, self.match_id, source.source_instance, source.plan,
                                         actor_id=source.actor_id, awarded=True))
            edges.append((source.key[0], item_id))
        summary = quota_resolution.plan_to_json(awards)
        delta = quota_resolution.consumed_by(awards, resolutions)
        if any(self.port.item(item.instance_id) is not None for item in items):
            raise _fail("派生事项标识已经装入队列")
        append_items(self.port, items)
        board_movement.register_children(runtime, edges)
        for key, count in delta.items():
            self.quota_used[key] = self.quota_used.get(key, 0) + count
        runtime.rng.setstate(rng.getstate())
        sync_status(self.port)
        del self.checkpoints[checkpoint_id]
        self.arbitrations[checkpoint_id] = summary
        return {"ok": True}


def _persist(dispatch):
    runtime, port, state = dispatch.runtime, dispatch.port, dispatch.state
    if port.queue.pending:
        runtime.responses[_PENDING] = tuple(port.item(key) for key in port.queue.pending)
    else:
        runtime.responses.pop(_PENDING, None)
    if not dispatch.registered_keys and not port.queue.pending and state.phase == region_scheduler.PHASE_QUIESCENT:
        runtime.responses.pop(_SCHEDULE, None)
        return
    waiting = runtime.state.movement_data.get("active", {})
    chain = {key for row in waiting.values() if row["phase"] == "waiting" for key in row.get("chain", ())}
    response = pending(runtime)
    paused_item = response["itemId"] if response and response["itemId"] in port.queue.pending else None
    runtime.responses[_SCHEDULE] = {
        "registeredKeys": frozenset(dispatch.registered_keys),
        "quotaUsed": dispatch.quota_used,
        "arbitrations": dispatch.arbitrations,
        "checkpointSeq": dispatch.checkpoint_seq,
        "state": state,
        "pausedItem": paused_item,
        "locationTrace": tuple(trace for trace in port.trace if trace.instance_id in chain),
    }


def settle_pending(runtime) -> None:
    """Complete queued and derived work, stopping at response, input or quiescence."""
    if (runtime.state.lifecycle != "active" or pending(runtime) or runtime.paid_cursor
            or runtime.responses.get("formalFailure")):
        return
    saved = runtime.responses.get(_SCHEDULE, {})
    if saved.get("state") and saved["state"].phase == region_scheduler.PHASE_BUDGET_PAUSE:
        raise _fail("派生事件达到自动推进上限")
    dispatch = _Dispatch(runtime)
    movements = runtime.state.movement_data.get("active", {})
    failed_before = {row["occurrence"] for row in movements.values() if row["phase"] == "failed"}
    previous = saved.get("state")
    made_progress = previous is not None and previous.phase in ("response", "input")
    try:
        while dispatch.state.phase == region_scheduler.PHASE_READY:
            if host_lifecycle.checkpoint_pending(runtime, dispatch.port.queue.pending):
                raise _fail("等待正式宿主处理到期工作")
            # A trigger can target the new input leaf. Keep the awarded item
            # intact until its own participants have sealed that exact round.
            if dispatch.port.queue.pending:
                front = dispatch.port.item(dispatch.port.queue.pending[0])
                flow = front.plan.flow_id
                if (front.source_instance == runtime.flow_instance(flow)
                        and runtime._input_declaration(flow, runtime.flow_states.get(flow))
                        and runtime.bind_input_round(flow) and not runtime.input_sealed):
                    dispatch.state.phase = "input"
                    dispatch.state.stop_reason = "等待当前输入轮锁定"
                    break
            before = (runtime.revision, dispatch.checkpoint_seq, len(dispatch.arbitrations),
                      tuple(dispatch.port.queue.pending))
            trace_count = len(dispatch.port.trace)
            region_scheduler.advance_region_schedule(dispatch, dispatch, dispatch.state)
            after = (runtime.revision, dispatch.checkpoint_seq, len(dispatch.arbitrations),
                     tuple(dispatch.port.queue.pending))
            made_progress |= before != after
            trace = dispatch.port.trace[-1] if len(dispatch.port.trace) > trace_count else None
            if trace and trace.phase == "failed":
                raise _fail("派生事件执行失败")
            newly_failed = any(row["phase"] == "failed" and row["occurrence"] not in failed_before
                               for row in runtime.state.movement_data.get("active", {}).values())
            if newly_failed:
                raise _fail("地点事件未能完成")
            if before == after and dispatch.state.phase == region_scheduler.PHASE_READY:
                raise _fail("派生事件调度没有前进")
        if dispatch.state.phase == region_scheduler.PHASE_ERROR:
            raise _fail(dispatch.state.stop_reason or "派生事件调度失败")
        if dispatch.state.phase == region_scheduler.PHASE_BUDGET_PAUSE:
            raise _fail("派生事件达到自动推进上限")
    finally:
        if made_progress or dispatch.state.phase != region_scheduler.PHASE_QUIESCENT:
            _persist(dispatch)
