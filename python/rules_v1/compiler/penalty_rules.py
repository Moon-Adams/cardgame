"""Validate authored card matching, seat order and penalty rules."""

from copy import deepcopy

from .host_fields import FieldError


KIND = "penalty/1"
PATH = "/initialSetup/penaltyRules"
SHORTAGES = {"reject": "牌不足时拒绝", "recycle": "保留顶弃牌，洗回其余弃牌"}
MAX_PENALTY = 100
_KEYS = {"id", "eventId", "deck", "discard", "seats", "colorField", "rankField",
         "penaltyField", "wildField", "colors", "colorInput", "shortage"}
_SLOT_KEYS = {"playerId", "stateId", "handId"}
_FIELDS = {"colorField": {"enum"}, "rankField": {"integer", "enum"},
           "penaltyField": {"integer"}, "wildField": {"bool"}}


def _name(value):
    return isinstance(value, str) and 0 < len(value.strip()) <= 128


def card_field_options(doc):
    options = {name: set() for name in _FIELDS}
    for row in doc.get("definitions", ()):
        attributes = (row.get("body") or {}).get("cardAttributes") or {}
        for field, declaration in attributes.items():
            if isinstance(declaration, dict):
                for key, types in _FIELDS.items():
                    if declaration.get("type") in types:
                        options[key].add(field)
    return options


def seat_options(doc, flow):
    """Discover sole-actor card-selection states and their declared hand regions."""
    opening = (doc.get("initialSetup") or {}).get("flowStart") or {}
    if opening.get("flowId") != flow:
        return {}
    states = {row["id"] for row in doc.get("definitions", ()) if row["kind"] == "player"}
    one = next((row for row in doc.get("flows", ()) if row["id"] == flow), {})
    if one.get("cardCycle"):
        return {}
    inputs = {row["stateId"]: row for row in one.get("inputRounds") or () if row.get("cardChoice")}
    seats = {}
    for instruction in opening.get("states", ()):
        state = instruction["id"]
        item = inputs.get(state, {})
        choices = item.get("cardChoice", {})
        actors = instruction.get("actors", ())
        if (instruction.get("input") != "open" or len(actors) != 1 or actors[0] not in states
                or item.get("participantRefs") != list(actors) or not _name(choices.get("inputField"))):
            continue
        hand = choices.get("regionByPlayer", {}).get(actors[0])
        if _name(hand):
            seats[state] = {"stateId": state, "playerId": actors[0], "handId": hand,
                            "inputField": choices["inputField"]}
    return seats


def eligible_events(doc):
    found = {}
    by_flow = {}
    opening = (doc.get("initialSetup") or {}).get("flowStart") or {}
    automatic = set(opening.get("startEvents", ()))
    automatic.update(key for row in opening.get("states", ()) for key in row.get("enterEvents", ()))
    for event in doc.get("events", ()):
        if event["id"] in automatic or any(key in event for key in ("trigger", "condition", "quota")):
            continue
        segments = event.get("segments") or {}
        if segments.get("paymentInvocationIds") or segments.get("resultInvocationIds") != []:
            continue
        flow = event["flowId"]
        if flow not in by_flow:
            by_flow[flow] = seat_options(doc, flow)
        state = (event.get("binding") or {}).get("state")
        if state in by_flow[flow]:
            found[event["id"]] = (event, by_flow[flow])
    return found


_PLAY_OPTIONS = {"playOptionsVersion", "matchMode", "fixedDraw", "skipMode"}


def _validate_play_options(rule, path):
    if (set(rule) != _KEYS | _PLAY_OPTIONS or type(rule["playOptionsVersion"]) is not int
            or rule["playOptionsVersion"] != 2 or rule["matchMode"] not in ("any", "all")
            or rule["skipMode"] not in ("never", "draw", "always")
            or not all(_name(rule[key]) for key in ("id", "eventId", "discard"))):
        raise FieldError(path, "请检查出牌事件、属性条件和轮转方式")
    for key in _FIELDS:
        if rule[key] is not None and not _name(rule[key]):
            raise FieldError(path + "/" + key, "请选择已声明的属性")
    fixed = rule["fixedDraw"]
    if type(fixed) is not int or not 0 <= fixed <= MAX_PENALTY or (fixed and rule["penaltyField"]):
        raise FieldError(path + "/fixedDraw", "抽牌张数请选择固定值或牌面属性中的一种")
    draw = bool(fixed or rule["penaltyField"])
    if (draw and not _name(rule["deck"])) or (not draw and rule["deck"] is not None):
        raise FieldError(path + "/deck", "需要抽牌时请选择抽牌堆")
    if not draw and (rule["skipMode"] == "draw" or rule["shortage"] != "reject"):
        raise FieldError(path + "/skipMode", "未设置抽牌时，请选择正常轮转或跳过下一席")
    if not rule["colorField"] and (rule["wildField"] or rule["colors"] != []):
        raise FieldError(path + "/colorField", "指定替代值前请先选择分类属性")


def _validate_shape(rule, path):
    if isinstance(rule, dict) and "playOptionsVersion" in rule:
        _validate_play_options(rule, path)
        _validate_options(rule, path)
        return
    if not isinstance(rule, dict) or set(rule) != _KEYS or not all(
            _name(rule[key]) for key in ("id", "eventId", "deck", "discard", "colorField", "rankField", "penaltyField")):
        raise FieldError(path, "请检查出牌与罚牌的规则字段")
    _validate_options(rule, path)


def _validate_options(rule, path):
    if (rule["wildField"] is None) != (rule["colorInput"] is None) or (
            rule["wildField"] is not None and not (_name(rule["wildField"]) and _name(rule["colorInput"]))):
        raise FieldError(path + "/colorInput", "替代分类需要同时设置万用牌属性和输入字段")
    colors = rule["colors"]
    if (not isinstance(colors, list) or not int(bool(rule["colorField"])) <= len(colors) <= 32
            or not all(_name(color) and color.strip() == color for color in colors)
            or len(set(colors)) != len(colors)):
        raise FieldError(path + "/colors", "请设置 1 至 32 个不同的分类名称")
    if not isinstance(rule["shortage"], str) or rule["shortage"] not in SHORTAGES:
        raise FieldError(path + "/shortage", "请选择牌不足时的处理方法")


def _validate_seats(rule, seat_rows, state, regions, path):
    seats = rule["seats"]
    if not isinstance(seats, list) or not 2 <= len(seats) <= len(seat_rows):
        raise FieldError(path + "/seats", "请按行牌顺序设置至少两席")
    ordered = []
    for row in seats:
        ref = row.get("stateId") if isinstance(row, dict) else None
        seat = seat_rows.get(ref) if _name(ref) else None
        if (not seat or set(row) != _SLOT_KEYS or any(seat[key] != row[key] for key in _SLOT_KEYS)
                or row["handId"] not in regions):
            raise FieldError(path + "/seats", "每席需要独立的实状态、玩家和选牌手牌区")
        ordered.append(seat)
    for key in _SLOT_KEYS:
        if len({row[key] for row in ordered}) != len(ordered):
            raise FieldError(path + "/seats", "玩家、实状态和手牌区各自不得重复")
    if state not in {row["stateId"] for row in ordered}:
        raise FieldError(path + "/eventId", "请将事件所在的实状态加入席序")
    return ordered


def compile_penalties(plan, fields):
    """Compile ordinary result events backed by a sole actor's locked card choice."""
    rules = (plan.get("initialSetup") or {}).get("penaltyRules", [])
    if not isinstance(rules, list):
        raise FieldError(PATH, "出牌与罚牌规则需要是列表")
    if not rules:
        return []
    events, attributes = eligible_events(plan), card_field_options(plan)
    regions = {row["id"] for row in plan["definitions"] if row["kind"] == "region"}
    result, ids, placements = [], set(), set()
    for index, rule in enumerate(rules):
        path = f"{PATH}/{index}"
        _validate_shape(rule, path)
        info = events.get(rule["eventId"])
        if info is None:
            raise FieldError(path + "/eventId", "请选择单一行动席状态中独立的空结果段事件")
        event, seat_rows = info
        state = event["binding"]["state"]
        placement = (event["flowId"], state)
        if placement in placements or rule["id"] in ids:
            raise FieldError(path + "/id", "规则编号和出牌状态各自只能使用一次")
        seats = _validate_seats(rule, seat_rows, state, regions, path)
        actor = seat_rows[state]
        reserved = {row["handId"] for row in seats}
        piles = {rule["discard"]}
        if rule["deck"] is not None:
            piles.add(rule["deck"])
        if rule["deck"] == rule["discard"] or piles & reserved or not piles <= regions:
            raise FieldError(path + "/deck", "出牌区、抽牌堆和手牌区应各自独立")
        for key, choices in attributes.items():
            if rule[key] is not None and rule[key] not in choices:
                raise FieldError(path + "/" + key, "请选择类型相符的已声明牌面属性")
        if rule["colorInput"] and any(rule["colorInput"] == row["inputField"] for row in seats):
            raise FieldError(path + "/colorInput", "选色输入字段须与选牌字段不同")
        ids.add(rule["id"])
        placements.add(placement)
        result.append(dict(deepcopy(rule), kind=KIND, flowId=event["flowId"], stateId=state,
                           actor=actor["playerId"], inputField=actor["inputField"], sourcePath=path))
    return result
