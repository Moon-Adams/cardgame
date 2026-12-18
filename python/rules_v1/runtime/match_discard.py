"""Attribute matching and declared suit changes on a shared face-up pile."""
from ..compiler.host_fields import FieldError
from ..domain import match, region
from . import card_table as table
from .draw_atomic import draw_top, draw_penalty
from .matching import matches, rule, spec
from .penalty_rules import _value


def validate(doc, policy):
    cards = table.validate(doc, policy)
    config = policy["rules"]
    suits = config["colors"]
    if not suits or len(set(suits)) != len(suits) or not all(isinstance(x, str) and x for x in suits):
        raise FieldError(table.PATH + "/colors", "请设置可选的不同颜色")
    defs = {row["id"]: row.get("body", {}).get("cardAttributes", {})
            for row in doc["definitions"] if row["kind"] == "material"}
    effects = config.get("effects")
    if effects is not None and (not isinstance(effects, dict)
            or any(type(effects.get(k)) is not int or effects[k] < 1
                   for k in ("targetScore", "penaltyLimit", "reportPenalty"))
            or any(not isinstance(effects.get(k), str) for k in ("points", "draw", "skip", "reverse"))
            or effects["reportPenalty"] > effects["penaltyLimit"] or len(policy["players"]) < 3):
        raise FieldError(table.PATH + "/effects", "请检查目标分、罚抽上限、漏报罚数和至少三席")
    lead = False
    for row in doc["initialSetup"]["cards"]:
        if row["id"] not in cards:
            continue
        attrs = defs[row["definitionId"]]

        def get(name):
            key = config[name]
            return row.get("values", {}).get(key, attrs.get(key, {}).get("default"))

        shade, rank, wild = get("colorField"), get("rankField"), get("wildField")
        if (type(wild) is not bool or not wild and shade not in suits or type(rank) not in (str, int)
                or type(get("firstField")) is not bool or type(get("restrictedField")) is not bool):
            raise FieldError(table.PATH, "请核对每张牌的颜色、牌面和出牌条件")
        if effects:
            def read(name):
                key = effects[name]
                return row.get("values", {}).get(key, attrs.get(key, {}).get("default"))
            if (type(read("points")) is not int or read("points") < 0 or type(read("draw")) is not int
                    or not 0 <= read("draw") <= effects["penaltyLimit"]
                    or type(read("reverse")) is not bool or type(read("skip")) is not bool):
                raise FieldError(table.PATH + "/effects", "请核对计分、加抽、反向和跳过属性")
        lead |= get("firstField") and not wild
    if not lead:
        raise FieldError(table.PATH + "/firstField", "牌堆里至少需要一张有颜色的起始牌")


def _face(rt, board, cfg, key):
    def read(field):
        return _value(rt, board, key, cfg[field + "Field"])
    return {field: read(field) for field in ("color", "rank", "wild", "restricted", "first")}


def _title(face):
    return ("" if face["wild"] else str(face["color"]) + " ") + str(face["rank"])


def _deal(rt, board, policy, data, rng):
    cfg = policy["rules"]
    board = table.deal(board, policy, data["first"], rng)
    pile = board.region(cfg["deck"])
    for offset, key in enumerate(pile.members):
        face = _face(rt, board, cfg, key)
        if face["first"] and not face["wild"]:
            board = board.with_region(region.reorder(pile, pile.members[offset:] + pile.members[:offset]))
            board, _ = draw_top(board, cfg["deck"], cfg["discard"], 1)
            data.pop("lastPlay", None)
            data.update(playerId=data["first"], color=face["color"], direction=1)
            return board, data
    table.require(False, "余堆没有可作为起始牌的牌")


def start(runtime, board, policy, rng):
    players = policy["players"]
    return _deal(runtime, board, policy, dict(first=players[0], scores=dict.fromkeys(players, 0), hands=[]), rng)


def _legal(runtime, board, cfg, data, player):
    top = _face(runtime, board, cfg, board.region(cfg["discard"]).members[-1])
    tests = [rule("color", data["color"])]
    if not top["wild"]:
        tests.append(rule("rank", top["rank"]))
    condition = spec(*tests, mode="any")
    cards = {key: _face(runtime, board, cfg, key) for key in board.region(table.hands(cfg)[player]).members}
    has_color = any(not face["wild"] and face["color"] == data["color"] for face in cards.values())
    return {k: face for k, face in cards.items() if
            (not face["restricted"] or not has_color) and (face["wild"] or matches(face, condition))}


def actions(runtime, board, policy, data, player):
    cfg = policy["rules"]
    if offer := data.get("report"):
        name = board.seats.get(offer["subject"], offer["subject"])
        return [dict(id="report", label=f"举报{name}漏报"), dict(id="ignore", label="略过")]
    options = _legal(runtime, board, cfg, data, player)
    if not options:
        return [dict(id="draw", label="无牌可出 · 抽一张")]
    result = []
    for key, face in options.items():
        fields = [table.choice("color", "接下来使用哪种颜色", cfg["colors"])] if face["wild"] else []
        if cfg.get("effects") and len(board.region(table.hands(cfg)[player]).members) == 2:
            fields.append(table.choice("announce", "出牌后还剩一张", ["yes", "no"], ["报一", "不报"]))
        result.append(dict(id="play/" + key, label="出 " + _title(face), fields=fields))
    return result


def _draw(board, cfg, player, count, rng):
    """Do not disturb the top discard. Insufficient supply consumes no random draw."""
    deck, discard, hand = cfg["deck"], cfg["discard"], table.hands(cfg)[player]
    ready = len(board.region(deck).members)
    old = board.region(discard).members[:-1]
    if ready + len(old) < count:
        return None
    if ready:
        board, _ = draw_penalty(board, deck, hand, min(count, ready))
    if ready < count:
        board = match.transfer_members(board, discard, deck, old)
        board = table.shuffle(board, deck, rng)
        board, _ = draw_penalty(board, deck, hand, count - ready)
    return board


def _close(rt, board, policy, data, winner, rng):
    cfg = policy["rules"]
    effects = cfg["effects"]
    amount = 0
    if winner:
        amount = sum(_value(rt, board, key, effects["points"])
                     for owner, hand in table.hands(cfg).items() if owner != winner
                     for key in board.region(hand).members)
        data["scores"][winner] += amount
    counts = {p: len(board.region(h).members) for p, h in table.hands(cfg).items()}
    data["hands"].append(dict(winner=winner, amount=amount, first=data["first"], counts=counts))
    data.pop("report", None)
    if winner and data["scores"][winner] >= effects["targetScore"]:
        data.update(ended=True, winner=winner, playerId=winner)
        return board, data
    data["first"] = table.seat_order(policy["players"], data["first"])[1]
    return _deal(rt, board, policy, data, rng)


def apply(runtime, board, policy, data, player, key, values, rng):
    cfg = policy["rules"]
    hand = table.hands(cfg)[player]
    effects = cfg.get("effects")
    if report := data.get("report"):
        remaining = report["remaining"]
        table.require(player == remaining[0] and key in ("report", "ignore"), "举报时机已过")
        remaining.pop(0)
        if key == "report":
            drawn = _draw(board, cfg, report["subject"], effects["reportPenalty"], rng)
            if drawn is None:
                return _close(runtime, board, policy, data, None, rng)
            board = drawn
            remaining.clear()
        data["playerId"] = remaining[0] if remaining else data.pop("report")["resume"]
        return board, data
    options = _legal(runtime, board, cfg, data, player)
    if key == "draw":
        table.require(not options, "有可出的牌")
        drawn = _draw(board, cfg, player, 1, rng)
        if drawn is None and effects:
            return _close(runtime, board, policy, data, None, rng)
        table.require(drawn is not None, "牌堆已用尽")
        board = drawn
    else:
        card = key.removeprefix("play/")
        face = options.get(card)
        table.require(face and key.startswith("play/"), "请选择本席可出的手牌")
        color = values.get("color") if face["wild"] else face["color"]
        table.require(color in cfg["colors"], "请选择新颜色")
        board = match.transfer_members(board, hand, cfg["discard"], (card,))
        data["color"] = color
        data["lastPlay"] = dict(player=player, face=_title(face), color=color if face["wild"] else None)
        if effects:
            def value(k):
                return _value(runtime, board, card, effects[k])
            data["lastPlay"]["effect"] = _effect_text(runtime, board, policy, card, player, data["direction"])
            if value("reverse"):
                data["direction"] *= -1
            order = table.seat_order(policy["players"], player, data["direction"])
            count = value("draw")
            if count:
                drawn = _draw(board, cfg, order[1], count, rng)
                if drawn is None:
                    return _close(runtime, board, policy, data, None, rng)
                board = drawn
            resume = order[2 if count or value("skip") else 1]
            left = len(board.region(hand).members)
            if not left:
                return _close(runtime, board, policy, data, player, rng)
            if left == 1 and values.get("announce") != "yes":
                data["report"] = dict(subject=player, remaining=order[1:], resume=resume)
                resume = order[1]
            data["playerId"] = resume
            return board, data
    data["playerId"] = table.seat_order(policy["players"], player, data["direction"])[1]
    return board, data


def _effect_text(runtime, board, policy, card, player, direction):
    cfg = policy["rules"]
    effects = cfg["effects"]
    reverse = _value(runtime, board, card, effects["reverse"])
    count = _value(runtime, board, card, effects["draw"])
    skip = _value(runtime, board, card, effects["skip"])
    parts = []
    if reverse:
        parts.append("反向")
    if count or skip:
        order = table.seat_order(policy["players"], player, -direction if reverse else direction)
        target = board.seats.get(order[1], order[1])
        parts.append(f"{target}抽 {count} 张并跳过一轮" if count else f"跳过{target}")
    return "，".join(parts)


def view(runtime, board, policy, data, player):
    cfg = policy["rules"]
    top = _face(runtime, board, cfg, board.region(cfg["discard"]).members[-1])
    summary = " · ".join(f"{board.seats.get(p, p)} {len(board.region(h).members)} 张"
                         for p, h in table.hands(cfg).items())
    lines = ["当前颜色 · " + data["color"] + ("　顺时针" if data["direction"] == 1 else "　逆时针"), summary]
    if last := data.get("lastPlay"):
        name = board.seats.get(last["player"], last["player"])
        chosen = "，指定" + last["color"] if last["color"] else ""
        effect = "，" + last["effect"] if last.get("effect") else ""
        lines.insert(1, f"{name}打出{last['face']}{chosen}{effect}")
    if not data.get("ended") and not data.get("report"):
        lines.append("接同色、同数字或同符号的牌。无色牌可以换色。")
    if cfg.get("effects"):
        lines.append(f"目标 {cfg['effects']['targetScore']} 分 · " + "　".join(f"{board.seats.get(p,p)} {score} 分" for p, score in data["scores"].items()))
        if data["hands"]:
            last = data["hands"][-1]
            lines.append("上手流局" if not last["winner"] else
                         f"{board.seats.get(last['winner'],last['winner'])} 得 {last['amount']} 分")
    return dict(title="顶牌 · " + _title(top), lines=lines)


def results(board, rules, data):
    return dict(winner=data["winner"], reason="达到目标分",
                **{f"total:{p}": score for p, score in data["scores"].items()})
