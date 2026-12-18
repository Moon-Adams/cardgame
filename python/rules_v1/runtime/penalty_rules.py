"""Atomic authorized card play, optional deck refill, and seat advancement facts."""

from collections.abc import Mapping
from dataclasses import replace

from ..compiler.penalty_rules import KIND, MAX_PENALTY
from ..domain import match
from ..domain.errors import BusinessFailure
from .draw_atomic import draw_penalty
from .init import DerivedFieldUnavailable, card_field
from .matching import matches, rule as match_rule, spec as match_spec
from .region_method_plan import plan_region_method
from .region_segment_execution import RegionMethodCall
from .turn_order import TurnOrder


def active_rule(runtime, flow_id):
    state = runtime.flow_states.get(flow_id)
    return next((rule for rule in runtime.compiled.readPlans
                 if isinstance(rule, dict) and rule.get("kind") == KIND and rule["flowId"] == flow_id
                 and rule["stateId"] == state), None)


def _fail(message):
    raise BusinessFailure("BUSINESS-001", message)


def _value(runtime, board, card, field):
    if not field:
        return None
    index = runtime.compiled.cardIndex or {}
    try:
        return card_field(board, card, field, index.get("definitions", {}), index)
    except KeyError:
        return None
    except DerivedFieldUnavailable as error:
        raise BusinessFailure("BUSINESS-001", "当前牌面属性无法读取") from error


def _check_card(runtime, board, rule, player, payload):
    if player != rule["actor"] or not isinstance(payload, Mapping):
        _fail("当前只有行动席可以出牌")
    current = next(seat for seat in rule["seats"] if seat["playerId"] == player)
    card = payload.get(rule["inputField"])
    if (not isinstance(card, str) or board.member_kinds.get(card) != "card"
            or card not in board.region(current["handId"]).members):
        _fail("请选择当前行动席手牌区的牌")
    chosen = payload.get(rule["colorInput"]) if rule["colorInput"] else None
    wild = _value(runtime, board, card, rule["wildField"]) is True
    color = _value(runtime, board, card, rule["colorField"])
    rank = _value(runtime, board, card, rule["rankField"])
    if wild:
        if chosen not in rule["colors"]:
            _fail("请选择万用牌生效的分类")
        return card, chosen, current
    if chosen is not None:
        _fail("普通牌使用自身分类")
    if rule["colorField"] and color not in rule["colors"]:
        _fail("这张牌的分类不在允许范围内")
    discard = board.region(rule["discard"]).members
    if not discard or not (rule["colorField"] or rule["rankField"]):
        return card, color, current
    top = discard[-1]
    if board.member_kinds.get(top) != "card":
        _fail("弃牌区的顶物料不是牌")
    version = board.placements[top].membership_revision
    # A wild choice belongs to the attribute used when the top card was played.
    # Resolve through ruleId so existing saved rounds retain their substitutions.
    prior = next((row for row in reversed(board.penalty_history)
                  if row["discard"] == rule["discard"] and row["cardId"] == top
                  and row.get("placementRevision") == version), None)
    recorded_color = None
    if prior and rule["colorField"]:
        source = next((plan for plan in runtime.compiled.readPlans
                       if isinstance(plan, dict) and plan.get("kind") == KIND
                       and plan["id"] == prior["ruleId"]), None)
        if source and source["colorField"] == rule["colorField"]:
            recorded_color = prior["color"]
    top_color = recorded_color if recorded_color is not None else _value(runtime, board, top, rule["colorField"])
    top_rank = _value(runtime, board, top, rule["rankField"])
    tests = []
    if rule["colorField"] and top_color in rule["colors"]:
        tests.append(match_rule("color", top_color))
    if type(top_rank) in (int, str) and type(rank) is type(top_rank):
        tests.append(match_rule("rank", top_rank))
    mode = rule.get("matchMode", "any")
    required = int(bool(rule["colorField"])) + int(bool(rule["rankField"]))
    if (not tests or (mode == "all" and len(tests) != required)
            or not matches({"color": color, "rank": rank}, match_spec(*tests, mode=mode))):
        _fail("这张牌与上一张牌的属性不匹配" if "matchMode" in rule else "这张牌的颜色和点数都不匹配")
    return card, color, current


def color_options(runtime, rule, card):
    return rule["colors"] if _value(runtime, runtime.state, card, rule["wildField"]) is True else []


def choice_problem(runtime, player, payload):
    """Allow a bad pre-lock submission to be corrected without consuming a turn."""
    rule = active_rule(runtime, (runtime.input_binding or {}).get("flowId"))
    if rule is not None:
        try:
            _check_card(runtime, runtime.state, rule, player, payload)
        except BusinessFailure as error:
            return str(error)
    return None


def _step(context, method, kind, receiver, suffix, params):
    return RegionMethodCall(method_id=method, receiver_kind=kind, receiver_id=receiver,
                            invocation_id=f"{context.item_id}/result/penalty/{suffix}", params=params)


def _transfer_step(context, source, destination, members, suffix):
    return _step(context, "Z.TRANSFER", "region", source, suffix,
                 {"members": list(members), "target": {"region": destination}})


def _draw(board, context, rule, victim, count, rng, steps):
    deck, discard = rule["deck"], rule["discard"]
    available = board.region(deck).members
    if len(available) < count:
        recycled = list(board.region(discard).members[:-1])
        if rule["shortage"] != "recycle" or len(available) + len(recycled) < count:
            _fail("抽牌堆无法提供完整的罚牌数量")
        if any(board.member_kinds.get(card) != "card" for card in recycled):
            _fail("需要洗回的弃牌中包含非牌物料")
        candidate = match.transfer_members(board, discard, deck, tuple(recycled))
        candidate = match.flip_batch(candidate, deck, tuple(recycled), "face_down")
        steps.append((_transfer_step(context, discard, deck, recycled, "recycle"), board, candidate))
        shuffle = _step(context, "Z.SHUFFLE", "region", deck, "shuffle", {"members": recycled})
        board = plan_region_method(candidate, "Z.SHUFFLE", deck, shuffle.params, candidate_rng=rng)
        steps.append((shuffle, candidate, board))
    if any(board.member_kinds.get(card) != "card" for card in board.region(deck).members[:count]):
        _fail("抽牌堆顶包含非牌物料")
    candidate, drawn = draw_penalty(board, deck, victim["handId"], count)
    steps.append((_transfer_step(context, deck, victim["handId"], drawn, "draw"), board, candidate))
    return candidate, drawn


def plan_penalty(runtime, board, context, rule, rng):
    """Plan play, full draw/skip, and history against the same execution candidate."""
    binding = runtime.input_binding or {}
    batch = runtime.input_round
    round_id = binding.get("roundId")
    if (context is None or context.event_id != rule["eventId"] or context.flow_id != rule["flowId"]
            or runtime.flow_states.get(context.flow_id) != rule["stateId"] or batch is None or not batch.locked
            or not round_id or binding.get("instanceId") != context.source_instance
            or (context.actor_id is not None and context.actor_id != rule["actor"])):
        _fail("出牌需要当前席位已锁定的选牌轮")
    if any(row["roundId"] == round_id for row in board.penalty_history):
        _fail("这轮出牌已经结清")
    actor = rule["actor"]
    payload = runtime.locked_snapshot(context.flow_id).get(actor)
    card, color, current = _check_card(runtime, board, rule, actor, payload)
    count = rule.get("fixedDraw") or _value(runtime, board, card, rule["penaltyField"])
    count = 0 if count is None else count
    if type(count) is not int or not 0 <= count <= MAX_PENALTY:
        _fail(f"罚牌数量需要在 0 至 {MAX_PENALTY} 之间")
    seats = {seat["playerId"]: seat for seat in rule["seats"]}
    order = tuple(seats)
    active = set(board.participating_players)
    if actor not in active:
        _fail("行动席已退出对局")
    pointer = TurnOrder(order, order.index(actor))
    ineligible = set(order) - active
    next_player = pointer.advance(tuple(ineligible)).current
    victim = next_player if count else None
    if victim == actor:
        _fail("没有可接受罚牌的下一席")
    skip = rule.get("skipMode", "draw")
    if skip == "always" or (skip == "draw" and count):
        if next_player == actor:
            _fail("没有可以跳过的下一席")
        next_player = pointer.advance(tuple(ineligible | {next_player})).current

    discard = rule["discard"]
    candidate = match.transfer_members(board, current["handId"], discard, (card,))
    move = _transfer_step(context, current["handId"], discard, (card,), "play")
    reveal = _step(context, "T.CARD_FLIP", "material", card, "reveal", {"facing": "face_up"})
    shown = match.flip_batch(candidate, discard, (card,), "face_up")
    steps = [(move, board, candidate), (reveal, candidate, shown)]
    candidate, drawn = _draw(shown, context, rule, seats[victim], count, rng, steps) if victim else (shown, ())
    record = dict(ruleId=rule["id"], itemId=context.item_id, roundId=round_id,
                  flowId=context.flow_id, cardId=card, discard=discard, color=color,
                  placementRevision=candidate.placements[card].membership_revision,
                  playerId=actor, count=count, victim=victim, drawn=list(drawn),
                  nextPlayer=next_player, nextState=seats[next_player]["stateId"])
    if "skipMode" in rule:
        record["skipped"] = skip == "always" or bool(skip == "draw" and count)
    return replace(candidate, penalty_history=(*board.penalty_history, record)), steps


def reconcile_next_seat(board, rule):
    """Later results may retire the chosen seat. Keep the actual draw and skip intact."""
    record = board.penalty_history[-1]
    active = set(board.participating_players)
    if record["nextPlayer"] in active:
        return board
    states = {seat["playerId"]: seat["stateId"] for seat in rule["seats"]}
    order = tuple(states)
    if active.isdisjoint(order):
        _fail("结算后没有可以继续出牌的玩家，请调整离场步骤或终局条件")
    pointer = TurnOrder(order, order.index(record["nextPlayer"]))
    player = pointer.advance(tuple(set(states) - active)).current
    updated = dict(record, nextPlayer=player, nextState=states[player])
    return replace(board, penalty_history=(*board.penalty_history[:-1], updated))
