"""Bind authored movement to actual map, pawn and region instances."""
from copy import deepcopy
from .host_fields import FieldError

KIND = "movement/1"
PATH = "/initialSetup/movementRules"
METHODS = {"T.MOVE", "T.PLACE", "T.RELOCATE", "F.STEP", "T.MAP_FIELD"}


def _landing_rules(rules, routes, regions):
    path = "/initialSetup/landingRules"
    if not isinstance(rules, list):
        raise FieldError(path, "请逐张地图设置落点规则")
    by_map = {row["mapId"]: row for row in routes}
    used_maps = set()
    for index, rule in enumerate(rules):
        here = f"{path}/{index}"
        if (not isinstance(rule, dict) or set(rule) != {"version", "mapId", "locations", "groups"}
                or rule.get("version") != "landing/1"
                or not isinstance(rule.get("mapId"), str) or rule["mapId"] not in by_map
                or rule["mapId"] in used_maps):
            raise FieldError(here, "每张已有路线的地图可设置一条落点规则")
        route = by_map[rule["mapId"]]
        used_maps.add(rule["mapId"])
        locations = rule.get("locations")
        stops = {s["locationId"]: s["regionId"] for s in route["stops"]}
        if (not isinstance(locations, list) or not locations
                or not all(isinstance(k, str) and k in stops for k in locations)
                or len(set(locations)) != len(locations)):
            raise FieldError(here + "/locations", "请选择会发生送回的落点，每个地点只选一次")
        targets = {stops[k] for k in locations}
        groups = rule.get("groups")
        if not isinstance(groups, list) or len(groups) < 2:
            raise FieldError(here + "/groups", "请至少设置两组棋子")
        ids, returns = set(), {}
        for number, group in enumerate(groups):
            at = f"{here}/groups/{number}"
            if (not isinstance(group, dict) or set(group) != {"id", "homeRegion", "pieces"}
                    or not isinstance(group.get("id"), str)
                    or not group["id"].strip() or group["id"] in ids):
                raise FieldError(at, "请给每组起一个不同的名称")
            ids.add(group["id"])
            home = group.get("homeRegion")
            if not isinstance(home, str) or home not in regions or home in targets:
                raise FieldError(at + "/homeRegion", "请选择落点之外的返回区域")
            if not isinstance(group.get("pieces"), list) or not group["pieces"]:
                raise FieldError(at + "/pieces", "请为每组选择棋子")
            for piece in group["pieces"]:
                if not isinstance(piece, str) or piece not in route["pieces"] or piece in returns:
                    raise FieldError(at + "/pieces", "同一地图上的每枚棋子只能加入一组")
                returns[piece] = dict(group=group["id"], home=home)
        yield dict(kind="landing/1", mapId=rule["mapId"], locations=list(locations),
                   returns=returns, sourcePath=here)


def _finish_orders(rules, routes):
    path = "/initialSetup/finishOrders"
    if not isinstance(rules, list):
        raise FieldError(path, "请逐张地图设置终点与排名")
    by_map = {r["mapId"]: r for r in routes}
    seen = set()
    for i, rule in enumerate(rules):
        here = f"{path}/{i}"
        if (not isinstance(rule, dict) or set(rule) != {"version", "mapId", "rankLast", "groups"}
                or rule["version"] != "finish-order/1" or type(rule["rankLast"]) is not bool):
            raise FieldError(here, "请检查终点与排名设置")
        key = rule["mapId"]
        if not isinstance(key, str) or key not in by_map or key in seen:
            raise FieldError(here + "/mapId", "每张已有路线的地图可设置一次排名")
        seen.add(key)
        route = by_map[key]
        locations = {stop["locationId"] for stop in route["stops"]}
        if not isinstance(rule["groups"], list) or len(rule["groups"]) < 2:
            raise FieldError(here + "/groups", "排名至少需要两组棋子")
        teams, members = {}, {}
        for j, group in enumerate(rule["groups"]):
            at = f"{here}/groups/{j}"
            if not isinstance(group, dict) or set(group) != {"id", "locationId", "pieces"}:
                raise FieldError(at, "请为每组填好名称、终点和棋子")
            name = group["id"]
            if not isinstance(name, str) or not name.strip() or name in teams:
                raise FieldError(at + "/id", "请给每组起一个不同的名称")
            target = group["locationId"]
            if not isinstance(target, str) or target not in locations:
                raise FieldError(at + "/locationId", "请选择这张地图上的终点")
            if not isinstance(group["pieces"], list) or not group["pieces"]:
                raise FieldError(at + "/pieces", "每组至少要有一枚棋子")
            for piece in group["pieces"]:
                if not isinstance(piece, str) or piece not in route["pieces"] or piece in members:
                    raise FieldError(at + "/pieces", "请从本地图选择棋子，每枚只加入一组")
                members[piece] = name
            teams[name] = dict(target=target, count=len(group["pieces"]))
        yield dict(kind="finish-order/1", mapId=key, members=members, teams=teams,
                   rankLast=rule["rankLast"], sourcePath=here)


def compile_movement(doc):
    setup = doc.get("initialSetup") or {}
    if "movementRules" not in setup:
        if "movementTurn" in setup:
            raise FieldError("/initialSetup/movementTurn", "请先添加棋子与地图路线")
        if setup.get("finishOrders"):
            raise FieldError("/initialSetup/finishOrders", "请先添加地图路线")
        if setup.get("landingRules"):
            raise FieldError("/initialSetup/landingRules", "请先添加地图路线")
        return [], set()
    profile = setup["movementRules"]
    if (not isinstance(profile, dict) or profile.get("version") not in (KIND, "movement/2", "movement/3") or
            not isinstance(profile.get("routes"), list)):
        raise FieldError(PATH, "请检查移动路线版本和列表")
    defs = {d["id"]: d for d in doc["definitions"]}
    materials = {m["id"]: defs.get(m["definitionId"], {}).get("body", {}) for m in setup.get("materials", ())}
    regions = {k for k, v in defs.items() if v["kind"] == "region"}
    events = {e["id"]: e for e in doc.get("events", ())}
    maps, pieces, used = {}, set(), set()
    for i, route in enumerate(profile["routes"]):
        path = f"{PATH}/routes/{i}"
        if not isinstance(route, dict) or not isinstance(route.get("mapId"), str):
            raise FieldError(path, "请选择地图实例")
        ref = route["mapId"]
        body = materials.get(ref, {})
        if body.get("materialKind") != "map" or ref in maps or type(route.get("ring")) is not bool:
            raise FieldError(path, "请指定一张地图和路线类型，每个地图实例只能设置一次")
        stops = route.get("stops")
        locations = body.get("map", {}).get("locations")
        if (not isinstance(stops, list) or len(stops) < 2 or not all(isinstance(s, dict) for s in stops)
                or [s.get("locationId") for s in stops] != locations or len(set(locations)) != len(stops)):
            raise FieldError(path, "地点必须与地图顺序一致且不重复")
        maps[ref] = set(locations)
        for stop in stops:
            region = stop.get("regionId")
            if not isinstance(region, str) or region not in regions or region in used:
                raise FieldError(path, "每处地点需要一个独立的用途区域")
            used.add(region)
            if "eventId" in stop and stop["eventId"] not in events:
                raise FieldError(path, "找不到地点事件")
        if not isinstance(route.get("pieces"), list) or not route["pieces"]:
            raise FieldError(path, "请至少选择一个棋子实例")
        for piece in route["pieces"]:
            if (not isinstance(piece, str) or piece in pieces or
                    materials.get(piece, {}).get("materialKind") != "pawn"):
                raise FieldError(path, "棋子不存在或已设置其他移动路线")
            pieces.add(piece)
    verified = set()
    for i, call in enumerate(doc.get("invocations", ())):
        method = call.get("methodBinding", {}).get("methodId")
        if method not in METHODS:
            continue
        receiver = call["receiverBinding"]
        ref = receiver["instanceId"]
        if method == "T.PLACE" and materials.get(ref, {}).get("materialKind") == "site_piece":
            continue
        args = call.get("parameters")
        path = f"/invocations/{i}"
        if not isinstance(args, dict):
            raise FieldError(path, "请填写动作参数")
        ok = receiver.get("kind") == "material" and ref in pieces
        if method == "T.MOVE":
            ok = ok and type(args.get("steps")) is int and 1 <= args["steps"] <= 10000
        elif method == "F.STEP":
            ok = receiver.get("kind") == "flow" and ref == call["flowId"] and args.get("stepKey") in pieces
        elif method == "T.MAP_FIELD":
            ok = (receiver.get("kind") == "material" and args.get("locationId") in maps.get(ref, ())
                  and isinstance(args.get("fieldPath"), str) and args["fieldPath"] and "value" in args)
        else:
            ok = (ok and isinstance(args.get("target"), dict) and args["target"].get("region") in regions
                  and (method != "T.PLACE" or args.get("facing") in ("face_up", "face_down")))
        segments = events.get(call.get("eventId"), {}).get("segments") or {}
        if not ok or not any(call["id"] in segments.get(k, ()) for k in ("paymentInvocationIds","resultInvocationIds")):
            raise FieldError(path, "请检查棋子、步数、地点或事件段")
        verified.add(call["id"])
    bindings = {}
    calls = {c["id"]: c for c in doc.get("invocations", ())}
    inputs = {(f["id"], item["id"]): item for f in doc.get("flows", ())
              for item in (f.get("inputRounds") or ()) if isinstance(item, dict) and item.get("collection")}
    if not isinstance(profile.get("bindings", []), list):
        raise FieldError(PATH, "移动来源应为列表")
    for binding in profile.get("bindings", ()):
        key = binding.get("invocationId") if isinstance(binding, dict) else None
        action = calls.get(key, {}) if isinstance(key, str) else {}
        if (not action or key not in verified or key in bindings or
                action["methodBinding"]["methodId"] != "T.MOVE" or
                not (binding.get("inputId") or binding.get("rollId"))):
            raise FieldError(PATH, "请为移动动作选择唯一的输入或投掷来源")
        flow = action["flowId"]
        info = {}
        if "inputId" in binding:
            item = inputs.get((flow, binding["inputId"]), {}) if isinstance(binding["inputId"], str) else {}
            spec = item.get("collection", {})
            state = events[action["eventId"]].get("binding", {}).get("state")
            if (spec.get("kind") not in ("piece", "integer") or binding.get("player") not in item["participantRefs"]
                    or (state and state != item["stateId"]) or (spec["kind"] == "integer" and "rollId" in binding)):
                raise FieldError(PATH, "请选择事件所处状态的选棋或步数输入以及实际参与者，步数只可有一个来源")
            info.update(kind=spec["kind"], field=spec["field"])
        if "rollId" in binding:
            roll = calls.get(binding["rollId"], {}) if isinstance(binding["rollId"], str) else {}
            if roll.get("methodBinding", {}).get("methodId") != "T.ROLL" or roll.get("flowId") != flow:
                raise FieldError(PATH, "请选择本流程的投掷动作")
        bindings[key] = dict(binding, **info)
    plans = [dict(kind=KIND, bindings=bindings, routes=deepcopy(profile["routes"]), sourcePath=PATH)]
    if profile["version"] == "movement/3":
        path = PATH + "/guards"
        if not isinstance(profile.get("guards"), list) or not profile["guards"]:
            raise FieldError(path, "请选择有条件的移送动作")
        guards = {}
        for index, guard in enumerate(profile["guards"]):
            where = f"{path}/{index}"
            if (not isinstance(guard, dict) or set(guard) != {"invocationId", "rollId", "total", "fromRegion"}
                    or not all(isinstance(guard[k], str) for k in ("invocationId", "rollId", "fromRegion"))
                    or type(guard["total"]) is not int or guard["fromRegion"] not in regions):
                raise FieldError(where, "请选择移送动作、投掷动作和原区域，并填写整数点数")
            key, roll = guard["invocationId"], guard["rollId"]
            move = calls.get(key, {})
            event = events.get(move.get("eventId"), {})
            order = (event.get("segments") or {}).get("resultInvocationIds", ())
            if (key not in verified or key in guards or move["methodBinding"]["methodId"] != "T.RELOCATE"
                    or key not in order or roll not in order[:order.index(key)]
                    or calls.get(roll, {}).get("methodBinding", {}).get("methodId") != "T.ROLL"
                    or calls[roll].get("eventId") != move["eventId"]):
                raise FieldError(where, "移送条件只可设置一次，请在同一事件的结果中先掷骰再移送")
            guards[key] = dict(guard)
        plans.append(dict(kind="move-guard/1", guards=guards, sourcePath=path))
    elif "guards" in profile:
        raise FieldError(PATH + "/version", "条件移送需要 movement/3")
    if profile["version"] == "movement/2" or (profile["version"] == "movement/3" and "walkAll" in profile):
        selected = profile.get("walkAll")
        path = PATH + "/walkAll"
        if (not isinstance(selected, list) or not selected or not all(isinstance(k, str) for k in selected)
                or len(set(selected)) != len(selected)):
            raise FieldError(path, "请选择要一次走完的移动动作，每个动作只选一次")
        for key in selected:
            if key not in verified or calls[key]["methodBinding"]["methodId"] != "T.MOVE":
                raise FieldError(path, "一次走完只能用于沿路线移动的动作")
            ref = calls[key]["receiverBinding"]["instanceId"]
            route = next(row for row in profile["routes"] if ref in row["pieces"])
            if any(stop.get("eventId") for stop in route["stops"]):
                raise FieldError(path, "这条路线需要处理地点事件，请使用逐步移动")
        plans.append(dict(kind="walk-all/1", invocationIds=list(selected), sourcePath=path))
    elif "walkAll" in profile:
        raise FieldError(PATH + "/version", "一次走完需要 movement/2")
    plans.extend(_landing_rules(setup.get("landingRules", []), profile["routes"], regions))
    plans.extend(_finish_orders(setup.get("finishOrders", []), profile["routes"]))
    if "movementTurn" in setup:
        from .movement_turn import compile_turn
        plans.extend(compile_turn(doc))
    return plans, verified
