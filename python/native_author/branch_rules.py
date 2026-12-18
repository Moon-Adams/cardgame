"""Author transactions and map choices for 0.2.12 branch movement."""

from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass

from rules_v1.compiler.branch_routes import ROUTE_OPTIONS_VERSION, compile_branches
from rules_v1.compiler.host_fields import FieldError, compile_fields

from .host_rules import declarations, supported, write_placements
from .material_document import Diagnostic, EditResult
from .movement_rules import routes
from .rules_assembly import assemble_project
from .rules_document import validate_rules_project


PATH = "/initialSetup/branchRules"
OVERSHOOTS = {"stay": "留在原地", "bounce": "到终点后原路折返"}
MAX_STEPS = 10000
FIXED_ROUTE_OPTIONS_VERSION = 3


@dataclass(frozen=True)
class BranchEdit:
    identifier: str
    value: Mapping | None
    create: bool = False


def branch_rules(project):
    setup = project["document"].get("initialSetup") or {}
    rows = setup.get("branchRules", ())
    if not isinstance(rows, (list, tuple)):
        return ()
    return tuple(row for row in rows if isinstance(row, Mapping) and isinstance(row.get("id"), str))


def move_options(project, editing=None):
    """Pair an eligible authored movement call with the pawn's map route."""
    doc = project["document"]
    occupied = {row.get("invocationId") for row in branch_rules(project) if row["id"] != editing}
    by_piece = {piece: route for route in routes(project) for piece in route["pieces"]}
    choices = []
    for call in doc.get("invocations", ()):
        if call.get("methodBinding", {}).get("methodId") != "T.MOVE" or call["id"] in occupied:
            continue
        route = by_piece.get(call.get("receiverBinding", {}).get("instanceId"))
        placements = list(write_placements(doc, call["id"]))
        if call.get("receiverBinding", {}).get("kind") == "material" and route and len(placements) == 1 and placements[0][0]["id"] == call.get("eventId"):
            choices.append((call, route))
    return choices


def finish_fields(project):
    """Return field names that can receive a completion increment."""
    doc = project["document"]
    score_outputs = {row["scoreField"] for row in doc.get("queries", ()) if row.get("kind") == "round-score/1"}
    return sorted({
        row["field"] for row in declarations(doc)
        if row["target"]["kind"] == "player" and row["type"] == "integer"
        and row["source"] == "instance" and "add" in row["writes"]
        and row["field"] not in score_outputs
    })


def with_arrival(rule, field, delta):
    """Keep existing +1 rules in their original shape and encode independent settings."""
    value = {key: item for key, item in rule.items() if key not in ("finishField", "finishDelta")}
    if value.get("mode") == "fixed":
        value["routeOptionsVersion"] = FIXED_ROUTE_OPTIONS_VERSION
    elif field is None or delta != 1 or "routeOptionsVersion" in value:
        value["routeOptionsVersion"] = ROUTE_OPTIONS_VERSION
    if field is not None:
        value["finishField"] = field
        if "routeOptionsVersion" in value:
            value["finishDelta"] = delta
    return value


def apply_branch_rules(project: Mapping, edit: BranchEdit) -> EditResult:
    """Validate one branch change before offering a complete, undoable author draft."""
    doc = project.get("document")
    if not isinstance(doc, Mapping) or not supported(project):
        return EditResult(None, [Diagnostic("$.document.schemaVersion", "分支走棋需要双 0.2.12 工程。")])
    candidate = deepcopy(dict(project))
    try:
        setup = candidate["document"].setdefault("initialSetup", {})
        rows = setup.setdefault("branchRules", [])
        if not isinstance(rows, list):
            raise FieldError(PATH, "分支规则需要是列表。")
        matches = [index for index, row in enumerate(rows)
                   if isinstance(row, Mapping) and row.get("id") == edit.identifier]
        if (not isinstance(edit.identifier, str) or not edit.identifier.strip()
                or (edit.create and (matches or edit.value is None))
                or (not edit.create and len(matches) != 1)):
            raise FieldError(PATH, "请填写唯一的分支规则编号，或选择一条已有规则。")
        if edit.value is None:
            rows.pop(matches[0])
            if not rows:
                setup.pop("branchRules")
        else:
            if not isinstance(edit.value, Mapping) or edit.value.get("id") != edit.identifier:
                raise FieldError(PATH, "请沿用分支规则编号。")
            row = deepcopy(dict(edit.value))
            if edit.create:
                rows.append(row)
            else:
                rows[matches[0]] = row

        diagnostics = validate_rules_project(candidate)
        if diagnostics:
            return EditResult(None, diagnostics)
        if edit.value is not None:
            assembled = assemble_project(candidate, include_dependencies=True)
            if not assembled.ok:
                return EditResult(None, assembled.diagnostics)
            document = assembled.document
            fields, _ = compile_fields(document)
            compile_branches(document, fields)
    except FieldError as error:
        return EditResult(None, [Diagnostic(error.path, str(error).partition(" · ")[2])])
    return EditResult(candidate, detail={"changed": candidate != project})
