"""Bind an authored branch choice to one verified board movement invocation."""
from copy import deepcopy

from .host_fields import LIMIT, FieldError

KIND = "branch/1"
PATH = "/initialSetup/branchRules"
MAX_VISITS = 10_000
ROUTE_OPTIONS_VERSION = 2
ROUTE_FIELDS = {"id", "invocationId", "paths", "pathId", "finish", "overshoot", "limit"}
LEGACY_FIELDS = ROUTE_FIELDS | {"finishField"}
OPTIONS_FIELDS = ROUTE_FIELDS | {"routeOptionsVersion"}
ARRIVAL_FIELDS = {"finishField", "finishDelta"}


def _name(value):
    return isinstance(value, str) and bool(value.strip())


def _paths(rule, locations, path):
    choices = rule["paths"]
    if rule.get("mode") == "fixed":
        if not isinstance(choices, list) or len(choices) != 1:
            raise FieldError(path + "/paths", "固定路线需要恰好一条路径")
    elif not isinstance(choices, list) or len(choices) < 2:
        raise FieldError(path + "/paths", "请设置至少两条候选分叉")
    starts, ids, routes = set(), set(), set()
    for index, choice in enumerate(choices):
        here = f"{path}/paths/{index}"
        if (not isinstance(choice, dict) or set(choice) != {"id", "locations"}
                or not _name(choice["id"]) or choice["id"] in ids):
            raise FieldError(here, "请给每条分叉路径设置唯一编号")
        stops = choice["locations"]
        if (not isinstance(stops, list) or not 2 <= len(stops) <= MAX_VISITS + 1
                or any(not _name(stop) or stop not in locations for stop in stops)
                or len(set(stops)) != len(stops) or stops[-1] != rule["finish"]):
            raise FieldError(here + "/locations", "每条路径须依次经过同一地图的不重复地点并到达共同终点")
        route = tuple(stops)
        if route in routes:
            raise FieldError(here + "/locations", "候选路径须不同")
        routes.add(route)
        ids.add(choice["id"])
        starts.add(stops[0])
    if len(starts) != 1:
        raise FieldError(path + "/paths", "候选路径须从同一分叉地点出发")
    if not _name(rule["pathId"]) or rule["pathId"] not in ids:
        raise FieldError(path + "/pathId", "请选择实际存在的分叉路径")


def _validate_shape(rule, path, ids):
    if not isinstance(rule, dict) or not _name(rule.get("id")) or rule["id"] in ids:
        raise FieldError(path, "请检查分叉规则的字段和唯一编号")
    if "routeOptionsVersion" not in rule:
        if set(rule) != LEGACY_FIELDS:
            raise FieldError(path, "请检查分叉规则的字段")
        return
    version = rule["routeOptionsVersion"]
    if type(version) is not int or version not in (ROUTE_OPTIONS_VERSION, 3):
        raise FieldError(path + "/routeOptionsVersion", "不支持此分叉设置版本")
    allowed = OPTIONS_FIELDS
    if version == 3:
        if rule.get("mode") != "fixed":
            raise FieldError(path + "/mode", "请选择固定路线")
        allowed = allowed | {"mode"}
    if set(rule) not in (allowed, allowed | ARRIVAL_FIELDS):
        raise FieldError(path, "到达时修改属性需同时填写字段和整数增减值")
    if "finishDelta" in rule:
        delta = rule["finishDelta"]
        if type(delta) is not int or not -LIMIT <= delta <= LIMIT:
            raise FieldError(path + "/finishDelta", f"增减值须为 {-LIMIT} 至 {LIMIT} 的整数")


def _validate_arrival(rule, key, call, route, owners, writable, score_fields, bindings, inputs, path):
    name = rule["finishField"]
    eligible = writable.get(name, set()) if _name(name) else set()
    binding = bindings.get(key, {})
    chooses_piece = inputs.get((call["flowId"], binding.get("inputId"))) == "piece"
    pieces = route["pieces"] if chooses_piece else (call["receiverBinding"]["instanceId"],)
    if _name(name) and name in score_fields:
        raise FieldError(path + "/finishField", "请使用独立冲线属性，供轮结算作为积分来源")
    if not eligible or {owners[pawn] for pawn in pieces if pawn in owners} - eligible:
        raise FieldError(path + "/finishField", "请为可移动棋子的归属玩家声明同名且允许增加的整数属性")


def compile_branches(plan, fields):
    """Resolve movement, path, and optional arrival declarations into branch/1 read plans."""
    setup = plan.get("initialSetup") or {}
    rules = setup.get("branchRules", [])
    if not isinstance(rules, list):
        raise FieldError(PATH, "分叉规则须为列表")
    if not rules:
        return []
    movement = setup.get("movementRules") or {}
    routes = {piece: route for route in movement.get("routes", ()) for piece in route["pieces"]}
    bindings = {row["invocationId"]: row for row in movement.get("bindings", ())}
    calls = {row["id"]: row for row in plan.get("invocations", ())}
    inputs = {(flow["id"], row["id"]): row["collection"].get("kind")
              for flow in plan.get("flows", ()) for row in flow.get("inputRounds") or ()
              if row.get("collection")}
    score_fields = {row["scoreField"] for row in plan.get("queries", ())
                    if row.get("kind") == "round-score/1"}
    owners = {row["id"]: row["owner"] for row in (setup.get("tableSetup") or {}).get("relations", ())
              if row["kind"] in ("material", "pawn") and row.get("owner")}
    writable = {}
    for row in fields:
        if (row["target"]["kind"] == "player" and row["source"] == "instance"
                and row["type"] == "integer" and "add" in row["writes"]):
            writable.setdefault(row["field"], set()).add(row["target"]["instanceId"])
    compiled, ids, used = [], set(), set()
    for index, rule in enumerate(rules):
        path = f"{PATH}/{index}"
        _validate_shape(rule, path, ids)
        key = rule["invocationId"]
        call = calls.get(key, {}) if _name(key) else {}
        receiver = call.get("receiverBinding", {})
        piece = receiver.get("instanceId")
        route = routes.get(piece) if isinstance(piece, str) else None
        if (call.get("methodBinding", {}).get("methodId") != "T.MOVE"
                or receiver.get("kind") != "material" or not route or key in used):
            raise FieldError(path + "/invocationId", "请为已设置移动路线的棋子动作配置一条分叉规则")
        if rule["overshoot"] not in ("stay", "bounce"):
            raise FieldError(path + "/overshoot", "请选择超步时留在原地或回弹")
        if type(rule["limit"]) is not int or not 1 <= rule["limit"] <= MAX_VISITS:
            raise FieldError(path + "/limit", f"访问预算须为 1–{MAX_VISITS} 的整数")
        _paths(rule, {stop["locationId"] for stop in route["stops"]}, path)
        if "finishField" in rule:
            _validate_arrival(rule, key, call, route, owners, writable, score_fields, bindings, inputs, path)
        ids.add(rule["id"])
        used.add(key)
        compiled.append(dict(deepcopy(rule), kind=KIND, mapId=route["mapId"], sourcePath=path))
    return compiled
