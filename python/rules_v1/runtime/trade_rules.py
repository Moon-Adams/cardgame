"""Plan a trade or ordered settlement atomically in the event result segment."""
from dataclasses import asdict, replace
from ..domain.errors import BusinessFailure
from ..domain.match import set_owner, set_participation
from ..domain.region import adjust_quantity, transfer_quantity
from .settlement import SettlementLeg, settle_regions
from .monopoly_bankrupt import settlement_order
from .vote_result import _locked_round
from .region_segment_execution import RegionMethodCall


def _fail(reason):
    raise BusinessFailure("BUSINESS-001", reason)


def _plan_steps(board, context, rule):
    candidate = board
    legs, changes = [], []
    cash = rule["currency"]
    accounts = {**rule["wallets"], None: rule["bank"]}
    for index, step in enumerate(rule["steps"]):
        kind = step["kind"]
        invocation = f"{context.item_id}/trade/{index}"
        before = candidate
        try:
            if kind == "pay":
                payer, payee = accounts[step["payer"]], accounts[step["payee"]]
                if payer not in before.regions or payee not in before.regions:
                    _fail("付款或收款账户已移除")
                leg = SettlementLeg(payer, payee, cash, step["amount"])
                candidate = transfer_quantity(before, before.region(payer), before.region(payee),
                                              "balance", cash, leg.amount)
                call = RegionMethodCall("Z.QUANTITY", payer, {"resource": cash, "quantity": leg.amount,
                                        "target": {"region": payee}}, invocation, "region")
                legs.append(asdict(leg))
            elif kind == "owner":
                region, owner = step["region"], step["owner"]
                candidate = set_owner(before, ("region", region), owner)
                call = RegionMethodCall("O.OWNER", region, {"owner": owner}, invocation, "region")
            else:
                player = step["player"]
                candidate = set_participation(before, player, "left")
                call = RegionMethodCall("P.PARTICIPATE", player, {"participation": "left"}, invocation, "player")
        except BusinessFailure as exc:
            raise BusinessFailure(exc.code, f"结算步骤 {index + 1}：{exc.message}") from exc
        changes.append((call, before, candidate))
    entry = dict(itemId=context.item_id, eventId=context.event_id, action="custom", roundId=None,
                 currency=cash, legs=legs, steps=[dict(step) for step in rule["steps"]])
    return replace(candidate, trade_history=(*board.trade_history, entry)), changes


def plan_trade(runtime, board, context, rule):
    action, cash = rule["action"], rule["currency"]
    if action == "custom":
        return _plan_steps(board, context, rule)
    land, bank, wallets = rule["regions"][0], rule["bank"], rule["wallets"]
    players = board.participating_players
    mortgaged = {name: spec["mortgaged"] for name, spec in rule["lots"].items()}
    previous = next((entry for entry in reversed(board.trade_history) if "mortgaged" in entry), None)
    if previous is not None:
        mortgaged.update(previous["mortgaged"])
    actor, price = rule.get("actor"), rule.get("price")
    snapshot = None
    if action == "auction":
        locked = _locked_round(runtime, context, rule)
        snapshot = locked["roundId"]
        if any(t["roundId"] == snapshot for t in board.trade_history):
            _fail("该轮出价已经成交")
        bids = [(p, locked["values"][p][rule["inputField"]]) for p in locked["order"] if p in players]
        bids = [(p, v) for p, v in bids if type(v) is int and v >= price]
        if not bids:
            _fail("无人达到底价")
        actor, price = max(bids, key=lambda pair: pair[1])
    if actor not in players:
        _fail("交易发起人已离场")
    for name in rule["regions"]:
        if name not in board.regions or ("region", name) not in board.owners:
            _fail(f"地块 {name} 已移除")
    wallet = wallets[actor]
    owner = board.owners["region", land]
    legs, transfers, debts = [], {}, []
    retire = action == "liquidate"

    def pay(source, target, amount):
        if amount:
            legs.append(SettlementLeg(source, target, cash, amount))

    if action in ("sale", "auction"):
        if owner == actor or mortgaged[land] or owner is not None and owner not in players:
            _fail("当前产权或抵押状态不允许成交")
        pay(wallet, wallets[owner] if owner is not None else bank, price)
        transfers[land] = actor
    elif action in ("mortgage", "redeem"):
        mortgage = action == "mortgage"
        if owner != actor or mortgaged[land] == mortgage:
            _fail("请检查产权人和当前抵押状态")
        pay(bank if mortgage else wallet, wallet if mortgage else bank, rule["lots"][land]["credit"])
        mortgaged[land] = mortgage
    else:
        for name in rule["regions"]:
            creditor = board.owners["region", name]
            if creditor == actor or creditor not in players or mortgaged[name]:
                _fail(f"{name} 当前无法向该玩家收租")
            spec = rule["lots"][name]
            count = len(board.regions[name].members)
            due = spec["base"] + count * spec["perFacility"]
            debts.append(dict(region=name, creditor=creditor, facilities=count, due=due))
        order = tuple(dict.fromkeys(d["creditor"] for d in debts))
        available = board.region(wallet).balances.get(cash, 0)
        if retire:
            if available >= sum(d["due"] for d in debts):
                _fail("余额足够，请正常付租")
            order = settlement_order(actor, order, {actor: order})
            for name in rule["lots"]:
                if board.owners.get(("region", name)) == actor:
                    transfers[name] = None
                    mortgaged[name] = False
        for person in order:
            for debt in debts:
                if debt["creditor"] == person:
                    paid = min(available, debt["due"]) if retire else debt["due"]
                    debt["paid"] = paid
                    available -= paid
                    pay(wallet, wallets[person], paid)

    candidate = settle_regions(board, legs) if legs else board
    # The settlement primitive checks net funds. Enforce authored per-wallet limits as well.
    for key in {k for leg in legs for k in (leg.payer, leg.payee)}:
        old = board.region(key)
        delta = candidate.region(key).balances.get(cash, 0) - old.balances.get(cash, 0)
        if delta:
            adjust_quantity(old, "balance", cash, delta, attachments=board.attachments)
    changes = []
    def record(method, kind, receiver, params, before, after):
        call = RegionMethodCall(method, receiver, params, f"{context.item_id}/trade/{len(changes)}", kind)
        changes.append((call, before, after))
    for leg in legs:
        record("Z.QUANTITY", "region", leg.payer, {"resource": cash, "quantity": leg.amount,
               "target": {"region": leg.payee}}, board, candidate)
    for name, buyer in transfers.items():
        after = set_owner(candidate, ("region", name), buyer)
        record("O.OWNER", "region", name, {"owner": buyer}, candidate, after)
        candidate = after
    if retire:
        after = set_participation(candidate, actor, "left")
        record("P.PARTICIPATE", "player", actor, {"participation": "left"}, candidate, after)
        candidate = after
    entry = dict(itemId=context.item_id, eventId=context.event_id, action=action, actor=actor, roundId=snapshot,
                 currency=cash, legs=[asdict(leg) for leg in legs], debts=debts, mortgaged=mortgaged,
                 transfers=transfers, participation=candidate.participation_of(actor))
    candidate = replace(candidate, trade_history=(*board.trade_history, entry))
    return candidate, changes
