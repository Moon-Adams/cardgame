"""Logical clocks and per-instance register contents, committed with MatchState."""
from copy import deepcopy
from dataclasses import replace

from ..compiler.host_fields import LIMIT, FieldError
from ..compiler.host_lifecycle import KIND, check_op
from ..domain.errors import BusinessFailure
from .host_fields import _identity


def reject(message):
    raise BusinessFailure("BUSINESS-001", message)


def _board(runtime):
    return next((row["rules"] for row in getattr(runtime.compiled, "readPlans", ()) or ()
                 if isinstance(row, dict) and row.get("kind") == KIND), None)


def _record(slots, operation, **data):
    seq = len(slots["records"]) + 1
    slots["records"].append(dict(id=seq, at=slots["now"], operation=operation, **deepcopy(data)))
    return str(seq)


def _emit(slots, row, event, payload):
    if event:
        slots["pending"].append({"id": _record(slots, "scheduled", eventId=event),
                                 "hostRef": row["hostRef"], "eventId": event,
                                 "delivery": row.get("delivery", "global"), "output": deepcopy(payload)})


def _release(slots, row, reason):
    if row.get("receipt"):
        return row["receipt"]
    default = not row["entries"] and "default" in row
    entries = row["entries"]
    if default:
        entries = [dict(id="default", submitter="$rule", value=row["default"])]
    receipt = dict(registerId=row["registerId"], hostRef=row["hostRef"], generation=row["generation"],
                   reason=reason, usedDefault=default, entries=entries)
    receipt["releaseId"] = "release-" + _record(slots, "release", **receipt)
    event = row.get("endEventId") if reason == "end" else row.get("eventId")
    if event:
        receipt["eventId"] = event
    slots["releases"].append(receipt)
    row.update(receipt=receipt, entries=[], status="released")
    _emit(slots, row, event, receipt)
    return receipt


def _number(n):
    if type(n) is not int or not 0 <= n <= LIMIT:
        reject("时间必须是范围内的非负整数")
    return n


def _schedule(slots, row, status, remaining):
    row.update(status=status, startedAt=slots["now"], remaining=_number(remaining),
               deadline=_number(slots["now"] + remaining) if status == "running" else None,
               schedule=row["schedule"] + 1)


def synchronize(runtime, ending=False):
    rules = _board(runtime)
    if not rules:
        return
    board = runtime.state
    slots = deepcopy(board.host_slots) or dict(now=0, until=0, timers=[], registers=[], rounds=[],
                                              releases=[], records=[], pending=[])
    for group, field in (("registers", "registerId"), ("timers", "timerId")):
        live = [] if ending else [row for row in slots[group] if row.get("markerExpiry")]
        for spec in (() if ending else rules[group]):
            target = spec["target"]
            try:
                instance = _identity(runtime, board, dict(target=target, field=spec[field]))
            except BusinessFailure:
                continue
            host = dict(matchId=board.match_id, kind="state" if "stateId" in target else target["kind"],
                        instanceId=instance)
            row = next((s for s in slots[group] if not s.get("markerExpiry") and s["hostRef"] == host and s[field] == spec[field]), None)
            if row is None:
                row = dict(deepcopy(spec), hostRef=host, generation=1)
                if row.get("type") == "reference" and "default" in row:
                    row["default"] = _reference(board, row["default"])
                if group == "registers":
                    row.update(status="open", entries=[])
                else:
                    row.update(schedule=0)
                    auto = spec["start"] == "automatic"
                    _schedule(slots, row, "running" if auto else "ready",
                              spec["duration"] * (1000 if spec["unit"] == "second" else 1))
            if group == "timers":
                suspended = target["kind"] == "flow" and not runtime.is_active_flow(target["instanceId"])
                binding = runtime.input_binding or {}
                eligible = (target["kind"] == "player"
                            and (not binding or instance in (binding.get("participantRefs") or ()))
                            and not (binding and runtime.input_sealed)
                            and any(runtime.can_accept_flow_input(flow, instance) for flow in runtime.flow_states))
                stop = ((suspended and spec["suspension"] == "pause")
                        or (spec["while"] == "eligible" and not eligible))
                if stop and row["status"] == "running":
                    _schedule(slots, row, "paused", row["remaining"])
                    row["automaticPause"] = True
                elif not stop and row.pop("automaticPause", False):
                    _schedule(slots, row, "running", row["remaining"])
            live.append(row)
        for old in slots[group]:
            if old not in live:
                if group == "registers":
                    _release(slots, old, "end")
                else:
                    _record(slots, "end", hostRef=old["hostRef"], timerId=old[field], generation=old["generation"])
        slots[group] = live
    if ending and board.ending:
        # Register end effects are already ordered by the finite worklist.
        slots["pending"].clear()
        slots["until"] = slots["now"]
    runtime.state = replace(board, host_slots=slots)


def _reference(board, value):
    ref = deepcopy(value)
    if ref["matchId"] == "$match":
        ref["matchId"] = board.match_id
    live = {"player": board.players, "region": board.regions, "material": board.member_kinds}
    if ref["matchId"] != board.match_id or ref["instanceId"] not in live[ref["kind"]]:
        reject("请选择本局仍存在的对象")
    return ref


def operate(board, target, method, params, actor):
    slots = deepcopy(board.host_slots)
    if method not in ("H.TIMER", "H.REGISTER") or not isinstance(params, dict):
        reject("请选择计时或寄存操作")
    timer = method == "H.TIMER"
    group, field = ("timers", "timerId") if timer else ("registers", "registerId")
    ref = params.get("slotRef")
    if not isinstance(ref, dict):
        reject("请选择需要操作的编号")
    row = next((s for s in slots.get(group, ()) if s["target"] == target and s[field] == ref.get(field)), None)
    if row is None:
        reject("找不到活动宿主上的计时器或寄存")
    try:
        check_op(row, params, field)
    except FieldError as error:
        reject(str(error))
    op = ref["operation"]
    if ref.get("submitter", actor) != actor:
        reject("提交者与当前身份不符")
    if timer:
        value = params["deadline"]
        status = row["status"]
        if (op, status) in (("pause", "paused"), ("resume", "running")):
            return board, deepcopy(row)
        if op == "start":
            row["generation"] += 1
            _schedule(slots, row, "running", value - slots["now"])
        elif op == "pause" and status == "running":
            _schedule(slots, row, "paused", row["remaining"])
        elif op == "resume" and status == "paused":
            _schedule(slots, row, "running", row["remaining"])
        elif op == "adjust" and status in ("running", "paused"):
            _schedule(slots, row, status, max(0, row["remaining"] + value))
        elif op == "cancel" and status in ("running", "paused", "ready"):
            _schedule(slots, row, "cancelled", 0)
        else:
            reject("计时器当前状态不允许该操作")
        if op != "adjust":
            row.pop("automaticPause", None)
        _record(slots, op, hostRef=row["hostRef"], timerId=row[field], schedule=row["schedule"],
                generation=row["generation"], deadline=row["deadline"], actor=actor, reason=ref.get("reason"))
    elif op == "release":
        return replace(board, host_slots=slots), _release(slots, row, "normal")
    elif row["status"] != "open":
        reject("寄存已封存或释放")
    elif op == "seal":
        row["status"] = "sealed"
        _record(slots, op, hostRef=row["hostRef"], registerId=row[field], actor=actor)
    else:
        if row["type"] == "reference":
            params = dict(params, value=_reference(board, params["value"]))
        entries = row["entries"]
        old = next((e for e in entries if row["write"] == "replaceOwn" and e["submitter"] == actor), None)
        if not old and len(entries) >= row["capacity"]:
            reject("寄存已满")
        seq = _record(slots, op, hostRef=row["hostRef"], registerId=row[field], actor=actor)
        if old:
            old["value"] = deepcopy(params["value"])
        else:
            entries.append(dict(id="entry-" + seq, submitter=actor, value=deepcopy(params["value"])))
        if len(entries) == row["capacity"] and row["release"] == "capacity":
            _release(slots, row, "capacity")
    return replace(board, host_slots=slots), deepcopy(row)


def plan_host(runtime, board, call, context):
    target = runtime._find_invocation(call.invocation_id)["receiverBinding"]
    return operate(board, target, call.method_id, call.params, getattr(context, "actor_id", None) or "$rule")[0]


def notice(row):
    return {k: row[k] for k in ("hostRef", "timerId", "generation", "schedule", "deadline")}


def next_due(slots):
    return min((r["deadline"] for r in slots.get("timers", ()) if r["status"] == "running"
                and r["deadline"] <= slots["until"]), default=None)


def advance(board, until, notifications=None):
    slots = deepcopy(board.host_slots)
    if not slots or _number(until) < slots["now"]:
        reject("时钟尚未配置或目标时间早于当前时间")
    slots["until"] = until
    at = next_due(slots)
    slots["now"] = until if at is None else at
    due = []
    for row in slots["timers"]:
        if row["status"] == "running":
            row["remaining"] = row["deadline"] - slots["now"]
            if row["deadline"] == at:
                due.append(row)
    items = [notice(row) for row in due]
    if notifications is not None:
        seen = []
        for item in notifications:
            if item not in items or item in seen:
                _record(slots, "discard", reason="通知已失效、重复或尚未到期")
            else:
                seen.append(item)
    if due:
        slots["rounds"].append(dict(at=at, items=items))
        for row in due:
            row["status"] = "expired"
            _record(slots, "expire", **notice(row))
            _emit(slots, row, row.get("eventId"), row.get("value") if row["output"] != "empty" else None)
            if row["service"]["kind"] == "register":
                for reg in slots["registers"]:
                    if reg["hostRef"] == row["hostRef"] and reg["registerId"] == row["service"]["id"]:
                        _release(slots, reg, "deadline")
    return replace(board, host_slots=slots), dict(at=slots["now"], items=items)


def checkpoint_pending(runtime, pending=()):
    slots = getattr(runtime.state, "host_slots", {})
    if not slots:
        return False
    if slots["pending"]:
        return True
    # Finish all awarded effects at the previous deadline before crossing to a later tick.
    return bool(next_due(slots) == slots["now"] or
                (not pending and slots["until"] > slots["now"]))


def candidates(runtime, slots):
    """Freeze simultaneous notifications on one live position for ordinary quota arbitration."""
    from .event_condition import preview_runtime_event_condition
    from .region_checkpoint import RegionFrozenCandidate, _transition_target
    from .region_write_set import planned_region_writes
    from .saved_region_event_plan import build_saved_region_event_plan, saved_segments

    frozen = []
    for i, item in enumerate(slots["pending"]):
        event_id = item["eventId"]
        event = runtime.compiled.eventIndex[event_id]
        try:
            plan = build_saved_region_event_plan(runtime.compiled, event_id, allow_no_transition=True)
            source = runtime.flow_instance(plan.flow_id)
            if not source or not runtime.is_active_flow(plan.flow_id) or runtime.flow_states[plan.flow_id] != plan.source_state:
                raise ValueError("事件来源已退出")
            if item["delivery"] == "state" and item["hostRef"]["instanceId"] != source:
                raise ValueError("原状态已退出")
            condition = preview_runtime_event_condition(runtime, event_id)["outcome"]
            target = _transition_target(plan)
            if condition["kind"] not in ("candidate", "not_configured") or (
                    condition["kind"] == "candidate" and condition.get("target") != target):
                raise ValueError(condition.get("reason") or "条件不成立")
            payment, result = saved_segments(runtime.compiled, event_id)
            writes, unresolved = planned_region_writes(runtime, plan, source)
            exits = target or getattr(plan.flow_control_call, "method_id", None) == "F.FINISH"
            frozen.append(RegionFrozenCandidate(
                "notice-" + item["id"], (item["id"], event_id, source), i, plan.flow_id,
                plan.source_state, source, event.get("priority", 5), (source,), (source,) if exits else (),
                None, plan, tuple(payment), tuple(result), write_set=writes, write_set_unresolved=unresolved))
        except (ValueError, BusinessFailure) as error:
            _record(slots, "delivery_failed", eventId=event_id, reason=str(error))
    slots["pending"].clear()
    return tuple(frozen)
