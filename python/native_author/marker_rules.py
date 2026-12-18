"""Author transactions for marker definitions and event invocations."""
from collections.abc import Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass

from rules_v1.compiler.expanded_package import check_marker_alternatives
from rules_v1.compiler.host_fields import FieldError
from rules_v1.compiler.instance_markers import KIND, METHODS, PATH, check, compile_markers, marker_fields

from .facility_rules import facility_insertion_limit
from .host_rules import SEGMENTS, _row_index, _set_row, host_choices, supported, write_placements
from .match_options import match_option_definitions
from .material_document import Diagnostic, EditResult
from .rules_document import validate_rules_project


SELECTED = "$selected"
SELECTOR_PATH = "/initialSetup/markerSelectors"


@dataclass(frozen=True)
class MarkerCall:
    event_id: str
    segment: str
    method_id: str
    receiver: Mapping
    parameters: Mapping
    grant_id: str | None = None
    selector_host: Mapping | None = None
    position: int | None = None
    otherwise: str | None = None


@dataclass(frozen=True)
class MarkerEdit:
    collection: str
    identifier: str
    value: Mapping | MarkerCall | None
    create: bool = False


def marker_definitions(project):
    return {row["id"]: marker_fields(row["body"]) for row in match_option_definitions(project)
            if row["kind"] == "material" and (row.get("body") or {}).get("materialKind") == "marker"}


def marker_rules(project):
    setup = project["document"].get("initialSetup") or {}
    return (setup.get("markerRules") or {}).get("rules", ())


def marker_selectors(project):
    setup = project["document"].get("initialSetup") or {}
    return {row["invocationId"]: row for row in setup.get("markerSelectors", ())}


def marker_calls(project):
    document = project["document"]
    setup = document.get("initialSetup") or {}
    definitions = marker_definitions(project)
    opening = {row["id"] for row in setup.get("materials", ()) if row["definitionId"] in definitions}
    marker_receivers = opening | {SELECTED}
    for row in document.get("invocations", ()):
        method = (row.get("methodBinding") or {}).get("methodId")
        receiver = row.get("receiverBinding") or {}
        if method in ("H.GRANT", "T.MARKER_COUNT", "T.MARKER_REMOVE") or (
            method == "T.REATTACH" and receiver.get("kind") == "material"
            and receiver.get("instanceId") in marker_receivers
        ):
            yield row


def marker_sources(project):
    document = project["document"]
    yield from (target for target in host_choices(document) if "stateId" not in target)
    for row in (document.get("initialSetup") or {}).get("cards", ()):
        yield {"kind": "material", "instanceId": row["id"]}


def marker_hosts(project):
    document = project["document"]
    setup = document.get("initialSetup") or {}
    definitions = {row["id"]: (row.get("body") or {}).get("materialKind")
                   for row in match_option_definitions(project) if row["kind"] == "material"}
    for source in host_choices(document):
        if "stateId" in source:
            yield {"matchId": "$match", "kind": "real_state", "instanceId": source["stateId"]}
        elif source["kind"] != "material":
            yield {"matchId": "$match", **source}
    for collection in ("cards", "materials"):
        for row in setup.get(collection, ()):
            kind = "card" if collection == "cards" else definitions.get(row["definitionId"])
            if kind and kind != "material":
                yield {"matchId": "$match", "kind": kind, "instanceId": row["id"]}


def _stage_rule(project, edit):
    setup = project["document"].setdefault("initialSetup", {})
    config = setup.get("markerRules", {"version": KIND, "rules": []})
    rules = config["rules"]
    positions = [i for i, row in enumerate(rules) if row["definitionId"] == edit.identifier]
    if edit.create == bool(positions) or len(positions) > 1:
        raise FieldError(PATH, "该定义已有规则，或原规则不存在。")
    value = edit.value
    if value is not None:
        if not isinstance(value, Mapping) or value.get("definitionId") != edit.identifier:
            raise FieldError(PATH, "请选择已有的标记物料定义。")
        value = deepcopy(dict(value))
        check("MarkerRule", value, PATH + "/rules")
    if value is None and any(row["methodBinding"]["methodId"] == "H.GRANT"
                             and (row.get("parameters") or {}).get("markerDef") == edit.identifier
                             for row in marker_calls(project)):
        raise FieldError(PATH, "请先删除引用该规则的授予动作。")
    _set_row(rules, positions[0] if positions else None, value)
    if rules:
        setup["markerRules"] = config
    else:
        setup.pop("markerRules", None)


def _selector(identifier, call):
    if call.method_id == "H.GRANT":
        if any(value is not None for value in (call.grant_id, call.selector_host, call.otherwise)):
            raise FieldError(SELECTOR_PATH, "授予动作使用来源对象。")
        return None
    if call.receiver == {"kind": "material", "instanceId": SELECTED}:
        check("Id", call.grant_id, SELECTOR_PATH + "/grantInvocationId")
        value = {"invocationId": identifier, "grantInvocationId": call.grant_id}
        if call.selector_host is not None:
            check("AttachmentTarget", call.selector_host, SELECTOR_PATH + "/host")
            value["host"] = deepcopy(dict(call.selector_host))
        if call.otherwise is not None:
            if call.method_id != "T.MARKER_COUNT" or call.parameters.get("operation", "consume") != "consume":
                raise FieldError(SELECTOR_PATH, "只有消费操作可以配置无标记时的备用动作。")
            check("Id", call.otherwise, SELECTOR_PATH + "/otherwise")
            value["otherwise"] = call.otherwise
        return value
    if any(value is not None for value in (call.grant_id, call.selector_host, call.otherwise)):
        raise FieldError(SELECTOR_PATH, "开局实例已具有固定编号。")
    return None


def _stage_call(project, edit):
    document = project["document"]
    calls = document.setdefault("invocations", [])
    editable = {row["id"] for row in marker_calls(project)}
    index = _row_index(calls, edit.identifier, lambda row: row["id"] in editable, edit.create, "/invocations")
    existing = calls[index] if index is not None else {}
    if "expansionBinding" in existing:
        raise FieldError("/invocations", "请先解除组合动作的绑定。")
    placements = list(write_placements(document, edit.identifier))
    if len(placements) > 1 or (edit.create and placements):
        raise FieldError("/events", "动作编号已被其他事件段引用。")
    source, old_position = None, None
    if placements:
        previous, segment, old_position = placements[0]
        source = previous["segments"][SEGMENTS[segment]]

    call, row, selector = edit.value, None, None
    if call is not None:
        if not isinstance(call, MarkerCall) or call.method_id not in METHODS:
            raise FieldError("/invocations", "请选择标记动作。")
        schema = METHODS[call.method_id]
        parameters = deepcopy(dict(call.parameters))
        if schema is not None:
            check(schema, parameters, "/invocations/parameters")
        elif parameters != {}:
            raise FieldError("/invocations/parameters", "移除操作的参数须留空。")
        if call.method_id != "H.GRANT" and call.receiver.get("kind") != "material":
            raise FieldError("/invocations/receiverBinding", "请选择标记实例。")
        selector = _selector(edit.identifier, call)
        event = next((row for row in document.get("events", ()) if row["id"] == call.event_id), None)
        if event is None or call.segment not in SEGMENTS or not isinstance(event.get("segments"), dict):
            raise FieldError("/events", "请选择带支付段或结果段的事件。")
        row = {
            **existing, "id": edit.identifier, "eventId": event["id"], "flowId": event["flowId"],
            "receiverBinding": deepcopy(dict(call.receiver)), "methodBinding": {"methodId": call.method_id},
            "parameters": parameters,
        }
        destination = event["segments"].setdefault(SEGMENTS[call.segment], [])
        new_order = [identifier for identifier in destination if identifier != edit.identifier]
        limit = facility_insertion_limit(project, call.segment, new_order)
        position = call.position
        if position is None:
            position = old_position if source is destination else limit
        if type(position) is not int or not 0 <= position <= limit:
            raise FieldError("/events", "请选择结果控制和组合动作前的有效位置。")
        if call.otherwise is not None:
            following = next((item for item in calls if item["id"] == call.otherwise), {})
            if (position >= len(new_order) or new_order[position] != call.otherwise
                    or (following.get("methodBinding") or {}).get("methodId") != "H.WRITE"):
                raise FieldError(SELECTOR_PATH, "备用动作须为同段紧随其后的属性写入。")
    if source is not None:
        source.pop(old_position)
    if row is not None:
        destination.insert(position, edit.identifier)
    _set_row(calls, index, row)

    setup = document.setdefault("initialSetup", {})
    selectors = setup.get("markerSelectors", [])
    selector_index = next((i for i, item in enumerate(selectors) if item["invocationId"] == edit.identifier), None)
    if selector is not None or selector_index is not None:
        _set_row(selectors, selector_index, selector)
        if selectors:
            setup["markerSelectors"] = selectors
        else:
            setup.pop("markerSelectors", None)


def stage_marker_edit(project, edit):
    """Stage the edit on a private draft pending compilation checks."""
    if not supported(project):
        raise FieldError("/schemaVersion", "实例标记需要 0.2.12 工程。请先另存升级。")
    check("Id", edit.identifier, PATH)
    if not edit.identifier.strip() or (edit.create and edit.value is None):
        raise FieldError(PATH, "请填写编号和配置。")
    if edit.collection == "rules":
        _stage_rule(project, edit)
    elif edit.collection == "calls":
        _stage_call(project, edit)
    else:
        raise FieldError(PATH, "请选择标记规则或事件动作。")


def apply_marker_rule(project: Mapping, edit: MarkerEdit | Sequence[MarkerEdit]) -> EditResult:
    """Validate a group of rules and placements before a single undoable adoption."""
    candidate = deepcopy(dict(project))
    try:
        for change in (edit,) if isinstance(edit, MarkerEdit) else edit:
            stage_marker_edit(candidate, change)
        diagnostics = validate_rules_project(candidate)
        if diagnostics:
            return EditResult(None, diagnostics)
        document = {**candidate["document"], "definitions": match_option_definitions(candidate)}
        compile_markers(document)
        if (document.get("initialSetup") or {}).get("markerSelectors"):
            check_marker_alternatives(document)
    except FieldError as error:
        return EditResult(None, [Diagnostic(error.path, str(error).partition(" · ")[2])])
    return EditResult(candidate, detail={"changed": candidate != project})
