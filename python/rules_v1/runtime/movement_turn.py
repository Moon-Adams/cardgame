"""Guard and settle authored dice turns using the current segment candidate."""
from dataclasses import replace

from ..compiler.movement_turn import KIND
from ..domain.errors import BusinessFailure
from . import branch_routes
from .board_movement import _table


def _plans(runtime):
    return (plan for plan in getattr(runtime.compiled, "readPlans", ())
            if isinstance(plan, dict) and plan.get("kind") == KIND)


def rule(runtime, flow_id, state_id):
    """Look up a turn rule bound to this flow and state."""
    return next((plan for plan in _plans(runtime)
                 if (plan["flowId"], plan["stateId"]) == (flow_id, state_id)), None)


def state(board, rule):
    """Return the saved turn, or the first player's opening roll when it has no save yet."""
    if not rule:
        return {}
    saved = board.movement_data.get("turn")
    if saved is not None:
        return dict(saved)
    return dict(playerId=rule["players"][0]["playerId"], value=None, streak=0, rollId=None,
                lastValue=None, lastPlayerId=None)


def current(board, rule) -> str:
    return state(board, rule).get("playerId", "")


def _placement(board, piece):
    return getattr(board.placements.get(piece), "region_id", None)


def _can_choose(board, piece, player_id):
    if branch_routes.owner_of(board.owners, piece) != player_id:
        return False
    for kind in ("material", "pawn"):
        controllers = board.controllers.get((kind, piece))
        if controllers is not None and player_id not in controllers:
            return False
    active = board.movement_data.get("active", {}).get(piece)
    return not active or active["phase"] in ("complete", "cancelled", "failed")


def choices(board, rule) -> dict[str, str]:
    """Project actions for the current actor, using direct placements and actual route bindings."""
    if not rule or board.lifecycle == "ended":
        return {}
    turn = state(board, rule)
    value = turn["value"]
    if value is None:
        return {rule["rollId"]: "掷骰"}
    player = next(row for row in rule["players"] if row["playerId"] == turn["playerId"])
    try:
        table = _table(rule, board)
    except BusinessFailure:
        return {}
    locations = {region: location for location, region in table.items()}
    available = {}
    for piece in player["pieces"]:
        key = piece["id"]
        if not _can_choose(board, key, player["playerId"]):
            continue
        region = _placement(board, key)
        start = locations.get(region)
        if region == player["homeRegion"]:
            if value in rule["entryValues"] and table.get(player["entryLocation"]) == player["entryRegion"]:
                available[piece["enterId"]] = f"让 {key} 入场"
        elif start is not None:
            try:
                branch_routes.visits(piece["branch"], start, value)
            except BusinessFailure:
                continue
            available[piece["moveId"]] = f"移动 {key}（{value} 步）"
    return available


def _for_call(runtime, invocation_id):
    for plan in _plans(runtime):
        if invocation_id == plan["rollId"]:
            return plan, "roll"
        for player in plan["players"]:
            for piece in player["pieces"]:
                if invocation_id == piece["moveId"]:
                    return plan, "move"
                if invocation_id == piece["enterId"]:
                    return plan, "enter"
    return None, None


def before(runtime, board, call, context):
    """Require the current actor and offered action, then bind the verified die value."""
    plan, action = _for_call(runtime, call.invocation_id)
    if not plan:
        return call
    flow = plan["flowId"]
    turn = state(board, plan)
    if (getattr(context, "flow_id", None) != flow
            or runtime.flow_states.get(flow) != plan["stateId"]
            or getattr(context, "source_instance", None) != runtime.flow_instance(flow)
            or getattr(context, "actor_id", None) != turn["playerId"]
            or call.invocation_id not in choices(board, plan)):
        raise BusinessFailure("BUSINESS-001", "当前席、流程状态或掷骰结果已变，请刷新并重新选择")
    if action == "move":
        return replace(call, params={**call.params, "steps": turn["value"]})
    return call


def _consume(turn, plan, *, give_repeat):
    ranked = turn.get("order", ())
    if not give_repeat or turn["playerId"] in ranked or turn["value"] not in plan["repeatValues"]:
        players = [row["playerId"] for row in plan["players"]]
        offset = players.index(turn["playerId"]) + 1
        remaining = [p for p in players[offset:] + players[:offset] if p not in ranked]
        if remaining:
            turn["playerId"] = remaining[0]
        else:
            turn["ended"] = True
        turn["streak"] = 0
    turn["value"] = None


def _new_roll(board, call, context):
    records = board.facility_dice.get("records", ())
    record = records[-1] if records else {}
    results = record.get("results") or ()
    if (record.get("operation") != "roll" or record.get("invocationId") != call.invocation_id
            or record.get("itemId") != context.item_id or record.get("actorId") != context.actor_id
            or len(results) != 1 or results[0].get("instanceId") != call.receiver_id
            or type(results[0].get("value")) is not int
            or not 1 <= results[0]["value"] <= 10_000):
        raise BusinessFailure("BUSINESS-001", "本次结果段缺少匹配的整数投掷记录")
    return record["id"], results[0]["value"]


def _write(board, turn):
    data = {"active": {}, "fields": {}, "records": [], **board.movement_data, "turn": turn}
    return replace(board, movement_data=data)


def after(runtime, board, call, context):
    """Update turn state after the dice or piece planner succeeds, before committing."""
    plan, action = _for_call(runtime, call.invocation_id)
    if not plan:
        return board
    turn = state(board, plan)
    if action == "roll":
        identity, value = _new_roll(board, call, context)
        turn.update(value=value, rollId=identity, lastOutcome=None, lastValue=value, lastPlayerId=turn["playerId"])
        if value in plan["repeatValues"]:
            turn["streak"] += 1
        else:
            turn["streak"] = 0

        if turn["streak"] >= plan["streakLimit"]:
            turn["lastOutcome"] = "streakLimit"
            _consume(turn, plan, give_repeat=False)
        elif not choices(_write(board, turn), plan):
            turn["lastOutcome"] = "noMove"
            _consume(turn, plan, give_repeat=True)
    else:
        if ranks := plan.get("rankPlayers"):
            results = board.movement_data.get("finishOrders", {}).get(plan["mapId"], {})
            turn["order"] = [ranks[group] for group in results.get("order", ())]
            turn["arrivals"] = {ranks[group]: len(members)
                                for group, members in results.get("arrivals", {}).items()}
        turn["lastOutcome"] = "moved" if action == "move" else "entered"
        _consume(turn, plan, give_repeat=True)
    return _write(board, turn)

