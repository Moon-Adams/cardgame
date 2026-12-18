"""Compile a count of one integer ballot value from a locked input round."""

from copy import deepcopy

from .host_fields import FieldError, LIMIT


KIND = "vote/1"
PATH = "/initialSetup/voteRules"
DISCLOSURES = {"anonymous": "匿名（只显示汇总）", "named": "实名（显示各人的有效票）"}
_KEYS = {"id", "flowId", "inputId", "eventId", "value", "fieldId", "disclosure"}


def _name(value):
    return isinstance(value, str) and bool(value.strip())


def input_options(doc):
    return {
        (flow["id"], row["id"]): row
        for flow in doc.get("flows", ())
        for row in flow.get("inputRounds") or ()
        if (isinstance(row, dict) and row.get("collection", {}).get("kind") == "integer"
            and _name(row["collection"].get("field")))
    }


def event_options(doc):
    return {
        row["id"]: row for row in doc.get("events", ())
        if isinstance((row.get("segments") or {}).get("resultInvocationIds"), list)
    }


def result_events_for(doc, source, item):
    spec = item["collection"]
    states = {item["stateId"], *(spec[reason] for reason in ("onTimeout", "onMissing", "onEmpty") if reason in spec)}
    return {identifier: event for identifier, event in event_options(doc).items()
            if event["flowId"] == source[0] and (event.get("binding") or {}).get("state") in states}


def field_options(fields):
    return {
        row["id"]: row for row in fields
        if (row["type"] == "integer" and row["source"] == "instance" and "set" in row["writes"]
            and "stateId" not in row["target"])
    }


def compile_votes(plan, fields):
    """Resolve ballot source, result-segment placement and writable host target."""
    rules = (plan.get("initialSetup") or {}).get("voteRules", [])
    if not isinstance(rules, list):
        raise FieldError(PATH, "计票规则需要是列表")
    if not rules:
        return []
    inputs, targets = input_options(plan), field_options(fields)
    compiled, ids, sources, placements = [], set(), set(), set()
    for index, rule in enumerate(rules):
        path = f"{PATH}/{index}"
        if not isinstance(rule, dict) or set(rule) != _KEYS or not all(
                _name(rule[key]) for key in _KEYS - {"value"}):
            raise FieldError(path, "请检查计票规则的编号和字段")
        if rule["id"] in ids:
            raise FieldError(path + "/id", "计票规则编号重复")
        source = rule["flowId"], rule["inputId"]
        if source not in inputs or source in sources:
            raise FieldError(path + "/inputId", "请选择唯一的整数投票输入轮")
        event = result_events_for(plan, source, inputs[source]).get(rule["eventId"])
        if not event or event["id"] in placements:
            raise FieldError(path + "/eventId", "请选择输入状态或其锁定出口中带结果段的独立计票事件")
        if type(rule["value"]) is not int or abs(rule["value"]) > LIMIT:
            raise FieldError(path + "/value", "请填写要计数的整数票值")
        if rule["disclosure"] not in DISCLOSURES:
            raise FieldError(path + "/disclosure", "请选择匿名或实名披露")
        target = targets.get(rule["fieldId"])
        if not target:
            raise FieldError(path + "/fieldId", "请选择允许设置的整数实例属性")
        ids.add(rule["id"])
        sources.add(source)
        placements.add(event["id"])
        compiled.append(dict(rule, kind=KIND, inputField=inputs[source]["collection"]["field"],
                             target=deepcopy(target["target"]), field=target["field"], sourcePath=path))
    return compiled
