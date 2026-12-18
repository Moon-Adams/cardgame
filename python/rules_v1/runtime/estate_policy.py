"""Configured ring, purchases, open auction and detention for a turn-policy leaf."""
from copy import deepcopy
from dataclasses import replace

from ..compiler.host_fields import FieldError, LIMIT
from ..domain import match, region
from ..domain.errors import BusinessFailure
from . import movement, estate_accounts as accounts
from .dice import roll_many
from .monopoly_turn import Rules, advance

PATH = "/initialSetup/turnPolicy/rules"


def _require(ok, path, message):
    if not ok:
        raise FieldError(f"{PATH}/{path}", message)


def _integer(value, minimum=0):
    return type(value) is int and minimum <= value <= LIMIT


def _ref(value, choices):
    return isinstance(value, str) and value in choices


def _array(value):
    return isinstance(value, list) and all(isinstance(row, dict) for row in value)


def validate(doc, policy):
    """Reject unresolved or incompatible author bindings before the match starts."""
    rules, setup = policy["rules"], doc["initialSetup"]
    definitions = {row["id"]: row for row in doc["definitions"]}
    materials = {row["id"]: definitions.get(row["definitionId"], {}).get("body", {})
                 for row in setup.get("materials", ())}
    regions = {key for key, row in definitions.items() if row["kind"] == "region"}
    placed = {row["member"]: row["region"] for row in setup.get("placements", ())}
    relations = {(row["kind"], row["id"]): row for row in
                 (setup.get("tableSetup") or {}).get("relations", ())}
    for name in ("salary", "initialCash", "bail"):
        _require(_integer(rules.get(name)), name, "请输入非负整数")
    ring = rules.get("ring")
    _require(isinstance(ring, list) and len(ring) >= 3
             and all(_ref(key, regions) for key in ring) and len(ring) == len(set(ring)),
             "ring", "请依序选择互不重复的环道区域，首项为起点")
    for name in ("jailRegion", "goToJailRegion"):
        _require(_ref(rules.get(name), ring[1:]), name, "请选择除起点外的环道区域")
    _require(rules["jailRegion"] != rules["goToJailRegion"], "goToJailRegion", "移送区与拘留所须分开")
    map_id = rules.get("mapId")
    _require(_ref(map_id, materials) and materials[map_id].get("materialKind") == "map",
             "mapId", "请选择开局地图实例")
    locations = materials[map_id].get("map", {}).get("locations", [])
    _require(ring == locations, "ring", "区域顺序须与所选地图的地点标识一致")
    cash_key = rules.get("cashKey")
    _require(_ref(cash_key, {key for key, row in definitions.items() if row["kind"] == "material" and row.get("body", {}).get("materialKind") == "resource"}),
             "cashKey", "请选择资源定义作为现金数量键")

    dice = rules.get("dice")
    _require(isinstance(dice, list) and len(dice) == 2
             and all(_ref(key, materials) and materials[key].get("materialKind") == "die" for key in dice)
             and dice[0] != dice[1] and all(key in placed for key in dice),
             "dice", "请选择已放置的两枚不同骰子")
    profiles = {row["instanceId"]: row.get("faces", ()) for row in
                (setup.get("facilityDice") or {}).get("dice", ())}
    for key in dice:
        faces = profiles.get(key, ())
        _require(len(faces) == 6 and sorted(
            face.get("value") for face in faces if type(face.get("value")) is int
            and face.get("weight", 1) == 1) == list(range(1, 7)),
            "dice", "两枚骰子都须有点数 1–6，各面权重为 1")

    seats = rules.get("seats")
    _require(_array(seats) and len(seats) >= 2, "seats", "请配置至少两席的棋子和现金区域")
    seen_players, seen_pawns, used_regions = set(), set(), set(ring)
    for i, seat in enumerate(seats):
        path = f"seats/{i}"
        player, pawn, account = (seat.get(key) for key in ("playerId", "pawnId", "cashId"))
        _require(_ref(player, policy["players"]) and player not in seen_players,
                 path + "/playerId", "请选择未重复的对局玩家")
        _require(_ref(pawn, materials) and pawn not in seen_pawns
                 and materials[pawn].get("materialKind") == "pawn" and placed.get(pawn) == ring[0]
                 and relations.get(("material", pawn), {}).get("owner") == player,
                 path + "/pawnId", "请选择归本席所有并置于起点的独立棋子")
        _require(_ref(account, regions) and account not in used_regions,
                 path + "/cashId", "请选择棋盘之外、本席独用的现金区域")
        seen_players.add(player)
        seen_pawns.add(pawn)
        used_regions.add(account)
    _require(seen_players == set(policy["players"]), "seats", "每位行动玩家都须配置棋子和现金区域")

    properties = rules.get("properties")
    _require(_array(properties), "properties", "请配置地产列表")
    reserved = {ring[0], rules["jailRegion"], rules["goToJailRegion"]}
    deeds = set()
    for i, prop in enumerate(properties):
        path = f"properties/{i}"
        location, deed = prop.get("regionId"), prop.get("deedId")
        _require(_ref(location, ring) and location not in reserved, path + "/regionId", "请选择未用的普通格")
        _require(_ref(deed, materials) and deed not in deeds
                 and materials[deed].get("materialKind") == "site_piece" and placed.get(deed) == location
                 and relations.get(("material", deed), {}).get("owner") is None,
                 path + "/deedId", "请选择放在此格且归银行的产权物料")
        _require(_integer(prop.get("price"), 1), path + "/price", "请输入正整数地价")
        _require(prop.get("group") is None or isinstance(prop["group"], str) and prop["group"].strip(),
                 path + "/group", "请输入组名或留空")
        rents, builds, sells = (prop.get(k) for k in ("rents", "buildCosts", "sellValues"))
        for key, values in (("rents", rents), ("buildCosts", builds), ("sellValues", sells)):
            _require(isinstance(values, list) and all(_integer(n) for n in values),
                     path + "/" + key, "请输入非负整数价表")
        _require(len(rents) in (1, 4) and len(builds) == len(sells) == len(rents) - 1,
                 path + "/rents", "单级地产填 1 档租金，三级设施填 4 档租金及 3 档建拆价")
        reserved.add(location)
        deeds.add(deed)

    if "economy" in rules:
        accounts.validate(rules)
    auction = rules.get("auction")
    _require(isinstance(auction, dict), "auction", "请配置拍卖底价和加价步幅")
    for key in ("minimum", "step"):
        _require(_integer(auction.get(key), 1), "auction/" + key, "请输入正整数")


def _fail(message):
    raise BusinessFailure("BUSINESS-001", message)


def _seat(rules, player):
    return next(row for row in rules["seats"] if row["playerId"] == player)


def _balance(board, rules, player):
    return board.region(_seat(rules, player)["cashId"]).balances.get(rules["cashKey"], 0)


def _cash(board, rules, player, delta):
    account = board.region(_seat(rules, player)["cashId"])
    return board.with_region(region.adjust_quantity(account, "balance", rules["cashKey"], delta,
                                                   attachments=board.attachments))


def _property(rules, location):
    return next((prop for prop in rules["properties"] if prop["regionId"] == location), None)


def _owner(board, prop):
    return board.owners.get(("material", prop["deedId"]))


def start(runtime, board, policy, rng):
    rules, players = policy["rules"], policy["players"]
    for player in players:
        board = _cash(board, rules, player, rules["initialCash"] - _balance(board, rules, player))
    data = dict(playerId=players[0], turnPlayer=players[0], phase="roll", doubles=0,
                       repeat=False, detainees={}, acquisitions={}, lastRoll=None, lastMove=None,
                       lastAuction=None, sequence=0)
    if "economy" in rules:
        data.update(out=[], levels={p["regionId"]: 0 for p in rules["properties"]},
                    pile=[], discard=list(range(len(rules["economy"]["cards"]))), pledges=[], auctions=[])
    return board, data


def _advance_seat(players, current):
    return players[(players.index(current) + 1) % len(players)]


def _finish(policy, data, *, forced=False):
    if data["repeat"] and not forced:
        data.update(playerId=data["turnPlayer"], phase="roll", repeat=False)
        return
    next_player = _advance_seat(policy["players"], data["turnPlayer"])
    while next_player in data.get("out", ()):
        next_player = _advance_seat(policy["players"], next_player)
    data.update(playerId=next_player, turnPlayer=next_player, doubles=0, repeat=False,
                phase="jail" if next_player in data["detainees"] else "roll")


def _acquire(board, rules, data, prop, player, amount):
    if _owner(board, prop) is not None:
        _fail("地产归属已变化")
    board = _cash(board, rules, player, -amount)
    board = match.set_owner(board, ("material", prop["deedId"]), player)
    data["acquisitions"][prop["regionId"]] = amount
    return board


def _bid_minimum(rules, auction):
    return (rules["auction"]["minimum"] if auction["highBid"] is None else
            auction["highBid"] + rules["auction"]["step"])


def _advance_auction(board, policy, data, after):
    rules, auction, players = policy["rules"], data["auction"], policy["players"]
    required = _bid_minimum(rules, auction)
    for offset in range(1, len(players) + 1):
        player = players[(players.index(after) + offset) % len(players)]
        if player in data.get("out", ()) or player == auction["highBidder"] or player in auction["withdrawn"]:
            continue
        if _balance(board, rules, player) >= required:
            data["playerId"] = player
            return board
        auction["withdrawn"].append(player)
    if auction["highBidder"] is not None:
        board = _acquire(board, rules, data, _property(rules, auction["regionId"]),
                         auction["highBidder"], auction["highBid"])
    data["lastAuction"] = data.pop("auction")
    data.pop("pendingProperty", None)
    return accounts.finish(board, policy, data)


def _start_auction(board, policy, data, location):
    data.update(phase="auction", pendingProperty=location,
                auction=dict(regionId=location, highBid=None, highBidder=None, withdrawn=[]))
    return _advance_auction(board, policy, data, data["turnPlayer"])


def _placement(board, pawn):
    return getattr(board.placements.get(pawn), "region_id", None)


def _progress(rules, data, board, pawn, path):
    return movement.MovementProgress(pawn, rules["mapId"], f"estate-{data['sequence']}",
                                     tuple(path), stamp=board.placements[pawn].membership_revision)


def _detain(board, policy, data, reason):
    rules, player = policy["rules"], data["turnPlayer"]
    pawn = _seat(rules, player)["pawnId"]
    origin = _placement(board, pawn)
    progress = _progress(rules, data, board, pawn, [origin])
    board, _ = movement.relocate(board, progress, rules["jailRegion"])
    data["detainees"][player] = 0
    data["lastMovementEvent"] = dict(reason=reason, playerId=player, source=origin,
                                     target=rules["jailRegion"])
    _finish(policy, data, forced=True)
    return board


def _walk(board, policy, data, steps, rng):
    rules, player = policy["rules"], data["turnPlayer"]
    pawn = _seat(rules, player)["pawnId"]
    ring, origin = rules["ring"], _placement(board, pawn)
    if origin not in ring or board.owners.get(("material", pawn)) != player:
        _fail("当前棋子须由本席控制并位于配置的环道上")
    start = ring.index(origin)
    map_rules = Rules(board_size=len(ring))
    dest, _ = advance(start, steps, map_rules)
    path = [ring[advance(start, step, map_rules)[0]] for step in range(steps + 1)]
    progress, work = _progress(rules, data, board, pawn, path), movement.StepWork()
    salary = 0
    for _ in range(steps):
        board, progress, work = movement.advance(board, progress, work)
        if progress.position == ring[0]:
            board = _cash(board, rules, player, rules["salary"])
            salary += rules["salary"]
        work = work.settle(movement.location_work_key(progress))

    location = ring[dest]
    data["lastMove"] = dict(playerId=player, route=path, regionId=location, salary=salary)
    if location == rules["goToJailRegion"]:
        return _detain(board, policy, data, "goToJail")
    prop = _property(rules, location)
    if prop is not None and _owner(board, prop) is None:
        if _balance(board, rules, player) < prop["price"]:
            return _start_auction(board, policy, data, location)
        data.update(phase="purchase", pendingProperty=location)
    elif "economy" in rules:
        return accounts.land(board, policy, data, location, rng)
    else:
        _finish(policy, data)
    return board


def _roll(runtime, board, policy, data, rng):
    rules, player = policy["rules"], data["turnPlayer"]
    profile = next((row for row in runtime.compiled.readPlans
                    if row.get("kind") == "facility-dice/1"), {})
    face_ids = {row["instanceId"]: {face["value"]: face["id"] for face in row["faces"]}
                for row in profile.get("dice", ())}
    if any(board.member_kinds.get(key) != "die" or key not in face_ids or not _placement(board, key)
           for key in rules["dice"]):
        _fail("双骰实例当前不可用")
    rolled = roll_many(rng, 2, 6)
    old = board.facility_dice
    current = dict(old.get("current", {}))
    results = []
    for die, value in zip(rules["dice"], rolled.dice, strict=True):
        face = face_ids[die][value]
        results.append(dict(instanceId=die, before=current.get(die), face=face, value=value))
        current[die] = face
    records = old.get("records", [])
    new = dict(id=f"facility-dice-{len(records) + 1}", invocationId="estate.roll", itemId=None,
               eventId=None, actorId=player, flowExecutionId=runtime.flow_execution_id(policy["flowId"]),
               flowInstanceId=runtime.flow_instance(policy["flowId"]), operation="roll",
               results=results, sourceRollId=None)
    board = replace(board, facility_dice={"current": current, "records": [*records, new]})
    data["lastRoll"] = dict(playerId=player, values=list(rolled.dice), id=new["id"])
    for k in ("debt", "chance", "chanceOrigin"):
        data.pop(k, None)
    data["lastMovementEvent"] = None
    data["lastMove"] = None
    pair = rolled.dice[0] == rolled.dice[1]
    if data["phase"] == "jail":
        failures = data["detainees"][player] + 1
        if pair:
            del data["detainees"][player]
        elif failures < 3:
            data["detainees"][player] = failures
            _finish(policy, data, forced=True)
            return board
        elif "economy" in rules:
            board = accounts.settle(board, policy, data, rules["bail"])
            if player in data["out"]:
                return accounts.finish(board, policy, data)
            del data["detainees"][player]
        elif _balance(board, rules, player) < rules["bail"]:
            data.update(phase="bailDebt", pendingBail=dict(playerId=player, amount=rules["bail"],
                                                           steps=rolled.value))
            return board
        else:
            board = _cash(board, rules, player, -rules["bail"])
            del data["detainees"][player]
    elif pair:
        data["doubles"] += 1
        if data["doubles"] == 3:
            return _detain(board, policy, data, "tripleDouble")
        data["repeat"] = True
    return _walk(board, policy, data, rolled.value, rng)


def _choice(key, label, *fields):
    return dict(id=key, label=label, fields=list(fields))


def actions(runtime, board, policy, data, player):
    if player != data["playerId"]:
        return []
    rules, phase = policy["rules"], data["phase"]
    extra = accounts.offers(board, policy, data, player) if "economy" in rules else []
    if phase in ("proposal", "reply"):
        return extra
    if phase == "roll":
        return [_choice("estate.roll", "掷双骰")] + extra
    if phase == "jail":
        options = [_choice("estate.roll", "掷双骰尝试释放")]
        if _balance(board, rules, player) >= rules["bail"]:
            options.append(_choice("estate.bail", f"付保释金 {rules['bail']}"))
        return options + extra
    if phase == "purchase":
        prop = _property(rules, data["pendingProperty"])
        options = [_choice("estate.decline", "放弃购买并公开拍卖")]
        if _balance(board, rules, player) >= prop["price"]:
            options.insert(0, _choice("estate.buy", f"按标价 {prop['price']} 购买"))
        return options
    if phase == "auction":
        auction = data["auction"]
        return [_choice("estate.bid", "提交公开报价",
                        dict(parameterId="amount", label="报价", kind="integer",
                             minimum=_bid_minimum(rules, auction), maximum=_balance(board, rules, player))),
                _choice("estate.pass", "退出本次拍卖")]
    return []


def apply(runtime, board, policy, data, player, key, values, rng):
    if key not in {row["id"] for row in actions(runtime, board, policy, data, player)}:
        _fail("该席位当前不能执行此行动")
    if key.startswith("manage/"):
        data = deepcopy(data)
        data["sequence"] += 1
        return accounts.manage(board, policy, data, player, key, values), data
    required = {"amount"} if key == "estate.bid" else set()
    if not isinstance(values, dict) or set(values) != required:
        _fail("请提交此行动要求的参数")
    data = deepcopy(data)
    data["sequence"] += 1
    rules = policy["rules"]
    if key == "estate.roll":
        board = _roll(runtime, board, policy, data, rng)
    elif key == "estate.bail":
        board = _cash(board, rules, player, -rules["bail"])
        del data["detainees"][player]
        data["phase"] = "roll"
    elif key == "estate.buy":
        prop = _property(rules, data.pop("pendingProperty"))
        board = _acquire(board, rules, data, prop, player, prop["price"])
        _finish(policy, data)
    elif key == "estate.decline":
        board = _start_auction(board, policy, data, data["pendingProperty"])
    else:
        auction = data["auction"]
        if key == "estate.bid":
            minimum, amount = _bid_minimum(rules, auction), values["amount"]
            if (type(amount) is not int or not minimum <= amount <= _balance(board, rules, player)
                    or (amount - minimum) % rules["auction"]["step"]):
                _fail("报价须达到底价，按规定步幅加价，且不得超过余额")
            auction.update(highBid=amount, highBidder=player)
        else:
            auction["withdrawn"].append(player)
        board = _advance_auction(board, policy, data, player)
    return board, data


def view(runtime, board, policy, data, player):
    rules = policy["rules"]
    roster = policy["players"]
    names = {seat: board.seats.get(seat, seat) for seat in roster}
    actor = names[data["playerId"]]
    lines = [f"当前行动 · {actor}"]
    for seat in roster:
        pawn = _seat(rules, seat)["pawnId"]
        status = " · 拘留中" if seat in data["detainees"] else ""
        assets = [p["regionId"] for p in rules["properties"] if _owner(board, p) == seat]
        holdings = "、".join(assets) if assets else "无"
        lines.append(f"{names[seat]} · {_placement(board, pawn)} · {_balance(board, rules, seat)} 元{status} · 产权 {holdings}")
    if roll := data["lastRoll"]:
        first, second = roll["values"]
        lines.append(f"{names[roll['playerId']]} 掷出 {first} + {second}")
    if moved := data["lastMove"]:
        award = f"，起点工资 {moved['salary']} 元" if moved["salary"] else ""
        lines.append(f"{moved['route'][0]} → {moved['regionId']}{award}")
    if data.get("lastMovementEvent"):
        lines.append(f"直接送往拘留所 {rules['jailRegion']}")
    if data["phase"] == "purchase":
        lines.append(f"请选择购买或弃购 · {data['pendingProperty']}")
    elif data["phase"] == "auction":
        auction = data["auction"]
        high = "尚无报价" if auction["highBid"] is None else (
            f"{names[auction['highBidder']]} 报价 {auction['highBid']} 元")
        lines.append(f"公开拍卖 · {auction['regionId']} · {high} · 下一档 {_bid_minimum(rules, auction)} 元")
    elif data["phase"] == "bailDebt":
        lines.append(f"第三次尝试释放失败，待清偿 {rules['bail']} 元")
    if "economy" in rules:
        lines += accounts.summary(data, names, player)
    return dict(title="环道置业", lines=lines, totalLabel="现金余额（元）")


results = accounts.results

