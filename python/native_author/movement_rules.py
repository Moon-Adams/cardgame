"""Author transactions for linear and circular movement in 0.2.12."""

from collections.abc import Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass
from typing import Any

from .host_rules import SEGMENTS, FieldError, _result_controls, _row_index, _set_row, supported, write_placements
from .material_document import Diagnostic, EditResult, SAFE_INTEGER
from .match_options import match_option_definitions
from .rules_document import validate_rules_project
from .rules_locations import _definitions_by_id, location_candidates
from .rules_spatial import region_ids


PATH = "/initialSetup/movementRules"
VERSION = "movement/1"
WALK_ALL_VERSION = "movement/2"
GUARD_VERSION = "movement/3"
LANDING_VERSION = "landing/1"
LANDING_PATH = "/initialSetup/landingRules"
FINISH_ORDER_VERSION = "finish-order/1"
FINISH_ORDER_PATH = "/initialSetup/finishOrders"
TURN_VERSION = "movement-turn/1"
TURN_PATH = "/initialSetup/movementTurn"
METHODS = {
    "T.MOVE": "沿路径移动",
    "T.RELOCATE": "直接移送",
    "T.PLACE": "放置并设置朝向",
    "F.STEP": "继续移动",
    "Z.SPATIAL": "设置区域空间映射",
    "T.MAP_FIELD": "写入地点字段",
}
QUERIES = {"neighbor": "相邻地点", "path": "行经地点", "distance": "距离", "contents": "地点内容"}
FACINGS = {"face_up": "正面朝上", "face_down": "背面朝上"}


@dataclass(frozen=True)
class MovementCall:
    event_id: str
    segment: str
    method_id: str
    receiver: str
    parameters: Mapping[str, Any]
    binding: Mapping[str, str] | None = None
    walk_all: bool = False
    guard: Mapping[str, Any] | None = None


@dataclass(frozen=True)
class MoveRuleEdit:
    collection: str
    identifier: str
    value: Mapping[str, Any] | MovementCall | None
    create: bool = False


def routes(project):
    setup = project["document"].get("initialSetup") or {}
    return (setup.get("movementRules") or {}).get("routes", ())


def landing_rules(project):
    setup = project["document"].get("initialSetup") or {}
    return setup.get("landingRules", ())


def _available_map_routes(project, existing, editing):
    occupied = {row.get("mapId") for row in existing}
    return {row["mapId"]: row for row in routes(project)
            if row["mapId"] == editing or row["mapId"] not in occupied}


def landing_routes(project, *, editing=None):
    return _available_map_routes(project, landing_rules(project), editing)


def finish_orders(project):
    setup = project["document"].get("initialSetup") or {}
    return setup.get("finishOrders", ())


def finish_order_routes(project, *, editing=None):
    return _available_map_routes(project, finish_orders(project), editing)


def landing_locations(route):
    return {stop["locationId"]: stop["regionId"] for stop in route["stops"]}


def suggest_landing_groups(project, route, selected, groups):
    """Suggest memberships from initial placement, leaving existing groups intact."""
    setup = project["document"].get("initialSetup") or {}
    present = {row["member"]: row["region"] for row in setup.get("placements", ())}
    stops = landing_locations(route)
    excluded = {stops[location] for location in selected if location in stops}
    valid_regions = set(region_ids(project)) - excluded
    assigned = {piece for group in groups for piece in group["pieces"]}
    ideas = {}
    for piece in route["pieces"]:
        home = present.get(piece)
        if piece not in assigned and home in valid_regions:
            ideas.setdefault(home, []).append(piece)
    ids = {group["id"] for group in groups}
    suggestions = []
    for home, pieces in ideas.items():
        identifier, index = home, 2
        while identifier in ids:
            identifier = f"{home}-{index}"
            index += 1
        suggestions.append({"id": identifier, "homeRegion": home, "pieces": pieces})
        ids.add(identifier)
    return suggestions


def movement_turn(project):
    return (project["document"].get("initialSetup") or {}).get("movementTurn")


def movement_turn_states(project):
    doc = project["document"]
    start = (doc.get("initialSetup") or {}).get("flowStart") or {}
    flow_id = start.get("flowId")
    flow = next((row for row in doc.get("flows", ()) if row["id"] == flow_id), {})
    players = {row["id"] for row in doc.get("definitions", ()) if row["kind"] == "player"}
    occupied = {row["stateId"] for row in flow.get("inputRounds") or ()}
    return {(flow_id, state["id"]): list(state["actors"])
            for state in start.get("states", ())
            if len(players) >= 2 and state["id"] not in occupied and state["id"] in flow.get("states", ())
            and state.get("input") == "open" and set(state.get("actors") or ()) == players}


def movement_turn_actions(project, flow_id, state_id):
    """List dedicated author calls for the selected open state."""
    doc = project["document"]
    setup = doc.get("initialSetup") or {}
    dice = setup.get("facilityDice") or {}
    die_ids = {row["instanceId"] for row in dice.get("dice", ())
               if row.get("faces") and all(type(face.get("value")) is int and 1 <= face["value"] <= 10_000
                                           for face in row["faces"])}
    players = set(movement_turn_states(project).get((flow_id, state_id), ()))
    placed = {row["member"] for row in setup.get("placements", ())}
    relations = {row["id"]: row for row in (setup.get("tableSetup") or {}).get("relations", ())
                 if row.get("kind") in ("material", "pawn")}
    registry = _movement_config(project)
    conflicting = {row["invocationId"] for key in ("bindings", "guards") for row in registry.get(key, ())}
    roll_profiles = {row["invocationId"]: row for row in dice.get("rolls", ())}
    branches = {row["invocationId"]: row for row in setup.get("branchRules", ())}
    walk_all = set(walk_all_calls(project))
    eligible = {}
    for call in doc.get("invocations", ()):
        method = call.get("methodBinding", {}).get("methodId")
        if method not in ("T.ROLL", "T.MOVE", "T.RELOCATE") or call.get("flowId") != flow_id:
            continue
        receiver = call.get("receiverBinding", {})
        if receiver.get("kind") != "material":
            continue
        identifier = call["id"]
        placements = list(write_placements(doc, identifier))
        if len(placements) != 1:
            continue
        event, segment, _ = placements[0]
        segments = event["segments"]
        if (segment != "result" or event["id"] != call.get("eventId") or event["flowId"] != flow_id
                or event.get("binding", {}).get("state") != state_id or segments.get("paymentInvocationIds")
                or any(event.get(key) for key in ("trigger", "condition", "conditionGraph", "control", "quota"))
                or segments.get("resultInvocationIds") != [identifier]):
            continue
        if method != "T.ROLL" and identifier in conflicting:
            continue
        if method == "T.MOVE":
            branch = branches.get(identifier, {})
            if (identifier not in walk_all or branch.get("routeOptionsVersion") != 3
                    or branch.get("mode") != "fixed" or branch.get("overshoot") != "bounce"
                    or call.get("parameters") != {"steps": 1}):
                continue
        elif method == "T.ROLL":
            profile = roll_profiles.get(identifier, {})
            die = receiver.get("instanceId")
            relation = relations.get(die, {})
            if (die not in die_ids or die not in placed or call.get("parameters") != {}
                    or "rerollOf" in profile or profile.get("dice", [die]) != [die]
                    or relation.get("owner") is not None
                    or ("controllers" in relation and set(relation["controllers"]) != players)):
                continue
        else:
            region = call.get("parameters", {}).get("target", {}).get("region")
            if not region or call["parameters"] != {"target": {"region": region}}:
                continue
        eligible[identifier] = (call, event)
    return eligible


def movement_turn_members(project):
    setup = project["document"].get("initialSetup") or {}
    owners = {row["id"]: row["owner"] for row in (setup.get("tableSetup") or {}).get("relations", ())
              if row.get("kind") in ("pawn", "material") and row.get("owner")
              and row["owner"] in row.get("controllers", [row["owner"]])}
    homes = {row["member"]: row["region"] for row in setup.get("placements", ())}
    return owners, homes


def _movement_config(project):
    setup = project["document"].get("initialSetup") or {}
    return setup.get("movementRules") or {}


def walk_all_calls(project):
    return _movement_config(project).get("walkAll", ())


def move_guard(project, invocation_id):
    return next((row for row in _movement_config(project).get("guards", ())
                 if row.get("invocationId") == invocation_id), None)


def _result_position(doc, order):
    if not order:
        return 0
    tail = next((row for row in doc.get("invocations", ()) if row["id"] == order[-1]), {})
    if tail.get("methodBinding", {}).get("methodId") in _result_controls() or "expansionBinding" in tail:
        return len(order) - 1
    return len(order)


def guard_rolls(project, event_id, invocation_id):
    """Return result-segment rolls before the existing or normally appended move."""
    doc = project["document"]
    event = next((row for row in doc.get("events", ()) if row["id"] == event_id), {})
    order = (event.get("segments") or {}).get(SEGMENTS["result"], ())
    position = order.index(invocation_id) if invocation_id in order else _result_position(doc, order)
    rolls = {row["id"] for row in doc.get("invocations", ()) if (
        row.get("flowId") == event.get("flowId") and row.get("eventId") == event_id
        and row.get("methodBinding", {}).get("methodId") == "T.ROLL"
    )}
    return [key for key in dict.fromkeys(order[:position]) if key in rolls]


def calls(project):
    facilities = set(_material_instances(project, "site_piece"))
    return [row for row in project["document"].get("invocations", ()) if (
        row.get("methodBinding", {}).get("methodId") in METHODS
        and (row["methodBinding"]["methodId"] != "T.PLACE"
             or row.get("receiverBinding", {}).get("instanceId") not in facilities)
    )]


def piece_ids(project):
    return _material_instances(project, "pawn")


def _material_instances(project, material_kind):
    doc = project["document"]
    definitions = _definitions_by_id(doc, project)
    return [
        row["id"] for row in (doc.get("initialSetup") or {}).get("materials", ())
        if (definitions.get(row.get("definitionId"), {}).get("body") or {}).get("materialKind") == material_kind
    ]


def location_ids(project, map_id):
    return [row["locationId"] for row in location_candidates(project, map_id)]


def _validate_route(project, row):
    map_id = row.get("mapId")
    path = f"{PATH}/routes/{map_id}"
    locations = location_ids(project, map_id)
    stops = row.get("stops") or ()
    if not isinstance(row.get("ring"), bool):
        raise FieldError(path, "请选择直线或环形。")
    if (len(locations) < 2 or len(set(locations)) != len(locations)
            or [stop.get("locationId") for stop in stops] != locations):
        raise FieldError(path, "至少需要两个地点，并按地图定义的顺序为每个地点配置用途区域。")
    known_regions = set(region_ids(project))
    used_regions = set()
    events = {event["id"] for event in project["document"].get("events", ())}
    for stop in stops:
        location = stop["locationId"]
        region = stop.get("regionId")
        if region not in known_regions:
            raise FieldError(path, f"请为地点 {location} 选择用途区域。")
        if region in used_regions:
            raise FieldError(path, f"区域 {region} 已用于这条路线上的另一个地点。")
        used_regions.add(region)
        if "eventId" in stop and stop["eventId"] not in events:
            raise FieldError(path, f"地点 {location} 的到达事件已失效，请重新选择。")
    allowed = set(piece_ids(project))
    pieces = row.get("pieces", [])
    if not pieces:
        raise FieldError(path, "请至少选择一枚棋子。")
    if any(piece not in allowed for piece in pieces) or len(set(pieces)) != len(pieces):
        raise FieldError(path, "请选择仍在开局中的棋子实例，每枚棋子只能选择一次。")


def _stage_route(project, edit):
    setup = project["document"].setdefault("initialSetup", {})
    config = setup.get("movementRules") or {"version": VERSION, "routes": []}
    rows = config["routes"]
    positions = [index for index, row in enumerate(rows) if row["mapId"] == edit.identifier]
    if (edit.create and positions) or (not edit.create and len(positions) != 1):
        raise FieldError(PATH, "地图已有一条路线，或原路线已经不存在。")
    value = edit.value
    if value is not None:
        if not isinstance(value, Mapping) or value.get("mapId") != edit.identifier:
            raise FieldError(PATH, "请选择地图实例。")
        _validate_route(project, value)
        value = deepcopy(dict(value))
    _set_row(rows, positions[0] if positions else None, value)
    if rows or config.get("bindings") or config.get("walkAll") or config.get("guards"):
        setup["movementRules"] = config
    else:
        setup.pop("movementRules", None)


def _check_guard(project, call, invocation_id):
    path = f"{PATH}/guards/{invocation_id}"
    guard = call.guard
    if call.method_id != "T.RELOCATE" or call.segment != "result":
        raise FieldError(path, "条件移送须使用结果段的「直接移送」。")
    if not isinstance(guard, Mapping) or set(guard) != {"rollId", "total", "fromRegion"}:
        raise FieldError(path, "请填写投掷、点数和棋子所在区域。")
    if guard["rollId"] not in guard_rolls(project, call.event_id, invocation_id):
        raise FieldError(path, "请选择本事件结果段中、先于移送执行的投掷。")
    if type(guard["total"]) is not int or abs(guard["total"]) > SAFE_INTEGER:
        raise FieldError(path, "点数须填写有效整数。")
    if guard["fromRegion"] not in region_ids(project):
        raise FieldError(path, "请选择棋子当前所在的区域。")


def _check_call(project, call, event, *, invocation_id=None, check_route=False):
    path = "/invocations"
    method, receiver, params = call.method_id, call.receiver, call.parameters
    if method not in METHODS or not isinstance(params, Mapping):
        raise FieldError(path, "请选择移动或地图操作并填写参数。")
    if call.guard is not None:
        _check_guard(project, call, invocation_id)
    if type(call.walk_all) is not bool or (call.walk_all and method != "T.MOVE"):
        raise FieldError(path, "只有沿路径移动可选择一次走完。")
    if call.walk_all:
        route = next((row for row in routes(project) if receiver in row["pieces"]), None)
        if route is None:
            raise FieldError(path, f"要一次走完，请先把棋子「{receiver}」加入路线。")
        stop = next((stop for stop in route["stops"] if stop.get("eventId")), None)
        if stop is not None:
            raise FieldError(path, f"地点「{stop['locationId']}」有到达事件，不能一次走完。请取消勾选后逐步移动。")
    maps = [row["mapId"] for row in routes(project)]
    pieces = [piece for row in routes(project) for piece in row["pieces"]] if check_route else piece_ids(project)
    if method == "F.STEP":
        if receiver != event["flowId"] or params.get("stepKey") not in pieces:
            raise FieldError(path, "续步需要所属流程和有效的棋子实例。")
    elif method == "T.MAP_FIELD":
        if check_route and receiver not in maps:
            raise FieldError(path, f"请先为地图 {receiver} 配置移动路线。")
        locations = location_ids(project, receiver)
        if (params.get("locationId") not in locations or not isinstance(params.get("fieldPath"), str)
                or not params["fieldPath"] or "value" not in params):
            raise FieldError(path, "写入地点字段需要选择地点，并填写字段路径和值。")
    elif method == "Z.SPATIAL":
        if receiver not in region_ids(project) or "spaceRef" not in params:
            raise FieldError(path, "请选择区域和空间映射。")
        space = params["spaceRef"]
        if space is not None and (not isinstance(space, Mapping)
                                  or space.get("locationId") not in location_ids(project, space.get("mapId"))):
            raise FieldError(path, "请选择对应地图的地点。")
    else:
        if receiver not in pieces:
            raise FieldError(path, f"请将棋子 {receiver} 绑定到一条移动路线。" if check_route else "请选择有效的棋子实例。")
        if method == "T.MOVE":
            steps = params.get("steps")
            if type(steps) is not int or not 1 <= steps <= 10000:
                raise FieldError(path, "步数需要 1–10000 的整数。")
        else:
            target = params.get("target")
            if not isinstance(target, Mapping) or target.get("region") not in region_ids(project):
                raise FieldError(path, "请选择明确的目标区域。")
            if method == "T.PLACE" and params.get("facing") not in FACINGS:
                raise FieldError(path, "请选择放置后的朝向。")


def _stage_call(project, edit):
    doc = project["document"]
    rows = doc.setdefault("invocations", [])
    editable = {row["id"] for row in calls(project)}
    index = _row_index(rows, edit.identifier, lambda row: row["id"] in editable,
                       edit.create, "/invocations")
    existing = rows[index] if index is not None else {}
    if existing.get("expansionBinding"):
        raise FieldError("/invocations", "请先在组合动作中解除绑定。")
    placements = list(write_placements(doc, edit.identifier))
    if len(placements) > 1 or (edit.create and placements):
        raise FieldError("/events", "该动作编号已被其他事件段引用。")

    call = edit.value
    row, destination = None, None
    if call is not None:
        if not isinstance(call, MovementCall):
            raise FieldError("/invocations", "请选择事件及动作。")
        event = next((item for item in doc.get("events", ()) if item["id"] == call.event_id), None)
        if event is None or call.segment not in SEGMENTS or not isinstance(event.get("segments"), dict):
            raise FieldError("/events", "请选择带支付段或结果段的事件。")
        _check_call(project, call, event, invocation_id=edit.identifier)
        method = call.method_id
        binding = existing.get("methodBinding", {})
        kind = {"F.STEP": "flow", "Z.SPATIAL": "region"}.get(method, "material")
        row = {
            **existing, "id": edit.identifier, "eventId": event["id"], "flowId": event["flowId"],
            "receiverBinding": {"kind": kind, "instanceId": call.receiver},
            "methodBinding": binding if binding.get("methodId") == method else {"methodId": method},
            "parameters": deepcopy(dict(call.parameters)),
        }
        destination = event["segments"].setdefault(SEGMENTS[call.segment], [])

    if placements:
        old_event, old_segment, old_position = placements[0]
        source = old_event["segments"][SEGMENTS[old_segment]]
        if source is not destination:
            source.pop(old_position)
    else:
        source = None
    if destination is not None and source is not destination:
        position = _result_position(doc, destination) if call.segment == "result" else len(destination)
        destination.insert(position, edit.identifier)
    _set_row(rows, index, row)
    _update_call_config(doc, edit.identifier, call)


def _update_action_setting(config, key, invocation_id, value):
    entries = list(config.get(key, ()))
    index = next((idx for idx, row in enumerate(entries) if row["invocationId"] == invocation_id), None)
    if value is not None or index is not None:
        _set_row(entries, index, dict(value, invocationId=invocation_id) if value is not None else None)
    if entries:
        config[key] = entries
    else:
        config.pop(key, None)


def _update_call_config(doc, invocation_id, call):
    setup = doc.get("initialSetup") or {}
    config = setup.get("movementRules") or {"version": VERSION, "routes": []}
    binding = call.binding if call and call.method_id == "T.MOVE" and call.binding else None
    _update_action_setting(config, "bindings", invocation_id, binding)
    _update_action_setting(config, "guards", invocation_id, call.guard if call else None)

    walk_all = list(config.get("walkAll", ()))
    if call and call.walk_all and invocation_id not in walk_all:
        walk_all.append(invocation_id)
    elif not (call and call.walk_all) and invocation_id in walk_all:
        walk_all.remove(invocation_id)
    if walk_all:
        config["walkAll"] = walk_all
    else:
        config.pop("walkAll", None)

    if any(config.get(key) for key in ("routes", "bindings", "walkAll", "guards")):
        config["version"] = GUARD_VERSION if config.get("guards") else WALK_ALL_VERSION if walk_all else VERSION
        setup["movementRules"] = config
        doc["initialSetup"] = setup
    else:
        setup.pop("movementRules", None)


def _unique_names(value):
    return (isinstance(value, list) and bool(value)
            and all(isinstance(name, str) and name.strip() for name in value)
            and len(set(value)) == len(value))


def _validate_landing(project, row):
    if not isinstance(row, Mapping) or set(row) != {"version", "mapId", "locations", "groups"}:
        raise FieldError(LANDING_PATH, "请填写落点处理的地图、地点和棋子分组。")
    map_id = row["mapId"]
    route = next((route for route in routes(project) if route["mapId"] == map_id), None)
    path = f"{LANDING_PATH}/{map_id}"
    if route is None or row["version"] != LANDING_VERSION:
        raise FieldError(path, "请为已有移动路线的棋盘配置落点处理。")
    stops = landing_locations(route)
    selected = row["locations"]
    if not _unique_names(selected) or any(location not in stops for location in selected):
        raise FieldError(path, "请勾选至少一个本地图的普通格，每个地点只能选择一次。")
    allowed_homes = set(region_ids(project)) - {stops[location] for location in selected}
    available_pieces = set(route["pieces"])
    groups = row["groups"]
    if not isinstance(groups, list) or len(groups) < 2:
        raise FieldError(path, "请至少配置两组棋子。")
    group_ids, assigned = set(), set()
    for group in groups:
        if not isinstance(group, Mapping) or set(group) != {"id", "homeRegion", "pieces"}:
            raise FieldError(path, "每组都需要名称、送回区域和棋子。")
        name, home, pieces = group["id"], group["homeRegion"], group["pieces"]
        if not isinstance(name, str) or not name.strip() or name in group_ids:
            raise FieldError(path, "请给每组填写不同的名称。")
        if not isinstance(home, str) or home not in allowed_homes:
            raise FieldError(path, f"「{name}」的送回区域必须已存在，且不属于勾选的普通格。")
        if not _unique_names(pieces) or not set(pieces) <= available_pieces:
            raise FieldError(path, f"请为「{name}」选择本地图的至少一枚棋子，每枚只选择一次。")
        overlap = assigned.intersection(pieces)
        if overlap:
            raise FieldError(path, f"每枚棋子只能属于一组：{'、'.join(sorted(overlap))}。")
        group_ids.add(name)
        assigned.update(pieces)


def _validate_finish_order(project, row):
    if not isinstance(row, Mapping) or set(row) != {"version", "mapId", "rankLast", "groups"}:
        raise FieldError(FINISH_ORDER_PATH, "请填写地图、末名设置和排名分组。")
    map_id = row["mapId"]
    path = f"{FINISH_ORDER_PATH}/{map_id}"
    route = next((route for route in routes(project) if route["mapId"] == map_id), None)
    if route is None or row["version"] != FINISH_ORDER_VERSION:
        raise FieldError(path, "请为已有移动路线的地图配置终点与排名。")
    if type(row["rankLast"]) is not bool:
        raise FieldError(path, "请选择是否自动登记最后一组。")
    groups = row["groups"]
    if not isinstance(groups, list) or len(groups) < 2:
        raise FieldError(path, "请至少配置两组参加排名的棋子。")
    locations, available = landing_locations(route), set(route["pieces"])
    names, assigned = set(), set()
    for group in groups:
        if not isinstance(group, Mapping) or set(group) != {"id", "pieces", "locationId"}:
            raise FieldError(path, "每组都需要名称、参赛棋子和终点。")
        name, pieces, finish = group["id"], group["pieces"], group["locationId"]
        if not isinstance(name, str) or not name.strip() or name in names:
            raise FieldError(path, "请给每个排名组填写不同的名称。")
        if not isinstance(finish, str) or finish not in locations:
            raise FieldError(path, f"请为「{name}」选择这张地图上的终点。")
        if not _unique_names(pieces) or not set(pieces) <= available:
            raise FieldError(path, f"请为「{name}」选择本地图的至少一枚棋子，每枚只选择一次。")
        overlap = assigned.intersection(pieces)
        if overlap:
            raise FieldError(path, f"每枚棋子只能属于一个排名组：{'、'.join(sorted(overlap))}。")
        names.add(name)
        assigned.update(pieces)


def _stage_map_rule(project, edit, *, key, path, title, validate):
    setup = project["document"].setdefault("initialSetup", {})
    rows = setup.get(key, [])
    if not isinstance(rows, list):
        raise FieldError(path, f"「{title}」需要配置列表。")
    indices = [index for index, row in enumerate(rows)
               if isinstance(row, Mapping) and row.get("mapId") == edit.identifier]
    if (edit.create and indices) or (not edit.create and len(indices) != 1):
        raise FieldError(path, f"每张地图只配置一条「{title}」。请编辑已有配置，或选择另一张地图。")
    value = edit.value
    if value is not None:
        if not isinstance(value, Mapping) or value.get("mapId") != edit.identifier:
            raise FieldError(path, "请选择原有地图。")
        validate(project, value)
        value = deepcopy(dict(value))
    _set_row(rows, indices[0] if indices else None, value)
    if rows:
        setup[key] = rows
    else:
        setup.pop(key, None)


def _validate_map_rules(project, rows, path, title, validate):
    seen = set()
    for row in rows:
        validate(project, row)
        if row["mapId"] in seen:
            raise FieldError(path, f"「{row['mapId']}」已有{title}。")
        seen.add(row["mapId"])


def _stage_turn(project, edit):
    setup = project["document"].setdefault("initialSetup", {})
    original = setup.get("movementTurn")
    if edit.create == (original is not None):
        raise FieldError(TURN_PATH, "一个工程只配置一条轮流掷骰规则。请新增或编辑已有规则。")
    if edit.value is None:
        setup.pop("movementTurn")
    elif not isinstance(edit.value, Mapping) or edit.value.get("version") != TURN_VERSION:
        raise FieldError(TURN_PATH, "请配置轮流掷骰选棋。")
    else:
        setup["movementTurn"] = deepcopy(dict(edit.value))


def stage_movement_edit(project, edit):
    """Apply one edit to the dialog's private draft."""
    if not supported(project):
        raise FieldError("/schemaVersion", "移动规则需要 0.2.12 工程。请先另存升级。")
    if not edit.identifier or (edit.create and edit.value is None):
        raise FieldError(PATH, "请填写编号和配置。")
    if edit.collection == "routes":
        _stage_route(project, edit)
    elif edit.collection == "calls":
        _stage_call(project, edit)
    elif edit.collection == "landing":
        _stage_map_rule(project, edit, key="landingRules", path=LANDING_PATH, title="落点碰撞",
                        validate=_validate_landing)
    elif edit.collection == "finish":
        _stage_map_rule(project, edit, key="finishOrders", path=FINISH_ORDER_PATH, title="终点与排名",
                        validate=_validate_finish_order)
    elif edit.collection == "turn":
        _stage_turn(project, edit)
    else:
        raise FieldError(PATH, "请选择地图路线、事件动作、落点碰撞、终点与排名或轮流掷骰选棋。")


def apply_movement_rules(
    project: Mapping[str, Any], edit: MoveRuleEdit | Sequence[MoveRuleEdit],
) -> EditResult:
    """Validate a group of author changes as one undoable draft transaction."""
    candidate = deepcopy(dict(project))
    try:
        for change in (edit,) if isinstance(edit, MoveRuleEdit) else edit:
            stage_movement_edit(candidate, change)
        used_regions, used_pieces = set(), set()
        for row in routes(candidate):
            _validate_route(candidate, row)
            regions = {stop["regionId"] for stop in row["stops"]}
            pieces = set(row["pieces"])
            duplicates = (used_regions & regions) | (used_pieces & pieces)
            if duplicates:
                names = "、".join(sorted(duplicates))
                raise FieldError(PATH, f"路线 {row['mapId']} 的区域或棋子已用于其他路线：{names}。")
            used_regions.update(regions)
            used_pieces.update(pieces)
        collisions, ranking = landing_rules(candidate), finish_orders(candidate)
        _validate_map_rules(candidate, collisions, LANDING_PATH, "落点碰撞", _validate_landing)
        _validate_map_rules(candidate, ranking, FINISH_ORDER_PATH, "终点与排名", _validate_finish_order)
        events = {event["id"]: event for event in candidate["document"].get("events", ())}
        walk_all = walk_all_calls(candidate)
        for row in calls(candidate):
            method = row["methodBinding"]["methodId"]
            if method == "Z.SPATIAL":
                continue
            event = events.get(row.get("eventId"))
            if event:
                receiver = row.get("receiverBinding", {}).get("instanceId")
                guard = move_guard(candidate, row["id"])
                placements = list(write_placements(candidate["document"], row["id"])) if guard else ()
                segment = placements[0][1] if len(placements) == 1 else ""
                conditions = {key: value for key, value in guard.items() if key != "invocationId"} if guard else None
                call = MovementCall(event["id"], segment, method, receiver, row.get("parameters"),
                                    walk_all=row["id"] in walk_all, guard=conditions)
                _check_call(candidate, call, event, invocation_id=row["id"], check_route=True)
        config = _movement_config(candidate)
        if (collisions or ranking or config.get("bindings")
                or config.get("version") in (WALK_ALL_VERSION, GUARD_VERSION)):
            from rules_v1.compiler.board_movement import compile_movement
            compile_movement(dict(candidate["document"], definitions=match_option_definitions(candidate)))
        diagnostics = validate_rules_project(candidate)
        if diagnostics:
            return EditResult(None, diagnostics)
        if movement_turn(candidate) is not None:
            from rules_v1.compiler.movement_turn import compile_turn
            from .rules_assembly import assemble_project

            assembled = assemble_project(candidate, include_dependencies=True)
            if not assembled.ok:
                return EditResult(None, assembled.diagnostics)
            compile_turn(assembled.document)
    except ValueError as error:
        return EditResult(None, [Diagnostic(getattr(error, "path", PATH), str(error))])
    return EditResult(candidate, detail={"changed": candidate != project})