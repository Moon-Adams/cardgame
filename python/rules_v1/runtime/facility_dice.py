"""Plan facility and dice changes against a segment's candidate state."""
from dataclasses import replace

from ..compiler.facility_dice import DICE_METHODS, FACILITY_METHODS, FACINGS, KIND
from ..domain import match, region
from ..domain.errors import BusinessFailure
from ..model.instance import MatchState
from . import facilities
from .dice import roll_many


def _fail(reason):
    raise BusinessFailure("BUSINESS-001", reason)


def _profile(runtime):
    return next((row for row in runtime.compiled.readPlans
                 if isinstance(row, dict) and row.get("kind") == KIND), {})


def handles(runtime, call):
    """Leave ordinary site-piece placement and resource recycling to their handlers."""
    if call.method_id in FACILITY_METHODS:
        group = "facilities"
    elif call.method_id in DICE_METHODS:
        group = "dice"
    else:
        return False
    return call.receiver_kind == "material" and any(
        row["instanceId"] == call.receiver_id for row in _profile(runtime).get(group, ()))


def _check_receiver(board, member, expected, context):
    if board.member_kinds.get(member) != expected:
        _fail("此物料实例当前不可用")
    actor = getattr(context, "actor_id", None)
    owner = board.owners.get(("material", member)) or board.owners.get((expected, member))
    controllers = board.controllers.get(("material", member), ()) + board.controllers.get((expected, member), ())
    if actor and owner and actor != owner and actor not in controllers:
        _fail("当前玩家无权操作此物料")


def _region(board, region_id):
    if region_id not in board.regions:
        _fail("设施配置中的区域当前不存在")
    return board.region(region_id)


def _facility(board, call, context, config):
    member = call.receiver_id
    _check_receiver(board, member, "site_piece", context)
    site = config["siteRegion"]
    site_region = _region(board, site)
    before = facilities.facility_level(site_region, member)
    source = getattr(board.placements.get(member), "region_id", None)
    cost = None
    if call.method_id == "T.RECYCLE":
        target = config["recycleRegion"]
        if call.params != {"target": {"region": target}} or source != site or before < 1:
            _fail("请把已建成的设施送往配置的回收区")
        _region(board, target)
        board = facilities.recycle_facility(board, site, member)
        board = match.transfer_members(board, site, target, (member,))
        operation, after = "recycle", 0
    else:
        facing = call.params.get("facing")
        if call.params.get("target") != {"region": site} or facing not in FACINGS:
            _fail("请选择设施配置中的地点区域和有效朝向")
        if not (source == config["supplyRegion"] and before == 0
                or source == site and before > 0 and member in site_region.members):
            _fail("设施必须位于供应区或自己的建造地点")
        if before >= config["maxLevel"]:
            _fail(f"设施已达到最高等级 {config['maxLevel']}")
        cost = config["costs"][before]
        if cost is not None:
            account = _region(board, cost["region"])
            paid = region.adjust_quantity(account, cost["kind"], cost["key"], -cost["amount"],
                                          attachments=board.attachments)
            board = board.with_region(paid)
        if before == 0:
            _region(board, source)
            board = match.transfer_members(board, source, site, (member,))
        board = facilities.upgrade_facility(board, site, member, config["maxLevel"])
        if board.placements[member].facing != facing:
            board = match.flip_batch(board, site, (member,), facing)
        operation, target, after = "upgrade" if before else "build", site, before + 1
    detail = {"instanceId": member, "sourceRegion": source, "targetRegion": target,
              "beforeLevel": before, "afterLevel": after,
              "cost": dict(cost) if cost is not None else None}
    return board, operation, detail


def _pick(rng, faces):
    weights = [face.get("weight", 1) for face in faces]
    draw = roll_many(rng, 1, sum(weights), "each").dice[0]
    for face, weight in zip(faces, weights, strict=True):
        draw -= weight
        if draw <= 0:
            return face
    _fail("随机源返回的值超出骰面范围")


def _original(records, source, flow, actor, members):
    original = None
    last_by_die = {}
    for record in reversed(records):
        if "results" not in record:
            continue
        for result in record["results"]:
            if result["instanceId"] in members:
                last_by_die.setdefault(result["instanceId"], record)
        if (record["operation"] == "roll" and record["invocationId"] == source
                and record["flowExecutionId"] == flow):
            original = record
            break
    if not flow or original is None:
        _fail("本次流程中还没有可引用的原投掷记录")
    if actor and original["actorId"] and actor != original["actorId"]:
        _fail("此次重掷对应其他玩家的投掷")
    origin = original["id"]
    if any(member not in last_by_die or (
            last_by_die[member]["id"] != origin and last_by_die[member].get("sourceRollId") != origin
    ) for member in members):
        _fail("对应骰子已被另一投掷或指定骰面更新")
    return origin


def _dice(runtime, board, call, context, rng, profile, current, records, identity):
    receiver = call.receiver_id
    dice = {row["instanceId"]: row["faces"] for row in profile["dice"]}
    if call.method_id == "T.SET_FACE":
        _check_receiver(board, receiver, "die", context)
        face = next((row for row in dice[receiver] if row["id"] == call.params.get("face")), None)
        if face is None:
            _fail("请选择此骰子的有效骰面")
        selected = [(receiver, face)]
        operation, source = "set_face", None
    else:
        if not callable(getattr(rng, "randint", None)) or rng is getattr(runtime, "rng", None):
            _fail("投掷需要独立的段内随机候选")
        roll = next((row for row in profile["rolls"] if row["invocationId"] == call.invocation_id), {})
        members = roll.get("dice", [receiver])
        if not members or members[0] != receiver or any(member not in dice for member in members):
            _fail("投掷动作的骰子接收者与已编译选择不一致")
        for member in members:
            _check_receiver(board, member, "die", context)
        source = (_original(records, roll["rerollOf"], identity["flowExecutionId"], identity["actorId"], members)
                  if "rerollOf" in roll else None)
        selected = [(member, _pick(rng, dice[member])) for member in members]
        operation = "reroll" if source else "roll"
    results = [{"instanceId": member, "before": current.get(member), "face": face["id"], "value": face["value"]}
               for member, face in selected]
    changes = {member: face["id"] for member, face in selected}
    return {**current, **changes}, {"operation": operation, "results": results, "sourceRollId": source}


def plan_facility(runtime, board: MatchState, call, context, rng) -> MatchState:
    """Return a candidate board. The caller commits it with the segment's RNG state."""
    if not handles(runtime, call):
        _fail("该动作需要已编译的设施或骰子实例")
    profile = _profile(runtime)
    current = board.facility_dice.get("current", {})
    records = board.facility_dice.get("records", [])
    flow_id = getattr(context, "flow_id", None)
    execution = runtime.flow_execution_id(flow_id) if flow_id else None
    scope = execution or getattr(context, "source_instance", None)
    identity = {"id": f"facility-dice-{len(records) + 1}",
                "invocationId": call.invocation_id, "itemId": getattr(context, "item_id", None),
                "eventId": getattr(context, "event_id", None), "actorId": getattr(context, "actor_id", None),
                "flowExecutionId": scope, "flowInstanceId": runtime.flow_instance(flow_id) if flow_id else None}
    if call.method_id in FACILITY_METHODS:
        config = next(row for row in profile["facilities"] if row["instanceId"] == call.receiver_id)
        board, operation, detail = _facility(board, call, context, config)
        fact = {"operation": operation, **detail}
    else:
        current, fact = _dice(runtime, board, call, context, rng, profile, current, records, identity)
    return replace(board, facility_dice={"current": current, "records": [*records, {**identity, **fact}]})

