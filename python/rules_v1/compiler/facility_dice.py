"""Compile facility and dice setup against real instances and event actions."""
from copy import deepcopy

from .host_fields import FieldError, LIMIT

KIND = "facility-dice/1"
PATH = "/initialSetup/facilityDice"
FACILITY_METHODS = frozenset({"T.PLACE", "T.RECYCLE"})
DICE_METHODS = frozenset({"T.ROLL", "T.SET_FACE"})
FACINGS = ("face_up", "face_down")
_SEGMENTS = ("paymentInvocationIds", "resultInvocationIds")


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _positive(value):
    return type(value) is int and 1 <= value <= LIMIT


def _shape(row, required, optional=()):
    return (isinstance(row, dict) and set(required) <= row.keys()
            and row.keys() <= set(required) | set(optional))


def _facility(row, path, regions, definitions):
    if not _shape(row, (
        "instanceId", "supplyRegion", "siteRegion", "recycleRegion", "maxLevel", "costs",
    )):
        raise FieldError(path, "请填写设施实例、供应区、地点区域、回收区、等级上限和各级成本")
    for key in ("supplyRegion", "siteRegion", "recycleRegion"):
        if not _text(row[key]) or row[key] not in regions:
            raise FieldError(path + "/" + key, "请选择已定义的区域")
    if row["siteRegion"] in (row["supplyRegion"], row["recycleRegion"]):
        raise FieldError(path + "/siteRegion", "地点区域须与供应区、回收区分开")
    costs = row["costs"]
    if not _positive(row["maxLevel"]) or not isinstance(costs, list) or len(costs) != row["maxLevel"]:
        raise FieldError(path + "/costs", "从买入到最高等级，每一级需要一个成本或免费项")
    for i, cost in enumerate(costs):
        if cost is None:
            continue
        cost_path = f"{path}/costs/{i}"
        if (not _shape(cost, ("region", "kind", "key", "amount"))
                or not _text(cost["region"]) or cost["region"] not in regions
                or cost["kind"] not in ("balance", "stock")
                or not _text(cost["key"]) or cost["key"] not in definitions
                or not _positive(cost["amount"])):
            raise FieldError(cost_path, "请选择区域中的实际余额或库存及正整数成本")
        if cost["kind"] == "balance" and definitions[cost["key"]].get("materialKind") != "resource":
            raise FieldError(cost_path + "/key", "余额成本请选择资源物料定义")


def _die(row, path):
    if not _shape(row, ("instanceId", "faces")):
        raise FieldError(path, "请选择骰子实例并配置骰面")
    faces = row["faces"]
    if not isinstance(faces, list) or len(faces) < 2:
        raise FieldError(path + "/faces", "至少需要两个骰面")
    seen, total = set(), 0
    for i, face in enumerate(faces):
        face_path = f"{path}/faces/{i}"
        if (not _shape(face, ("id", "value"), ("weight",)) or not _text(face["id"])
                or face["id"] in seen):
            raise FieldError(face_path, "骰面编号须非空且在这枚骰子内唯一")
        value = face["value"]
        if not (_text(value) or type(value) is int and abs(value) <= LIMIT):
            raise FieldError(face_path + "/value", "骰面值需为安全整数或非空符号")
        weight = face.get("weight", 1)
        if not _positive(weight):
            raise FieldError(face_path + "/weight", "骰面权重须为正整数")
        seen.add(face["id"])
        total += weight
    if total > LIMIT:
        raise FieldError(path + "/faces", "骰面总权重超出安全整数范围")


def _profiles(profile, materials, regions, definitions):
    facilities, dice = {}, {}
    for name, target, material in (("facilities", facilities, "site_piece"), ("dice", dice, "die")):
        for i, row in enumerate(profile[name]):
            path = f"{PATH}/{name}/{i}"
            receiver = row.get("instanceId") if isinstance(row, dict) else None
            if (not _text(receiver) or receiver in target
                    or materials.get(receiver, {}).get("materialKind") != material):
                raise FieldError(path + "/instanceId", "请选择未重复配置且类型正确的开局物料实例")
            if name == "facilities":
                _facility(row, path, regions, definitions)
            else:
                _die(row, path)
            target[receiver] = row
    return facilities, dice


def _invocations(doc, facilities, dice):
    events = {row["id"]: row for row in doc.get("events", ())}
    verified, dice_calls = set(), {}
    for i, call in enumerate(doc.get("invocations", ())):
        method = (call.get("methodBinding") or {}).get("methodId")
        if method not in FACILITY_METHODS | DICE_METHODS:
            continue
        receiver = call.get("receiverBinding") or {}
        member = receiver.get("instanceId")
        if method in FACILITY_METHODS and member not in facilities:
            continue
        path = f"/invocations/{i}"
        if receiver.get("kind") != "material" or (method in DICE_METHODS and member not in dice):
            raise FieldError(path + "/receiverBinding", "请选择已配置的对应类型物料实例")
        params = call.get("parameters", {})
        if method in FACILITY_METHODS:
            place = method == "T.PLACE"
            fields = ("target", "facing") if place else ("target",)
            region = facilities[member]["siteRegion" if place else "recycleRegion"]
            if (not _shape(params, fields) or params["target"] != {"region": region}
                    or place and params["facing"] not in FACINGS):
                raise FieldError(path + "/parameters", "请选择设施配置中的区域和有效放置朝向")
        elif method == "T.ROLL":
            if params != {}:
                raise FieldError(path + "/parameters", "随机源由本局执行段提供，请留空")
            dice_calls[call["id"]] = (member, call.get("flowId"))
        elif not _shape(params, ("face",)) or params["face"] not in [f["id"] for f in dice[member]["faces"]]:
            raise FieldError(path + "/parameters/face", "请选择这枚骰子已有的骰面编号")
        event = events.get(call.get("eventId"), {})
        segments = event.get("segments") or {}
        if sum(segments.get(segment, ()).count(call["id"]) for segment in _SEGMENTS) != 1:
            raise FieldError(path, "请把动作加入支付或结果段，且只执行一次")
        verified.add(call["id"])
    return verified, dice_calls


def _rolls(profile, dice, calls):
    rolls, paths = {}, {}
    for i, row in enumerate(profile["rolls"]):
        path = f"{PATH}/rolls/{i}"
        if not _shape(row, ("invocationId", "dice"), ("rerollOf",)):
            raise FieldError(path, "请填写投掷动作及本次骰子实例")
        call = row["invocationId"]
        if not _text(call) or call not in calls or call in rolls:
            raise FieldError(path + "/invocationId", "请选择未重复配置的投掷动作")
        members = row["dice"]
        if (not isinstance(members, list) or not members or members[0] != calls[call][0]
                or not all(_text(m) and m in dice for m in members) or len(set(members)) != len(members)):
            raise FieldError(path + "/dice", "骰子须存在且不重复，首枚须为此动作的接收者")
        rolls[call], paths[call] = row, path
    for call, row in rolls.items():
        if "rerollOf" not in row:
            continue
        source = row["rerollOf"]
        if (not _text(source) or source not in calls or source == call
                or calls[source][1] != calls[call][1]):
            raise FieldError(paths[call] + "/rerollOf", "请选择同一流程中的另一投掷动作")
        original = rolls.get(source, {"dice": [calls[source][0]]})
        if "rerollOf" in original or not set(row["dice"]) <= set(original["dice"]):
            raise FieldError(paths[call] + "/dice", "重掷只能选取原投掷内的骰子，请直接引用原投掷")
    return rolls


def compile_facility_dice(doc):
    """Return persistent declarations plus the invocation IDs verified here."""
    setup = doc.get("initialSetup") or {}
    if "facilityDice" not in setup:
        return [], set()
    profile = setup["facilityDice"]
    lists = ("facilities", "dice", "rolls")
    if (not _shape(profile, ("version", *lists)) or profile["version"] != KIND
            or not all(isinstance(profile[name], list) for name in lists)):
        raise FieldError(PATH, "请使用 facility-dice/1，并填写设施、骰子和投掷列表")
    definitions = {d["id"]: d.get("body") or {} for d in doc["definitions"] if d["kind"] == "material"}
    materials = {m["id"]: definitions.get(m["definitionId"], {}) for m in setup.get("materials", ())}
    regions = {d["id"] for d in doc["definitions"] if d["kind"] == "region"}
    facilities, dice = _profiles(profile, materials, regions, definitions)
    verified, dice_calls = _invocations(doc, facilities, dice)
    _rolls(profile, dice, dice_calls)
    return [{"kind": KIND, "sourcePath": PATH,
             **{name: deepcopy(profile[name]) for name in lists}}], verified

