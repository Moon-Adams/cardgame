"""Bind a configurable sequence of player choices to an open flow leaf.

The caller stages an unpublished match including its RNG. Only a fully applied
operation advances the cursor and gets a durable receipt.
"""
from copy import deepcopy

from ..compiler.host_fields import FieldError
from ..domain.errors import BusinessFailure

KIND = "turn-policy/1"
PATH = "/initialSetup/turnPolicy"
STATE = "turnPolicy"


def component(policy):
    key = policy["rules"]["kind"]
    if key == "match-discard/1":
        from . import match_discard
        return match_discard
    if key == "trick/1":
        from . import trick_policy
        return trick_policy
    if key == "wall-play/1":
        from . import wall_policy
        return wall_policy
    if key == "estate/1":
        from . import estate_policy
        return estate_policy
    raise FieldError(PATH + "/rules/kind", "请选择已支持的轮流行动方式")


def compile_policy(doc):
    setup = doc["initialSetup"]
    policy = setup["turnPolicy"]
    if (not isinstance(policy, dict) or policy.get("version") != KIND
            or not isinstance(policy.get("rules"), dict)
            or not isinstance(policy["rules"].get("kind"), str)):
        raise FieldError(PATH, "请检查轮流行动的配置与版本")
    flow_id, state_id = policy.get("flowId"), policy.get("stateId")
    start = setup.get("flowStart", {})
    flow = next((r for r in doc["flows"] if r["id"] == flow_id), {})
    leaf = next((r for r in start.get("states", ()) if r["id"] == state_id), {})
    if (not leaf or start.get("flowId") != flow_id or leaf.get("input") != "open"
            or state_id not in flow.get("states", ())
            or any(r["stateId"] == state_id for r in flow.get("inputRounds") or ())
            or (setup.get("movementTurn") or {}).get("stateId") == state_id):
        raise FieldError(PATH + "/stateId", "请选择独立开放的行动步骤")
    players = policy.get("players")
    if (not isinstance(players, list) or not players or not all(isinstance(p, str) for p in players)
            or len(set(players)) != len(players) or set(players) != set(leaf["actors"])
            or set(players) - {d["id"] for d in doc["definitions"] if d["kind"] == "player"}):
        raise FieldError(PATH + "/players", "请按行动顺序列出本步骤所有玩家，每人一次")
    component(policy).validate(doc, policy)
    return dict(kind=KIND, flowId=flow_id, stateId=state_id, sourcePath=PATH, policy=deepcopy(policy))


def rule(rt, flow):
    return next((row["policy"] for row in rt.compiled.readPlans
                 if row.get("kind") == KIND and row["policy"]["flowId"] == flow
                 and row["policy"]["stateId"] == rt.flow_states.get(flow)), None)


def enter(rt, policy):
    if STATE not in rt.responses:
        board, data = component(policy).start(rt, rt.state, policy, rt.rng)
        rt.state, rt.responses[STATE] = board, data
        rt.revision += 1


def actor(rt):
    return rt.responses[STATE]["playerId"]


def choices(rt, policy, player):
    if player != actor(rt) or rt.state.lifecycle != "active":
        return ()
    return component(policy).actions(rt, rt.state, policy, rt.responses[STATE], player)


def apply(rt, policy, player, key, values, request):
    if not any(row["id"] == key for row in choices(rt, policy, player)):
        raise BusinessFailure("BUSINESS-001", "行动已经变化，请重新选择")
    board, data = component(policy).apply(rt, rt.state, policy, rt.responses[STATE],
                                         player, key, values, rt.rng)
    rt.state, rt.responses[STATE] = board, data
    rt.revision += 1
    if data.get("ended"):
        from .region_segment_execution import RegionMethodCall
        from .match_end import begin
        begin(rt, RegionMethodCall("M.END", board.match_id,
                                  invocation_id=f"turn/{request}/end", receiver_kind="match"), None)


def public_view(rt, policy, player):
    return component(policy).view(rt, rt.state, policy, rt.responses[STATE], player)
