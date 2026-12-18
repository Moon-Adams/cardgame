"""Advance authored termination work. Only project data released to this principal."""
from types import SimpleNamespace

from ..runtime.match_end import command
from ..runtime.round_score import visible_scores


def finish_pending(runtime, *, retry=False):
    """Complete the finite worklist up to a required failure, or seal exactly once."""
    session = SimpleNamespace(runtime=runtime)
    while (info := runtime.state.ending) and not info["sealed"]:
        key = info["currentStepId"]
        if not key:
            command(session, "seal", {})
            return
        step = next(row for row in info["steps"] if row["id"] == key)
        if step["status"] == "failed" and not retry:
            return
        operation = "recover" if step["status"] == "failed" else "advance"
        command(session, operation, {"stepId": key})
        retry = False


def result_fields(runtime, player, phase):
    """Collect the latest authorized score metrics before applying result audiences."""
    board = runtime.state
    values = {}
    if board.score_history:
        last = board.score_history[-1]
        subjects = {entry["viewRecordId"]: entry["playerId"] for entry in last["scores"]}
        ranks = {}
        for record in visible_scores(runtime, player):
            key = subjects.get(record["recordId"])
            if not key:
                continue
            for field in record["fields"]:
                name, value = field["fieldId"], field["value"]
                if name == "rank":
                    ranks[key] = value
                if name not in ("roundNumber", "playerId"):
                    values[f"{name}:{key}"] = value
                elif name == "roundNumber":
                    values[name] = value
        if phase == "final" and ranks and set(ranks) == set(subjects.values()):
            values["winner"] = "、".join(sorted(p for p, rank in ranks.items() if rank == 1))
    if phase == "final":
        data = runtime.responses.get("turnPolicy", {})
        if data.get("ended"):
            from ..runtime.turn_policy import component, KIND
            policy = next(p["policy"] for p in runtime.compiled.readPlans if p.get("kind") == KIND)
            values.update(component(policy).results(board, policy["rules"], data))
        turn = board.movement_data.get("turn", {})
        if turn.get("ended") and turn.get("order"):
            values.update(winner=turn["order"][0], reason="所有名次已确定")
            values.update({f"rank:{p}": rank for rank, p in enumerate(turn["order"], 1)})
        if board.ending:
            values["reason"] = board.ending["reason"]
        if winner := board.role_data.get("winner"):
            values["faction"] = "、".join(winner) if isinstance(winner, list) else winner
    return values
