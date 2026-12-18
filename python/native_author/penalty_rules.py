"""Undoable author transactions for match-and-penalty rules."""

from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass

from rules_v1.compiler.host_fields import FieldError, compile_fields
from rules_v1.compiler.penalty_rules import PATH, compile_penalties

from .host_rules import supported
from .material_document import Diagnostic, EditResult
from .rules_assembly import assemble_project
from .rules_document import validate_rules_project


@dataclass(frozen=True)
class PenaltyEdit:
    identifier: str
    value: Mapping | None
    create: bool = False


def penalty_rules(project):
    rows = (project["document"].get("initialSetup") or {}).get("penaltyRules", [])
    if not isinstance(rows, list):
        return ()
    return tuple(row for row in rows if isinstance(row, Mapping) and isinstance(row.get("id"), str))


def apply_penalty_rule(project: Mapping, edit: PenaltyEdit) -> EditResult:
    if not supported(project):
        return EditResult(None, [Diagnostic("$.document.schemaVersion", "出牌与罚牌需要双 0.2.12 工程。")])
    candidate = deepcopy(dict(project))
    try:
        setup = candidate["document"].setdefault("initialSetup", {})
        rows = setup.setdefault("penaltyRules", [])
        if not isinstance(rows, list):
            raise FieldError(PATH, "出牌与罚牌规则需要是列表。")
        positions = [i for i, row in enumerate(rows)
                     if isinstance(row, Mapping) and row.get("id") == edit.identifier]
        if (not edit.identifier or (edit.create and (positions or edit.value is None))
                or (not edit.create and len(positions) != 1)):
            raise FieldError(PATH, "请选择唯一的规则编号或已有规则。")
        if edit.value is None:
            rows.pop(positions[0])
            if not rows:
                setup.pop("penaltyRules")
        else:
            if not isinstance(edit.value, Mapping) or edit.value.get("id") != edit.identifier:
                raise FieldError(PATH, "请沿用规则编号。")
            row = deepcopy(dict(edit.value))
            if edit.create:
                rows.append(row)
            else:
                rows[positions[0]] = row
        diagnostics = validate_rules_project(candidate)
        if diagnostics:
            return EditResult(None, diagnostics)
        if edit.value is not None:
            assembled = assemble_project(candidate, include_dependencies=True)
            if not assembled.ok:
                return EditResult(None, assembled.diagnostics)
            compile_penalties(assembled.document, compile_fields(assembled.document)[0])
    except FieldError as error:
        return EditResult(None, [Diagnostic(error.path, str(error).partition(" · ")[2])])
    return EditResult(candidate, detail={"changed": candidate != project})
