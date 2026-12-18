"""Prepare the existing rule declarations required by one secret-role phase."""
from collections.abc import Mapping
from copy import deepcopy

from rules_v1.compiler.host_fields import FieldError
from rules_v1.compiler.input_collection import KIND as COLLECTION_KIND, compile_collections
from rules_v1.compiler.observer_rules import compile_observers
from rules_v1.compiler.role_rules import (
    PATH, _consumed_inputs, flow_options, phase_event_options, phase_input_options, players,
)

from .flow_rules import apply_flow_rules
from .host_rules import supported
from .material_document import Diagnostic, EditResult
from .observer_rules import RULES_PATH, ObserverEdit, apply_observer_rules, observer_rules
from .rules_document import validate_rules_project
from .rules_event import edit_event


def _problem(path, message):
    return EditResult(None, [Diagnostic(path, message)])


def _available_id(label, occupied):
    number = 1
    candidate = label[:128]
    while candidate in occupied:
        number += 1
        suffix = f"-{number}"
        candidate = label[:128 - len(suffix)] + suffix
    return candidate


def _open_state(project, opening, state_id, seats):
    state = next((row for row in opening["states"] if row["id"] == state_id), None)
    if state is not None:
        if state["input"] != "open" or state["actors"] and set(state["actors"]) != set(seats):
            return _problem("initialSetup.flowStart.states", f"「{state_id}」已有锁定或限席设置。请在开局与流程中调整。")
        if state["actors"]:
            return EditResult(project)
    draft = deepcopy(opening)
    if state is None:
        draft["states"].append(dict(id=state_id, actors=seats, input="open", enterEvents=[]))
    else:
        next(row for row in draft["states"] if row["id"] == state_id)["actors"] = seats
    return apply_flow_rules(project, draft)


def _prepare_input(doc, flow, state_id, seats, observations, assigned_inputs):
    flow_id = flow["id"]
    rounds = flow.get("inputRounds") or []
    current = [row for row in rounds if row["stateId"] == state_id]
    if any(row["id"] in assigned_inputs for row in current):
        raise FieldError(PATH + "/phases", f"「{state_id}」已有角色阶段。请编辑现有阶段。")
    if current:
        input_id = current[0]["id"]
        if (len(current) != 1 or input_id not in phase_input_options(doc, flow_id)
                or input_id in _consumed_inputs(doc, flow_id)):
            raise FieldError("flows.inputRounds", f"「{state_id}」已有其他输入用途。请调整后重试或选择另一流程步骤。")
        if any(row["id"] == input_id for other in doc["flows"] if other is not flow
               for row in other.get("inputRounds") or ()):
            raise FieldError(RULES_PATH, f"输入轮「{input_id}」与其他流程重名。请先为其改名。")
        return current[0]

    used_ids = {row["id"] for other in doc["flows"] for row in other.get("inputRounds") or ()}
    used_ids.update(row["id"] for row in observations if row["kind"] == "invocation")
    declaration = dict(
        id=_available_id(f"{state_id}选席", used_ids),
        stateId=state_id, mode="all", participantRefs=seats,
        collection=dict(version=COLLECTION_KIND, kind="integer", field="seat",
                        default=0, allowReplace=True, allowWithdraw=True),
    )
    flow.setdefault("inputRounds", []).append(declaration)
    return declaration


def _prepare_observation(observations, declaration, seat_count):
    input_id = declaration["id"]
    field = declaration["collection"]["field"]
    options = list(range(seat_count + 1))
    rule = next((row for row in observations if row["kind"] == "invocation" and row["id"] == input_id), None)
    if rule is None:
        return [*observations, dict(kind="invocation", id=input_id, audience=dict(kind="public"),
                                    parameterId=field, options=options)]
    if (rule["audience"] != {"kind": "public"} or rule["parameterId"] != field
            or sorted(rule["options"]) != options):
        raise FieldError(RULES_PATH, f"「{input_id}」的观察选项已有其他设置。请检查受众及 0 到 {seat_count} 的选席值。")
    return observations


def prepare_phase(project: Mapping, flow_id: str, state_id: str) -> EditResult:
    """Prepare an input and a result event in a candidate author draft."""
    if not isinstance(project.get("document"), Mapping) or not supported(project):
        return _problem("$.document.schemaVersion", "配置角色阶段需要双 0.2.12 工程。")
    if errors := validate_rules_project(project):
        return EditResult(None, errors)
    document = project["document"]
    flow = flow_options(document).get(flow_id)
    if flow is None:
        return _problem("initialSetup.flowStart.flowId", "请先选择已设置开局的作者自建主流程。")
    setup = document["initialSetup"]
    opening = setup["flowStart"]
    if state_id == opening["entryState"] or state_id not in flow["states"]:
        return _problem("initialSetup.flowStart.states", "请选择主流程中开局之后的实状态。")
    seats = players(document)
    if not seats:
        return _problem("definitions", "请先创建玩家席位。")

    profile = setup.get("roleRules") or {}
    stages = profile.get("phases", []) if profile.get("flowId") == flow_id else []
    occupied_events = {row["eventId"] for row in stages}
    if profile.get("assignEventId"):
        occupied_events.add(profile["assignEventId"])
    if any(event["id"] in occupied_events and event["flowId"] == flow_id
           and (event.get("binding") or {}).get("state") == state_id
           for event in document.get("events", ())):
        return _problem(PATH + "/phases", f"「{state_id}」已有角色阶段。请编辑现有阶段。")

    opened = _open_state(deepcopy(dict(project)), opening, state_id, seats)
    if not opened.ok:
        return opened
    candidate = opened.package
    doc = candidate["document"]
    flow = flow_options(doc)[flow_id]
    observations = observer_rules(doc)
    try:
        compile_collections(doc)
        compile_observers(doc)
        declaration = _prepare_input(doc, flow, state_id, seats, observations, {row["inputId"] for row in stages})
        compile_collections(doc)
        rows = _prepare_observation(observations, declaration, len(seats))
        observed = apply_observer_rules(candidate, ObserverEdit(rows))
    except FieldError as error:
        return _problem(error.path, str(error).partition(" · ")[2])
    if not observed.ok:
        return observed
    candidate = observed.package

    input_id = declaration["id"]
    events = phase_event_options(candidate["document"], flow_id, input_id)
    available = [event_id for event_id in events if event_id not in occupied_events]
    if len(available) > 1:
        return _problem("events", f"「{state_id}」有多个可用结算事件。请在阶段编辑中选择。")
    if available:
        event_id = available[0]
    else:
        event_id = _available_id(f"{state_id}结算", {row["id"] for row in doc.get("events", ())})
        created = edit_event(candidate, event_id, "create", {"flowId": flow_id, "binding": {"state": state_id}})
        if not created.ok:
            return EditResult(None, created.diagnostics)
        candidate = created.package
    return EditResult(candidate, detail=dict(inputId=input_id, eventId=event_id, changed=candidate != project))
