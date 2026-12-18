"""Undoable edits to comparison rules in a native rules project."""

from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass

from rules_v1.compiler.compare_rules import PATH, compile_compares
from rules_v1.compiler.host_fields import FieldError, compile_fields

from .host_rules import supported
from .material_document import Diagnostic, EditResult
from .rules_assembly import assemble_project
from .rules_document import validate_rules_project


@dataclass(frozen=True)
class CompareRuleEdit:
    rule_id: str
    value: Mapping | None
    create: bool = False


def compare_rules(project):
    rows = (project["document"].get("initialSetup") or {}).get("compareRules", [])
    if not isinstance(rows, list):
        return ()
    return tuple(row for row in rows if isinstance(row, dict) and isinstance(row.get("id"), str))


def apply_compare_rule(project, edit):
    """Return a validated whole-project draft for a single author undo step."""
    if not supported(project):
        return EditResult(None, [Diagnostic("$.document.schemaVersion", "比牌规则需要双 0.2.12 工程。")])
    candidate = deepcopy(dict(project))
    try:
        setup = candidate["document"].setdefault("initialSetup", {})
        rows = setup.setdefault("compareRules", [])
        if not isinstance(rows, list):
            raise FieldError(PATH, "比牌规则需要是列表")
        matches = [index for index, row in enumerate(rows) if isinstance(row, Mapping)
                   and row.get("id") == edit.rule_id]
        if (not isinstance(edit.rule_id, str) or not edit.rule_id.strip()
                or (edit.create and (matches or edit.value is None))
                or (not edit.create and len(matches) != 1)):
            raise FieldError(PATH, "请填写唯一规则编号，或选择一条已有比牌规则")
        if edit.value is None:
            rows.pop(matches[0])
            if not rows:
                setup.pop("compareRules")
        else:
            if not isinstance(edit.value, Mapping) or edit.value.get("id") != edit.rule_id:
                raise FieldError(PATH, "编辑时请沿用比牌规则编号")
            row = deepcopy(dict(edit.value))
            if edit.create:
                rows.append(row)
            else:
                rows[matches[0]] = row
        diagnostics = validate_rules_project(candidate)
        if diagnostics:
            return EditResult(None, diagnostics)
        if rows:
            assembled = assemble_project(candidate, include_dependencies=True)
            if not assembled.ok:
                return EditResult(None, assembled.diagnostics)
            fields, _ = compile_fields(assembled.document)
            compile_compares(assembled.document, fields)
    except FieldError as error:
        return EditResult(None, [Diagnostic(error.path, str(error).partition(" · ")[2])])
    return EditResult(candidate, detail={"changed": candidate != project})

