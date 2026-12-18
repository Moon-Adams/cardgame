"""Author transactions for the 0.2.12 host field contract."""
from collections.abc import Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass
from functools import cache
from typing import Any

from rules_v1.compiler.host_fields import KIND, FieldError, compile_fields, key
from rules_v1.model.loader import load_method_catalog, schema_dir_for_version

from .material_document import Diagnostic, EditResult
from .rules_document import validate_rules_project


VERSION = "0.2.12"
SEGMENTS = {"payment": "paymentInvocationIds", "result": "resultInvocationIds"}
HOST_LABELS = {"match": "对局", "player": "玩家", "material": "物料",
               "region": "区域", "flow": "流程"}


@dataclass(frozen=True)
class HostWrite:
    event_id: str
    segment: str
    field_id: str
    operation: str
    value: str | int | bool | None = None


@dataclass(frozen=True)
class HostFieldEdit:
    collection: str
    identifier: str
    # None removes an existing declaration or write. Existing IDs are stable.
    value: Mapping[str, Any] | HostWrite | None
    create: bool = False


def supported(project):
    doc = project["document"]
    return doc.get("schemaVersion") == doc.get("semanticVersion") == VERSION


def declarations(doc):
    return [row for row in doc.get("queries", ()) if row.get("kind") == KIND]


def host_choices(doc):
    yield {"kind": "match", "instanceId": "$match"}
    for row in doc.get("definitions", ()):
        if row["kind"] in ("player", "region"):
            yield {"kind": row["kind"], "instanceId": row["id"]}
    for row in (doc.get("initialSetup") or {}).get("materials", ()):
        yield {"kind": "material", "instanceId": row["id"]}
    for flow in doc.get("flows", ()):
        yield {"kind": "flow", "instanceId": flow["id"]}
        for state in flow["states"]:
            yield {"kind": "flow", "instanceId": flow["id"], "stateId": state}


def host_label(target):
    kind, instance, state = key(target)
    if kind == "match":
        return "本局"
    if state is not None:
        return f"实状态 · {instance} → {state}"
    return f"{HOST_LABELS.get(kind, kind)} · {instance}"


def host_writes(doc):
    cards = {card["id"] for card in (doc.get("initialSetup") or {}).get("cards", ())}
    for call in doc.get("invocations", ()):
        target = call.get("receiverBinding", {})
        if (call.get("methodBinding", {}).get("methodId") == "H.WRITE"
                and not (target.get("kind") in ("material", "card") and target.get("instanceId") in cards)):
            yield call


def write_placements(doc, identifier):
    for event in doc.get("events", ()):
        for segment, name in SEGMENTS.items():
            ids = (event.get("segments") or {}).get(name, ())
            for position, call_id in enumerate(ids):
                if call_id == identifier:
                    yield event, segment, position


def _row_index(rows, identifier, editable, create, path):
    positions = [i for i, row in enumerate(rows) if row["id"] == identifier]
    if create and not positions:
        return None
    if not create and len(positions) == 1 and editable(rows[positions[0]]):
        return positions[0]
    raise FieldError(path, "编号已占用或找不到可修改的条目")


def _set_row(rows, index, row):
    if row is None:
        rows.pop(index)
    elif index is None:
        rows.append(row)
    else:
        rows[index] = row


def _stage_field(doc, edit):
    rows = doc.setdefault("queries", [])
    index = _row_index(rows, edit.identifier, lambda row: row.get("kind") == KIND, edit.create, "/queries")
    row = edit.value
    if row is not None:
        if not isinstance(row, Mapping) or row.get("kind") != KIND or row.get("id") != edit.identifier:
            raise FieldError("/queries", "请选择稳定编号的宿主属性")
        row = deepcopy(dict(row))
    _set_row(rows, index, row)


@cache
def _result_controls():
    catalog = load_method_catalog(schema_dir_for_version(VERSION))
    return {row["methodId"] for row in catalog["methods"]
            if "result_control" in row.get("allowedSegments", ())}


def _stage_write(doc, edit):
    calls = doc.setdefault("invocations", [])
    editable = {row["id"] for row in host_writes(doc)}
    index = _row_index(calls, edit.identifier, lambda row: row["id"] in editable,
                       edit.create, "/invocations")
    if index is not None and calls[index].get("expansionBinding"):
        raise FieldError("/invocations", "请先在组合动作中解除这条写入的组合绑定")
    placements = list(write_placements(doc, edit.identifier))
    if edit.create and placements:
        raise FieldError("/events", "该动作编号仍被事件引用")

    row = None
    new_segment = None
    if edit.value is not None:
        write = edit.value
        if not isinstance(write, HostWrite):
            raise FieldError("/invocations", "请选择事件段和写入属性")
        events = [row for row in doc.get("events", ()) if row["id"] == write.event_id]
        segment = SEGMENTS.get(write.segment)
        if len(events) != 1 or not segment or not isinstance(events[0].get("segments"), dict):
            raise FieldError("/events", "请选择带支付或结果段的事件")
        event = events[0]
        fields = [row for row in declarations(doc) if row["id"] == write.field_id]
        if len(fields) != 1 or write.operation not in fields[0]["writes"]:
            raise FieldError("/queries", "请选择已开放此操作的属性")
        field = fields[0]
        target = field["target"]
        parameters = {"fieldPath": field["field"], "operation": write.operation}
        if write.operation != "reset":
            parameters["value"] = write.value
        row = {**(calls[index] if index is not None else {}),
               "id": edit.identifier, "flowId": event.get("flowId"), "eventId": write.event_id,
               "receiverBinding": deepcopy(target),
               "methodBinding": calls[index]["methodBinding"] if index is not None else {"methodId": "H.WRITE"},
               "parameters": parameters}
        new_segment = event["segments"].setdefault(segment, [])

    keep_position = (len(placements) == 1 and
                     placements[0][0]["segments"][SEGMENTS[placements[0][1]]] is new_segment)
    if not keep_position:
        for event, segment, position in reversed(placements):
            event["segments"][SEGMENTS[segment]].pop(position)
        if new_segment is not None:
            index_by_id = {call["id"]: call for call in calls}
            position = len(new_segment)
            if write.segment == "result" and new_segment:
                tail = index_by_id.get(new_segment[-1], {})
                method = tail.get("methodBinding", {}).get("methodId")
                if method in _result_controls() or "expansionBinding" in tail:
                    # A final expansion can also end in a terminal method.
                    position -= 1
            new_segment.insert(position, edit.identifier)
    _set_row(calls, index, row)


def stage_edit(project, edit):
    """Mutate only a private dialog candidate. Validate the whole edit at adoption."""
    if not supported(project):
        raise FieldError("/schemaVersion", "宿主属性需要另存为 0.2.12 工程")
    if not edit.identifier or not edit.identifier.strip() or (edit.create and edit.value is None):
        raise FieldError("", "请填写编号和配置")
    doc = project["document"]
    if edit.collection == "field":
        _stage_field(doc, edit)
    elif edit.collection == "write":
        _stage_write(doc, edit)
    else:
        raise FieldError("", "请选择宿主属性或写入动作")


def apply_host_fields(project: Mapping[str, Any], edit: HostFieldEdit | Sequence[HostFieldEdit]) -> EditResult:
    """Apply field declarations and event placements as one reversible author edit."""
    candidate = deepcopy(dict(project))
    try:
        if not supported(project):
            raise FieldError("/schemaVersion", "宿主属性需要另存为 0.2.12 工程")
        for change in (edit,) if isinstance(edit, HostFieldEdit) else edit:
            stage_edit(candidate, change)
        diagnostics = validate_rules_project(candidate)
        if diagnostics:
            return EditResult(None, diagnostics)
        compile_fields(candidate["document"])
    except FieldError as error:
        return EditResult(None, [Diagnostic(error.path, str(error).partition(" · ")[2])])
    return EditResult(candidate, detail={"changed": candidate != project})
