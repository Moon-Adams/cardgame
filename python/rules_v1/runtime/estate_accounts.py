"""Optional development, negotiation and debt settlement for a priced ring."""
from ..domain import match
from . import estate_policy as ring
from .card_table import choice, require


def validate(rules):
    cfg = rules["economy"]
    spots = set(rules["ring"]) - {p["regionId"] for p in rules["properties"]}
    spots -= {rules["jailRegion"], rules["goToJailRegion"], rules["ring"][0]}
    taxes = [t["regionId"] for t in cfg["taxes"]]
    chance = cfg["chanceRegions"]
    ring._require(ring._integer(cfg["mortgageFee"]), "economy/mortgageFee", "赎回附加费应为非负整数")
    ring._require(len(set(taxes + chance)) == len(taxes + chance) and set(taxes + chance) <= spots
                  and all(ring._integer(t["amount"], 1) for t in cfg["taxes"]),
                  "economy", "从空地点选取机会格和收费格，金额须为正整数")
    ring._require(not chance or cfg["cards"], "economy/cards", "请添加机会事项")
    for item in cfg["cards"]:
        op = item["effect"]
        ok = op in ("start", "detain") or (op == "cash" and type(item.get("amount")) is int)
        if op == "next":
            ok = any(p.get("group") == item.get("group") for p in rules["properties"])
        ring._require(ok and item["label"].strip(), "economy/cards", "请填写事项名称并选好效果")


def _lots(rules):
    return sorted(rules["properties"], key=lambda p: rules["ring"].index(p["regionId"]))


def _group(rules, lot):
    if not lot.get("group"):
        return [lot]
    return [p for p in rules["properties"] if p.get("group") == lot["group"]]


def _options(board, rules, data, owner, lot):
    if ring._owner(board, lot) != owner:
        return {}
    key = lot["regionId"]
    debt = lot["price"] // 2
    group = _group(rules, lot)
    tiers = [data["levels"][p["regionId"]] for p in group]
    if key in data["pledges"]:
        return {"redeem": -debt - rules["economy"]["mortgageFee"]}
    level = data["levels"][key]
    complete = all(ring._owner(board, p) == owner and p["regionId"] not in data["pledges"] for p in group)
    options = {}
    if complete and level == min(tiers) and level < len(lot["buildCosts"]):
        options["build"] = -lot["buildCosts"][level]
    if level and level == max(tiers):
        options["sell"] = lot["sellValues"][level-1]
    if not max(tiers):
        options["pledge"] = debt
    return options


def _adjust(board, rules, data, player, lot, op):
    credit = _options(board, rules, data, player, lot)[op]
    board = ring._cash(board, rules, player, credit)
    key = lot["regionId"]
    if op == "pledge":
        data["pledges"].append(key)
    elif op == "redeem":
        data["pledges"].remove(key)
    else:
        data["levels"][key] += 1 if op == "build" else -1
    return board


def _transfer(board, rules, payer, payee, amount):
    board = ring._cash(board, rules, payer, -amount)
    return ring._cash(board, rules, payee, amount) if payee else board


def settle(board, policy, data, amount, recipient=None):
    rules, player = policy["rules"], data["turnPlayer"]
    lots = _lots(rules)
    record = dict(playerId=player, creditor=recipient, due=amount, paid=0, adjustments=[])
    data["debt"] = record
    for op in ("sell", "pledge", None):
        while True:
            payment = min(amount, ring._balance(board, rules, player))
            if payment:
                board = _transfer(board, rules, player, recipient, payment)
                record["paid"] += payment
                amount -= payment
            if not amount:
                return board
            asset = next((lot for lot in lots if op in _options(board, rules, data, player, lot)), None)
            if not asset:
                break
            board = _adjust(board, rules, data, player, asset, op)
            record["adjustments"].append([asset["regionId"], op])
    data["out"].append(player)
    data["repeat"] = False
    record["unpaid"] = amount
    record["assets"] = []
    for lot in lots:
        if ring._owner(board, lot) != player:
            continue
        key = lot["regionId"]
        record["assets"].append(key)
        board = match.set_owner(board, ("material", lot["deedId"]), recipient)
        if not recipient:
            data["levels"][key] = 0
            if key in data["pledges"]:
                data["pledges"].remove(key)
            data["auctions"].append(key)
    remaining = [p for p in policy["players"] if p not in data["out"]]
    if len(remaining) == 1:
        data.update(ended=True, phase="ended", winner=remaining[0])
    return board


def finish(board, policy, data):
    if not data.get("ended"):
        if data.get("auctions"):
            return ring._start_auction(board, policy, data, data["auctions"].pop(0))
        ring._finish(policy, data)
    return board


def land(board, policy, data, location, rng):
    rules, player = policy["rules"], data["turnPlayer"]
    cfg = rules["economy"]
    lot = ring._property(rules, location)
    if lot:
        owner = ring._owner(board, lot)
        if owner and owner != player and location not in data["pledges"]:
            level = data["levels"][location]
            rent = lot["rents"][level]
            group = _group(rules, lot)
            if not level and len(group) > 1 and all(
                    ring._owner(board, p) == owner and p["regionId"] not in data["pledges"] for p in group):
                rent *= 2
            board = settle(board, policy, data, rent, owner)
    for row in cfg["taxes"]:
        if row["regionId"] == location:
            board = settle(board, policy, data, row["amount"])
    if location in cfg["chanceRegions"]:
        if not data["pile"]:
            data["pile"] = data["discard"]
            data["discard"] = []
            rng.shuffle(data["pile"])
        index = data["pile"].pop()
        data["discard"].append(index)
        item = cfg["cards"][index]
        data["chance"] = item["label"]
        if item["effect"] == "detain":
            return ring._detain(board, policy, data, "chance")
        if item["effect"] == "cash":
            amount = item["amount"]
            board = (ring._cash(board, rules, player, amount) if amount >= 0
                     else settle(board, policy, data, -amount))
        else:
            route = rules["ring"]
            start = route.index(location)
            targets = ({p["regionId"] for p in rules["properties"] if p["group"] == item["group"]}
                       if item["effect"] == "next" else {route[0]})
            steps = min((route.index(stop) - start) % len(route) for stop in targets)
            data["chanceOrigin"] = data["lastMove"]
            return ring._walk(board, policy, data, steps, rng)
    return finish(board, policy, data)


LABELS = {"pledge": "抵押", "redeem": "赎回", "build": "升级", "sell": "降级"}


def _available(board, rules, data, player):
    return [lot["regionId"] for lot in _lots(rules) if ring._owner(board, lot) == player and
            all(not data["levels"][p["regionId"]] for p in _group(rules, lot))]


def offers(board, policy, data, player):
    if data["phase"] == "proposal":
        return [ring._choice("manage/send", "交给对方确认"), ring._choice("manage/cancel", "撤回提案")]
    if data["phase"] == "reply":
        return [ring._choice("manage/accept", "接受交易"), ring._choice("manage/decline", "拒绝交易")]
    if data["phase"] not in ("roll", "jail") or data["doubles"]:
        return []
    rules = policy["rules"]
    cash = ring._balance(board, rules, player)
    actions = []
    for lot in _lots(rules):
        for op, delta in _options(board, rules, data, player, lot).items():
            if cash + delta >= 0:
                key = lot["regionId"]
                actions.append(ring._choice(f"manage/{op}/{key}", f"{LABELS[op]} {key} · {delta:+} 元"))
    for other in policy["players"]:
        if other == player or other in data["out"]:
            continue
        mine, theirs = [_available(board, rules, data, p) for p in (player, other)]
        if not (mine or theirs):
            continue
        args = [choice("payer", "由谁付现金", [player, other], ["我方", "对方"]),
                dict(parameterId="amount", label="现金（只换地填 0）", kind="integer", minimum=0,
                     maximum=max(cash, ring._balance(board, rules, other)))]
        for key, title, ids in [("give", "我方转出", mine), ("receive", "对方转出", theirs)]:
            if ids:
                args.append(dict(choice(key, title, ids), kind="choices", minItems=0))
        actions.append(ring._choice("manage/offer/" + other, "与" + board.seats.get(other, other) + "交易", *args))
    return actions


def _trade(board, rules, data, offer):
    left, right = offer["sender"], offer["other"]
    payer, amount = offer["payer"], offer["amount"]
    require(payer in (left, right) and 0 <= amount <= ring._balance(board, rules, payer), "付款方余额不足")
    for side, field in [(left, "give"), (right, "receive")]:
        ids = offer.get(field, [])
        require((ids or payer == side and amount) and len(set(ids)) == len(ids)
                and set(ids) <= set(_available(board, rules, data, side)), "请确认双方各自给出的现金或可交易地产")
    if amount:
        board = _transfer(board, rules, payer, right if payer == left else left, amount)
    for field, to in [("give", right), ("receive", left)]:
        for key in offer.get(field, []):
            asset = ring._property(rules, key)
            board = match.set_owner(board, ("material", asset["deedId"]), to)
    return board


def manage(board, policy, data, player, key, values):
    rules = policy["rules"]
    _, action, *args = key.split("/", 2)
    if action in LABELS:
        return _adjust(board, rules, data, player, ring._property(rules, args[0]), action)
    if action == "offer":
        proposal = dict(**values, sender=player, other=args[0], prior=data["phase"])
        _trade(board, rules, data, proposal)
        data.update(phase="proposal", proposal=proposal)
    elif action == "send":
        data.update(phase="reply", playerId=data["proposal"]["other"])
    else:
        proposal = data.pop("proposal")
        if action == "accept":
            board = _trade(board, rules, data, proposal)
            data["lastTrade"] = proposal
        data.update(phase=proposal["prior"], playerId=proposal["sender"])
    return board


def summary(data, names, player):
    lines = []
    if item := data.get("chance"):
        lines.append("机会 · " + item)
    if debt := data.get("debt"):
        payee = names.get(debt["creditor"], "银行")
        lines.append(f"{names[debt['playerId']]} 应付 {payee} {debt['due']}，实付 {debt['paid']}")
    improved = [f"{k} {v}级" for k, v in data["levels"].items() if v]
    if improved:
        lines.append("已建 · " + "、".join(improved))
    if data["pledges"]:
        lines.append("已抵押 · " + "、".join(data["pledges"]))
    proposal = data.get("proposal")
    offer = proposal or data.get("lastTrade")
    if proposal and player not in (offer["sender"], offer["other"]):
        lines.append("交易待确认")
    elif offer:
        lines.append(("交易待确认" if proposal else "上次成交") +
                     f" · {names[offer['sender']]} 转出 {'、'.join(offer.get('give', [])) or '无地产'}，"
                     f"{names[offer['other']]} 转出 {'、'.join(offer.get('receive', [])) or '无地产'}，"
                     f"{names[offer['payer']]} 支付 {offer['amount']} 元")
    if data["out"]:
        lines.append("出局顺序 · " + "、".join(names[p] for p in data["out"]))
    return lines


def results(board, rules, data):
    order = [data["winner"], *reversed(data["out"])]
    return {"winner": data["winner"], "reason": "只余一席",
            **{f"rank:{p}": i for i, p in enumerate(order, 1)},
            **{f"total:{p}": ring._balance(board, rules, p) for p in order}}
