"""One physical move per step. Persist routes and child work as JSON in the board."""
from copy import deepcopy
from dataclasses import asdict, replace

from ..domain import match
from ..domain.errors import BusinessFailure
from ..query.map import MapState
from . import branch_routes
from .movement import MovementProgress, StepWork, advance, relocate


def fail(reason):
    raise BusinessFailure("BUSINESS-001", reason)


def _route(runtime, *, map_id=None, piece=None):
    for plan in runtime.compiled.readPlans:
        if isinstance(plan, dict) and plan.get("kind") == "movement/1":
            for route in plan["routes"]:
                if route["mapId"] == map_id or piece in route["pieces"]:
                    return route
    fail("未找到对应的棋子或地图路线")


def _table(route, board):
    locations = {}
    for stop in route["stops"]:
        region = board.region(stop["regionId"])
        if region.mapping_revision and not region.space_ref:
            fail("用途区域已解除地点绑定")
        map_id, location = route["mapId"], stop["locationId"]
        if region.space_ref:
            ref = region.space_ref
            if isinstance(ref, dict):
                map_id = ref.get("mapId") or ref.get("mapRef", {}).get("instanceId")
                location = ref["locationId"]
            else:
                map_id, location = ref.mapRef.instanceId, ref.locationId
        if map_id != route["mapId"] or location in locations:
            fail("用途区域不唯一或已移到其他地图")
        locations[location] = region.region_id
    return locations


def _model(route):
    return MapState(route["mapId"], tuple(s["locationId"] for s in route["stops"]), route["ring"])


def map_query(runtime, map_id, query, params):
    route = _route(runtime, map_id=map_id)
    model = _model(route)
    start, target = params.get("locationId"), params.get("to")
    direction = params.get("direction", "next")
    if query == "path":
        return model.path(start, target)
    if query == "distance":
        return model.distance(start, target, params.get("direction"))
    if query == "neighbor":
        return model.neighbor(start, direction)
    if query == "contents":
        region = _table(route, runtime.state).get(start)
        if not region:
            fail("地点没有配置用途区域")
        return {"region": region, "members": list(runtime.state.region(region).members),
                "fields": deepcopy(runtime.state.movement_data.get("fields", {}).get(map_id, {}).get(start, {}))}
    fail("请选择一种地图查询")


def _progress(row):
    return MovementProgress(**{**row["progress"], "route": tuple(row["route"])})


def _work(row):
    return StepWork(tuple(row["work"]), frozenset(row["settled"]), row["occurrence"])


def _control(board, piece):
    return [branch_routes.owner_of(board.owners, piece),
            list(board.controllers.get(("material", piece), board.controllers.get(("pawn", piece), ()))),
            board.movement_data.get("controlVersions", {}).get(piece, 0)]


def _land(runtime, board, data, progress, location):
    plan = next((rule for rule in runtime.compiled.readPlans if rule.get("kind") == "landing/1"
                 and rule["mapId"] == progress.map_id and location in rule["locations"]), None)
    if not plan or progress.piece not in plan["returns"]:
        return board
    source = progress.position
    own = plan["returns"][progress.piece]["group"]
    for piece in board.region(source).members:
        target = plan["returns"].get(piece)
        if not target or target["group"] == own:
            continue
        current = data["active"].get(piece)
        if current and current["phase"] == "waiting":
            fail("落点上的棋子还有地点事件需要处理")
        home = target["home"]
        if home == source:
            fail("返回区域已变为当前落点，请检查地图")
        board = match.transfer_members(board, source, home, (piece,))
        if current and current["phase"] == "ready":
            current["progress"]["cancelled"] = True
            current.update(phase="cancelled", work=[])
        data["records"].append(dict(operation="return", piece=piece, by=progress.piece,
                                    occurrence=progress.occurrence, source=source, region=home))
    return board


def _record_arrival(runtime, data, progress, location):
    plan = next((p for p in runtime.compiled.readPlans
                 if p.get("kind") == "finish-order/1" and p["mapId"] == progress.map_id), None)
    if not plan:
        return
    group = plan["members"].get(progress.piece)
    if not group or location != plan["teams"][group]["target"]:
        return
    rank = data.setdefault("finishOrders", {}).setdefault(
        progress.map_id, {"arrivals": {}, "order": []})
    reached = rank["arrivals"].setdefault(group, [])
    order = rank["order"]
    if progress.piece in reached or group in order:
        return
    reached.append(progress.piece)
    count = plan["teams"][group]["count"]
    data["records"].append(dict(operation="arrival", piece=progress.piece, group=group,
                                occurrence=progress.occurrence, arrived=len(reached), required=count))
    if len(reached) < count:
        return

    def assign(name, last=False):
        order.append(name)
        data["records"].append(dict(operation="rank", group=name, rank=len(order), last=last,
                                    piece=progress.piece, occurrence=progress.occurrence))

    assign(group)
    if plan["rankLast"] and len(order) + 1 == len(plan["teams"]):
        assign(next(name for name in plan["teams"] if name not in order), last=True)


def _step(runtime, board, data, piece, context=None, segment="result"):
    row = data["active"].get(piece)
    if not row or row["phase"] != "ready":
        fail("当前没有可继续的步，先完成地点事件")
    if row["control"] != _control(board, piece):
        fail("棋子归属或控制权已变化，请重新开始移动")
    if runtime.flow_instance(row["flow"]) != row["source"] or not runtime.is_active_flow(row["flow"]):
        fail("流程已切换，本次移动已失效")
    if any(board.region(k).mapping_revision != v for k, v in row["mappings"].items()):
        fail("地图用途已发生变化，请重新开始移动")
    board, progress, work = advance(board, _progress(row), _work(row))
    row.update(progress=asdict(progress), index=progress.index, phase="waiting", work=list(work.pending))
    stop = row["visits"][progress.index - 1]
    data["records"].append(dict(piece=piece, occurrence=row["occurrence"], operation="step",
                                index=progress.index, region=progress.position, locationId=stop["locationId"]))
    if progress.done:
        board = _land(runtime, board, data, progress, stop["locationId"])
        _record_arrival(runtime, data, progress, stop["locationId"])
    branch = row.get("branch")
    if branch and branch["exact"] and progress.done:
        if "finishField" in branch:
            board = branch_routes.add_finish(runtime, board, branch, progress, context, segment)
            data.setdefault("branchFinishes", {}).setdefault(piece, {}).setdefault(progress.map_id, {})[
                stop["locationId"]] = row["occurrence"]
        data["records"].append(dict(piece=piece, occurrence=row["occurrence"], operation="finish",
                                    locationId=stop["locationId"], branchId=branch["id"]))
    if stop.get("eventId"):
        row["eventId"] = stop["eventId"]
    else:
        _close(row)
    return replace(board, movement_data=data)


def _close(row):
    work = _work(row)
    for key in work.pending:
        work = work.settle(key)
    progress = _progress(row)
    phase = "complete" if progress.done else "ready"
    if progress.cancelled:
        phase = "cancelled"
    row.update(phase=phase, work=[], settled=sorted(work.settled))


def advance_piece(runtime, piece):
    board = runtime.state
    if not board.movement_data:
        fail("请先用移动动作开始走棋")
    return _step(runtime, board, deepcopy(board.movement_data), piece)


def relocation_allowed(runtime, board, call, steps):
    """Read the actual roll produced by this segment, never a previous turn's last roll."""
    guard = next((p["guards"][call.invocation_id] for p in runtime.compiled.readPlans
                  if p.get("kind") == "move-guard/1" and call.invocation_id in p["guards"]), None)
    if guard is None:
        return True
    for previous, _, result in reversed(steps):
        if getattr(previous, "invocation_id", None) != guard["rollId"]:
            continue
        roll = result.facility_dice["records"][-1]
        if roll["invocationId"] != guard["rollId"] or any(type(d["value"]) is not int for d in roll["results"]):
            fail("请使用本次动作中掷出的整数点数")
        return (sum(d["value"] for d in roll["results"]) == guard["total"]
                and getattr(board.placements.get(call.receiver_id), "region_id", None) == guard["fromRegion"])
    fail("移送前需要先执行所选的掷骰动作")


def resolve_move(runtime, board, call, context):
    if call.method_id != "T.MOVE":
        return call
    plan = next((p for p in runtime.compiled.readPlans if p.get("kind") == "movement/1"), {})
    binding = plan.get("bindings", {}).get(call.invocation_id)
    if not binding:
        return call
    actor = getattr(context, "actor_id", None)
    flow = runtime._find_invocation(call.invocation_id)["flowId"]
    piece, steps = call.receiver_id, call.params["steps"]
    if "inputId" in binding:
        player = binding["player"]
        if actor and actor != player or (runtime.input_binding or {}).get("collection") != binding["inputId"]:
            fail("请选择本状态、本人已锁定的输入")
        value = runtime.locked_snapshot(flow).get(player, {}).get(binding["field"])
        if binding["kind"] == "piece":
            if value not in _route(runtime, piece=piece)["pieces"]:
                fail("所选棋子不在指定路线")
            piece = value
            owner = branch_routes.owner_of(board.owners, piece)
            control = board.controllers.get(("material", piece), board.controllers.get(("pawn", piece)))
            if (control is not None and player not in control) or (not control and owner and owner != player):
                fail("已失去棋子的控制权")
        else:
            steps = value
    if "rollId" in binding:
        record = next((r for r in reversed(board.facility_dice.get("records", ()))
                       if r["invocationId"] == binding["rollId"] and r["actorId"] == actor
                       and r.get("flowInstanceId") == runtime.flow_instance(flow)), None)
        if not record or any(type(row["value"]) is not int for row in record["results"]):
            fail("本状态还没有该玩家的有效整数投掷记录")
        steps = sum(row["value"] for row in record["results"])
    if type(steps) is not int or not 1 <= steps <= 10000:
        fail("本次步数须在 1–10000 之间")
    return replace(call, receiver_id=piece, params=dict(call.params, steps=steps))


def plan_movement(runtime, board, call, context, segment="result"):
    data = deepcopy(board.movement_data) or dict(active={}, records=[], fields={})
    piece = call.receiver_id
    method, params = call.method_id, call.params
    if method == "T.MAP_FIELD":
        site = data["fields"].setdefault(piece, {}).setdefault(params["locationId"], {})
        site[params["fieldPath"]] = deepcopy(params["value"])
    elif method == "F.STEP":
        return _step(runtime, board, data, params["stepKey"], context, segment)
    elif method == "T.MOVE":
        route = _route(runtime, piece=piece)
        active = data["active"].get(piece)
        if active and active["phase"] not in ("complete", "cancelled", "failed"):
            fail("该棋子还有未结束的移动")
        owner = branch_routes.owner_of(board.owners, piece)
        actor = getattr(context, "actor_id", None)
        if actor and owner and owner != actor and actor not in board.controllers.get(("material", piece), ()):
            fail("当前玩家不能移动该棋子")
        table = _table(route, board)
        position = getattr(board.placements.get(piece), "region_id", None)
        start = next((key for key, region in table.items() if region == position), None)
        if not start:
            fail("棋子未放在这张地图的用途区域")
        rule = branch_routes.rule_for(runtime, call.invocation_id)
        branch = None
        if rule:
            if rule["mapId"] != route["mapId"]:
                fail("所选棋子不在这条分叉的地图上")
            if "finishField" in rule:
                if rule["finish"] in data.get("branchFinishes", {}).get(piece, {}).get(route["mapId"], {}):
                    fail("该棋子已冲过这处终点")
                if owner not in board.players:
                    fail("冲线的棋子须有归属玩家")
            locations, exact = branch_routes.visits(rule, start, params["steps"])
            branch = {key: rule[key] for key in ("id", "pathId", "finishField", "finishDelta") if key in rule}
            branch.update(exact=exact, owner=owner,
                          eventId=runtime._find_invocation(call.invocation_id)["eventId"])
        else:
            locations = _model(route).walk(start, "next", params["steps"])
        stops = {r["locationId"]: r for r in route["stops"]}
        occurrence = f"walk-{len(data['records']) + 1}"
        if any(x not in table or x not in stops for x in locations):
            fail("经过的地点缺少已配置的用途区域")
        path = [position] + [table[x] for x in locations]
        progress = MovementProgress(piece, route["mapId"], occurrence, tuple(path),
                                    stamp=board.placements[piece].membership_revision)
        flow = runtime._find_invocation(call.invocation_id)["flowId"]
        data["active"][piece] = dict(route=path, index=0, phase="ready", occurrence=occurrence,
            flow=flow, source=runtime.flow_instance(flow), control=_control(board, piece), progress=asdict(progress), work=[], settled=[],
            visits=[stops[x] for x in locations], mappings={r: board.region(r).mapping_revision for r in path})
        row = data["active"][piece]
        if branch:
            row["branch"] = branch
        if not locations:
            row["phase"] = "complete"
            data["records"].append(dict(piece=piece, occurrence=occurrence, operation="stay",
                                        locationId=start, branchId=branch["id"]))
            return replace(board, movement_data=data)
        walk_all = any(p.get("kind") == "walk-all/1" and call.invocation_id in p["invocationIds"]
                       for p in runtime.compiled.readPlans if isinstance(p, dict))
        # A locked choice may select a different piece than the reference in the call.
        if walk_all and any(stop.get("eventId") for stop in route["stops"]):
            fail("所选棋子的路线需要处理地点事件，请使用逐步移动")
        board = _step(runtime, board, data, piece, context, segment)
        while walk_all and row["phase"] == "ready":
            board = _step(runtime, board, data, piece, context, segment)
        return board
    else:
        target = params["target"]["region"]
        row = data["active"].get(piece)
        old = getattr(board.placements.get(piece), "region_id", None)
        if not old:
            board = match.insert_unplaced(board, piece, target, params.get("facing", "face_up"))
        elif method == "T.RELOCATE" and row and _progress(row).position == old:
            board, progress = relocate(board, _progress(row), target)
            row["progress"] = asdict(progress)
        elif old != target:
            board = match.transfer_members(board, old, target, (piece,))
        if method == "T.PLACE":
            board = match.flip_batch(board, target, (piece,), params["facing"])
        if row:
            if method == "T.RELOCATE":
                row["progress"]["cancelled"] = True
                # The old route is cancelled immediately, but its awarded location
                # work still closes through the ordinary trace and descendant barrier.
                if row["phase"] != "waiting" or row.get("eventId"):
                    row.update(phase="cancelled", work=[])
            else:
                row.update(phase="cancelled", work=[])
    data["records"].append({"receiver": piece, "operation": method, "parameters": deepcopy(params)})
    return replace(board, movement_data=data)


def waiting(runtime):
    data = getattr(runtime.state, "movement_data", {})
    return any(row["phase"] == "waiting" for row in data.get("active", {}).values())


def register_children(runtime, edges):
    """Replace finished location work by its real awarded descendants in the same write."""
    if not edges or not waiting(runtime):
        return
    parents = {r.id: r.itemId for r in runtime.region_records}
    data = deepcopy(runtime.state.movement_data)
    for row in data["active"].values():
        if row["phase"] != "waiting":
            continue
        work = _work(row)
        for pending in work.pending:
            children = [child for record, child in edges if parents.get(record) == pending]
            if children:
                work = work.settle(pending, children)
                row["work"] = list(work.pending)
                row["settled"] = sorted(work.settled)
                row["chain"].extend(children)
                data["records"].append(dict(operation="derived", occurrence=row["occurrence"],
                                            parent=pending, children=children))
    runtime.state = replace(runtime.state, movement_data=data)


def settle(session, *, idle=False):
    """Install arrivals first. Author subscriptions run to quiescence before the next step."""
    from .region_event_debug import RegionEventItem
    from .region_event_install import append_items, sync_status
    from .saved_region_event_plan import build_saved_region_event_plan
    from .event_condition import preview_runtime_event_condition

    runtime = session.runtime
    if not waiting(runtime):
        return False
    data = deepcopy(runtime.state.movement_data)
    for piece, row in data["active"].items():
        if row["phase"] != "waiting":
            continue
        event = row.pop("eventId", None)
        if event:
            try:
                plan = build_saved_region_event_plan(runtime.compiled, event, allow_no_transition=True)
                live = runtime.flow_instance(plan.flow_id)
                if not live or not runtime.is_active_flow(plan.flow_id) or runtime.flow_states[plan.flow_id] != plan.source_state:
                    fail("地点事件的来源状态已退出")
                outcome = preview_runtime_event_condition(runtime, event)["outcome"]
                if outcome["kind"] not in ("not_configured", "candidate"):
                    fail(outcome.get("reason") or "地点事件条件未满足")
                key = _progress(row).active_work
                row["chain"] = [key]
                append_items(session.port, [RegionEventItem(key, session.match_id, live, plan, awarded=True)])
                sync_status(session.port)
            except (BusinessFailure, ValueError) as error:
                row.update(phase="failed", work=[], reason=str(error))
        elif idle:
            failure = next((t for t in session.port.trace if t.instance_id in row["chain"] and t.phase != "completed"), None)
            if failure:
                row.update(phase="failed", work=[], reason=failure.segment_status)
            else:
                _close(row)
            data["records"].append(dict(piece=piece, operation=row["phase"], occurrence=row["occurrence"]))
        else:
            continue
        runtime.state = replace(runtime.state, movement_data=data)
        runtime.revision += 1
        return True
    return False
