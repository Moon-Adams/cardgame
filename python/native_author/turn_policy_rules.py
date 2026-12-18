"""Author transactions and object choices for round-robin policies."""

from collections.abc import Mapping
from copy import deepcopy

from rules_v1.runtime.turn_policy import KIND, PATH, compile_policy

from .host_rules import FieldError, supported
from .match_options import match_option_definitions
from .material_document import Diagnostic, EditResult
from .rules_assembly import assemble_project
from .rules_document import validate_rules_project


def turn_policy(project):
    return (project["document"].get("initialSetup") or {}).get("turnPolicy")


# Only existing, author-editable settings. A caller never supplies a document path.
_FIELDS = {
    "match-discard/1": (
        ("handSize", "每席起手数"),
        ("effects.targetScore", "获胜分数"),
        ("effects.penaltyLimit", "每次最多罚抽"),
        ("effects.reportPenalty", "漏报罚抽"),
    ),
    "trick/1": (
        ("minBid", "最低叫分"),
        ("maxBid", "最高叫分"),
        ("scoring.cap", "倍率上限"),
        ("scoring.springFactor", "春天倍率"),
        ("scoring.counterSpringFactor", "反春倍率"),
    ),
    "estate/1": (
        ("initialCash", "每席初始现金"),
        ("salary", "起点工资"),
        ("bail", "保释金"),
        ("economy.mortgageFee", "赎回附加费"),
    ),
    "wall-play/1": (
        ("initialPoints", "每席初始点数"),
        ("settlement.target", "终场目标点"),
        ("settlement.deposit", "立直棒点数"),
    ),
}


def _entries(policy):
    rules = (policy or {}).get("rules") or {}
    for path, name in _FIELDS.get(rules.get("kind"), ()):
        parent, _, key = path.rpartition(".")
        owner = rules.get(parent) if parent else rules
        if isinstance(owner, dict) and type(owner.get(key)) is int:
            yield key, name, owner


def parameters(project):
    return [dict(id=key, name=name, value=owner[key]) for key, name, owner in _entries(turn_policy(project))]


def turn_policy_states(project):
    doc = project["document"]
    setup = doc.get("initialSetup") or {}
    opening = setup.get("flowStart") or {}
    flow_id = opening.get("flowId")
    flow = next((row for row in doc.get("flows", ()) if row["id"] == flow_id), {})
    actors = {row["id"] for row in doc.get("definitions", ()) if row["kind"] == "player"}
    occupied = {row["stateId"] for row in flow.get("inputRounds") or ()}
    walking = setup.get("movementTurn") or {}
    if walking.get("flowId") == flow_id:
        occupied.add(walking.get("stateId"))
    return {(flow_id, state["id"]): list(state["actors"])
            for state in opening.get("states", ())
            if state.get("input") == "open" and state.get("actors") and set(state["actors"]) <= actors
            and state["id"] in flow.get("states", ()) and state["id"] not in occupied}


def apply_turn_policy(project, rule):
    """Adopt a complete, checked policy as one reversible author change."""
    if not supported(project):
        return EditResult(None, [Diagnostic(PATH, "轮流行动需要双 0.2.12 工程。")])
    updated = deepcopy(project)
    setup = updated["document"].setdefault("initialSetup", {})
    if rule is None:
        setup.pop("turnPolicy", None)
    elif not isinstance(rule, Mapping):
        return EditResult(None, [Diagnostic(PATH, "请填写轮流行动规则。")])
    else:
        setup["turnPolicy"] = deepcopy(dict(rule))
    diagnostics = validate_rules_project(updated)
    if diagnostics:
        return EditResult(None, diagnostics)
    if rule is not None:
        checked = assemble_project(updated, include_dependencies=True)
        if not checked.ok:
            return EditResult(None, checked.diagnostics)
        try:
            compile_policy(checked.document)
        except FieldError as error:
            return EditResult(None, [Diagnostic(error.path, str(error).partition(" · ")[2])])
    return EditResult(updated, detail={"changed": updated != project})


def turn_resources(project):
    """Read referenced opening objects once for editor selectors."""
    doc = project["document"]
    setup = doc.get("initialSetup") or {}
    definitions = {row["id"]: row for row in match_option_definitions(project)}
    materials = {row["id"]: definitions.get(row["definitionId"], {}).get("body", {})
                 for row in setup.get("materials", ())}
    regions = [key for key, row in definitions.items() if row["kind"] == "region"]
    places = {row["member"]: row["region"] for row in setup.get("placements", ())}
    relations = {(row["kind"], row["id"]): row.get("owner")
                 for row in (setup.get("tableSetup") or {}).get("relations", ())}
    return definitions, materials, regions, places, relations


def card_policy_defaults(project, kind):
    """Draft shared card settings for registered round-robin card policies."""
    _, _, _, _, relations = turn_resources(project)
    players = [row["id"] for row in project["document"].get("definitions", ()) if row["kind"] == "player"]
    seats = []
    for player in players:
        owned = [ref for (kind_of_ref, ref), owner in relations.items()
                 if kind_of_ref == "region" and owner == player]
        seats.append({"playerId": player, "handId": owned[0] if len(owned) == 1 else ""})
    return {"kind": kind, "deck": "", "discard": "", "seats": seats, "handSize": 1}
