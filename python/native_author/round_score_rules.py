"""Undoable author operations for the 0.2.12 round-score contract."""
from collections import defaultdict
from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass

from rules_v1.compiler.collection_batch import compile_batches
from rules_v1.compiler.host_fields import FieldError, compile_fields
from rules_v1.compiler.round_score import KIND, compile_scores

from .host_rules import declarations, supported
from .material_document import Diagnostic, EditResult
from .rules_document import validate_rules_project


METRICS = {"roundDelta": "本轮增减", "total": "累计分数", "rank": "名次"}


@dataclass(frozen=True)
class ScoreRuleEdit:
    rule_id: str
    value: Mapping | None
    create: bool = False


def score_rules(project):
    return tuple(row for row in project["document"].get("queries", ()) if row.get("kind") == KIND)


def result_events(project, editing=None):
    doc = project["document"]
    occupied = {row["placement"]["eventId"] for row in score_rules(project) if row["id"] != editing}
    flows = {row["id"] for row in doc["flows"]}
    return [event for event in doc["events"]
            if event["id"] not in occupied and event["flowId"] in flows
            and "resultInvocationIds" in (event.get("segments") or {})]


def score_fields(project, editing=None):
    doc = project["document"]
    players = {row["id"] for row in doc["definitions"] if row["kind"] == "player"}
    occupied = {row["scoreField"] for row in score_rules(project) if row["id"] != editing}
    owners = defaultdict(set)
    for row in declarations(doc):
        target = row["target"]
        if (target["kind"] == "player" and row["field"] not in occupied and row.get("unit")
                and row["type"] == "integer" and not row.get("nullable")
                and row["source"] == "instance" and "add" in row["writes"]
                and type(row.get("default")) is int):
            owners[row["field"], row["unit"]].add(target["instanceId"])
    return sorted(key for key, ids in owners.items() if players and players <= ids)


def score_sources(project):
    """Find saved query outputs typed as the closed record list accepted by scoring."""
    doc = project["document"]
    fields, _ = compile_fields(doc)
    choices = []
    for query in compile_batches(doc, fields):
        if query["parameters"] or query["basis"] not in (
            {"kind": "committed_state"}, {"kind": "plan_state", "segment": "result", "at": "start"},
        ):
            continue
        types = query["compiled"]["nodeTypes"]
        for output, node_id in query["outputs"].items():
            node_type = types[node_id]
            columns = node_type.get("item", {}).get("fields", {})
            if (node_type["type"] == "list" and set(columns) == {"playerRef", "value"}
                    and columns["playerRef"] == {"type": "ref", "refKind": "player"}
                    and columns["value"]["type"] == "integer"):
                choices.append((query["id"], output, columns["value"].get("unit")))
    return choices


def apply_score_rule(project: Mapping, edit: ScoreRuleEdit) -> EditResult:
    """Stage a validated declaration. The window adopts it as one undo step."""
    if not supported(project):
        return EditResult(None, [Diagnostic("$.document.schemaVersion", "轮积分需要双 0.2.12 工程。")])
    candidate = deepcopy(dict(project))
    try:
        doc = candidate["document"]
        rows = doc.setdefault("queries", [])
        matches = [index for index, row in enumerate(rows) if row.get("id") == edit.rule_id]
        if (not isinstance(edit.rule_id, str) or not edit.rule_id.strip()
                or (edit.create and (matches or edit.value is None))
                or (not edit.create and (len(matches) != 1 or rows[matches[0]].get("kind") != KIND))):
            raise FieldError("/queries", "请填写唯一的积分规则编号，或选择已有积分规则。")
        if edit.value is None:
            rows.pop(matches[0])
        else:
            if (not isinstance(edit.value, Mapping) or edit.value.get("id") != edit.rule_id
                    or edit.value.get("kind") != KIND):
                raise FieldError("/queries", "已有积分规则沿用原编号和类型。")
            row = deepcopy(dict(edit.value))
            if edit.create:
                rows.append(row)
            else:
                rows[matches[0]] = row
        diagnostics = validate_rules_project(candidate)
        if diagnostics:
            return EditResult(None, diagnostics)
        if score_rules(candidate):
            fields, _ = compile_fields(doc)
            compile_scores(doc, fields, compile_batches(doc, fields))
    except FieldError as error:
        return EditResult(None, [Diagnostic(error.path, str(error).partition(" · ")[2])])
    return EditResult(candidate, detail={"changed": candidate != project})

