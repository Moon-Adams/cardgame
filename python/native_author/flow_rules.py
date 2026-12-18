"""Native author transaction for configured flow start and leaf controls."""
from collections.abc import Mapping
from copy import deepcopy

from rules_v1.runtime.flow_start import check_flow_start

from . import material_document as md
from . import rules_document as rd


def flow_rules_diagnostics(document: Mapping, path: str) -> list[md.Diagnostic]:
    definitions = document.get("definitions") or ()
    players = [item["id"] for item in definitions
               if isinstance(item, Mapping) and item.get("kind") == "player" and "id" in item]
    return [md.Diagnostic(f"{path}.{key}", reason) for key, reason in check_flow_start(
        document.get("schemaVersion"), document.get("semanticVersion"),
        document.get("initialSetup"), document.get("flows") or (),
        document.get("events") or (), players)]


def apply_flow_rules(project: Mapping, edit: Mapping | None) -> md.EditResult:
    """Replace the complete opening configuration without mutating the caller's draft."""
    candidate = deepcopy(dict(project))
    document = candidate["document"]
    setup = document.get("initialSetup")
    if edit is not None:
        if setup is None:
            setup = document["initialSetup"] = {}
        setup["flowStart"] = deepcopy(dict(edit))
    elif setup is not None:
        setup.pop("flowStart", None)
    problems = flow_rules_diagnostics(document, "document") or rd.validate_rules_project(candidate)
    return md.EditResult(None if problems else candidate, problems)
