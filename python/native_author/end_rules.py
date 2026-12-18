"""Undoable author operations for finite match-end worklists."""
from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass
import json

from rules_v1.compiler.host_fields import FieldError, compile_fields
from rules_v1.compiler.match_end import compile_end_rules, validator

from .host_rules import declarations, supported
from .material_document import Diagnostic, EditResult
from .rules_document import validate_rules_project


PATH = "/initialSetup/endRules"


@dataclass(frozen=True)
class EndRuleEdit:
    rule_id: str
    value: Mapping | None
    create: bool = False


def end_rules(project):
    setup = project["document"].get("initialSetup") or {}
    rows = setup.get("endRules", [])
    return tuple(row for row in rows if isinstance(row, Mapping)) if isinstance(rows, list) else ()


def end_rule_shape_problem(project):
    setup = project["document"].get("initialSetup") or {}
    error = next(validator().iter_errors(setup.get("endRules", [])), None)
    return Diagnostic(PATH + error.json_path[1:], error.message) if error else None


def end_invocations(project, editing=None):
    doc = project["document"]
    occupied = {row.get("endInvocationId") for row in end_rules(project) if row.get("id") != editing}
    events = {row["id"]: row for row in doc["events"]}
    for call in doc["invocations"]:
        event_id = call.get("eventId")
        event = events.get(event_id, {})
        result = (event.get("segments") or {}).get("resultInvocationIds", [])
        if (call["id"] not in occupied and result[-1:] == [call["id"]]
                and (call.get("methodBinding") or {}).get("methodId") == "M.END"):
            yield call["id"], event_id


def end_step_events(project):
    doc = project["document"]
    setup = doc.get("initialSetup") or {}
    windows = (setup.get("responseRules") or {}).get("windows", ())
    sources = {row.get("eventId") for row in windows}
    calls = {call["id"]: call for call in doc["invocations"]}
    for event in doc["events"]:
        parts = event.get("segments") or {}
        results = parts.get("resultInvocationIds") or ()
        if (not results or parts.get("paymentInvocationIds") or event["id"] in sources
                or any(event.get(key) for key in ("trigger", "transition", "control", "condition", "conditionGraph"))):
            continue
        if all(
            (call.get("methodBinding") or {}).get("methodId") in ("H.WRITE", "Z.TRANSFER")
            and call.get("eventId") == event["id"] and call.get("flowId") == event["flowId"]
            and "$source" not in json.dumps(call.get("parameters"))
            for call in (calls.get(identifier, {}) for identifier in results)
        ):
            yield event["id"], event["flowId"]


def end_result_fields(project):
    return tuple((row["target"]["instanceId"], row["field"])
                 for row in declarations(project["document"])
                 if row["target"]["kind"] == "player" and row["type"] == "integer")


def apply_end_rule(project: Mapping, edit: EndRuleEdit) -> EditResult:
    if not supported(project):
        return EditResult(None, [Diagnostic("$.document.schemaVersion", "终局配置需要双 0.2.12 工程。")])
    candidate = deepcopy(dict(project))
    doc = candidate["document"]
    setup = doc.get("initialSetup") or {}
    doc["initialSetup"] = setup
    try:
        rows = setup.get("endRules", [])
        if not isinstance(rows, list):
            raise FieldError(PATH, "已有终局配置格式不受支持。")
        matches = [i for i, row in enumerate(rows) if isinstance(row, Mapping) and row.get("id") == edit.rule_id]
        if (not isinstance(edit.rule_id, str) or not edit.rule_id.strip()
                or (edit.create and (matches or edit.value is None))
                or (not edit.create and len(matches) != 1)):
            raise FieldError(PATH, "请填写唯一的终局规则编号，或选择一条已有规则。")
        if edit.value is None:
            rows.pop(matches[0])
        elif not isinstance(edit.value, Mapping) or edit.value.get("id") != edit.rule_id:
            raise FieldError(PATH, "编辑规则时沿用原编号。")
        elif edit.create:
            rows.append(deepcopy(dict(edit.value)))
        else:
            rows[matches[0]] = deepcopy(dict(edit.value))
        if rows:
            setup["endRules"] = rows
        else:
            setup.pop("endRules", None)
        diagnostics = validate_rules_project(candidate)
        if diagnostics:
            return EditResult(None, diagnostics)
        if rows:
            fields, _ = compile_fields(doc)
            compile_end_rules(doc, fields)
    except FieldError as error:
        return EditResult(None, [Diagnostic(error.path, str(error).partition(" · ")[2])])
    return EditResult(candidate, detail={"changed": candidate != project})
