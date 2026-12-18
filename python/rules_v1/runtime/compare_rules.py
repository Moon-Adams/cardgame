"""Plan compare results and their actual transfers or scoring inputs atomically."""

from copy import deepcopy
from dataclasses import replace

from ..compiler.host_fields import LIMIT
from ..domain.errors import BusinessFailure
from . import host_fields, input_collection, region_method_plan
from .region_segment_execution import RegionMethodCall


def _reject(message):
    raise BusinessFailure("BUSINESS-001", message)


def _safe_points(value):
    if type(value) is not int or abs(value) > LIMIT:
        _reject("叫分、倍率或阵营积分超出安全整数范围")
    return value


def _locked(runtime, context, rule, board):
    binding = runtime.input_binding or {}
    batch = runtime.input_round
    if (not batch or not batch.locked or not runtime.input_sealed
            or binding.get("instanceId") != context.source_instance
            or binding.get("flowId") != context.flow_id
            or binding.get("roundId") != batch.round_id
            or input_collection.declaration(runtime).get("id") != rule["inputId"]
            or (input_collection.declaration(runtime).get("collection") or {}) != rule["inputSpec"]):
        _reject("该事件需要当前状态中已封口的指定输入轮")
    if any(row.get("inputRoundId") == batch.round_id and row["group"] == rule["group"]
           for row in board.compare_history):
        _reject("本结算组已用过这批封口输入")
    spec = rule["inputSpec"]
    answers = runtime.locked_snapshot(context.flow_id)
    values = {player: data.get(spec["field"]) for player, data in answers.items()
              if player in board.participating_players}
    return batch, values


def _transfer(runtime, candidate, context, source, destination, members):
    call = RegionMethodCall(
        method_id="Z.TRANSFER", receiver_kind="region", receiver_id=source,
        invocation_id=f"{context.item_id}/result/compare/transfer/{source}",
        params={"target": {"region": destination}, "members": list(members)},
    )
    updated = region_method_plan.plan_region_method(candidate, call.method_id, source, call.params,
                                                     card_index=runtime.compiled.cardIndex)
    return updated, (call, candidate, updated)


def _clear(runtime, candidate, context, table, discard):
    previous = candidate.regions.get(table)
    if previous is None:
        _reject("比较所用桌面区已失效")
    if not previous.members:
        return candidate, []
    candidate, step = _transfer(runtime, candidate, context, table, discard, previous.members)
    return candidate, [step]


def _play(runtime, candidate, context, rule, history):
    batch, values = _locked(runtime, context, rule, candidate)
    picked = [(player, value) for player, value in values.items() if value is not None]
    if len(picked) != 1 or picked[0][0] not in batch.responses:
        _reject("请封口一份有效出牌解释")
    player, value = picked[0]
    if context.actor_id is not None and context.actor_id != player:
        _reject("这个事件的玩家与封口出牌者不一致")
    spec = rule["inputSpec"]
    try:
        checked = input_collection.validate(runtime, player, value)
    except BusinessFailure as error:
        _reject(f"封口的牌型解释已失效，请在新输入轮重新选择 · {error.message}")
    if (checked["dictionary"] != value["dictionary"] or checked["cards"] != value["cards"]
            or checked["choice"]["ref"]["explanationId"] != value["choice"]["ref"]["explanationId"]):
        _reject("牌面或牌型字典已变，请在新输入轮重新选择")
    pattern = checked["choice"]["patternId"]
    factor = rule["multipliers"].get(pattern, 1)
    old_factor = next((row["multiplier"] for row in reversed(history) if "multiplier" in row), 1)
    multiplier = _safe_points(old_factor * factor)
    table = spec["tableRegionId"]
    candidate, steps = _clear(runtime, candidate, context, table, rule["discardRegion"])
    candidate, step = _transfer(runtime, candidate, context, spec["regionId"], table, checked["members"])
    steps.append(step)
    detail = dict(inputRoundId=batch.round_id, playerId=player, patternId=pattern,
                  choice=value["choice"], dictionary=value["dictionary"], factor=factor, multiplier=multiplier)
    return candidate, steps, detail


def _bid(runtime, candidate, context, rule, history):
    if any(row["operation"] in ("bid", "play") for row in history):
        _reject("本轮出牌或角色分派已经开始")
    batch, values = _locked(runtime, context, rule, candidate)
    players = sorted(candidate.participating_players)
    if len(players) < 2 or not batch.is_complete() or not values or any(
            type(bid) is not int or not rule["minBid"] <= bid <= rule["maxBid"] for bid in values.values()):
        _reject("每份参局叫分都必须为配置范围内的整数")
    highest = max(values.values())
    candidates = [player for player in batch.responses if values.get(player) == highest]
    if highest <= 0 or not candidates:
        _reject("需要至少一位玩家提交正数的有效叫分")
    if len(candidates) > 1 and rule["tie"] == "reject":
        _reject("最高叫分并列，请在新输入轮重新叫分")
    solo = candidates[0]
    detail = dict(inputRoundId=batch.round_id, bid=highest, bids=values, solo=solo,
                  roles={player: "solo" if player == solo else "team" for player in players})
    return candidate, [], detail


def _award(runtime, candidate, context, rule, history):
    bid = next((row for row in history if row["operation"] == "bid"), None)
    play = next((row for row in reversed(history) if row["operation"] == "play"), {})
    players = set(candidate.participating_players)
    individual = rule.get("awardMode") == "winner/1"
    if not individual and (not bid or set(bid["roles"]) != players):
        _reject("阵营分派需要本轮叫分及未改变的参局名单")
    winner = context.actor_id if rule["winner"] == "actor" else play.get("playerId")
    if winner not in players:
        _reject("需要有效的本局胜出玩家")
    solo_won = not individual and winner == bid["solo"]
    multiplier = play.get("multiplier", 1)
    unit = _safe_points(rule["basePoints"] * (1 if individual else bid["bid"]) * multiplier)
    deltas, steps = {}, []
    for player in sorted(players):
        if individual:
            deltas[player] = unit if player == winner else 0
        else:
            solo = player == bid["solo"]
            weight = rule["soloWeight"] if solo else rule["teamWeight"]
            deltas[player] = _safe_points(unit * weight * (1 if solo == solo_won else -1))
        call = RegionMethodCall(
            method_id="H.WRITE", receiver_id=player, receiver_kind="player",
            invocation_id=f"{context.item_id}/result/compare/{rule['id']}/{player}",
            params=dict(fieldPath=rule["scoreField"], operation="set", value=deltas[player]),
        )
        updated = host_fields.plan_write(runtime, candidate, call, context, "result")
        steps.append((call, candidate, updated))
        candidate = updated
    if individual:
        return candidate, steps, dict(winner=winner, multiplier=multiplier, contributions=deltas)
    return candidate, steps, dict(winner=winner, winningRole=bid["roles"][winner], bid=bid["bid"],
                                  multiplier=multiplier, contributions=deltas)


def _pass(runtime, candidate, context, rule, history):
    if "clearTable" not in rule:
        return candidate, [], {}
    candidate, steps = _clear(runtime, candidate, context, rule["clearTable"], rule["discardRegion"])
    return candidate, steps, {"clearedTable": rule["clearTable"]}


def plan_compare(runtime, candidate, context, rule):
    """Plan a result on the supplied board. The caller owns committing its steps."""
    if (context is None or context.match_id != candidate.match_id
            or rule["flowId"] != context.flow_id or rule["eventId"] != context.event_id
            or context.source_instance != runtime.flow_instance(context.flow_id)):
        _reject("比牌规则需要当前状态中匹配的结果段")
    execution = runtime.flow_execution_id(context.flow_id)
    history = []
    for record in reversed(candidate.compare_history):
        if (record["flowId"], record["group"], record["executionId"]) != (context.flow_id, rule["group"], execution):
            continue
        if record["occurrenceId"] == context.item_id:
            _reject("本事项已有比牌结果，请查看原回执")
        if record["operation"] == "award":
            break
        history.append(record)
    handler = {"bid": _bid, "play": _play, "pass": _pass, "award": _award}[rule["operation"]]
    board, steps, detail = handler(runtime, candidate, context, rule, history[::-1])
    record = dict(kind="compare-record/1", ruleId=rule["id"], group=rule["group"],
                  eventId=context.event_id, occurrenceId=context.item_id,
                  flowId=context.flow_id, executionId=execution, sourceInstance=context.source_instance,
                  actorId=context.actor_id, operation=rule["operation"], **deepcopy(detail))
    return replace(board, compare_history=(*candidate.compare_history, record)), steps

