"""Wall rounds on a configured 34-kind dictionary. Instances stay in board zones."""
from collections import Counter

from ..domain import match
from ..query import tile_score as score
from . import wall_policy as wall, card_table as table
from .input_round import InputRound, Participant
from .response_priority import adjudicate


def validate(doc, policy):
    cfg = policy["rules"]
    opts = cfg["settlement"]

    def check(condition, message):
        wall._check(condition, "settlement", message)
    check(isinstance(opts, dict) and all(type(opts.get(key)) is int and 0 < opts[key] <= 1000000
          for key in ("target", "deposit")), "请填写目标分和每次立直点数")
    check(len(policy["players"]) == 4 and cfg["handSize"] == 13 and cfg["initialPoints"] > 0
          and cfg["replacementCount"] == 4 and cfg["indicatorPairs"] == 5
          and cfg["copiesPerTile"] == 4, "四席计分需要每席 13 张、每种 4 张、4 张补牌、5 对指示牌")
    check(set(cfg["yakuDeclarations"]) <= set(score.HAN) | set(score.LIMITS)
          and cfg["yakuDeclarations"], "请选择计分表中至少一种役")
    han = opts.get("han")
    check(isinstance(han, dict) and han.keys() == score.HAN.keys()
          and all(type(v) is int and 1 <= v <= 13 for v in han.values()), "各普通役需填写 1 到 13 番")
    check(len(cfg["sequenceSuits"]) == 3 and wall._names(opts.get("honors")) and len(opts["honors"]) == 7,
          "选三种数牌花色，按风牌、三元牌顺序填写七种字牌")
    definitions = {d["id"]: d["body"]["cardAttributes"] for d in doc["definitions"]
                   if d["kind"] == "material" and (d.get("body") or {}).get("materialKind") == "card"}
    kinds = Counter()
    for row in doc["initialSetup"]["cards"]:
        def attr(key):
            name = cfg[key]
            return row.get("values", {}).get(name, definitions[row["definitionId"]][name].get("default"))
        kinds[number(cfg, attr("tileSuitField"), attr("tileRankField"))] += 1
    check(kinds == Counter(dict.fromkeys(range(34), 4)), "请检查 1 到 9 的数牌和风牌、三元牌，每种各四张")
    bindings = wall._validate_areas(doc, policy)
    limits = {cfg["indicatorRegion"]: 5}
    for seat in cfg["seats"]:
        limits.update({seat["meldId"]: 16, seat["riverId"]: 31, seat["handId"]: 14})
    wall._validate_capacity(doc, bindings, limits)


def number(cfg, suit, rank):
    seq, eq = cfg["sequenceSuits"], cfg["settlement"]["honors"]
    if suit in seq and type(rank) is int and 1 <= rank <= 9:
        return seq.index(suit) * 9 + rank - 1
    if suit not in seq and rank in eq:
        return 27 + eq.index(rank)
    return -1


def _hand(board, cfg, p):
    return board.region(wall._seat(cfg, p)["handId"]).members


def _round(board, policy, data, rng):
    cfg = policy["rules"]
    deck = cfg["deck"]
    areas = [cfg["deadWall"], cfg["indicatorRegion"]]
    areas += [row[k] for row in cfg["seats"] for k in ("handId", "riverId", "meldId")]
    for area in areas:
        if tiles := board.region(area).members:
            board = match.transfer_members(board, area, deck, tiles)
    board = table.shuffle(board, deck, rng)
    reserve = board.region(deck).members[-14:]
    board = match.transfer_members(board, deck, cfg["deadWall"], reserve[:4] + reserve[5:])
    board = match.transfer_members(board, deck, cfg["indicatorRegion"], (reserve[4],))
    seats = table.seat_order(policy["players"], data["dealer"])
    for _ in range(cfg["handSize"]):
        for p in seats:
            board, _ = wall.draw_top(board, deck, wall._seat(cfg, p)["handId"], 1)
    data.update(drawCount=0, discardCount=0, response=None, riichi={}, ippatsu=[], temporary=[],
                locked=[], indicator=list(reserve[4::2]), hidden=list(reserve[5::2]),
                replacements=list(reserve[:4]), interrupted=False, rinshan=False,
                melds={p: [] for p in seats}, discardHistory={p: [] for p in seats})
    return wall._draw(board, cfg, data, data["dealer"])


def start(rt, board, policy, rng):
    cfg, players = policy["rules"], policy["players"]
    numbers = {key: number(cfg, *wall._tile(rt, board, cfg, key))
               for key in board.region(cfg["deck"]).members}
    data = dict(dealer=players[0], handNumber=1, repeat=0, deposits=0, history=[], numbers=numbers,
                points=dict.fromkeys(players, cfg["initialPoints"]))
    return _round(board, policy, data, rng)


def _numbers(data, members):
    return tuple(sorted(data["numbers"][m] for m in members))


def _fixed(data, p):
    return tuple(tile for m in data["melds"][p] for tile in m["tiles"])


def _wait(data, hand, p):
    return score.waits(_numbers(data, hand), _fixed(data, p))


def _uninterrupted(data, p):
    return not data["discardHistory"][p] and not data["interrupted"]


def _evaluate(board, policy, data, p, *, response=None):
    cfg = policy["rules"]
    hand = _hand(board, cfg, p)
    member = response["tile"] if response else data["drawn"]
    if member is None:
        return None
    win = data["numbers"][member]
    tags = []
    if response:
        if p in data["locked"] or p in data["temporary"]:
            return None
        waits = _wait(data, hand, p)
        if win not in waits or waits.intersection(_numbers(data, data["discardHistory"][p])):
            return None
        hand = (*hand, member)
        if response["type"] != "discard":
            tags.append("抢杠")
        elif not board.region(cfg["deck"]).members and not data["rinshan"]:
            tags.append("河底")
    else:
        if _uninterrupted(data, p):
            tags.append("天和" if p == data["dealer"] else "地和")
        if data["rinshan"]:
            tags.append("岭上")
        elif not board.region(cfg["deck"]).members:
            tags.append("海底")
    if p in data["riichi"]:
        tags.append(data["riichi"][p])
        if p in data["ippatsu"]:
            tags.append("一发")
    indicators = board.region(cfg["indicatorRegion"]).members
    if p in data["riichi"]:
        indicators = (*indicators, *data["hidden"][:len(indicators)])
    order = table.seat_order(policy["players"], data["dealer"])
    facts = dict(win=win, wind=27 + (data["handNumber"] - 1) // 4, seat=27 + order.index(p),
                 tsumo=not response, situational=tags, indicators=_numbers(data, indicators),
                 orphansOnly=bool(response and response["type"] == "hidden"))
    return score.evaluate(_numbers(data, hand), data["melds"][p], facts, cfg)


def _kong_allowed(board, cfg, data):
    return data["replacements"] and board.region(cfg["deck"]).members


def _new_meld(data, kind, members, exposed, source):
    return dict(kind=kind, tiles=list(_numbers(data, members)), open=exposed,
                members=list(members), source=source)


def _matching(data, hand, ranks):
    remaining = list(hand)
    result = []
    for k in ranks:
        tile = next((t for t in remaining if data["numbers"][t] == k), None)
        if tile is None:
            return ()
        remaining.remove(tile)
        result.append(tile)
    return tuple(result)


def _responses(board, policy, data, p):
    cfg = policy["rules"]
    response = data["response"]
    actions = {}
    if win := _evaluate(board, policy, data, p, response=response):
        actions["ron"] = ("荣和", win)
    actions["pass"] = ("过", None)
    if (response["type"] != "discard" or p in data["riichi"]
            or not board.region(cfg["deck"]).members):
        return actions
    hand = _hand(board, cfg, p)
    k = data["numbers"][response["tile"]]
    if pair := _matching(data, hand, [k, k]):
        actions["pon"] = ("碰", pair)
        if _kong_allowed(board, cfg, data) and (triple := _matching(data, hand, [k] * 3)):
            actions["kan"] = ("明杠", triple)
    if k < 27 and p == response["nextPlayer"]:
        for start in range(k-2, k+1):
            if start // 9 == (start + 2) // 9:
                need = [i for i in range(start, start+3) if i != k]
                if tiles := _matching(data, hand, need):
                    actions[f"chi/{start}"] = (f"吃 {start%9+1}、{start%9+2}、{start%9+3}", tiles)
    return actions


def _declare(board, cfg, data, p):
    if (p in data["riichi"] or data["points"][p] < cfg["settlement"]["deposit"]
            or any(m["open"] for m in data["melds"][p]) or len(board.region(cfg["deck"]).members) < 4):
        return ()
    hand = _hand(board, cfg, p)
    return [t for t in hand if _wait(data, tuple(m for m in hand if m != t), p)]


def _kongs(board, cfg, data, p):
    if not _kong_allowed(board, cfg, data) or not data["drawn"]:
        return
    hand = _hand(board, cfg, p)
    for k, n in Counter(_numbers(data, hand)).items():
        if n == 4:
            members = _matching(data, hand, [k]*4)
            if p in data["riichi"]:
                wait = _wait(data, tuple(t for t in hand if t != data["drawn"]), p)
                remain = _numbers(data, tuple(t for t in hand if t not in members))
                if data["drawn"] not in members or wait != score.waits(remain, _fixed(data, p) + (k,)*4):
                    continue
            yield "hidden", k, members
        elif p not in data["riichi"] and any(m["kind"] == "triplet" and m["tiles"][0] == k
                                             for m in data["melds"][p]):
            yield "add", k, _matching(data, hand, [k])


def actions(rt, board, policy, data, player):
    cfg = policy["rules"]
    if data.get("ended") or player != data["playerId"]:
        return []
    if data["response"]:
        return [dict(id=key, label=label) for key, (label, _) in _responses(board, policy, data, player).items()]
    if data["phase"] == "draw":
        return [dict(id="draw", label="摸牌")]
    hand = _hand(board, cfg, player)

    def label(t):
        return wall._tile_label(rt, board, cfg, t)

    def action(key, text, tiles):
        ordered = sorted(tiles, key=data["numbers"].get)
        names = [label(t) + ("（刚摸）" if t == data["drawn"] else "") for t in ordered]
        return dict(id=key, label=text, fields=[table.choice("tile", "选一张打出", ordered, names)])

    choices = []
    if _evaluate(board, policy, data, player):
        choices.append(dict(id="tsumo", label="自摸和牌"))
    if (_uninterrupted(data, player) and len(score.OUTSIDE.intersection(_numbers(data, hand))) >= 9):
        choices.append(dict(id="abort", label="九种九牌流局"))
    for kind, k, tiles in _kongs(board, cfg, data, player):
        choices.append(dict(id=f"{kind}/{k}", label=("暗杠 " if kind == "hidden" else "加杠 ") + label(tiles[0])))
    if ready := _declare(board, cfg, data, player):
        choices.append(action("declare", "立直并舍牌", ready))
    choices.append(action("discard", "舍牌", [data["drawn"]] if player in data["riichi"] else hand))
    return choices


def _respond(data, policy, p, kind, tile, *, declaration=False, members=()):
    order = table.seat_order(policy["players"], p)[1:]
    serial = len(data["history"]), data["discardCount"], len(data["replacements"]), kind
    batch = InputRound("/".join(map(str, serial)), [Participant(q, str(i)) for i, q in enumerate(order)])
    response = dict(source=p, type=kind, tile=tile, members=list(members), nextPlayer=order[0],
                    remaining=order, batch=batch.to_payload(), declaration=declaration)
    data.update(phase="response", playerId=order[0], response=response, drawn=None)


def _replacement(board, cfg, data, player):
    supplement = data["replacements"].pop(0)
    indicator = data["indicator"][4-len(data["replacements"])]
    dead, deck = cfg["deadWall"], cfg["deck"]
    hand = wall._seat(cfg, player)["handId"]
    board = match.transfer_members(board, dead, cfg["indicatorRegion"], (indicator,))
    board = match.transfer_members(board, dead, hand, (supplement,))
    board = match.transfer_members(board, deck, dead, board.region(deck).members[-1:])
    data["temporary"] = [q for q in data["temporary"] if q != player]
    data.update(phase="discard", playerId=player, rinshan=True, drawn=supplement)
    return board, data


def _meld(board, policy, data, p, response, key, members):
    cfg = policy["rules"]
    seat = wall._seat(cfg, p)
    source = response["source"]
    private = key in ("hidden", "add")
    zone = seat["meldId"]
    board = match.transfer_members(board, seat["handId"], zone, members)
    if not private:
        called = response["tile"]
        board = match.transfer_members(board, wall._seat(cfg, source)["riverId"], zone, (called,))
        members = (*members, called)
    records = data["melds"][p]
    if key == "add":
        old = next(m for m in records if m["kind"] == "triplet"
                   and m["tiles"][0] == data["numbers"][members[0]])
        records[records.index(old)] = _new_meld(data, "quad", (*old["members"], *members), True, old["source"])
    else:
        kind = "run" if key.startswith("chi/") else "triplet" if key == "pon" else "quad"
        records.append(_new_meld(data, kind, members, key != "hidden", source))
    data.update(ippatsu=[], interrupted=True, phase="discard", playerId=p, drawn=None, rinshan=False)
    if private or key == "kan":
        return _replacement(board, cfg, data, p)
    return board, data


def _abort(data):
    rivers = list(data["discardHistory"].values())
    if not data["interrupted"] and all(len(r) == 1 for r in rivers):
        ranks = {data["numbers"][r[0]] for r in rivers}
        if len(ranks) == 1 and ranks <= set(range(27, 31)):
            return "四风连打"
    if len(data["riichi"]) == 4:
        return "四家立直"
    if not data["replacements"] and sum(any(m["kind"] == "quad" for m in rows)
                                        for rows in data["melds"].values()) > 1:
        return "四杠流局"
    return None


def _resolve(board, policy, data, response, answers, rng):
    cfg = policy["rules"]
    p = response["source"]
    order = table.seat_order(policy["players"], p)[1:]
    candidates = [q for q in order if answers[q]["key"] != "pass"]
    take = None
    if candidates:
        weights = {"ron": 3, "pon": 2, "kan": 2, "chi": 1}
        priority = {q: weights[answers[q]["key"].split("/")[0]] for q in candidates}
        result = adjudicate(candidates, priority)
        take = next(q for q in order if q in result.tied)
    data["response"] = None
    if take and answers[take]["key"] == "ron":
        return _settle(board, policy, data, rng, "荣和", take, answers[take]["detail"], p,
                       winning=response["tile"])
    if response["type"] != "discard":
        return _meld(board, policy, data, p, response, response["type"], tuple(response["members"]))
    if response["declaration"]:
        cost = cfg["settlement"]["deposit"]
        data["points"][p] -= cost
        data["deposits"] += cost
        double = len(data["discardHistory"][p]) == 1 and not data["interrupted"]
        data["riichi"][p] = "双立直" if double else "立直"
        data["ippatsu"].append(p)
    if abort := _abort(data):
        return _settle(board, policy, data, rng, abort)
    if take:
        return _meld(board, policy, data, take, response, answers[take]["key"], tuple(answers[take]["detail"]))
    if not board.region(cfg["deck"]).members:
        return _settle(board, policy, data, rng, "荒牌")
    data.update(phase="draw", playerId=order[0])
    return board, data


def apply(rt, board, policy, data, player, key, values, rng):
    cfg = policy["rules"]
    table.require(player == data["playerId"] and not data.get("ended"), "请由当前席操作")
    if response := data["response"]:
        options = _responses(board, policy, data, player)
        table.require(key in options and response["remaining"][0] == player, "回应已经变化")
        batch = InputRound.from_payload(response["batch"])
        batch.submit(player, dict(key=key, detail=options[key][1]))
        if key != "ron" and "ron" in options:
            data["locked" if player in data["riichi"] else "temporary"].append(player)
        response["remaining"].pop(0)
        if batch.is_complete():
            batch.lock()
            return _resolve(board, policy, data, response, batch.result()["responses"], rng)
        response["batch"] = batch.to_payload()
        data["playerId"] = response["remaining"][0]
        return board, data
    if key == "draw":
        data["rinshan"] = False
        data["temporary"] = [q for q in data["temporary"] if q != player]
        return wall._draw(board, cfg, data, player)
    if key == "tsumo":
        result = _evaluate(board, policy, data, player)
        table.require(result, "本手暂时不能和牌")
        return _settle(board, policy, data, rng, "自摸", player, result, winning=data["drawn"])
    if key == "abort":
        return _settle(board, policy, data, rng, "九种九牌")
    if player in data["ippatsu"]:
        data["ippatsu"].remove(player)
    if key in ("discard", "declare"):
        seat = wall._seat(cfg, player)
        tile = values["tile"]
        if key == "declare":
            table.require(tile in _declare(board, cfg, data, player), "请打出立直候选中的牌")
        if player in data["riichi"]:
            table.require(tile == data["drawn"], "立直后只能打出刚摸的牌")
        board = wall.discard(board, seat["handId"], seat["riverId"], tile)
        data["discardCount"] += 1
        data["discardHistory"][player].append(tile)
        _respond(data, policy, player, "discard", tile, declaration=key == "declare")
        return board, data
    for kind, k, members in _kongs(board, cfg, data, player):
        if key == f"{kind}/{k}":
            _respond(data, policy, player, kind, members[-1], members=members)
            return board, data
    table.require(False, "请从本席当前操作中选择")


def _settle(board, policy, data, rng, reason, winner=None, result=None, source=None, winning=None):
    cfg, players, dealer = policy["rules"], policy["players"], data["dealer"]
    points = data["points"]
    repeat = data["repeat"]
    number = data["handNumber"]
    paid = dict.fromkeys(players, 0)
    ready = []
    pool = data["deposits"]
    if winner:
        payers = [source] if source else sorted((q for q in players if q != winner), key=lambda q: q != dealer)
        amounts = score.shares(result["base"], winner == dealer, not source, repeat)
        for q, amount in zip(payers, amounts, strict=True):
            paid[q] -= amount
            paid[winner] += amount
        paid[winner] += pool
        data["deposits"] = 0
        keep = winner == dealer
    elif reason == "荒牌":
        ready = [p for p in players if _wait(data, _hand(board, cfg, p), p)]
        if 0 < len(ready) < 4:
            paid = {p: 3000 // len(ready) if p in ready else -3000 // (4 - len(ready)) for p in players}
        keep = dealer in ready
    else:
        keep = True
    for q, delta in paid.items():
        points[q] += delta
    at_target = max(points.values()) >= cfg["settlement"]["target"]
    finished = (min(points.values()) < 0 or number >= 8 or
                (at_target and (number > 4 or number == 4 and not keep)))
    order = sorted(players, key=lambda q: -points[q])
    if finished and data["deposits"]:
        points[order[0]] += data["deposits"]
        paid[order[0]] += data["deposits"]
        data["deposits"] = 0
    table.require(sum(points.values()) + data["deposits"] == cfg["initialPoints"] * 4, "场棒与点数总额不符")
    record = dict(reason=reason, winner=winner, fromPlayer=source, dealer=dealer,
                  number=number, repeat=repeat, paid=paid, totals=dict(points), depositBefore=pool,
                  depositAfter=data["deposits"], ready=ready, score=result)
    if winner:
        shown = board.region(cfg["indicatorRegion"]).members
        record.update(tiles=list(_hand(board, cfg, winner)), melds=data["melds"][winner], winningTile=winning,
                      indicators=list(shown), ura=data["hidden"][:len(shown)] if winner in data["riichi"] else [])
    data["history"].append(record)
    if finished:
        data.update(phase="finished", ended=True, order=order, playerId=order[0])
        return board, data
    if not keep:
        data.update(dealer=table.seat_order(players, dealer)[1], handNumber=number+1)
    data["repeat"] = repeat + 1 if keep or not winner else 0
    return _round(board, policy, data, rng)


def _title(number, repeat):
    return f"{'东' if number <= 4 else '南'}{(number-1)%4+1}局 · {repeat} 本场"


def history_lines(board, data, cfg):
    def name(p):
        return board.seats.get(p, p)
    if not data["history"]:
        return []
    last = data["history"][-1]
    lines = [_title(last["number"], last["repeat"]) + " · " +
             (name(last["winner"]) if last["winner"] else "") + last["reason"]]
    if result := last["score"]:
        detail = (f"{result['limits']} 倍役满" if result["limits"] else
                  f"{result['han']} 番 {result['fu']} 符")
        lines.append("、".join(result["terms"]) + " · " + detail)
        if last["ura"]:
            names = [data["numbers"][i] for i in last["ura"]]
            def label(k):
                if k >= 27:
                    return cfg["settlement"]["honors"][k-27]
                return str(k % 9 + 1) + cfg["sequenceSuits"][k//9]
            lines.append("里指示 · " + "、".join(map(label, names)))
    lines.append("结算 · " + "　".join(f"{name(q)} {v:+}" for q, v in last["paid"].items()))
    return lines


def view(rt, board, policy, data, p):
    cfg = policy["rules"]
    def name(q):
        return board.seats.get(q, q)

    lines = ["　".join(f"{name(q)} {data['points'][q]}{' 立直' if q in data['riichi'] else ''}"
                      for q in policy["players"]),
             f"庄家 {name(data['dealer'])} · 供托 {data['deposits']} 点 · 活牌 {len(board.region(cfg['deck']).members)} 张"]
    def label(m):
        return wall._tile_label(rt, board, cfg, m)

    lines.append("宝牌指示 · " + "、".join(map(label, board.region(cfg["indicatorRegion"]).members)))
    if response := data["response"]:
        action = {"discard": "打出", "add": "加杠", "hidden": "暗杠"}[response["type"]]
        lines.insert(0, name(response["source"]) + ("宣告立直并" if response["declaration"] else "") +
                     action + label(response["tile"]))
    if p in data["temporary"] or p in data["locked"]:
        lines.append("当前振听 · 可自摸，不能荣和")
    lines += history_lines(board, data, cfg)
    if data.get("ended"):
        lines.append("最终分 · " + "　".join(f"{name(q)} {(data['points'][q]-cfg['initialPoints'])/1000:+g}"
                                             for q in data["order"]))
    return dict(title=_title(data["handNumber"], data["repeat"]), lines=lines, totalLabel="点数")


def results(board, cfg, data):
    return dict(winner=data["order"][0], reason=data["history"][-1]["reason"],
                **{f"rank:{p}": rank for rank, p in enumerate(data["order"], 1)},
                **{f"total:{p}": pts for p, pts in data["points"].items()})
