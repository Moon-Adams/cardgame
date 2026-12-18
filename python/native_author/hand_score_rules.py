"""Apply a hand-score rule as one native author transaction."""
from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass

from rules_v1.compiler.host_fields import FieldError
from rules_v1.compiler.pattern_config import PatternConfigError, compile_dictionaries

from .host_rules import supported
from .material_document import Diagnostic, EditResult
from .rules_assembly import assemble_project
from .rules_document import validate_rules_project


KIND = "hand-score/1"


@dataclass(frozen=True)
class HandScoreEdit:
    rule_id: str
    value: Mapping | None
    create: bool = False


def hand_score_rules(project: Mapping) -> tuple[dict, ...]:
    return tuple(row for row in project["document"].get("queries", ())
                 if isinstance(row, dict) and row.get("kind") == KIND)


def apply_hand_score_rule(project: Mapping, edit: HandScoreEdit) -> EditResult:
    if not supported(project):
        return EditResult(None, [Diagnostic("$.document.schemaVersion", "和牌计分需要双 0.2.12 工程。")])
    candidate = deepcopy(dict(project))
    document = candidate["document"]
    rows = document.setdefault("queries", [])
    if not isinstance(rows, list):
        return EditResult(None, [Diagnostic("/queries", "查询列表需要是数组。")])
    matches = [index for index, row in enumerate(rows)
               if isinstance(row, Mapping) and row.get("id") == edit.rule_id]
    if edit.create:
        if matches or edit.value is None:
            return EditResult(None, [Diagnostic("/queries", "请填写唯一的和牌计分规则编号。")])
        index = len(rows)
    else:
        if len(matches) != 1 or rows[matches[0]].get("kind") != KIND:
            return EditResult(None, [Diagnostic("/queries", "请选择已有的和牌计分规则。")])
        index = matches[0]
    path = f"/queries/{index}"
    if edit.value is None:
        rows.pop(index)
    else:
        if edit.value.get("id") != edit.rule_id or edit.value.get("kind") != KIND:
            return EditResult(None, [Diagnostic(path, "保存时请沿用规则的编号和类型。")])
        rows[index:index + 1] = [deepcopy(dict(edit.value))]
    diagnostics = validate_rules_project(candidate)
    if diagnostics:
        return EditResult(None, diagnostics)
    if edit.value is not None:
        # Use the production compiler for rule semantics and assembled material fields.
        from rules_v1.compiler.hand_score import compile_hand_score

        assembly = assemble_project(candidate, include_dependencies=True)
        if not assembly.ok:
            return EditResult(None, assembly.diagnostics)
        definitions = assembly.document.get("definitions", ())
        try:
            dictionaries = compile_dictionaries(assembly.document.get("patterns", ()), definitions)
            reference = edit.value.get("dictionary")
            dictionary = next((row for row in dictionaries
                               if isinstance(reference, Mapping) and row["id"] == reference.get("id")
                               and row["version"] == reference.get("version")), None)
            if dictionary is None:
                raise FieldError(f"{path}/dictionary", "请选择已有字典及其版本。")
            compile_hand_score(rows[index], dictionary, path=path, definitions=definitions)
        except PatternConfigError as error:
            return EditResult(None, [Diagnostic(error.path, error.message)])
        except FieldError as error:
            return EditResult(None, [Diagnostic(error.path, getattr(error, "message", str(error)))])
    return EditResult(candidate, detail={"changed": candidate != project})



# Native author fragments retain just one editable page, outside the runtime package.
PART_FIELDS = {"group": ("roles", "layouts"), "terms": ("terms", "eligibility"),
               "formula": ("formulas", "outputs")}


def check_score_part(part, section):
    from rules_v1.compiler.hand_score import shape_problem

    keys = PART_FIELDS[section]
    if (not isinstance(part, dict) or part.get("format") != "score-part/1"
            or part.get("section") != section or set(part) != {"format", "section", *keys}):
        raise ValueError("请打开与当前页相同类型的规则片段。")
    for key in keys:
        error = shape_problem(part[key], "AuthorHandScore/properties/" + key, "/" + key)
        if error is not None:
            raise ValueError(f"请检查本页的内容（{error}）。")
        if isinstance(part[key], list):
            ids = [item["id"] for item in part[key]]
            if len(set(ids)) != len(ids):
                raise ValueError("本页有重复的编号。")
    if section == "group":
        roles = {row["id"] for row in part["roles"]}
        if any(group not in roles for layout in part["layouts"] for group in layout["groups"]):
            raise ValueError("组合中有尚未定义的组。")
