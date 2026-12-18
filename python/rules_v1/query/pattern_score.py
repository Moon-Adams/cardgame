"""Enumerate and score complete hands over a trusted frozen read set."""

from copy import deepcopy
from hashlib import sha256
from itertools import combinations
import json

from ..compiler.hand_score import FACT_TYPES, formula_units, shape_problem

MAX_INT = 2**53 - 1


class HandScoreError(ValueError):
    def __init__(self, code, path, message):
        super().__init__(message)
        self.result = dict(status="error", code=f"HAND-SCORE-{code}", path=path, message=message)


def reject(code, path, message):
    raise HandScoreError(code, path, message)


def rule_ref(plan):
    return dict(id=plan["id"], version=plan["ruleVersion"], digest=plan["planDigest"])


def _frozen_cards(plan, dictionary, snapshot):
    match_id = snapshot["basis"]["matchId"]
    cards = {}
    definition_ids = dictionary.get("allowedDefinitionIds")
    orders = {name: set(dictionary["fieldOrders"][name]) for name in plan["readFields"]}
    for i, row in enumerate(snapshot["cards"]):
        card = row["card"]
        member = card["instanceId"]
        path = f"/snapshot/cards/{i}"
        if card["matchId"] != match_id or member in cards:
            reject("INVALID-INPUT", f"{path}/card", "牌引用须在本局且唯一")
        if definition_ids is not None and row["definitionId"] not in definition_ids:
            reject("INVALID-INPUT", f"{path}/definitionId", "牌的物料定义超出字典范围")
        if any(row["fields"].get(field) not in order for field, order in orders.items()):
            reject("INVALID-INPUT", f"{path}/fields", "牌字段缺失或超出字典值域")
        cards[member] = row
    winning = snapshot["winning"]
    winner_card = winning["card"]["instanceId"]
    if winner_card not in cards or winning["card"] != cards[winner_card]["card"]:
        reject("INVALID-INPUT", "/snapshot/winning/card", "和牌卡须来自本次冻结成员")
    related = (winning["player"], winning["source"]["actor"],
               winning["state"]["flow"], winning["state"]["realState"])
    if any(ref["matchId"] != match_id for ref in related):
        reject("INVALID-INPUT", "/snapshot/winning", "和牌事实须引用本局实例")
    used = {winner_card}
    fixed = {}
    fixed_ids = set()
    for i, row in enumerate(snapshot["fixedGroups"]):
        where = f"/snapshot/fixedGroups/{i}"
        if row["id"] in fixed_ids:
            reject("INVALID-INPUT", f"{where}/id", "固定组标识须唯一")
        fixed_ids.add(row["id"])
        members = []
        for card in row["members"]:
            member = card["instanceId"]
            if member in used or member not in cards or card != cards[member]["card"]:
                reject("INVALID-INPUT", f"{where}/members", "固定组须使用未重复且不含和牌卡的冻结成员")
            used.add(member)
            members.append(member)
        fixed[tuple(sorted(members))] = row
    for name, binding in plan["factBindings"].items():
        row = snapshot["facts"].get(name)
        if row is None or type(row["value"]) is not FACT_TYPES[binding["type"]]:
            reject("INVALID-INPUT", "/snapshot/facts", "缺少必需事实或事实类型不符")
    return cards, fixed, used - {winner_card}


class _Work:
    def __init__(self, plan, dictionary, requested):
        self.budget = {stage: min(limit, plan["maxWork"][stage]) for stage, limit in requested.items()}
        self.budget["enumeration"] = min(self.budget["enumeration"], dictionary["maxWork"])
        self.used = dict(enumeration=0, scoring=0)

    def charge(self, stage, cost=1):
        total = self.used[stage] + cost
        if total > self.budget[stage]:
            reject("BUDGET-EXCEEDED", f"/budget/{stage}", "和牌计分超出工作量预算")
        self.used[stage] = total


def _matches(role, members, fields, orders):
    rows = [fields[member] for member in members]
    for field, allowed in role.get("allowed", {}).items():
        if any(row[field] not in allowed for row in rows):
            return False
    if any(len({row[field] for row in rows}) != 1 for field in role.get("equalFields", ())):
        return False
    if any(len({row[field] for row in rows}) != len(rows) for field in role.get("distinctFields", ())):
        return False
    sequence = role.get("sequence")
    if sequence is None:
        return True
    field, step = sequence["field"], sequence["step"]
    ranks = sorted(orders[field][row[field]] for row in rows)
    return all(right - left == step for left, right in zip(ranks, ranks[1:]))


def _enumerate(plan, dictionary, cards, fixed, fixed_members, work):
    fields = {card_id: card["fields"] for card_id, card in cards.items()}
    orders = {field: {value: i for i, value in enumerate(order)}
              for field, order in dictionary["fieldOrders"].items()}
    roles = {role["id"]: role for role in plan["roles"]}

    def visit(slots, remaining, groups, found):
        if not slots:
            found.add(tuple(sorted(groups)))
            return
        role = slots[0]
        fixed_tag = role.get("fixedTag")
        for members in combinations(remaining, role["size"]):
            work.charge("enumeration")
            group = fixed.get(members)
            if fixed_tag is not None:
                if group is None or group["tag"] != fixed_tag:
                    continue
            elif fixed_members.intersection(members):
                continue
            if _matches(role, members, fields, orders):
                selected = set(members)
                rest = tuple(member for member in remaining if member not in selected)
                key = (role["id"], group["id"] if group else "", members)
                visit(slots[1:], rest, (*groups, key), found)

    # Exhaust the enumeration stage before entering scoring, even when both caps would fail.
    members = tuple(sorted(cards))
    results = []
    for layout in sorted(plan["layouts"], key=lambda row: row["id"]):
        work.charge("enumeration")
        slots = [roles[name] for name in layout["groups"]]
        if len(members) != sum(role["size"] for role in slots):
            continue
        found = set()
        visit(slots, members, (), found)
        results.extend((layout["id"], groups) for groups in sorted(found))
    return results


def _condition(predicate, layout_id, groups, winning_group, snapshot):
    kind = predicate["kind"]
    if kind == "layout":
        return predicate["id"] == layout_id, dict(kind=kind, layoutId=layout_id)
    if kind == "group_count":
        role = predicate["roleId"]
        indices = [i for i, group in enumerate(groups) if group[0] == role]
        return predicate["min"] <= len(indices) <= predicate["max"], dict(
            kind=kind, roleId=role, groupIndexes=indices)
    winning = snapshot["winning"]
    if kind == "winning_group":
        return groups[winning_group][0] == predicate["roleId"], dict(
            kind=kind, groupIndex=winning_group, factId=winning["id"])
    if kind == "winning_source":
        source = winning["source"]
        return source["kind"] == predicate["sourceKind"], dict(kind=kind, recordId=source["recordId"])
    fact_id = predicate["factId"]
    fact = snapshot["facts"][fact_id]
    return fact["value"] == predicate["value"], dict(kind=kind, factId=fact_id, recordId=fact["recordId"])


def _round(value, step, mode):
    quotient, rest = divmod(value, step)
    if mode == "ceil" and rest:
        quotient += 1
    if mode == "nearest_ties_away" and (rest * 2 > step or (rest * 2 == step and value >= 0)):
        quotient += 1
    return quotient * step


def _node_value(node, values, matches, path):
    op = node["op"]
    if op == "constant":
        return node["value"]
    if op == "term":
        return matches.get(node["termId"], 0)
    if op == "sum":
        return sum(values[name]["value"] for name in node["inputs"])
    value = values[node["input"]]["value"]
    if op == "scale":
        return value * node["factor"]
    if op == "round":
        return _round(value, node["step"], node["mode"])
    for tier in reversed(node["tiers"]):
        if tier["min"] <= value:
            return tier["value"]
    reject("ARITHMETIC", path, "公式输入低于首档下界")


def _explanation_id(plan_digest, layout_id, groups):
    payload = json.dumps([plan_digest, layout_id, groups], ensure_ascii=False, separators=(",", ":"))
    return sha256(payload.encode("utf-8")).hexdigest()


def _score(plan, layout_id, groups, scope_id, snapshot, cards, units, work):
    work.charge("scoring", 1 + sum(1 + len(term["when"]) for term in plan["terms"]))
    winner = snapshot["winning"]["card"]["instanceId"]
    winning_group = next(i for i, group in enumerate(groups) if winner in group[2])
    matched = []
    for term in plan["terms"]:
        checks = [_condition(pred, layout_id, groups, winning_group, snapshot) for pred in term["when"]]
        if all(ok for ok, _ in checks):
            matched.append(dict(termId=term["id"], tagId=term["tagId"], unit=term["unit"],
                                value=term["value"], reads=[trace for _, trace in checks]))
    candidate_groups = []
    for role, group_id, members in groups:
        row = dict(roleId=role, members=[cards[member]["card"] for member in members])
        if group_id:
            row["fixedGroupId"] = group_id
        candidate_groups.append(row)
    tags = {term["tagId"] for term in matched}
    candidate = dict(ref=dict(scopeId=scope_id, explanationId=_explanation_id(plan["planDigest"], layout_id, groups)),
                     layoutId=layout_id, tags=sorted(tags), groups=candidate_groups)
    eligibility = plan["eligibility"]
    if eligibility["mode"] == "any_tag" and tags.isdisjoint(eligibility["tags"]):
        return dict(candidate, status="ineligible", reason="missing_required_tag")
    nodes = plan["formulas"]
    work.charge("scoring", sum(1 + len(node.get("inputs", ())) + len(node.get("tiers", ())) for node in nodes))
    values = {}
    matches = {term["termId"]: term["value"] for term in matched}
    for i, node in enumerate(nodes):
        path = f"/formulas/{i}"
        value = _node_value(node, values, matches, path)
        if abs(value) > MAX_INT:
            reject("ARITHMETIC", path, "公式输出超出精确整数范围")
        key = node["id"]
        values[key] = dict(nodeId=key, unit=units[key], value=value)
    outputs = [dict(values[port["nodeId"]], id=port["id"]) for port in plan["outputs"]]
    return dict(candidate, status="scored", terms=matched, formulaValues=list(values.values()), outputs=outputs)


def evaluate_frozen(plan, dictionary, request, *, record_id, scope_id):
    """Evaluate an EvaluateInput built by the runtime from trusted records."""
    try:
        invalid = shape_problem(request, "EvaluateInput")
        if invalid is not None:
            reject("INVALID-INPUT", invalid, "冻结输入不符合和牌计分契约")
        expected_dictionary = dict(id=dictionary["id"], version=dictionary["version"], digest=dictionary["dictionaryDigest"])
        if request["dictionary"] != plan["dictionary"] or request["dictionary"] != expected_dictionary:
            reject("DICTIONARY-STALE", "/dictionary", "牌型字典依据已改变")
        if request["rule"] != rule_ref(plan):
            reject("RULE-STALE", "/rule", "和牌规则依据已改变")
        snapshot = deepcopy(request["snapshot"])
        cards, fixed, fixed_members = _frozen_cards(plan, dictionary, snapshot)
        work = _Work(plan, dictionary, request["budget"])
        decompositions = _enumerate(plan, dictionary, cards, fixed, fixed_members, work)
        units = formula_units({term["id"]: term for term in plan["terms"]}, plan["formulas"], "/formulas")
        candidates = [_score(plan, layout, groups, scope_id, snapshot, cards, units, work)
                      for layout, groups in decompositions]
        record = dict(kind="hand-score-record/1", id=record_id, scopeId=scope_id,
                      rule=rule_ref(plan), dictionary=deepcopy(expected_dictionary), snapshot=snapshot,
                      budget=work.budget, used=work.used)
        return dict(status="resolved" if candidates else "no_match", record=record, candidates=candidates)
    except HandScoreError as error:
        return error.result
