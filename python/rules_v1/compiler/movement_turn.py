"""Compile a shared dice action and each player's independent piece actions."""
from copy import deepcopy

from .host_fields import FieldError

KIND = "movement-turn/1"
PATH = "/initialSetup/movementTurn"
TURN_FIELDS = {"version", "flowId", "stateId", "mapId", "rollId",
               "entryValues", "repeatValues", "streakLimit", "players"}
PLAYER_FIELDS = {"playerId", "homeRegion", "entryLocation", "pieces"}
PIECE_FIELDS = {"id", "moveId", "enterId"}


def _id(value):
    return isinstance(value, str) and bool(value.strip())


def _shape(row, fields):
    return isinstance(row, dict) and row.keys() == fields


def _call(ref, method, calls, events, rule, used, path):
    call = calls.get(ref, {}) if _id(ref) else {}
    event = events.get(call.get("eventId"), {})
    segments = event.get("segments") or {}
    if (not call or ref in used or call.get("flowId") != rule["flowId"]
            or (call.get("methodBinding") or {}).get("methodId") != method
            or (call.get("receiverBinding") or {}).get("kind") != "material"
            or event.get("flowId") != rule["flowId"]
            or (event.get("binding") or {}).get("state") != rule["stateId"]
            or any(event.get(key) for key in ("trigger", "condition", "conditionGraph", "control", "quota"))
            or segments.get("paymentInvocationIds")
            or list(segments.get("resultInvocationIds") or ()) != [ref]):
        raise FieldError(path, "请选择本状态中独立的玩家事件，且只有一个对应的结果动作")
    used.add(ref)
    return call


def _roll_values(rule, roll, setup, relations, players, placements):
    profile = setup.get("facilityDice") or {}
    receiver = roll["receiverBinding"].get("instanceId")
    die = next((row for row in profile.get("dice", ()) if row.get("instanceId") == receiver), {})
    override = next((row for row in profile.get("rolls", ())
                     if row.get("invocationId") == rule["rollId"]), {})
    relation = relations.get(receiver, {})
    if (not _id(receiver) or receiver not in placements or roll.get("parameters") != {}
            or not die or override.get("dice", [receiver]) != [receiver] or "rerollOf" in override
            or relation.get("owner") is not None
            or "controllers" in relation and set(relation["controllers"]) != players):
        raise FieldError(PATH + "/rollId", "请选择开局已放置、所有行动席均可投掷的单枚骰子")
    faces = [face.get("value") for face in die.get("faces", ())]
    if not faces or any(type(value) is not int or not 1 <= value <= 10_000 for value in faces):
        raise FieldError(PATH + "/rollId", "骰面须为 1–10000 的整数步数")
    values = set(faces)
    for key in ("entryValues", "repeatValues"):
        selected = rule[key]
        if (not isinstance(selected, list)
                or not all(type(n) is int and n in values for n in selected)
                or len(selected) != len(set(selected))):
            raise FieldError(PATH + "/" + key, "请选择骰子已有的点数，每种点数只选一次")
    return values


def _player_order(rule, setup, definitions, flows):
    flow = flows.get(rule["flowId"], {})
    start = setup.get("flowStart") or {}
    leaf = next((row for row in start.get("states", ()) if row.get("id") == rule["stateId"]), {})
    seats = {row["id"] for row in definitions if row["kind"] == "player"}
    players = rule["players"]
    if (not isinstance(players, list) or len(players) < 2
            or any(not _shape(row, PLAYER_FIELDS) or not _id(row["playerId"]) for row in players)):
        raise FieldError(PATH + "/players", "请按行动顺序列出至少两名玩家及其棋子")
    ids = {row["playerId"] for row in players}
    if (len(ids) != len(players) or ids != seats or ids != set(leaf.get("actors") or ())
            or leaf.get("input") != "open" or start.get("flowId") != rule["flowId"]
            or rule["stateId"] not in (flow.get("states") or ())
            or any(row.get("stateId") == rule["stateId"] for row in flow.get("inputRounds") or ())):
        raise FieldError(PATH + "/players", "所有玩家须按顺序列出一次，并在同一普通叶状态开放操作")
    return ids


def compile_turn(doc) -> list[dict]:
    """Resolve real actors, a shared die, and single-result actions into a read plan."""
    setup = doc.get("initialSetup") or {}
    if "movementTurn" not in setup:
        return []
    turn = setup["movementTurn"]
    if (not _shape(turn, TURN_FIELDS) or turn["version"] != KIND
            or any(not _id(turn[key]) for key in ("flowId", "stateId", "mapId", "rollId"))):
        raise FieldError(PATH, "请检查轮流掷骰的设置与版本")
    if type(turn["streakLimit"]) is not int or turn["streakLimit"] < 1:
        raise FieldError(PATH + "/streakLimit", "连续重掷上限须为正整数")

    definitions = doc.get("definitions", ())
    flows = {row["id"]: row for row in doc.get("flows", ())}
    players = _player_order(turn, setup, definitions, flows)
    regions = {row["id"] for row in definitions if row["kind"] == "region"}
    calls = {row["id"]: row for row in doc.get("invocations", ())}
    events = {row["id"]: row for row in doc.get("events", ())}
    relations = {row["id"]: row for row in (setup.get("tableSetup") or {}).get("relations", ())
                 if row.get("kind") in ("material", "pawn")}
    placements = {row["member"]: row["region"] for row in setup.get("placements", ())}
    movement = setup.get("movementRules") or {}
    route = next((row for row in movement.get("routes", ()) if row.get("mapId") == turn["mapId"]), {})
    stops = {row["locationId"]: row["regionId"] for row in route.get("stops", ())}
    if not stops or any(row.get("eventId") for row in route["stops"]):
        raise FieldError(PATH + "/mapId", "请选择无需单独处理地点事件的实际路线")
    conflicting = {row["invocationId"] for key in ("bindings", "guards")
                   for row in movement.get(key, ())}
    branches = {row["invocationId"]: row for row in setup.get("branchRules", ())}

    used_actions, used_pieces = set(), set()
    roll = _call(turn["rollId"], "T.ROLL", calls, events, turn, used_actions, PATH + "/rollId")
    values = _roll_values(turn, roll, setup, relations, players, placements)
    result = deepcopy(turn)
    for i, player in enumerate(result["players"]):
        path = f"{PATH}/players/{i}"
        owner, home, entry = player["playerId"], player["homeRegion"], player["entryLocation"]
        if not _id(home) or home not in regions:
            raise FieldError(path + "/homeRegion", "请选择已定义的开局区域")
        if not _id(entry) or entry not in stops:
            raise FieldError(path + "/entryLocation", "请选择路线上的起步地点")
        player["entryRegion"] = stops[entry]
        if not isinstance(player["pieces"], list) or not player["pieces"]:
            raise FieldError(path + "/pieces", "请为玩家至少设置一枚棋子")
        for j, piece in enumerate(player["pieces"]):
            here = f"{path}/pieces/{j}"
            if not _shape(piece, PIECE_FIELDS) or not _id(piece["id"]):
                raise FieldError(here, "请选择棋子及其移动和入场动作")
            key = piece["id"]
            relation = relations.get(key, {})
            if (key in used_pieces or key not in route["pieces"] or placements.get(key) != home
                    or relation.get("owner") != owner or owner not in relation.get("controllers", [owner])):
                raise FieldError(here + "/id", "棋子须在本席开局区域，由本席拥有并可操作，且只设置一次")
            used_pieces.add(key)
            for field, method, params in (
                ("moveId", "T.MOVE", {"steps": 1}),
                ("enterId", "T.RELOCATE", {"target": {"region": stops[entry]}}),
            ):
                ref = piece[field]
                call = _call(ref, method, calls, events, turn, used_actions, here + "/" + field)
                if (call["receiverBinding"].get("instanceId") != key
                        or call.get("parameters") != params or ref in conflicting):
                    raise FieldError(here + "/" + field, "请使用该棋子的独立动作与轮流掷骰参数")

            branch = branches.get(piece["moveId"], {})
            branch_paths = branch.get("paths") or ()
            locations = branch_paths[0].get("locations", ()) if len(branch_paths) == 1 else ()
            if (piece["moveId"] not in movement.get("walkAll", ())
                    or branch.get("routeOptionsVersion") != 3 or branch.get("mode") != "fixed"
                    or branch.get("overshoot") != "bounce"
                    or type(branch.get("limit")) is not int or branch["limit"] < max(values)
                    or len(locations) < 2 or locations[0] != entry
                    or any(not _id(location) or location not in stops for location in locations)
                    or any(stops[location] == home for location in locations)
                    or branch.get("finish") != locations[-1]
                    or branch.get("pathId") != branch_paths[0].get("id")):
                raise FieldError(here + "/moveId", "请选择从起步地点出发的固定回弹路线，动作须一次走完")
            piece["branch"] = {**deepcopy(branch), "mapId": turn["mapId"]}

    order = next((item for item in setup.get("finishOrders", ()) if item.get("mapId") == turn["mapId"]), None)
    if order:
        # Group labels can be renamed independently from players in the author window.
        ranks = {}
        for team in result["players"]:
            pieces = {row["id"] for row in team["pieces"]}
            group = next((g for g in order["groups"] if set(g["pieces"]) == pieces), None)
            if not group or any(p["branch"]["finish"] != group["locationId"] for p in team["pieces"]):
                raise FieldError(PATH + "/players", "请按每席的完整棋子和对应终点设置排名")
            ranks[group["id"]] = team["playerId"]
        if len(ranks) != len(order["groups"]):
            raise FieldError(PATH + "/players", "排名组和行动席须一一对应")
        result["rankPlayers"] = ranks
    return [{**result, "kind": KIND, "sourcePath": PATH, "stops": deepcopy(route["stops"])}]

