"""Reversible author edits for the 0.2.12 host lifecycle contract."""
from collections.abc import Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass
from typing import Any

from rules_v1.compiler.host_fields import key

from .host_rules import SEGMENTS, _result_controls, host_choices, supported, write_placements
from .material_document import Diagnostic, EditResult
from .rules_document import validate_rules_project


PATH = "/initialSetup/hostLifecycle"
VERSION = "host-lifecycle/1"
METHODS = {"timers": "H.TIMER", "registers": "H.REGISTER"}
SLOT_IDS = {"timers": "timerId", "registers": "registerId"}
OPERATIONS = {
    "timers": {"start": "启动", "pause": "暂停", "resume": "继续", "adjust": "调整", "cancel": "取消"},
    "registers": {"write": "写入", "seal": "封存", "release": "释放"},
}


class LifecycleEditError(ValueError):
    def __init__(self, path, message):
        self.path = path
        super().__init__(message)


@dataclass(frozen=True)
class LifecycleCall:
    event_id: str
    segment: str
    collection: str
    target: Mapping[str, str]
    parameters: Mapping[str, Any]


@dataclass(frozen=True)
class LifecycleEdit:
    collection: str
    identifier: str | tuple[str, str, str | None, str]
    value: Mapping[str, Any] | LifecycleCall | None
    create: bool = False


def lifecycle_rows(doc, collection):
    return ((doc.get("initialSetup") or {}).get("hostLifecycle") or {}).get(collection, ())


def lifecycle_calls(doc):
    return (row for row in doc.get("invocations", ())
            if (row.get("methodBinding") or {}).get("methodId") in METHODS.values())


def slot_key(collection, row):
    return (*key(row["target"]), row[SLOT_IDS[collection]])


def lifecycle_hosts(doc):
    yield from host_choices(doc)
    for row in (doc.get("initialSetup") or {}).get("cards", ()):
        yield {"kind": "material", "instanceId": row["id"]}


def call_parameters(collection, identifier, operation, *, deadline=0, reason="", value=None):
    slot = {SLOT_IDS[collection]: identifier, "operation": operation}
    if collection == "registers":
        return {"slotRef": slot, "value": value if operation == "write" else None}
    if reason:
        slot["reason"] = reason
    return {"slotRef": slot, "deadline": deadline if operation in ("start", "adjust") else 0}


def _position(rows, predicate, create, path):
    positions = [index for index, row in enumerate(rows) if predicate(row)]
    if create and not positions:
        return None
    if not create and len(positions) == 1:
        return positions[0]
    raise LifecycleEditError(path, "编号已占用或找不到原条目。")


def _replace(rows, index, value):
    if value is None:
        rows.pop(index)
    elif index is None:
        rows.append(value)
    else:
        rows[index] = value


def _stage_declaration(doc, edit):
    collection = edit.collection
    setup = doc.get("initialSetup")
    if not isinstance(setup, dict):
        raise LifecycleEditError(PATH, "请先配置开局。")
    config = setup.setdefault("hostLifecycle", {"version": VERSION, "timers": [], "registers": []})
    rows = config[collection]
    index = _position(rows, lambda row: slot_key(collection, row) == edit.identifier,
                      edit.create, f"{PATH}/{collection}")
    value = edit.value
    if value is not None:
        if not isinstance(value, Mapping) or not isinstance(value.get("target"), Mapping):
            raise LifecycleEditError(PATH, "请选择宿主并填写能力编号。")
        updated_key = (*key(value["target"]), value.get(SLOT_IDS[collection]))
        if updated_key != edit.identifier or not str(updated_key[-1] or "").strip():
            raise LifecycleEditError(PATH, "请保留选定的宿主和能力编号。")
        value = deepcopy(dict(value))
    _replace(rows, index, value)


def _stage_call(doc, edit):
    path = "/invocations"
    calls = doc.setdefault("invocations", [])
    index = _position(calls, lambda row: row["id"] == edit.identifier, edit.create, path)
    existing = calls[index] if index is not None else {}
    if existing and ((existing.get("methodBinding") or {}).get("methodId") not in METHODS.values()
                     or existing.get("expansionBinding")):
        raise LifecycleEditError(path, "该编号属于其他动作或仍在组合动作中。")
    placements = list(write_placements(doc, edit.identifier))
    if len(placements) > 1 or (edit.create and placements):
        raise LifecycleEditError("/events", "该动作仍被其他事件段引用。")

    row, destination = None, None
    if edit.value is not None:
        call = edit.value
        if not isinstance(call, LifecycleCall) or call.collection not in METHODS:
            raise LifecycleEditError(path, "请选择计时或寄存操作。")
        event = next((row for row in doc.get("events", ()) if row["id"] == call.event_id), None)
        if event is None or call.segment not in SEGMENTS or not isinstance(event.get("segments"), dict):
            raise LifecycleEditError("/events", "请选择带支付段或结果段的事件。")
        method = METHODS[call.collection]
        binding = existing.get("methodBinding", {})
        row = {
            **existing, "id": edit.identifier, "eventId": event["id"], "flowId": event["flowId"],
            "receiverBinding": deepcopy(dict(call.target)),
            "methodBinding": binding if binding.get("methodId") == method else {"methodId": method},
            "parameters": deepcopy(dict(call.parameters)),
        }
        destination = event["segments"].setdefault(SEGMENTS[call.segment], [])

    previous = placements[0] if placements else None
    if previous is None or previous[0]["segments"][SEGMENTS[previous[1]]] is not destination:
        if previous:
            event, segment, position = previous
            event["segments"][SEGMENTS[segment]].pop(position)
        if destination is not None:
            position = len(destination)
            if call.segment == "result" and destination:
                tail = next((row for row in calls if row["id"] == destination[-1]), {})
                tail_method = (tail.get("methodBinding") or {}).get("methodId")
                if tail_method in _result_controls() or "expansionBinding" in tail:
                    position -= 1
            destination.insert(position, edit.identifier)
    _replace(calls, index, row)


def stage_lifecycle_edit(project, edit):
    """Stage an edit on a private candidate. Cross-references are checked at adoption."""
    if not supported(project):
        raise LifecycleEditError("/schemaVersion", "计时与寄存需要 0.2.12 工程。请先另存升级。")
    if not edit.identifier or (edit.create and edit.value is None):
        raise LifecycleEditError(PATH, "请填写编号和配置。")
    doc = project["document"]
    if edit.collection in METHODS:
        _stage_declaration(doc, edit)
    elif edit.collection == "calls" and isinstance(edit.identifier, str) and edit.identifier.strip():
        _stage_call(doc, edit)
    else:
        raise LifecycleEditError(PATH, "请选择计时器、寄存器或事件动作。")


def apply_host_lifecycle(
    project: Mapping[str, Any], edit: LifecycleEdit | Sequence[LifecycleEdit]
) -> EditResult:
    """Validate all changes together and return one candidate for the window history."""
    from rules_v1.compiler.host_lifecycle import compile_lifecycle

    candidate = deepcopy(dict(project))
    try:
        if not supported(project):
            raise LifecycleEditError("/schemaVersion", "计时与寄存需要 0.2.12 工程。请先另存升级。")
        for change in (edit,) if isinstance(edit, LifecycleEdit) else edit:
            stage_lifecycle_edit(candidate, change)
        diagnostics = validate_rules_project(candidate)
        if diagnostics:
            return EditResult(None, diagnostics)
        compile_lifecycle(candidate["document"])
    except ValueError as error:
        return EditResult(None, [Diagnostic(getattr(error, "path", PATH), str(error))])
    return EditResult(candidate, detail={"changed": candidate != project})
