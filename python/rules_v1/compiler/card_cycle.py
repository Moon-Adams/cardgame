"""I1 validation of the opt-in card-cycle/1 flow extension."""
from collections.abc import Mapping


def check(package, flow):
    rule = flow["cardCycle"]
    if package.schemaVersion != "0.2.11":
        return "循环发牌需要规则版本 0.2.11"
    required = {"version", "inputRound", "deck", "discard", "targetScore", "scoreRegions",
                "shuffleFirst", "endEvents"}
    if not isinstance(rule, Mapping) or set(rule) != required or rule.get("version") != "card-cycle/1":
        return "请检查循环发牌的版本和参数"
    if type(rule["targetScore"]) is not int or not 1 <= rule["targetScore"] <= 9007199254740991:
        return "目标分数须为正整数"
    if type(rule["shuffleFirst"]) is not bool:
        return "请指定开局是否洗牌"
    for key in ("endEvents", "scoreRegions"):
        ids = rule[key]
        if (not isinstance(ids, (list, tuple)) or not ids or
                any(not isinstance(i, str) or not i for i in ids) or len(set(ids)) != len(ids)):
            return f"{key} 需要互不重复的有效标识"
    rows = [r for r in flow.get("inputRounds") or () if isinstance(r, Mapping)
            and r.get("id") == rule["inputRound"]]
    if len(rows) != 1 or not flow.get("states") or rows[0].get("stateId") != flow["states"][0]:
        return "请使用入口状态的选牌轮"
    row = rows[0]
    players = row.get("participantRefs")
    areas = (row.get("cardChoice") or {}).get("regionByPlayer", {})
    if not players or any(p not in areas for p in players):
        return "每位玩家需要一个选牌区"
    hands = [areas[p] for p in players]
    zones = [*hands, rule["deck"], rule["discard"]]
    regions = {d.id: d for d in package.definitions if d.kind == "region"}
    if any(not isinstance(z, str) or z not in regions for z in zones + list(rule["scoreRegions"])):
        return "牌堆、弃牌区、选牌区和计分区必须引用已定义的区域"
    if len(set(zones)) != len(zones):
        return "牌堆、弃牌区和每个选牌区须分别设置"
    setup = package.initialSetup or {}
    placements = [m for m in setup.get("placements", ()) if isinstance(m, Mapping)]
    if any(m.get("region") in hands for m in placements):
        return "循环发牌的选牌区开局应为空"
    cards = {c.get("id") for c in setup.get("cards", ()) if isinstance(c, Mapping)}
    piles = [m.get("member") for m in placements if m.get("region") in zones[-2:]]
    if len(piles) < len(hands) or any(m not in cards for m in piles):
        return "牌堆和弃牌区只能摆放卡牌，合计至少每人一张"
    events = {e.get("id"): e for e in package.events if isinstance(e, Mapping)}
    calls = {i.get("id"): i for i in package.invocations if isinstance(i, Mapping)}
    for key in rule["endEvents"]:
        e = events.get(key, {})
        ids = (e.get("segments") or {}).get("resultInvocationIds") or ()
        last = calls.get(ids[-1], {}) if ids else {}
        if (e.get("flowId") != flow["id"] or last.get("methodBinding", {}).get("methodId") != "M.END"
                or last.get("eventId") != key):
            return f"结算事件 {key} 需要在本流程用 M.END 结尾"
    return None
