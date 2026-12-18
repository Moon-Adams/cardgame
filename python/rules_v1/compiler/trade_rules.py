"""Resolve property contracts against real regions, ownership, wallets and input rounds."""
from copy import deepcopy
from .host_fields import FieldError, LIMIT
from .vote_result import event_options, input_options, result_events_for

KIND = "trade/1"
PATH = "/initialSetup/tradeRules"
STEPS_VERSION = "steps/1"
CUSTOM = "custom"
ACTIONS = {"sale": "按标价成交", "auction": "最高出价成交", "rent": "收取租金",
           "mortgage": "向银行抵押", "redeem": "赎回地产", "liquidate": "破产清偿"}


def currencies(doc):
    rules = (doc.get("initialSetup") or {}).get("resourceRules") or {}
    return {r["definitionId"]: {s["region"] for s in r["stores"] if s["kind"] == "balance"}
            for r in rules.get("resources", ())}


_STEP_FIELDS = {
    "pay": {"kind", "payer", "payee", "amount"},
    "owner": {"kind", "region", "owner"},
    "leave": {"kind", "player"},
}


def _is_player(value, players):
    return isinstance(value, str) and value in players


def _compile_steps(steps, path, players, regions, has_accounts):
    if not isinstance(steps, list) or not steps:
        raise FieldError(path, "请至少添加一个结算步骤")
    for index, step in enumerate(steps):
        where = f"{path}/{index}"
        kind = step.get("kind") if isinstance(step, dict) else None
        if not isinstance(kind, str) or kind not in _STEP_FIELDS or set(step) != _STEP_FIELDS[kind]:
            raise FieldError(where, "请检查结算步骤的类型和参数")
        if kind == "pay":
            if not has_accounts:
                raise FieldError(where, "请先在「玩家账户」配置币种、银行和钱包")
            for key in ("payer", "payee"):
                if step[key] is not None and not _is_player(step[key], players):
                    raise FieldError(where + "/" + key, "请选择玩家或银行")
            if step["payer"] == step["payee"]:
                raise FieldError(where, "付款方和收款方必须不同")
            if type(step["amount"]) is not int or not 1 <= step["amount"] <= LIMIT:
                raise FieldError(where + "/amount", "金额应为正整数")
        elif kind == "owner":
            if not isinstance(step["region"], str) or step["region"] not in regions:
                raise FieldError(where + "/region", "请选择已设置开局归属的区域")
            if step["owner"] is not None and not _is_player(step["owner"], players):
                raise FieldError(where + "/owner", "请选择玩家或解除归属")
        elif not _is_player(step["player"], players):
            raise FieldError(where + "/player", "请选择要离场的玩家")


def compile_trades(doc):
    setup = doc.get("initialSetup") or {}
    config = setup["tradeRules"]
    if not isinstance(config, dict):
        raise FieldError(PATH, "请检查账户、归属与结算的配置")
    version = config.get("version")
    accounts_only = version == "accounts/1"
    ownership_only = version == "ownership/1"
    steps_version = version == STEPS_VERSION
    account_fields = {"currency", "bank", "wallets"}
    keys = {"lots", "contracts"}
    if not ownership_only and (not steps_version or account_fields & config.keys()):
        keys |= account_fields
    if accounts_only or ownership_only or steps_version:
        keys.add("version")
    if set(config) != keys:
        raise FieldError(PATH, "请检查账户、归属与结算的配置")
    has_accounts = account_fields <= config.keys()
    if ownership_only and config["contracts"] != []:
        raise FieldError(PATH, "区域归属只保存区域和收益规则")
    if accounts_only and config["contracts"] != []:
        raise FieldError(PATH + "/contracts", "账户设置只记录账户和归属，请在交易事件中添加结算")
    players = {d["id"] for d in doc["definitions"] if d["kind"] == "player"}
    wallets = config.get("wallets", {})
    bank, currency = config.get("bank"), config.get("currency")
    if has_accounts and (not players or not isinstance(wallets, dict) or set(wallets) != players):
        raise FieldError(PATH + "/wallets", "请为每位玩家指定一个钱包")
    money = [bank, *wallets.values()] if has_accounts else []
    if has_accounts and (any(not isinstance(k, str) for k in [currency, *money])
            or len(set(money)) != len(money) or not set(money) <= currencies(doc).get(currency, set())):
        raise FieldError(PATH + "/wallets", "银行与钱包应使用不同区域，且均已配置该币种余额")
    table = (setup.get("tableSetup") or {}).get("relations", [])
    regions = {r["id"] for r in table if r["kind"] == "region"}
    for key in ("lots", "contracts"):
        required = not (accounts_only or steps_version or ownership_only and key == "contracts")
        if not isinstance(config[key], list) or (required and not config[key]):
            raise FieldError(PATH + "/" + key, "请至少添加一项")
    lots = {}
    for i, lot in enumerate(config["lots"]):
        path = f"{PATH}/lots/{i}"
        optional = (isinstance(lot, dict) and type(lot.get("lotOptionsVersion")) is int
                    and lot["lotOptionsVersion"] == 2)
        fields = {"region", "base", "perFacility", "credit", "mortgaged"}
        if optional:
            fields.add("lotOptionsVersion")
        if (not isinstance(lot, dict) or set(lot) != fields or type(lot["mortgaged"]) is not bool
                or any(type(lot[k]) is not int or not (0 if optional or k == "perFacility" else 1) <= lot[k] <= LIMIT
                       for k in ("base", "perFacility", "credit"))):
            raise FieldError(path, "请检查区域的租金和抵押款")
        if lot["mortgaged"] and not lot["credit"]:
            raise FieldError(path + "/credit", "开局已抵押的区域需要填写赎回金额")
        region = lot["region"]
        if not isinstance(region, str) or region not in regions or region in lots or region in money:
            raise FieldError(path + "/region", "请选择已设置归属的独立地块")
        lots[region] = lot
    events, inputs = event_options(doc), input_options(doc)
    plans = []
    event_ids = set()
    for i, row in enumerate(config["contracts"]):
        path = f"{PATH}/contracts/{i}"
        action = row.get("action") if isinstance(row, dict) else None
        if not isinstance(action, str) or action not in (*ACTIONS, CUSTOM):
            raise FieldError(path, "请选择结算方式")
        event_id = row.get("eventId")
        if not isinstance(event_id, str) or event_id not in events:
            raise FieldError(path + "/eventId", "请选择有结果段的事件")
        if event_id in event_ids:
            raise FieldError(path + "/eventId", "此事件已绑定结算")
        event_ids.add(event_id)
        event = events[event_id]
        entry = dict(id=event_id, eventId=event_id, flowId=event["flowId"], kind=KIND, action=action,
                     currency=currency, wallets=deepcopy(wallets), bank=bank, sourcePath=path)
        if action == CUSTOM:
            if not steps_version or set(row) != {"eventId", "action", "steps"}:
                raise FieldError(path, "自定义结算需要使用步骤列表")
            _compile_steps(row["steps"], path + "/steps", players, regions, has_accounts)
            plans.append(dict(entry, steps=deepcopy(row["steps"])))
            continue
        if not has_accounts:
            raise FieldError(path, "请先在「玩家账户」配置币种、银行和钱包")
        if not lots:
            raise FieldError(PATH + "/lots", "请先为交易配置地块")
        keys = {"eventId", "action", "regions", "inputId" if action == "auction" else "actor"}
        if action in ("sale", "auction"):
            keys.add("price")
        if set(row) != keys:
            raise FieldError(path, "请检查交易参数")
        if event.get("segments", {}).get("paymentInvocationIds"):
            raise FieldError(path, "请将交易金额放在本表，交易事件的预付段请留空")
        ids = row["regions"]
        if (not isinstance(ids, list) or not ids or any(not isinstance(k, str) or k not in lots for k in ids)
                or len(set(ids)) != len(ids) or action not in ("rent", "liquidate") and len(ids) != 1):
            raise FieldError(path, "请按清偿顺序选择地块，买卖和抵押每次选一处")
        if action in ("rent", "liquidate") and any(not (lots[k]["base"] or lots[k]["perFacility"]) for k in ids):
            raise FieldError(path + "/regions", "请先在「区域归属与收益」为收租区域设置租金")
        if action in ("mortgage", "redeem") and not lots[ids[0]]["credit"]:
            raise FieldError(path + "/regions", "请先在「区域归属与收益」设置抵押与赎回金额")
        if "price" in row and (type(row["price"]) is not int or not 1 <= row["price"] <= LIMIT):
            raise FieldError(path, "成交价或底价应为正整数")
        entry.update(deepcopy(row), lots=deepcopy(lots))
        if action == "auction":
            source = event["flowId"], row["inputId"]
            item = inputs.get(source) if isinstance(row["inputId"], str) else None
            if not item or item["mode"] != "all" or row["eventId"] not in result_events_for(doc, source, item):
                raise FieldError(path, "请选择对应状态中收齐全部出价的整数轮")
            entry["inputField"] = item["collection"]["field"]
        elif not _is_player(row["actor"], players):
            raise FieldError(path, "请选择交易玩家")
        plans.append(entry)
    return plans
