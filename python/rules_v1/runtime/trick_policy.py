"""Round-robin bidding, reserve transfer, and declared trick play."""
from copy import deepcopy
import json

from ..compiler.host_fields import FieldError, LIMIT
from ..compiler.pattern_config import (
    DICTIONARY_KIND, PatternConfigError, compile_dictionaries,
)
from ..domain import match
from ..query.pattern_dictionary import PatternMatch
from . import card_table as table
from .penalty_rules import _value
from .scoring import ScoreBoard
from .trick_patterns import declared


HAND_PARAMETER = "cards"


def _check(condition, field, message):
    if not condition:
        raise FieldError(table.PATH + "/" + field, message)


def validate(doc, policy):
    cfg, players = policy["rules"], policy["players"]
    setup = doc["initialSetup"]
    seats = cfg.get("seats")
    _check(len(players) >= 2 and isinstance(seats, list)
           and all(isinstance(row, dict) and isinstance(row.get("playerId"), str)
                   and isinstance(row.get("handId"), str) for row in seats),
           "seats", "至少需要两席，并且每席需要手牌区")
    for key in ("deck", "discard"):
        _check(isinstance(cfg.get(key), str) and bool(cfg[key]), key, "请选择区域")
    reserve = cfg.get("reserveSize")
    minimum, maximum = cfg.get("minBid"), cfg.get("maxBid")
    _check(type(reserve) is int and reserve > 0, "reserveSize", "请填写正整数底牌数")
    _check(type(cfg.get("handSize")) is int and cfg["handSize"] > 0,
           "handSize", "请填写正整数起手数")
    _check(type(minimum) is int and type(maximum) is int and 1 <= minimum <= maximum <= 100,
           "maxBid", "最低叫分和满分须为 1 至 100 的整数，最低叫分不可超过满分")
    for field in ("soloLabel", "teamLabel"):
        label = cfg.get(field, "")
        _check(isinstance(label, str) and len(label) <= 40, field, "身份名称最多填写 40 个字符")
    deck_ids = table.validate(doc, policy, reserve=reserve)
    _check(len(deck_ids) == cfg["handSize"] * len(players) + reserve,
           "reserveSize", "牌堆张数须恰好等于总起手数加底牌数")

    hand_regions = table.hands(cfg)
    region_specs = (setup.get("matchOptions") or {}).get("regions", {})
    relations = {row["id"]: row for row in (setup.get("tableSetup") or {}).get("relations", ())
                 if row["kind"] == "region"}

    def visibility(area, level, fields):
        rule = region_specs.get(area, {}).get("visibility", {})
        return all(rule.get(field, "public") == level for field in fields)

    faces = ("identity", "front", "back", "order")
    _check(visibility(cfg["deck"], "hidden", faces), "deck", "底牌区须隐藏身份、正背面与顺序")
    _check(visibility(cfg["discard"], "public", ("existence", *faces)),
           "discard", "出牌区须公开存在、身份、正背面与顺序")
    for player, area in hand_regions.items():
        _check(relations.get(area, {}).get("owner") == player and visibility(area, "owner", faces),
               "seats", "每个手牌区须归本席所有，身份、正背面与顺序仅本人可见")

    try:
        dictionaries = compile_dictionaries(doc.get("patterns", ()), doc["definitions"])
    except PatternConfigError as error:
        raise FieldError(error.path, error.message) from error
    dictionary = next((row for row in dictionaries if row["id"] == cfg.get("dictionaryId")), None)
    _check(dictionary is not None, "dictionaryId", "请选择有效牌型字典")
    _validate_play_rules(cfg, dictionary, len(players))
    defs = {row["id"]: row.get("body", {}).get("cardAttributes", {})
            for row in doc["definitions"] if row["kind"] == "material"}
    allowed = dictionary.get("allowedDefinitionIds", defs)
    for card in setup["cards"]:
        if card["id"] not in deck_ids:
            continue
        name = card["definitionId"]
        _check(name in allowed and name in defs, "dictionaryId", "牌堆含字典未允许的牌")
        for field in dictionary["readFields"]:
            entry = defs[name].get(field, {})
            value = card.get("values", {}).get(field, entry.get("default"))
            order = dictionary["fieldOrders"].get(field)
            _check((type(value) is int or isinstance(value, str) and bool(value))
                   and (order is None or value in order),
                   "dictionaryId", f"牌「{card['id']}」的「{field}」不符合字典")


def _validate_play_rules(cfg, dictionary, player_count):
    patterns = {row["id"]: row for row in dictionary["definitions"]}
    field = cfg.get("coreField")
    if field is not None:
        _check(isinstance(field, str) and field in dictionary["fieldOrders"]
               and all(field in row["compareFields"] for row in patterns.values()),
               "coreField", "请选择各牌型共用的比较字段")
    runs = cfg.get("coreRuns", {})
    _check(isinstance(runs, dict), "coreRuns", "连续核心按牌型设置组数")
    for pattern_id, length in runs.items():
        row = patterns.get(pattern_id, {})
        groups = row.get("groups", ())
        _check(type(length) is int and 2 <= length < len(groups) and row.get("distinctGroups")
               and not row.get("groupKeysConsecutive") and all(spec["field"] == field for spec in groups)
               and all(spec == groups[0] for spec in groups[:length]),
               "coreRuns/" + pattern_id, "连续核心需要相同规格、异点的前置核心组，并至少保留一组翼")
    score = cfg.get("scoring")
    if score is not None:
        _check(isinstance(score, dict), "scoring", "请配置阵营记分")
        limit = LIMIT // (cfg["maxBid"] * (player_count - 1))
        for field in ("cap", "springFactor", "counterSpringFactor"):
            value = score.get(field)
            _check(type(value) is int and 1 <= value <= limit,
                   "scoring/" + field, "请填写在对局整数范围内的正倍数")
        factors = score.get("patternFactors")
        _check(isinstance(factors, dict) and factors.keys() <= patterns.keys()
               and all(type(n) is int and 1 <= n <= limit for n in factors.values()),
               "scoring/patternFactors", "请选择有效牌型并设置正整数倍数")


def _dictionary(runtime, cfg):
    return next(row for row in runtime.compiled.readPlans
                if row.get("kind") == DICTIONARY_KIND and row["id"] == cfg["dictionaryId"])


def _next(policy, player):
    return table.seat_order(policy["players"], player)[1]


def _deal(board, policy, data, first, rng):
    board = table.deal(board, policy, first, rng)
    data.update(first=first, playerId=first, bids={}, highBid=0, highBidder=None)
    return board, data


def start(runtime, board, policy, rng):
    return _deal(board, policy, dict(phase="bid", dealNumber=1), policy["players"][0], rng)


def _bids(cfg, data):
    return [0, *range(max(cfg["minBid"], data["highBid"] + 1), cfg["maxBid"] + 1)]


def _bid(board, policy, data, player, value, rng):
    cfg = policy["rules"]
    table.require(type(value) is int and value in _bids(cfg, data), "叫分必须超过当前最高叫分")
    data["bids"][player] = value
    if value:
        data.update(highBid=value, highBidder=player)
    if value != cfg["maxBid"] and len(data["bids"]) < len(policy["players"]):
        data["playerId"] = _next(policy, player)
        return board, data
    bidder = data["highBidder"]
    if bidder is None:
        data["dealNumber"] += 1
        return _deal(board, policy, data, _next(policy, data["first"]), rng)

    reserve = board.region(cfg["deck"]).members
    board = match.transfer_members(board, cfg["deck"], table.hands(cfg)[bidder], reserve)
    data.update(phase="play", playerId=bidder, solo=bidder, revealedReserve=list(reserve),
                tableMatch=None, lastPlayer=None, passes=0)
    if cfg.get("scoring") is not None:
        data.update(multiplier=1, playCounts=dict.fromkeys(policy["players"], 0))
    return board, data


def actions(runtime, board, policy, data, player):
    cfg = policy["rules"]
    if data["phase"] == "bid":
        bids = _bids(cfg, data)
        return [dict(id="bid", label="叫分", fields=[
            table.choice("bid", "叫分", bids, ["不叫", *(f"{value} 分" for value in bids[1:])])])]
    if data["phase"] != "play":
        return []
    cards = board.region(table.hands(cfg)[player]).members
    dictionary = _dictionary(runtime, cfg)
    patterns = [row for row in dictionary["definitions"] if row["memberCount"] <= len(cards)]
    result = []
    if patterns:
        fields = [
            dict(table.choice("cards", "手牌，可选多张", cards), kind="choices", minItems=1,
                 maxItems=max(row["memberCount"] for row in patterns)),
            table.choice("patternId", "声明牌型", [row["id"] for row in patterns]),
        ]
        if field := cfg.get("coreField"):
            ranks = {_value(runtime, board, card, field) for card in cards}
            values = [value for value in dictionary["fieldOrders"][field] if value in ranks]
            fields.append(table.choice("core", "核心最高点", ["", *values],
                                       ["自动判定（唯一解释）", *map(str, values)]))
        result.append(dict(id="play", label="出牌", fields=fields))
    if data["tableMatch"] is not None:
        result.append(dict(id="pass", label="过牌"))
    return result


def _record(record):
    if record is None:
        return None
    return PatternMatch(**{**record, "members": tuple(record["members"]),
                           "groups": tuple(tuple(group) for group in record["groups"]),
                           "compare_keys": tuple(tuple(pair) for pair in record["compare_keys"])})


def _play(runtime, board, policy, data, player, values):
    cfg = policy["rules"]
    hand = table.hands(cfg)[player]
    cards = values.get("cards")
    table.require(isinstance(cards, list) and bool(cards) and all(isinstance(card, str) for card in cards)
                  and len(set(cards)) == len(cards) and set(cards) <= set(board.region(hand).members),
                  "请选择本席手牌区的不同牌")
    chosen = declared(runtime, board, cfg, _dictionary(runtime, cfg), cards,
                      values.get("patternId"), values.get("core"), _record(data["tableMatch"]))
    board = match.transfer_members(board, hand, cfg["discard"], cards)
    data.update(tableMatch=dict(pattern_id=chosen.pattern_id, tier=chosen.tier, order=chosen.order,
                                members=list(chosen.members), groups=[list(group) for group in chosen.groups],
                                compare_keys=[list(pair) for pair in chosen.compare_keys],
                                note=chosen.note, dictionary_id=chosen.dictionary_id,
                                dictionary_version=chosen.dictionary_version),
                lastPlayer=player, passes=0, playerId=_next(policy, player))
    if score := cfg.get("scoring"):
        data["playCounts"][player] += 1
        factor = score["patternFactors"].get(chosen.pattern_id, 1)
        data["multiplier"] = min(score["cap"], data["multiplier"] * factor)
    if not board.region(hand).members:
        data.update(phase="finished", playerId=player, wentOut=player, ended=True)
        if score:
            _settle(data, score, policy["players"], player)
    return board, data


def _settle(data, score, players, player):
    solo = data["solo"]
    team = [candidate for candidate in players if candidate != solo]
    solo_won = player == solo
    counts = data["playCounts"]
    kind, factor = "出完手牌", 1
    if solo_won and all(counts[candidate] == 0 for candidate in team):
        kind, factor = "春天", score["springFactor"]
    elif not solo_won and counts[solo] == 1:
        kind, factor = "反春", score["counterSpringFactor"]
    multiplier = min(score["cap"], data["multiplier"] * factor)
    unit = data["highBid"] * multiplier
    team_delta = -unit if solo_won else unit
    deltas = dict.fromkeys(team, team_delta)
    deltas[solo] = -len(team) * team_delta
    data.update(winners=[solo] if solo_won else team, reason=kind, multiplier=multiplier,
                unit=unit, scores=dict(ScoreBoard().add_many(deltas).scores))


def results(board, rules, data):
    return dict(winner="、".join(data.get("winners", [data["wentOut"]])),
                reason=data.get("reason", "出完手牌"),
                **{f"total:{player}": points for player, points in data.get("scores", {}).items()})


def apply(runtime, board, policy, data, player, key, values, rng):
    data = deepcopy(data)
    table.require(player == data["playerId"], "当前只有行动席可以提交")
    if key == "bid" and data["phase"] == "bid":
        return _bid(board, policy, data, player, values.get("bid"), rng)
    table.require(data["phase"] == "play", "当前尚未进入出牌")
    if key == "play":
        return _play(runtime, board, policy, data, player, values)
    table.require(key == "pass" and data["tableMatch"] is not None, "领出必须出牌")
    data["passes"] += 1
    data["playerId"] = _next(policy, player)
    if data["passes"] == len(policy["players"]) - 1:
        data.update(playerId=data["lastPlayer"], tableMatch=None, passes=0)
    return board, data


def view(runtime, board, policy, data, player):
    cfg = policy["rules"]
    seats = {seat: board.seats.get(seat, seat) for seat in policy["players"]}
    count = " · ".join(f"{seats[seat]} {len(board.region(area).members)} 张"
                       for seat, area in table.hands(cfg).items())
    called = table.seat_order(policy["players"], data["first"])
    bids = " · ".join(f"{seats[seat]} {data['bids'][seat] or '不叫'}"
                      for seat in called if seat in data["bids"])
    if data["phase"] == "bid":
        title = f"第 {data['dealNumber']} 次发牌 · {seats[data['playerId']]}叫分"
        return dict(title=title, lines=[count, f"底牌 {cfg['reserveSize']} 张 · 未揭示", bids or "尚未叫分"])
    solo = data["solo"]
    opponents = "、".join(seats[seat] for seat in policy["players"] if seat != solo)
    solo_label, team_label = cfg.get("soloLabel") or "独队", cfg.get("teamLabel") or "同队"
    lines = [count, f"{solo_label} {seats[solo]} · {team_label} {opponents} · 叫分 {data['highBid']}",
             bids,
             f"公开底牌：{'、'.join(data['revealedReserve'])}"]
    if "multiplier" in data:
        lines.append(f"当前倍率 ×{data['multiplier']}")
    if current := data["tableMatch"]:
        core = "、".join(str(json.loads(value)[1]) for _, value in current["compare_keys"])
        lines.append(f"{seats[data['lastPlayer']]}：{current['pattern_id']} · 核心 {core}")
    title = (f"{seats[data['wentOut']]}出完手牌" if data["phase"] == "finished" else
             f"{seats[data['playerId']]}{'跟牌' if data['tableMatch'] else '领牌'}")
    return dict(title=title, lines=lines)
