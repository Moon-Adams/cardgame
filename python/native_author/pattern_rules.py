"""Transactional edits of the 0.2.12 author-side pattern dictionary."""
from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass

from rules_v1.compiler.pattern_config import (
    DICTIONARY_KIND, PatternConfigError, check_shape, compile_dictionaries,
)

from .material_document import Diagnostic, EditResult
from .rules_assembly import assemble_project


VERSION = "0.2.12"


@dataclass(frozen=True)
class DictionaryEdit:
    dictionary: Mapping
    previous_id: str | None = None


def author_dictionaries(project: Mapping) -> list[dict]:
    return [row for row in project["document"].get("patterns", ())
            if isinstance(row, dict) and row.get("kind") == DICTIONARY_KIND]


def apply_dictionary(project: Mapping, edit: DictionaryEdit) -> EditResult:
    """Validate a candidate against assembled card definitions and preserve its author envelope."""
    document = project.get("document")
    if not isinstance(document, Mapping) or (
            document.get("schemaVersion"), document.get("semanticVersion")) != (VERSION, VERSION):
        return EditResult(None, [Diagnostic("$.document.schemaVersion", "牌型字典需要 0.2.12 工程")])
    candidate = deepcopy(dict(project))
    rows = candidate["document"].setdefault("patterns", [])
    if not isinstance(rows, list):
        return EditResult(None, [Diagnostic("/patterns", "牌型列表需要是数组")])
    index = len(rows)
    if edit.previous_id is not None:
        targets = [i for i, row in enumerate(rows)
                   if isinstance(row, Mapping) and row.get("kind") == DICTIONARY_KIND
                   and row.get("id") == edit.previous_id]
        if len(targets) != 1:
            return EditResult(None, [Diagnostic("/patterns", "要编辑的牌型字典不存在或标识重复")])
        index = targets[0]

    row = deepcopy(dict(edit.dictionary))
    path = f"/patterns/{index}"
    try:
        check_shape(row, "AuthorDictionary", path)
        if any(i != index and isinstance(other, Mapping) and other.get("id") == row["id"]
               for i, other in enumerate(rows)):
            raise PatternConfigError(f"{path}/id", "字典与同集合另一条目同名")
        if index == len(rows):
            rows.append(row)
        else:
            rows[index] = row
        assembled = assemble_project(candidate, include_dependencies=True)
        if not assembled.ok:
            return EditResult(None, assembled.diagnostics)
        compile_dictionaries(rows, assembled.document.get("definitions", ()))
    except PatternConfigError as error:
        return EditResult(None, [Diagnostic(error.path, error.message)])
    return EditResult(candidate)
