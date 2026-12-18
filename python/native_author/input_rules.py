"""Author transactions for the 0.2.12 multiplayer input declaration."""
from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass
from typing import Any

from rules_v1.compiler.host_fields import FieldError
from rules_v1.compiler.input_collection import KIND, compile_collections

from .host_rules import supported
from .lifecycle_rules import lifecycle_rows
from .material_document import Diagnostic, EditResult
from .rules_document import validate_rules_project


@dataclass(frozen=True)
class InputRuleEdit:
    flow_id: str
    round_id: str
    value: Mapping[str, Any] | None
    create: bool = False


def input_rules(doc):
    """Return this editor's rows, alongside their owning flow."""
    for flow in doc.get("flows", ()):
        for row in flow.get("inputRounds") or ():
            if isinstance(row, dict) and "collection" in row:
                yield flow["id"], row


def deadline_timers(doc, round_id):
    for timer in lifecycle_rows(doc, "timers"):
        if timer.get("service") == {"kind": "input", "id": round_id}:
            yield timer["timerId"]


def _stage(doc, edit):
    flow = next((row for row in doc.get("flows", ()) if row["id"] == edit.flow_id), None)
    path = f"/flows/{edit.flow_id}/inputRounds"
    if flow is None or not isinstance(flow.get("inputRounds", []), list):
        raise FieldError(path, "请选择可编辑的流程")
    rows = flow.setdefault("inputRounds", [])
    index = next((i for i, row in enumerate(rows) if isinstance(row, Mapping)
                  and row.get("id") == edit.round_id), None)
    if edit.create:
        identifiers = {row.get("id") for owner in doc.get("flows", ())
                       for row in (owner.get("inputRounds") or ()) if isinstance(row, Mapping)}
        if not isinstance(edit.round_id, str) or not edit.round_id.strip() or edit.round_id in identifiers:
            raise FieldError(path, "请输入工程内唯一的输入轮编号")
    elif index is None or not isinstance(rows[index].get("collection"), Mapping) or rows[index]["collection"].get("version") != KIND:
        raise FieldError(path, "请选择当前工程内可编辑的多人输入轮")

    if edit.value is None:
        if index is None:
            raise FieldError(path, "请选择要删除的输入轮")
        if next(deadline_timers(doc, edit.round_id), None) is not None:
            raise FieldError(path, "请先在计时与寄存中解除该输入轮的截止绑定")
        rows.pop(index)
        if not rows:
            flow.pop("inputRounds")
        return

    row = deepcopy(dict(edit.value))
    if row.get("id") != edit.round_id or "collection" not in row:
        raise FieldError(path, "请输入稳定的轮编号和收集规则")
    state = row.get("stateId")
    if state not in flow["states"]:
        raise FieldError(path + "/stateId", "请选择本流程的实状态")
    if any(i != index and isinstance(other, Mapping) and other.get("stateId") == state
           for i, other in enumerate(rows)):
        raise FieldError(path + "/stateId", "这个实状态已有输入轮")
    players = {p["id"] for p in doc.get("definitions", ()) if p["kind"] == "player"}
    refs = row.get("participantRefs")
    if (not isinstance(refs, list) or not refs or
            any(not isinstance(ref, str) or ref not in players for ref in refs) or len(set(refs)) != len(refs)):
        raise FieldError(path + "/participantRefs", "至少选择一位不同的已声明玩家")
    if index is None:
        rows.append(row)
    else:
        rows[index] = row


def apply_input_rule(project: Mapping, edit: InputRuleEdit) -> EditResult:
    """Validate and return one reversible document candidate."""
    if not supported(project):
        return EditResult(None, [Diagnostic("$.document.schemaVersion", "多人输入需要双 0.2.12 工程")])
    candidate = deepcopy(dict(project))
    doc = candidate["document"]
    try:
        _stage(doc, edit)
        diagnostics = validate_rules_project(candidate)
        if diagnostics:
            return EditResult(None, diagnostics)
        compile_collections({"definitions": [], **doc})
    except FieldError as error:
        return EditResult(None, [Diagnostic(error.path, str(error).partition(" · ")[2])])
    return EditResult(candidate, detail={"changed": candidate != project})

