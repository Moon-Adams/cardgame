"""Reversible author edit for the I6 disclosure rules."""
from collections.abc import Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass

from rules_v1.compiler.host_fields import FieldError
from rules_v1.compiler.observer_rules import compile_observers

from .host_rules import supported
from .material_document import Diagnostic, EditResult
from .rules_document import validate_rules_project

RULES_PATH = "/initialSetup/observerRules"


@dataclass(frozen=True)
class ObserverEdit:
    rows: Sequence[Mapping]


def observer_rules(doc):
    return (doc.get("initialSetup") or {}).get("observerRules", [])


def apply_observer_rules(project: Mapping, edit: ObserverEdit) -> EditResult:
    """Validate all rules together so group references can change atomically."""
    if not supported(project):
        return EditResult(None, [Diagnostic("$.document.schemaVersion", "观察者规则需要双 0.2.12 工程")])
    candidate = deepcopy(dict(project))
    doc = candidate["document"]
    if edit.rows:
        setup = doc.get("initialSetup") or {}
        setup["observerRules"] = deepcopy(list(edit.rows))
        doc["initialSetup"] = setup
    elif "observerRules" in (doc.get("initialSetup") or {}):
        doc["initialSetup"].pop("observerRules")
    try:
        compile_observers(doc)
    except FieldError as error:
        return EditResult(None, [Diagnostic(error.path, str(error).partition(" · ")[2])])
    diagnostics = validate_rules_project(candidate)
    if diagnostics:
        return EditResult(None, diagnostics)
    return EditResult(candidate, detail={"changed": candidate != project})
