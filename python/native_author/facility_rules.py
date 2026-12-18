"""Author transactions for 0.2.12 facility and dice configuration."""
from collections.abc import Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass

from rules_v1.compiler.facility_dice import KIND, PATH, compile_facility_dice
from rules_v1.compiler.host_fields import FieldError

from .host_rules import SEGMENTS, _result_controls, _row_index, _set_row, supported, write_placements
from .material_document import Diagnostic, EditResult
from .material_rules import resource_choices
from .match_options import match_option_definitions
from .rules_document import validate_rules_project


METHODS = {
    "T.PLACE": "购买或升级设施",
    "T.RECYCLE": "回收设施",
    "T.ROLL": "投掷或重掷",
    "T.SET_FACE": "指定骰面",
}
METHOD_GROUP = {"T.PLACE": "facilities", "T.RECYCLE": "facilities", "T.ROLL": "dice", "T.SET_FACE": "dice"}
MATERIAL_KIND = {"facilities": "site_piece", "dice": "die"}


@dataclass(frozen=True)
class FacilityCall:
    event_id: str
    segment: str
    method_id: str
    receiver: str
    parameters: Mapping
    dice: tuple[str, ...] = ()
    reroll_of: str | None = None
    position: int | None = None


@dataclass(frozen=True)
class FacilityOrDiceEdit:
    collection: str
    identifier: str
    value: Mapping | FacilityCall | None
    create: bool = False


def facility_rows(project, collection):
    setup = project["document"].get("initialSetup") or {}
    return (setup.get("facilityDice") or {}).get(collection, ())


def material_candidates(project, collection):
    _, templates, members = resource_choices(project)
    return {identifier: template for identifier, template in members.items()
            if templates.get(template) == MATERIAL_KIND[collection]}


def facility_calls(project):
    facilities = {row["instanceId"] for row in facility_rows(project, "facilities")}
    for row in project["document"].get("invocations", ()):
        method = (row.get("methodBinding") or {}).get("methodId")
        receiver = row.get("receiverBinding") or {}
        group = METHOD_GROUP.get(method)
        if group is None or receiver.get("kind") != "material":
            continue
        if group == "dice" or receiver.get("instanceId") in facilities:
            yield row


def _config(project):
    setup = project["document"].get("initialSetup")
    if not isinstance(setup, dict):
        raise FieldError(PATH, "请先配置开局物料。")
    return setup.setdefault("facilityDice", {"version": KIND, "facilities": [], "dice": [], "rolls": []})


def _stage_profile(project, edit):
    path = f"{PATH}/{edit.collection}"
    rows = _config(project)[edit.collection]
    positions = [index for index, row in enumerate(rows) if row["instanceId"] == edit.identifier]
    if edit.create == bool(positions) or len(positions) > 1:
        raise FieldError(path, "实例已有配置，或原配置不存在。")
    row = edit.value
    if row is None:
        if any(call["receiverBinding"]["instanceId"] == edit.identifier for call in facility_calls(project)):
            raise FieldError(path, "请先移除引用此实例配置的事件动作。")
    elif (not isinstance(row, Mapping) or row.get("instanceId") != edit.identifier
          or edit.identifier not in material_candidates(project, edit.collection)):
        raise FieldError(path, "请选择此类别下已有的开局实例。")
    _set_row(rows, positions[0] if positions else None, deepcopy(dict(row)) if row is not None else None)


def facility_insertion_limit(project, segment, order):
    if segment == "result" and order:
        tail = next((row for row in project["document"].get("invocations", ()) if row["id"] == order[-1]), {})
        if (tail.get("methodBinding") or {}).get("methodId") in _result_controls() or "expansionBinding" in tail:
            return len(order) - 1
    return len(order)


def _stage_call(project, edit):
    path = "/invocations"
    document = project["document"]
    calls = document.setdefault("invocations", [])
    editable = {row["id"] for row in facility_calls(project)}
    index = _row_index(calls, edit.identifier, lambda row: row["id"] in editable, edit.create, path)
    existing = calls[index] if index is not None else {}
    if existing.get("expansionBinding"):
        raise FieldError(path, "请先在组合动作中解除绑定。")
    placements = list(write_placements(document, edit.identifier))
    if len(placements) > 1 or edit.create and placements:
        raise FieldError("/events", "该动作编号已被其他事件段引用。")

    source, old_position = None, None
    if placements:
        previous, segment, old_position = placements[0]
        source = previous["segments"][SEGMENTS[segment]]

    call, row, roll = edit.value, None, None
    if call is not None:
        if not isinstance(call, FacilityCall) or call.method_id not in METHODS:
            raise FieldError(path, "请选择设施或骰子动作。")
        group = METHOD_GROUP[call.method_id]
        if not any(config["instanceId"] == call.receiver for config in facility_rows(project, group)):
            raise FieldError(path, "请先配置选中的设施或骰子。")
        event = next((row for row in document.get("events", ()) if row["id"] == call.event_id), None)
        if event is None or call.segment not in SEGMENTS or not isinstance(event.get("segments"), dict):
            raise FieldError("/events", "请选择带支付段或结果段的事件。")
        binding = existing.get("methodBinding", {})
        row = {
            **existing, "id": edit.identifier, "eventId": event["id"], "flowId": event["flowId"],
            "receiverBinding": {"kind": "material", "instanceId": call.receiver},
            "methodBinding": binding if binding.get("methodId") == call.method_id else {"methodId": call.method_id},
            "parameters": deepcopy(dict(call.parameters)),
        }
        destination = event["segments"].setdefault(SEGMENTS[call.segment], [])
        new_order = [identifier for identifier in destination if identifier != edit.identifier]
        limit = facility_insertion_limit(project, call.segment, new_order)
        position = call.position
        if position is None:
            position = old_position if source is destination else limit
        if type(position) is not int or not 0 <= position <= limit:
            raise FieldError("/events", "请选择结果控制和组合动作之前的有效位置。")
        if call.method_id == "T.ROLL" and (call.dice or call.reroll_of):
            roll = {"invocationId": edit.identifier, "dice": list(call.dice or (call.receiver,))}
            if call.reroll_of:
                roll["rerollOf"] = call.reroll_of
    if source is not None:
        source.pop(old_position)
    if row is not None:
        destination.insert(position, edit.identifier)
    _set_row(calls, index, row)
    rolls = _config(project)["rolls"]
    roll_index = next((i for i, item in enumerate(rolls) if item["invocationId"] == edit.identifier), None)
    if roll is not None or roll_index is not None:
        _set_row(rolls, roll_index, roll)


def stage_facility_edit(project, edit):
    """Stage an edit on a private candidate pending compiler validation."""
    if not supported(project):
        raise FieldError("/schemaVersion", "设施与骰子需要 0.2.12 工程。请先另存升级。")
    if not isinstance(edit.identifier, str) or not 1 <= len(edit.identifier.strip()) <= 128:
        raise FieldError(PATH, "请选择实例或填写 1–128 字符的动作编号。")
    if edit.create and edit.value is None:
        raise FieldError(PATH, "请填写配置。")
    if edit.collection in MATERIAL_KIND:
        _stage_profile(project, edit)
    elif edit.collection == "calls":
        _stage_call(project, edit)
    else:
        raise FieldError(PATH, "请选择设施、骰子或事件动作。")


def apply_facility_or_dice(
    project: Mapping, edit: FacilityOrDiceEdit | Sequence[FacilityOrDiceEdit],
) -> EditResult:
    """Validate grouped changes for adoption as one undoable author transaction."""
    candidate = deepcopy(dict(project))
    try:
        for change in (edit,) if isinstance(edit, FacilityOrDiceEdit) else edit:
            stage_facility_edit(candidate, change)
        diagnostics = validate_rules_project(candidate)
        if diagnostics:
            return EditResult(None, diagnostics)
        compile_facility_dice(dict(candidate["document"], definitions=match_option_definitions(candidate)))
    except ValueError as error:
        return EditResult(None, [Diagnostic(getattr(error, "path", PATH), str(error))])
    return EditResult(candidate, detail={"changed": candidate != project})
