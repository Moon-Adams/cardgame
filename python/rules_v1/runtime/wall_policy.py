"""Authored tile-wall setup and the draw, discard, and response cycle."""

from collections import Counter
from copy import deepcopy

from ..compiler.host_fields import FieldError
from ..domain import match
from . import card_table as table
from .draw_atomic import draw_top
from .penalty_rules import _value

KIND = "wall-play/1"
_PUBLIC_AREAS = ("indicatorRegion",)
_HIDDEN_AREAS = ("deck", "deadWall")
_SEAT_AREAS = ("handId", "riverId", "meldId")
_FACE_FIELDS = ("identity", "front", "back", "order")
_NUMBERS = {
    "handSize": ("每席起手数", 1, 40),
    "replacementCount": ("补牌张数", 0, 40),
    "indicatorPairs": ("指示牌对数", 1, 40),
    "copiesPerTile": ("每种牌张数", 1, 12),
    "initialPoints": ("每席初始点数", 0, 1000000),
}


HAND_PARAMETER = "tile"


def _check(condition, field, message):
    if not condition:
        raise FieldError(f"{table.PATH}/{field}", message)


def _name(value):
    return isinstance(value, str) and bool(value.strip())


def _names(values):
    return (isinstance(values, list) and all(_name(value) for value in values)
            and len(set(values)) == len(values))


def _role_visibility(setup, specs):
    areas = (setup.get("matchOptions") or {}).get("regions", {})
    for area, (level, config_key) in specs.items():
        visibility = areas.get(area, {}).get("visibility", {})
        _check(all(visibility.get(facet, "public") == level for facet in _FACE_FIELDS),
               config_key, f"区域「{area}」的牌面、身份与顺序须按牌墙规则设置可见性")
        _check(visibility.get("existence", "public") == "public"
               and visibility.get("count", "public") == "public",
               config_key, f"区域「{area}」须公开存在与数量")


def _validate_areas(doc, policy):
    cfg, setup = policy["rules"], doc["initialSetup"]
    regions = {row["id"] for row in doc["definitions"] if row["kind"] == "region"}
    owners = {row["id"]: row.get("owner")
              for row in (setup.get("tableSetup") or {}).get("relations", ())
              if row["kind"] == "region"}
    bindings = {}

    def bind(area, level, field):
        _check(_name(area) and area in regions, field, "请选择已有区域")
        _check(area not in bindings, field, f"区域「{area}」已被另一用途占用")
        bindings[area] = level, field

    for field in _HIDDEN_AREAS + _PUBLIC_AREAS:
        bind(cfg.get(field), "hidden" if field in _HIDDEN_AREAS else "public", field)
    seats = cfg.get("seats")
    players = policy["players"]
    _check(isinstance(seats, list) and all(isinstance(row, dict) for row in seats)
           and [row.get("playerId") for row in seats] == players and len(players) >= 2,
           "seats", "请按行动顺序设置各席手牌、牌河与副露")
    for row in seats:
        for field in _SEAT_AREAS:
            bind(row.get(field), "owner" if field == "handId" else "public", "seats")
        _check(owners.get(row["handId"]) == row["playerId"], "seats", "手牌区须由对应席位拥有")
    _role_visibility(setup, bindings)
    return bindings


def _validate_tiles(doc, cfg, cards):
    defs = {row["id"]: (row.get("body") or {}).get("cardAttributes", {})
            for row in doc["definitions"] if row["kind"] == "material"}
    suit_key, rank_key = cfg.get("tileSuitField"), cfg.get("tileRankField")
    _check(_name(suit_key) and _name(rank_key) and suit_key != rank_key,
           "tileSuitField", "请选择两个不同的花色与牌面属性")
    seq = cfg.get("sequenceSuits", [])
    _check(_names(seq), "sequenceSuits", "请填写不同的可组成顺子的花色")
    kinds = Counter()
    for key, card in cards.items():
        fields = defs.get(card["definitionId"], {})
        values = card.get("values", {})
        suit = values.get(suit_key, fields.get(suit_key, {}).get("default"))
        rank = values.get(rank_key, fields.get(rank_key, {}).get("default"))
        _check(_name(suit), "tileSuitField", f"牌「{key}」缺少花色值")
        _check(type(rank) is int or _name(rank), "tileRankField", f"牌「{key}」缺少牌面值")
        _check(suit not in seq or type(rank) is int, "tileRankField", f"顺子花色的牌「{key}」须用整数牌面")
        kinds[suit, rank] += 1
    _check(set(seq) <= {suit for suit, _ in kinds}, "sequenceSuits", "顺子花色须实际出现在牌组中")
    _check(all(total == cfg["copiesPerTile"] for total in kinds.values()),
           "copiesPerTile", "牌墙中每种牌的张数须符合设置")


def _validate_capacity(doc, bindings, required):
    options = (doc["initialSetup"].get("matchOptions") or {}).get("regions", {})
    for row in doc["definitions"]:
        area = row["id"]
        if row["kind"] != "region" or area not in bindings:
            continue
        _, field = bindings[area]
        spec = options.get(area, {})
        kinds = spec.get("memberKinds")
        _check(kinds is None or "card" in kinds, field, f"区域「{area}」须允许放入牌")
        need = required.get(area, 0)
        limit = ((row.get("body") or {}).get("capacities") or {}).get("members")
        combined = spec.get("combinedCapacity") or {}
        _check((limit is None or limit >= need)
               and combined.get("limit", 0) >= need * combined.get("members", 0),
               field, f"区域「{area}」须容纳至少 {need} 张牌")


def validate(doc, policy):
    cfg, setup = policy["rules"], doc["initialSetup"]
    for field, (label, minimum, maximum) in _NUMBERS.items():
        value = cfg.get(field)
        _check(type(value) is int and minimum <= value <= maximum,
               field, f"「{label}」须填写 {minimum} 至 {maximum} 的整数")
    _check(_names(cfg.get("yakuDeclarations", [])), "yakuDeclarations", "请填写不同的役名称")
    areas = _validate_areas(doc, policy)
    cards = {row["id"]: row for row in setup.get("cards", ())}
    placements = setup.get("placements", ())
    pile = [row["member"] for row in placements if row["region"] == cfg["deck"]]
    _check(len(pile) == len(cards) and set(pile) == set(cards),
           "deck", "请在活牌墙内摆放全部牌实例，每张一次")
    _check(all(row["region"] not in areas or row["region"] == cfg["deck"] for row in placements),
           "seats", "开局前请清空王牌、指示牌、手牌、牌河与副露区域")
    _check(all(row.get("facing", "face_up") == "face_up" for row in placements
               if row["region"] == cfg["deck"]), "deck", "请让开局牌以正面朝向摆放，并隐藏牌墙的可见性")
    reserve = _reserve_size(cfg)
    live = len(pile) - len(policy["players"]) * cfg["handSize"] - reserve
    _check(live > 0, "handSize", "发完起手牌与王牌后至少要留一张活牌")
    needed = {cfg["deck"]: len(pile), cfg["deadWall"]: reserve - 1, cfg["indicatorRegion"]: 1}
    for i, seat in enumerate(cfg["seats"]):
        needed[seat["handId"]] = cfg["handSize"] + (i < live)
        needed[seat["riverId"]] = len(range(i, live, len(cfg["seats"])))
    _validate_capacity(doc, areas, needed)
    _validate_tiles(doc, cfg, cards)
    if "settlement" in cfg:
        from .wall_round import validate as validate_scoring
        validate_scoring(doc, policy)


def _reserve_size(cfg):
    return cfg["replacementCount"] + 2 * cfg["indicatorPairs"]


def _seat(cfg, player):
    return next(row for row in cfg["seats"] if row["playerId"] == player)


def draw_one(state, wall_id, hand_id):
    """Draw a single live tile, leaving state unchanged when the wall is empty."""
    if not state.region(wall_id).members:
        return state, None
    state, (member,) = draw_top(state, wall_id, hand_id, 1)
    return state, member


def discard(state, hand_id, discard_id, member):
    """Move the selected tile out of the authorized hand and into its river."""
    table.require(_name(member) and member in state.region(hand_id).members, "请选择本席手牌")
    return match.transfer_members(state, hand_id, discard_id, (member,))


def _draw(board, cfg, data, player):
    board, member = draw_one(board, cfg["deck"], _seat(cfg, player)["handId"])
    table.require(member is not None, "活牌墙已用尽")
    data.update(phase="discard", playerId=player, drawn=member, drawCount=data["drawCount"] + 1)
    return board, data


def start(runtime, board, policy, rng):
    if "settlement" in policy["rules"]:
        from . import wall_round
        return wall_round.start(runtime, board, policy, rng)
    cfg, players = policy["rules"], policy["players"]
    dealer = players[0]
    board = table.shuffle(board, cfg["deck"], rng)
    reserve = board.region(cfg["deck"]).members[-_reserve_size(cfg):]
    offset = cfg["replacementCount"]
    board = match.transfer_members(board, cfg["deck"], cfg["deadWall"], reserve[:offset] + reserve[offset + 1:])
    board = match.transfer_members(board, cfg["deck"], cfg["indicatorRegion"], (reserve[offset],))
    for _ in range(cfg["handSize"]):
        for seat in cfg["seats"]:
            board, _ = draw_top(board, cfg["deck"], seat["handId"], 1)
    data = dict(dealer=dealer, handNumber=1, repeat=0, deposits=0,
                points=dict.fromkeys(players, cfg["initialPoints"]), drawCount=0,
                discardCount=0, response=None, discardHistory={player: [] for player in players})
    return _draw(board, cfg, data, dealer)


def _tile(runtime, board, cfg, member):
    return tuple(_value(runtime, board, member, cfg[key]) for key in ("tileSuitField", "tileRankField"))


def _tile_label(runtime, board, cfg, member):
    suit, rank = _tile(runtime, board, cfg, member)
    return str(rank) if suit not in cfg["sequenceSuits"] else f"{rank}{suit}"


def actions(runtime, board, policy, data, player):
    if "settlement" in policy["rules"]:
        from . import wall_round
        return wall_round.actions(runtime, board, policy, data, player)
    if player != data["playerId"]:
        return []
    cfg = policy["rules"]
    if data["phase"] == "draw":
        return [dict(id="draw", label="摸牌")]
    if data["phase"] == "response":
        return [dict(id="pass", label="过")]
    if data["phase"] == "discard":
        hand = board.region(_seat(cfg, player)["handId"]).members
        return [dict(id="discard", label="舍牌", fields=[
            table.choice("tile", "本席手牌", hand, [
                _tile_label(runtime, board, cfg, member) + ("（刚摸）" if member == data["drawn"] else "")
                for member in hand
            ])
        ])]
    return []


def _after_responses(board, cfg, data):
    response = data["response"]
    data["response"] = None
    if board.region(cfg["deck"]).members:
        data.update(phase="draw", playerId=response["nextPlayer"])
    else:
        data.update(phase="finished", ended=True)
    return board, data


def apply(runtime, board, policy, data, player, key, values, rng):
    if "settlement" in policy["rules"]:
        from . import wall_round
        return wall_round.apply(runtime, board, policy, data, player, key, values, rng)
    cfg = policy["rules"]
    data = deepcopy(data)
    table.require(player == data["playerId"], "当前只有行动席可以提交")
    if data["phase"] == "draw" and key == "draw":
        return _draw(board, cfg, data, player)
    if data["phase"] == "discard" and key == "discard":
        seat = _seat(cfg, player)
        tile = values.get("tile")
        board = discard(board, seat["handId"], seat["riverId"], tile)
        remaining = table.seat_order(policy["players"], player)[1:]
        data["discardCount"] += 1
        data["discardHistory"][player].append(tile)
        response = dict(number=data["discardCount"], source=player, tile=tile,
                        nextPlayer=remaining[0], remaining=remaining, selections={})
        data.update(phase="response", playerId=remaining[0], drawn=None, response=response)
        return board, data
    table.require(data["phase"] == "response" and key == "pass", "当前不能提交该行动")
    response = data["response"]
    remaining = response["remaining"]
    table.require(remaining[0] == player, "当前席位已响应")
    response["selections"][player] = "pass"
    remaining.pop(0)
    if not remaining:
        return _after_responses(board, cfg, data)
    data["playerId"] = remaining[0]
    return board, data


def view(runtime, board, policy, data, player):
    if "settlement" in policy["rules"]:
        from . import wall_round
        return wall_round.view(runtime, board, policy, data, player)
    cfg = policy["rules"]
    labels = board.seats
    lines = [
        f"庄家 {labels.get(data['dealer'], data['dealer'])} · 活牌 {len(board.region(cfg['deck']).members)} 张",
        "点数 · " + "　".join(f"{labels.get(p, p)} {value}" for p, value in data["points"].items()),
        "宝牌指示 · " + "、".join(_tile_label(runtime, board, cfg, member)
                                 for member in board.region(cfg["indicatorRegion"]).members),
    ]
    phase = data["phase"]
    if phase == "finished":
        return dict(title="活牌用尽 · 摸打演示结束", lines=lines)
    action = {"draw": "摸牌", "discard": "舍牌", "response": "回应弃牌"}[phase]
    actor = data["playerId"]
    if response := data["response"]:
        source = labels.get(response["source"], response["source"])
        lines.append(f"{source}舍 {_tile_label(runtime, board, cfg, response['tile'])}")
    return dict(title=f"{labels.get(actor, actor)} · {action}", lines=lines)


def results(board, rules, data):
    if "settlement" in rules:
        from . import wall_round
        return wall_round.results(board, rules, data)
    """B-stage ends at the exhausted wall without making a score ruling."""
    return dict(reason="活牌用尽 · 摸打演示结束")
