"""Bind authored movement to actual map, pawn and region instances."""
from copy import deepcopy
from .host_fields import FieldError

KIND = "movement/1"
PATH = "/initialSetup/movementRules"
METHODS = {"T.MOVE", "T.PLACE", "T.RELOCATE", "F.STEP", "T.MAP_FIELD"}


def compile_movement(doc):
    setup = doc.get("initialSetup") or {}
    if "movementRules" not in setup:
        return [], set()
    profile = setup["movementRules"]
    if (not isinstance(profile, dict) or profile.get("version") != KIND or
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
    return [dict(kind=KIND, bindings=bindings, routes=deepcopy(profile["routes"]), sourcePath=PATH)], verified
