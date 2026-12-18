"""编辑开局席位、归属和控制人，沿用工程校验与撤销边界。"""
from collections.abc import Mapping
from copy import deepcopy

from . import material_document as md
from . import rules_document as rd


def setup_diagnostics(document: Mapping, path: str) -> list[md.Diagnostic]:
    setup = document.get("initialSetup")
    if not isinstance(setup, Mapping) or "tableSetup" not in setup:
        return []
    from rules_v1.domain.table_setup import check_table_setup

    definitions = document.get("definitions", [])
    players = [d["id"] for d in definitions if d["kind"] == "player"]
    regions = [d["id"] for d in definitions if d["kind"] == "region"]
    return [md.Diagnostic(f"{path}.{key}", reason) for key, reason in
            check_table_setup(document.get("schemaVersion"), setup, players, regions)]


def apply_setup_rules(project: Mapping, edit: Mapping) -> md.EditResult:
    candidate = deepcopy(dict(project))
    document = candidate["document"]
    untouched = (edit == {"version": "table-setup/1", "seats": {}, "relations": []}
                 and "tableSetup" not in (document.get("initialSetup") or {})
                 and document.get("schemaVersion") in ("0.2.11", "0.2.12"))
    if not untouched:
        if document.get("initialSetup") is None:
            document["initialSetup"] = {}
        document["initialSetup"]["tableSetup"] = deepcopy(edit)
    problems = rd.validate_rules_project(candidate)
    return md.EditResult(None if problems else candidate, problems)
