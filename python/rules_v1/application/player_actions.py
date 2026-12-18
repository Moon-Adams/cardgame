"""Seat actions derived from the current authoritative runtime and I6 visibility."""
from __future__ import annotations

from ..runtime import turn_policy

from copy import deepcopy
from dataclasses import dataclass
import hashlib
import json
from typing import TYPE_CHECKING

from ..compiler.host_fields import LIMIT
from ..domain.errors import BusinessFailure
from ..model.identity import ObjectRef
from ..runtime import input_collection, penalty_rules, response_windows
from ..runtime.expanded_actions import permits
from ..runtime.host_lifecycle import next_due
from .observer_service import ObserverPrincipal, ObserverService, project_observer

if TYPE_CHECKING:
    from .player_service import ActiveMatch


@dataclass(frozen=True)
class SeatAction:
    action_id: str
    window_id: str
    kind: str
    label: str
    flow_id: str
    event_id: str | None
    invocation_spec_id: str
    runtime_context: dict
    fields: tuple[dict, ...]
    aliases: tuple[str, ...] = ()

    def public(self) -> dict:
        return {"actionId": self.action_id, "windowId": self.window_id,
                "label": self.label, "fields": deepcopy(list(self.fields))}

    def invocation(self) -> dict:
        context = {key: self.runtime_context[key] for key in
                   ("stateInstance", "inputVersion", "batchId", "roundId", "roundGeneration")
                   if self.runtime_context.get(key) is not None}
        context["stateInstance"] = self.runtime_context["sourceInstance"]
        return {"invocationSpecId": self.invocation_spec_id, "context": context,
                "candidateSets": [{"parameterId": f["parameterId"], "options": deepcopy(f["options"])}
                                  for f in self.fields if "options" in f]}


def seat_view(match: ActiveMatch, seat: ObjectRef) -> dict:
    """Resolve an I6 principal from a seat already authorized by the player host."""
    rt = match.runtime
    if (not isinstance(seat, ObjectRef) or seat.kind != "player" or seat.matchId != match.match_id
            or rt.state.match_id != match.match_id or seat.instanceId not in rt.state.players
            or all(row.player_id != seat.instanceId for row in match.seats)):
        raise PermissionError("not-available")
    service = ObserverService(rt)
    subject = rt.observer_state.get("subjects", {}).get("player:" + seat.instanceId, {})
    credential = subject.get("credential")
    principal = (ObserverPrincipal(match.match_id, seat.instanceId, subject["epoch"], credential)
                 if credential else service.grant(seat.instanceId))
    return project_observer(principal, rt)


def _action(match, player, window, kind, label, flow, spec, context, fields=(),
            *, event=None, aliases=()):
    material = json.dumps([match.match_id, player, window, kind, spec], separators=(",", ":"))
    action_id = "act-" + hashlib.sha256(material.encode("ascii")).hexdigest()
    return SeatAction(action_id, window, kind, label, flow, event, spec, context, fields, aliases)


def _visible_refs(view):
    return {row["ref"]["instanceId"]: row["ref"] for row in view["visibleObjects"]}


def _value(value):
    return {"kind": "value", "value": value}


def _field(name, kind, options=None, **constraints):
    row = {"parameterId": name, "kind": kind, **constraints}
    if options is not None:
        row["options"] = options
    return row


def _input_context(rt, binding):
    batch = rt.input_round
    return {"stateInstance": binding["instanceId"], "sourceInstance": binding["instanceId"],
            "inputVersion": rt.revision, "viewGeneration": rt.revision,
            "batchId": binding.get("batchId", batch.round_id), "roundId": batch.round_id,
            "roundGeneration": batch.view_generation}


def _card_fields(rt, player, card, refs):
    name = card["inputField"]
    rule = penalty_rules.active_rule(rt, (rt.input_binding or {}).get("flowId"))
    color_field = rule["colorInput"] if rule else None
    options, dependent = [], {}
    for key in rt.card_choices_for(player):
        if key not in refs:
            continue
        try:
            colors = penalty_rules.color_options(rt, rule, key) if color_field else ()
        except BusinessFailure:
            continue
        if colors:
            choices = [_value(color) for color in colors
                       if rt._card_choice_reason(player, {name: key, color_field: color}) is None]
            if not choices:
                continue
            dependent[key] = choices
        elif rt._card_choice_reason(player, {name: key}) is not None:
            continue
        options.append({"kind": "object", "ref": refs[key]})
    if not options:
        return ()
    fields = (_field(name, "card", options),)
    if dependent:
        colors = dict.fromkeys(option["value"] for choices in dependent.values() for option in choices)
        fields += (_field(color_field, "choice", [_value(color) for color in colors],
                          dependsOn=name, optionsByCandidate=dependent),)
    return fields


def _input_fields(rt, player, declaration, view):
    refs = _visible_refs(view)
    card = rt._card_choice_declaration()
    if card:
        return _card_fields(rt, player, card, refs)
    spec = declaration.get("collection")
    if not spec:
        return ()
    kind, name = spec["kind"], spec["field"]
    if kind == "integer":
        phase = input_collection.role_phase(rt)
        if phase:
            from ..runtime.role_rules import choice_options
            options = [_value(value) for _, value in choice_options(rt, phase, player)]
            return (_field(name, kind, options),) if options else ()
        bound = rt.input_binding
        bid = next((plan for plan in rt.compiled.readPlans if plan.get("kind") == "compare/1"
                    and plan.get("operation") == "bid"
                    and (plan["flowId"], plan["inputId"]) == (bound["flowId"], bound.get("collection"))), None)
        minimum, maximum = (bid["minBid"], bid["maxBid"]) if bid else (-LIMIT, LIMIT)
        return (_field(name, kind, minimum=minimum, maximum=maximum),)
    if kind not in ("piece", "permutation", "allocation", "pattern"):
        return ()
    legal = input_collection.choices(rt, spec, player)
    if not legal:
        return ()
    if kind == "pattern" and spec.get("onEmpty"):
        try:
            if not input_collection.can_choose(rt, spec, player):
                return ()
        except BusinessFailure:
            return ()
    if kind in ("permutation", "allocation") and any(key not in refs for key in legal):
        return ()
    options = [{"kind": "object", "ref": refs[key]} for key in legal if key in refs]
    constraints = {"total": spec["total"]} if kind == "allocation" else {}
    return (_field(name, kind, options, **constraints),) if options else ()


def _input_event_id(rt, cursor, input_id):
    events = {event_id for event_id, event in rt.compiled.eventIndex.items()
              if event.get("flowId") == cursor.flow_id
              and (event.get("binding") or {}).get("state") == cursor.state_id
              and not rt.is_flow_start_event(event_id) and not event.get("trigger")}
    linked = {rule["eventId"] for rule in rt.compiled.readPlans
              if rule.get("inputId") == input_id and rule.get("eventId") in events}
    candidates = linked or events
    return next(iter(candidates)) if len(candidates) == 1 else None


def _input_action(match, player, view):
    rt, cursor = match.runtime, match.cursor
    batch, binding = rt.input_round, rt.input_binding or {}
    if (not batch or batch.locked or rt.input_sealed or batch.round_id != cursor.window_id
            or binding.get("flowId") != cursor.flow_id or binding.get("instanceId") != cursor.source_instance
            or not input_collection.eligible(rt, player) or player not in batch.eligible_players()):
        return ()
    declaration = input_collection.declaration(rt)
    spec = declaration.get("collection") or {}
    if ((player in batch.responses and not spec.get("allowReplace"))
            or (batch.is_complete() and player not in batch.responses)
            or (spec and input_collection.deadlines(rt, declaration))):
        return ()
    key = declaration.get("id")
    if not key:
        return ()
    context = _input_context(rt, binding)
    entry = next((row for row in view["availableInvocations"] if row["invocationSpecId"] == key), None)
    observer_rule = any(rule.get("kind") == "observer/1" and rule.get("ruleKind") == "invocation"
                        and rule.get("id") == key for rule in rt.compiled.readPlans)
    if observer_rule:
        if not entry:
            return ()
        fields = tuple(_field(row["parameterId"], "choice", row["options"])
                       for row in entry["candidateSets"] if row["options"])
        kind = "observer-input"
    else:
        fields = _input_fields(rt, player, declaration, view)
        kind = "input"
    if not fields:
        return ()
    if phase := input_collection.role_phase(rt):
        from ..runtime.role_rules import choice_options
        labels = {value: label for label, value in choice_options(rt, phase, player)}
        fields = tuple(dict(field, optionLabels=[labels[o["value"]] for o in field["options"]])
                       for field in fields)
    label = ("选择牌" if rt._card_choice_declaration() else
             "提交数字" if spec.get("kind") == "integer" and not observer_rule else "选择行动")
    prompt = spec.get("prompt", {})
    label = prompt.get("action", label)
    if "field" in prompt:
        fields = tuple(dict(field, label=prompt["field"]) if field["parameterId"] == spec.get("field")
                       else field for field in fields)
    return (_action(match, player, cursor.window_id, kind, label, cursor.flow_id, key,
                    context, fields, event=_input_event_id(rt, cursor, key), aliases=(key,)),)


def _response_actions(match, player, row):
    rt = match.runtime
    answerers = [p for p in row["players"] if rt.state.participation.get(p, "playing") == "playing"]
    if (row["phase"] != "collect" or player not in answerers or player in row["answers"]
            or response_windows.ready(row, answerers)
            or rt.flow_instance(row["parent"]) != row["sourceInstance"]
            or rt.flow_instance(row["child"]) != row["childInstance"]):
        return ()
    context = {"sourceInstance": row["childInstance"], "inputVersion": rt.revision}
    options = [_value(option["eventId"]) for option in row["options"]
               if (event := rt.compiled.eventIndex.get(option["eventId"])) is not None
               and permits(rt, player, event, {"qualifications": []})]
    return (_action(match, player, row["windowId"], "response", "提交响应", row["child"],
                    row["ruleId"], context, (_field("eventId", "choice", [_value(""), *options]),)),)


def _movement_buttons(match, seat, view):
    rt, cursor = match.runtime, match.cursor
    ready = []
    visible = _visible_refs(view)
    for piece, row in rt.state.movement_data.get("active", {}).items():
        if row["phase"] != "ready" or (row["flow"], row["source"]) != (cursor.flow_id, cursor.source_instance):
            continue
        owner, controllers, _ = row["control"]
        if (piece not in visible or (controllers and seat.instanceId not in controllers)
                or (not controllers and owner and owner != seat.instanceId)):
            continue
        context = {"sourceInstance": cursor.source_instance, "inputVersion": rt.revision, "piece": piece}
        ready.append(_action(match, seat.instanceId, cursor.window_id, "step", f"{piece} · 续一步",
                             cursor.flow_id, "step:" + piece, context))
    return tuple(ready)


def _trade_buttons(match, seat, arrivals):
    rt, cursor = match.runtime, match.cursor
    for plan in rt.compiled.readPlans:
        if (plan.get("kind") != "trade/1" or plan.get("actor") != seat.instanceId
                or plan.get("flowId") != cursor.flow_id):
            continue
        key = plan["eventId"]
        event = rt.compiled.eventIndex[key]
        segments = event.get("segments") or {}
        if (key in arrivals or event.get("trigger") or rt.is_flow_start_event(key)
                or (event.get("binding") or {}).get("state") != cursor.state_id
                or segments.get("paymentInvocationIds")
                or any(rt._find_invocation(call)["methodBinding"]["methodId"] != "F.TRANSITION"
                       for call in segments.get("resultInvocationIds", ()))):
            continue
        context = {"sourceInstance": cursor.source_instance, "inputVersion": rt.revision}
        yield _action(match, seat.instanceId, cursor.window_id, "event", key, cursor.flow_id,
                      "event:" + key, context, event=key, aliases=(key,))


def _ordinary_actions(match, seat, view):
    rt, cursor = match.runtime, match.cursor
    if policy := turn_policy.rule(rt, cursor.flow_id):
        context = {"sourceInstance": cursor.source_instance, "inputVersion": rt.revision}
        return tuple(_action(match, seat.instanceId, cursor.window_id, "policy", row["label"],
                             cursor.flow_id, row["id"], context, row.get("fields", ()))
                     for row in turn_policy.choices(rt, policy, seat.instanceId))
    steps = _movement_buttons(match, seat, view)
    if steps:
        return steps
    arrivals = {stop["eventId"] for plan in rt.compiled.readPlans if plan.get("kind") == "movement/1"
                for route in plan["routes"] for stop in route["stops"] if stop.get("eventId")}
    finished = rt.state.movement_data.get("branchFinishes", {})
    from ..runtime import movement_turn
    rule = movement_turn.rule(rt, cursor.flow_id, cursor.state_id)
    labels = movement_turn.choices(rt.state, rule)
    actions = list(_trade_buttons(match, seat, arrivals))
    for entry in rt.project(seat).availableInvocations:
        key = entry["invocationSpecId"]
        call = rt._find_invocation(key)
        if not call or call.get("flowId") != cursor.flow_id:
            continue
        event = call["eventId"]
        definition = rt.compiled.eventIndex[event]
        if event in arrivals or definition.get("trigger"):
            continue
        calls = definition.get("segments", {}).get("resultInvocationIds", ())
        if any(plan["finish"] in finished.get(
                rt._find_invocation(plan["invocationId"])["receiverBinding"]["instanceId"], {}
                ).get(plan["mapId"], {}) for plan in rt.compiled.readPlans
               if plan.get("kind") == "branch/1" and plan["invocationId"] in calls):
            continue
        expansion = (rt.compiled.actionExpansionIndex or {}).get(event)
        alias = expansion["result"][0]["path"][0] if expansion else key
        context = {**entry["context"], "sourceInstance": cursor.source_instance}
        if rt.input_round:
            context.update(roundId=rt.input_round.round_id, roundGeneration=rt.input_round.view_generation)
        actions.append(_action(match, seat.instanceId, cursor.window_id, "invocation", labels.get(key, alias),
                               cursor.flow_id, key, context, event=event, aliases=(alias, key)))
    return tuple(actions)


def actions_for_seat(match: ActiveMatch, seat: ObjectRef, view: dict) -> tuple[SeatAction, ...]:
    rt, cursor = match.runtime, match.cursor
    ending = rt.state.ending
    if cursor.phase == "ended" and ending and not ending["sealed"] and seat.instanceId in cursor.eligible_players:
        if key := ending.get("currentStepId"):
            context = {"sourceInstance": cursor.source_instance, "inputVersion": rt.revision}
            return (_action(match, seat.instanceId, cursor.window_id, "retry-end", "重试未完成的结算",
                            cursor.flow_id, "retry-end", context),)
    if rt.state.lifecycle != "active" or rt.paid_cursor or next_due(rt.state.host_slots) is not None:
        return ()
    if row := response_windows.pending(rt):
        return _response_actions(match, seat.instanceId, row)
    from .player_opening import private_rotation
    if cursor.phase == "input" and private_rotation(rt):
        roster = cursor.eligible_players
        seen = rt.input_binding.get("visited", 0)
        if seen >= len(roster) or seat.instanceId != roster[seen]:
            return ()
        if seat.instanceId not in rt.input_round.eligible_players():
            return (_action(match, seat.instanceId, cursor.window_id, "pass-seat", "交给下一位",
                            cursor.flow_id, "pass-seat", {"inputVersion": rt.revision,
                            "sourceInstance": cursor.source_instance}),)
    if (seat.instanceId not in cursor.eligible_players or not rt.can_accept_flow_input(cursor.flow_id, seat.instanceId)
            or rt.flow_instance(cursor.flow_id) != cursor.source_instance
            or rt.flow_states.get(cursor.flow_id) != cursor.state_id):
        return ()
    if cursor.phase == "input":
        return _input_action(match, seat.instanceId, view)
    if cursor.phase == "action":
        return _ordinary_actions(match, seat, view)
    return ()


def resolve_action(match: ActiveMatch, seat: ObjectRef, action_id: str, window_id: str) -> SeatAction | None:
    """Re-evaluate the seat's eligibility and bind an opaque action to its live window."""
    view = seat_view(match, seat)
    return next((action for action in actions_for_seat(match, seat, view)
                 if action.action_id == action_id and action.window_id == window_id), None)
