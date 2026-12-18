"""Tally a committed input snapshot and plan its authoritative host-field write."""

from dataclasses import replace

from ..compiler.collection_batch import digest
from ..compiler.vote_result import KIND
from ..domain.errors import BusinessFailure
from .host_fields import plan_write
from .region_segment_execution import RegionMethodCall


def rule_for(runtime, context):
    if context is None:
        return None
    return next((rule for rule in runtime.compiled.readPlans
                 if isinstance(rule, dict) and rule.get("kind") == KIND
                 and rule["eventId"] == context.event_id and rule["flowId"] == context.flow_id), None)


def _locked_round(runtime, context, rule):
    flow = rule["flowId"]
    execution = runtime.flow_execution_id(flow)
    binding = runtime.input_binding or {}
    if (binding.get("collection") == rule["inputId"] and binding.get("flowId") == flow
            and binding.get("instanceId") == context.source_instance and not runtime.input_sealed):
        raise BusinessFailure("BUSINESS-001", "投票轮尚未锁定")
    snapshot = next((record for record in reversed(runtime.input_history)
                     if record.get("flowId") == flow and record.get("declaration") == rule["inputId"]
                     and record.get("executionId") == execution
                     and context.source_instance in (record.get("instanceId"), record.get("resultInstanceId"))),
                    None)
    if snapshot is None:
        raise BusinessFailure("BUSINESS-001", "当前状态没有可计票的锁定投票轮")
    return snapshot


def plan_vote(runtime, board, context, rule):
    """Write the tally and create its audit record in the same result candidate."""
    snapshot = _locked_round(runtime, context, rule)
    round_id = snapshot["roundId"]
    if any(row["ruleId"] == rule["id"] and row["roundId"] == round_id for row in board.vote_history):
        raise BusinessFailure("BUSINESS-001", "此投票轮已计票，请查看原结算记录")
    submitted = set(snapshot["order"])
    ballots = []
    for player, payload in sorted(snapshot["values"].items()):
        value = payload[rule["inputField"]]
        if value is not None and type(value) is not int:
            raise BusinessFailure("BUSINESS-001", "锁定投票快照包含无效票值")
        source = "submitted" if player in submitted else "default" if value is not None else "empty"
        ballots.append({"playerId": player, "value": value, "source": source})
    count = sum(row["value"] == rule["value"] for row in ballots)
    target = rule["target"]
    call = RegionMethodCall(
        method_id="H.WRITE", receiver_kind=target["kind"], receiver_id=target["instanceId"],
        invocation_id=f"{context.item_id}/result/vote/{rule['id']}",
        params={"fieldPath": rule["field"], "operation": "set", "value": count},
    )
    updated = plan_write(runtime, board, call, context, "result")
    named = rule["disclosure"] == "named"
    record = {
        "recordId": digest([board.match_id, rule["id"], round_id]), "matchId": board.match_id,
        "ruleId": rule["id"], "roundId": round_id, "eventId": context.event_id, "itemId": context.item_id,
        "value": rule["value"], "count": count, "submittedCount": len(submitted),
        "defaultCount": sum(row["source"] == "default" for row in ballots),
        "emptyCount": sum(row["source"] == "empty" for row in ballots),
        "disclosure": rule["disclosure"], "ballots": ballots if named else [],
    }
    candidate = replace(updated, vote_history=(*board.vote_history, record))
    return candidate, [(call, board, candidate)]


def visible_votes(runtime):
    """Expose only committed aggregates or explicitly named ballots through I6."""
    board = runtime.state
    visible = []
    for record in board.vote_history:
        if record["matchId"] != board.match_id:
            continue
        fields = [{"fieldId": name, "value": record[name]}
                  for name in ("value", "count", "submittedCount", "defaultCount", "emptyCount")]
        if record["disclosure"] == "named":
            for ballot in record["ballots"]:
                player = ballot["playerId"]
                fields.append({"fieldId": f"source:{player}", "value": ballot["source"]})
                if ballot["value"] is not None:
                    fields.append({"fieldId": f"ballot:{player}", "value": ballot["value"]})
        visible.append({"recordId": record["recordId"], "eventCode": KIND, "fields": fields})
    return visible
