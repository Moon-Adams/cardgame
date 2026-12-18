"""Compile authored comparison rules for the result-segment planner."""

from copy import deepcopy

from .host_fields import FieldError, LIMIT
from .pattern_config import DICTIONARY_KIND

KIND = "compare/1"
PATH = "/initialSetup/compareRules"
OPERATIONS = {"bid": "叫分与分派角色", "play": "判定并打出封口牌组",
              "pass": "过牌", "award": "分派阵营计分"}
TIES = {"first": "同分采用先提交者", "reject": "最高分并列时拒绝"}
WINNERS = {"lastPlay": "最后成功出牌者", "actor": "触发结算的玩家"}
_COMMON = {"id", "eventId", "group", "operation"}
_DETAILS = {
    "bid": {"inputId", "minBid", "maxBid", "tie"},
    "play": {"inputId", "discardRegion", "multipliers"},
    "pass": set(),
    "award": {"scoreField", "winner", "basePoints", "soloWeight", "teamWeight"},
}


def _name(value):
    return isinstance(value, str) and bool(value.strip())


def result_events(doc):
    return {row["id"]: row for row in doc.get("events", ())
            if isinstance((row.get("segments") or {}).get("resultInvocationIds"), list)}


def input_options(doc, event, kind):
    flow = next((row for row in doc.get("flows", ()) if row["id"] == event.get("flowId")), {})
    return {row["id"]: row for row in flow.get("inputRounds") or ()
            if row.get("stateId") == (event.get("binding") or {}).get("state")
            and (row.get("collection") or {}).get("kind") == kind}


def patterns(doc, spec):
    ref = spec.get("dictionary") or {}
    return next((row.get("definitions", ()) for row in doc.get("patterns", ())
                 if row.get("kind") == DICTIONARY_KIND
                 and (row["id"], row["version"]) == (ref.get("id"), ref.get("version"))), ())


def score_fields(doc, fields, event):
    players = {row["id"] for row in doc["definitions"] if row["kind"] == "player"}
    score = next((row for row in doc.get("queries", ()) if row.get("kind") == "round-score/1"
                  and row["placement"]["eventId"] == event), None)
    if not players or score is None:
        return []
    totals = {row["scoreField"] for row in doc.get("queries", ()) if row.get("kind") == "round-score/1"}
    by_field = {}
    for row in fields:
        target = row["target"]
        if (target["kind"] == "player" and row["field"] not in totals and row["source"] == "instance"
                and row["type"] == "integer" and row.get("view") == "rule"
                and not row.get("nullable") and row.get("unit") == score["unit"] and "set" in row["writes"]):
            by_field.setdefault(row["field"], set()).add(target["instanceId"])
    queries = {row["id"]: row for row in doc.get("queries", ()) if row.get("kind") == "collectionPipeline"}
    read_fields = set()
    for term in score["terms"]:
        source = term["source"]
        query = queries.get(source["queryId"]) or {}
        if query.get("basis") != {"kind": "plan_state", "segment": "result", "at": "start"}:
            continue
        output = (query.get("outputs") or {}).get(source["output"])
        node = next((item for item in query.get("nodes", ()) if item["id"] == output), {})
        record = (node.get("value") or {}).get("record", {})
        read = (record.get("value") or {}).get("read", {})
        if _name(read.get("field")) and read.get("receiver") == record.get("playerRef"):
            read_fields.add(read["field"])
    return sorted(field for field, owners in by_field.items() if players <= owners and field in read_fields)


def _value(rule, key, minimum, path):
    value = rule[key]
    if type(value) is not int or not minimum <= value <= LIMIT:
        raise FieldError(path + "/" + key, f"请填写 {minimum} 至 {LIMIT} 的整数")
    return value


def compile_compares(plan, fields):
    """Resolve result events and their card choice, bid, or round scoring bindings."""
    rows = (plan.get("initialSetup") or {}).get("compareRules", [])
    if not isinstance(rows, list):
        raise FieldError(PATH, "比牌规则需要是列表")
    if not rows:
        return []
    events, regions = result_events(plan), {row["id"] for row in plan["definitions"] if row["kind"] == "region"}
    used_events, used_ids, bid_sources, compiled = set(), set(), set(), []
    for index, rule in enumerate(rows):
        path = f"{PATH}/{index}"
        operation = rule.get("operation") if isinstance(rule, dict) else None
        if (not isinstance(operation, str) or operation not in _DETAILS
                or not (_COMMON | _DETAILS[operation]) <= rule.keys()
                or rule.keys() - (_COMMON | _DETAILS[operation] | ({"clearTable", "discardRegion"}
                                 if operation == "pass" else {"awardMode"} if operation == "award" else set()))
                or not all(_name(rule[k]) for k in _COMMON)):
            raise FieldError(path, "请检查比牌规则的编号、结算组、事件与操作字段")
        event = events.get(rule["eventId"])
        if not event or event["id"] in used_events:
            raise FieldError(path + "/eventId", "请选择独立且带结果段的事件")
        if rule["id"] in used_ids:
            raise FieldError(path + "/id", "规则编号重复")
        used_events.add(event["id"])
        used_ids.add(rule["id"])
        detail = {}
        if operation in ("bid", "play"):
            source = rule["inputId"]
            kind = "integer" if operation == "bid" else "pattern"
            item = input_options(plan, event, kind).get(source) if _name(source) else None
            if not item:
                raise FieldError(path + "/inputId", "请选择此事件状态中的相应多人输入轮")
            spec = item["collection"]
            detail["inputSpec"] = deepcopy(spec)
            if operation == "bid":
                bid_source = event["flowId"], rule["inputId"]
                if item["mode"] != "all" or bid_source in bid_sources:
                    raise FieldError(path + "/inputId", "叫分需要独立输入轮并收齐所有指定玩家")
                bid_sources.add(bid_source)
                if (_value(rule, "minBid", 0, path) > _value(rule, "maxBid", 1, path)
                        or not _name(rule["tie"]) or rule["tie"] not in TIES):
                    raise FieldError(path, "请检查叫分范围及并列规则")
            else:
                discard, table = rule["discardRegion"], spec.get("tableRegionId")
                if item["mode"] != "first":
                    raise FieldError(path + "/inputId", "打出牌组的输入轮应采用首份提交模式")
                if (not table or not _name(discard) or discard not in regions
                        or discard in (table, spec.get("regionId"))):
                    raise FieldError(path + "/discardRegion", "请选择与候选区和桌面区都不同的弃牌区")
                ids = {row["id"] for row in patterns(plan, spec)}
                factors = rule["multipliers"]
                if not isinstance(factors, dict) or not set(factors) <= ids:
                    raise FieldError(path + "/multipliers", "请选择输入轮字典中的牌型")
                for key in factors:
                    _value(factors, key, 1, path + "/multipliers")
        if operation == "pass" and ({"clearTable", "discardRegion"} & rule.keys()):
            clear, discard = rule.get("clearTable"), rule.get("discardRegion")
            if not all(_name(name) and name in regions for name in (clear, discard)) or clear == discard:
                raise FieldError(path, "清桌需要两个不同的区域")
        if operation == "award":
            if "awardMode" in rule and rule["awardMode"] != "winner/1":
                raise FieldError(path + "/awardMode", "请选择计分对象")
            if rule["scoreField"] not in score_fields(plan, fields, event["id"]):
                raise FieldError(path + "/scoreField", "需要同事件轮积分，以结果段起点的逐人查询读取同单位规则内贡献属性")
            if not _name(rule["winner"]) or rule["winner"] not in WINNERS:
                raise FieldError(path + "/winner", "请选择胜出者来源")
            for key in ("basePoints", "soloWeight", "teamWeight"):
                _value(rule, key, 1, path)
        extra_calls = 2 if operation == "play" else int(operation == "pass" and "clearTable" in rule)
        if len(event["segments"]["resultInvocationIds"]) + extra_calls > 128:
            raise FieldError(path + "/eventId", "比牌与本段方法调用合计超过 128 项")
        compiled.append(dict(deepcopy(rule), kind=KIND, flowId=event["flowId"], sourcePath=path, **detail))
    bid_groups = {(row["flowId"], row["group"]) for row in compiled if row["operation"] == "bid"}
    for row in compiled:
        if row["operation"] == "award" and row.get("awardMode") == "winner/1":
            if row["winner"] == "lastPlay" and not any(
                    entry["operation"] == "play" and entry["flowId"] == row["flowId"]
                    and entry["group"] == row["group"] for entry in compiled):
                raise FieldError(row["sourcePath"] + "/winner", "请先为这组添加出牌事件，或按触发者计分")
            continue
        if row["operation"] == "award" and (row["flowId"], row["group"]) not in bid_groups:
            raise FieldError(row["sourcePath"] + "/group", "请为此流程的结算组先配置叫分与角色分派")
    return compiled

