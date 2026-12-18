"""Validate formal action arguments and submit the corresponding input request."""
from __future__ import annotations

import json

from ..domain.errors import BusinessFailure
from ..runtime import input_collection
from ..runtime.input_request import InputRequest
from .observer_service import ObserverPrincipal, ObserverService
from .player_actions import seat_view
from .player_service import PlayerServiceError


def _invalid(name):
    path = "/arguments" + ("/" + name.replace("~", "~0").replace("/", "~1") if name else "")
    return PlayerServiceError("INVALID_ARGUMENTS", path, "请使用当前动作提供的参数和候选")


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _choice(value, options, name):
    for option in options:
        kind = option["kind"]
        short = (option["value"] if kind == "value" else
                 option["ref"]["instanceId"] if kind == "object" else option["handle"])
        if _json(value) in (_json(option), _json(short)):
            return short, option
    raise _invalid(name)


def _field_value(runtime, player, field, value):
    key, kind = field["parameterId"], field["kind"]
    options = field.get("options", ())
    if kind == "integer" and not options:
        if type(value) is not int or not field["minimum"] <= value <= field["maximum"]:
            raise _invalid(key)
        return value, None
    if kind in ("card", "piece", "integer", "choice"):
        return _choice(value, options, key)
    if kind == "choices" and isinstance(value, list):
        if not field.get("minItems", 1) <= len(value) <= field.get("maxItems", len(options)):
            raise _invalid(key)
        selected = [_choice(member, options, key)[0] for member in value]
        if len({_json(member) for member in selected}) != len(selected):
            raise _invalid(key)
        return selected, None
    if kind == "permutation" and isinstance(value, list):
        return [_choice(member, options, key)[0] for member in value], None
    if kind == "allocation" and isinstance(value, dict):
        return {_choice(member, options, key)[0]: count for member, count in value.items()}, None
    if kind == "pattern" and isinstance(value, dict):
        if set(value) - {"members", "explanationId"} or not isinstance(value.get("members"), list):
            raise _invalid(key)
        members = [_choice(member, options, key)[0] for member in value["members"]]
        if "explanationId" in value:
            if not isinstance(value["explanationId"], str):
                raise _invalid(key)
            return {"members": members, "explanationId": value["explanationId"]}, None
        spec = input_collection.declaration(runtime)["collection"]
        try:
            explanations = input_collection.explain(runtime, spec, player, members)
        except BusinessFailure as exc:
            raise _invalid(key) from exc
        if len(explanations) == 1:
            return {"members": members, "explanationId": explanations[0]["id"]}, None
    raise _invalid(key)


def parse_arguments(runtime, seat, action, arguments):
    """Bind wire values to projected candidates, retaining exact I6 choices."""
    if not isinstance(arguments, dict):
        raise _invalid("")
    fields = {field["parameterId"]: field for field in action.fields}
    if set(arguments) - fields.keys():
        raise _invalid("")
    values, choices = {}, {}
    try:
        for name, field in fields.items():
            required_by = field.get("dependsOn")
            if required_by is not None:
                options = field["optionsByCandidate"].get(values[required_by], ())
                if not options:
                    if name in arguments:
                        raise _invalid(name)
                    continue
                field = {**field, "options": options}
            if name not in arguments:
                raise _invalid(name)
            values[name], choices[name] = _field_value(runtime, seat.instanceId, field, arguments[name])
    except PlayerServiceError:
        raise
    except (TypeError, ValueError, RecursionError) as exc:
        raise _invalid("") from exc
    return values, choices


def _observer_input(match, seat, action, choices, request_id):
    runtime = match.runtime
    view = seat_view(match, seat)
    subject = runtime.observer_state["subjects"]["player:" + seat.instanceId]
    principal = ObserverPrincipal(match.match_id, seat.instanceId, subject["epoch"], subject["credential"])
    name, = choices
    request = {key: view[key] for key in ("matchId", "snapshotId", "revision", "viewGeneration")}
    request.update(requestId=request_id, invocationSpecId=action.invocation_spec_id,
                   parameterId=name, choice=choices[name])
    reply = ObserverService(runtime).submit(principal, request)
    return reply["status"]


def submit_input(match, seat, action, values, choices, request_id):
    runtime = match.runtime
    context = action.runtime_context
    if action.kind == "observer-input":
        status = _observer_input(match, seat, action, choices, request_id)
    else:
        status = runtime.submit_input(InputRequest(
            requestId=request_id, matchId=match.match_id, flowId=action.flow_id,
            stateId=match.cursor.state_id, player=seat.instanceId, payload=values,
            roundId=context["roundId"], roundGeneration=context["roundGeneration"],
        )).status
    if status != "accepted":
        raise _invalid("")
