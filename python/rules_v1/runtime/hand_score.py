"""Trusted hand-score reads from live and recorded match state."""

from collections.abc import Mapping
from copy import deepcopy
from uuid import uuid4

from ..compiler.hand_score import KIND, shape_problem
from ..compiler.pattern_config import DICTIONARY_KIND, digest
from ..domain.errors import BusinessFailure
from ..query.pattern_score import HandScoreError, evaluate_frozen, reject, rule_ref
from . import host_fields
from .init import card_field
from .region_occurrence import RECORD_KIND


def _plans(runtime, kind):
    return {row["id"]: row for row in runtime.compiled.readPlans
            if isinstance(row, Mapping) and row.get("kind") == kind}


def _field(row, name):
    return row.get(name) if isinstance(row, Mapping) else getattr(row, name, None)


def _ref(match_id, kind, instance):
    return dict(matchId=match_id, kind=kind, instanceId=instance)


def _entry_regions(runtime, record):
    """Uniquely identified incoming cards in a participating player’s hand."""
    state = runtime.state
    for region in _field(record, "regions") or ():
        owner = state.owners.get(("region", region["regionId"]))
        if owner not in state.participating_players:
            continue
        before = region.get("placementsBefore", {})
        after = region.get("placementsAfter", {})
        added = (after.keys() - before.keys()) & state.cardValues.keys()
        if len(added) == 1:
            yield region, next(iter(added)), owner


def _eligible_records(runtime, plans):
    ports = {plan["winningFactPort"] for plan in plans.values()}
    for row in runtime.region_records:
        if (_field(row, "matchId") == runtime.state.match_id
                and _field(row, "authorDigest") == runtime.compiled.authorDigest
                and _field(row, "kind") == RECORD_KIND and _field(row, "segment") == "result"
                and _field(row, "eventId") in ports
                and _field(row, "actor_id") in runtime.state.players):
            yield row


def options(runtime):
    """Choice data for the internal author debugger."""
    plans = _plans(runtime, KIND)
    cards = runtime.state.cardValues
    sources = []
    for record in _eligible_records(runtime, plans):
        if not _source_active(runtime, record):
            continue
        hands = {card: sorted(set(region["membersAfter"]).intersection(cards))
                 for region, card, _ in _entry_regions(runtime, record)}
        if hands:
            sources.append(dict(id=_field(record, "id"), eventId=_field(record, "eventId"),
                                cardIds=sorted(hands), memberIdsByCard=hands, actorId=_field(record, "actor_id")))
    return dict(rules=deepcopy(list(plans.values())), cards=sorted(cards), sources=sources)


def _source_record(runtime, plan, source_id):
    records = [row for row in _eligible_records(runtime, {plan["id"]: plan})
               if _field(row, "id") == source_id]
    if len(records) != 1:
        reject("INVALID-INPUT", "/snapshot/winning/source/recordId", "无法找到本局和牌来源结果")
    return records[0]


def _source_active(runtime, record):
    flow_id, source_state = _field(record, "flowId"), _field(record, "sourceInstance")
    return (runtime.state.lifecycle != "ended" and runtime.revision == _field(record, "afterRevision")
            and runtime.is_active_flow(flow_id) and runtime.flow_instance(flow_id) == source_state)


def _direct_evidence(region, member):
    entry = region.get("placementsAfter", {}).get(member)
    if entry is None or entry.get("region_id") != region["regionId"]:
        return None
    return (member, entry["membership_revision"], region["regionId"], region["mapping_revisionAfter"])


def _position_id(record, stamp):
    return digest([_field(record, "matchId"), _field(record, "id"), stamp])


def position_evidence(runtime, record_id, evidence_id):
    """Resolve a retained direct-placement stamp by its evidence ID."""
    for record in runtime.region_records:
        if _field(record, "id") != record_id or _field(record, "matchId") != runtime.state.match_id:
            continue
        for region in _field(record, "regions") or ():
            for member in region.get("placementsAfter", {}):
                stamp = _direct_evidence(region, member)
                if stamp is not None and _position_id(record, stamp) == evidence_id:
                    return stamp
    return None


def _freeze(runtime, plan, member_ids, winning_card_id, source_record_id):
    state = runtime.state
    if (not isinstance(member_ids, (tuple, list)) or not 1 <= len(member_ids) <= 64
            or any(not isinstance(member, str) or not member for member in member_ids)
            or len(member_ids) != len(set(member_ids))):
        reject("INVALID-INPUT", "/snapshot/cards", "请选择本局互异的牌实例")
    if winning_card_id not in member_ids:
        reject("INVALID-INPUT", "/snapshot/winning/card", "和牌卡须属于冻结成员")
    record = _source_record(runtime, plan, source_record_id)
    if not _source_active(runtime, record):
        reject("BASIS-STALE", "/snapshot/basis", "和牌来源的已提交位置或实状态已改变")
    flow_id = _field(record, "flowId")
    flow_instance = runtime.flow_execution_id(flow_id) or flow_id
    destinations = [(region, player) for region, card, player in _entry_regions(runtime, record)
                    if card == winning_card_id]
    if len(destinations) != 1:
        reject("INVALID-INPUT", "/snapshot/winning/card", "指定结果中没有唯一进入手牌区域的和牌卡")
    region, player = destinations[0]
    region_id = region["regionId"]
    hand = set(state.regions[region_id].members).intersection(state.cardValues)
    if hand != set(member_ids):
        reject("INVALID-INPUT", "/snapshot/cards", "冻结成员须恰好覆盖来源区域当前的牌")
    cards = []
    match_id = state.match_id
    card_index = runtime.compiled.cardIndex or {}
    compiled_cards = card_index.get("instances", {})
    for member in sorted(hand):
        evidence = _direct_evidence(region, member)
        live_stamp = state.position_stamp(member)
        if evidence != (member, live_stamp.membership_revision, live_stamp.region_id, live_stamp.mapping_revision):
            reject("BASIS-STALE", "/snapshot/basis", "冻结成员位置与结果来源不符")
        definition = state.material_instances.get(member) or compiled_cards.get(member, {}).get("definitionId")
        if not definition:
            reject("INVALID-INPUT", "/snapshot/cards", "当前牌缺少物料定义")
        try:
            card_values = {key: card_field(state, member, key, card_index.get("definitions"), card_index)
                           for key in plan["readFields"]}
        except (BusinessFailure, KeyError):
            reject("INVALID-INPUT", "/snapshot/cards", "当前牌缺少所需字段")
        cards.append(dict(card=_ref(match_id, "card", member), definitionId=definition,
                          positionEvidenceId=_position_id(record, evidence), fields=card_values))
    facts = {}
    for name, binding in plan["factBindings"].items():
        try:
            value = host_fields.read_field(runtime, binding["port"], internal=True)
        except BusinessFailure:
            reject("INVALID-INPUT", "/snapshot/facts", "当前结果依据缺少已绑定事实")
        facts[name] = dict(value=value, recordId=source_record_id)
    winning = dict(
        id=digest([source_record_id, player, winning_card_id]), player=_ref(match_id, "player", player),
        card=_ref(match_id, "card", winning_card_id),
        source=dict(kind=_field(record, "eventId"), recordId=source_record_id,
                    actor=_ref(match_id, "player", _field(record, "actor_id"))),
        state=dict(flow=_ref(match_id, "flow", flow_instance),
                   realState=_ref(match_id, "real_state", _field(record, "sourceInstance")),
                   recordId=source_record_id),
    )
    key = digest([plan["planDigest"], match_id, runtime.revision, source_record_id, cards, winning, facts])
    return dict(id=key, basis=dict(kind="committed_state", matchId=match_id, snapshotId=key),
                cards=cards, fixedGroups=[], winning=winning, facts=facts)


def _find_plans(runtime, rule_id):
    if runtime.compiled.schemaVersion != "0.2.12":
        reject("UNAVAILABLE", "", "当前装配没有和牌计分能力")
    if not isinstance(rule_id, str) or not rule_id:
        reject("INVALID-INPUT", "/rule/id", "请选择和牌规则")
    plan = _plans(runtime, KIND).get(rule_id)
    if plan is None:
        reject("UNAVAILABLE", "/rule/id", "找不到当前和牌规则")
    dictionary = _plans(runtime, DICTIONARY_KIND).get(plan["dictionary"]["id"])
    if dictionary is None or dictionary["dictionaryDigest"] != plan["dictionary"]["digest"]:
        reject("DICTIONARY-STALE", "/dictionary", "牌型字典依据已改变")
    return plan, dictionary


def evaluate(runtime, rule_id, *, member_ids, winning_card_id, source_record_id,
             budget=None, record_id=None, scope_id=None):
    """Capture and score a hand at an internal committed-result read point."""
    try:
        plan, dictionary = _find_plans(runtime, rule_id)
        snapshot = _freeze(runtime, plan, member_ids, winning_card_id, source_record_id)
        request = dict(mode="evaluate", rule=rule_ref(plan), dictionary=plan["dictionary"], snapshot=snapshot,
                       budget=plan["maxWork"] if budget is None else budget)
        return evaluate_frozen(plan, dictionary, request, record_id=record_id or uuid4().hex,
                               scope_id=scope_id or uuid4().hex)
    except HandScoreError as error:
        return error.result


def _history(runtime, match_id, record_id):
    if match_id != runtime.state.match_id:
        reject("INVALID-INPUT", "/matchId", "历史读取须属于本局")
    rows = [result for result in getattr(runtime.state, "hand_history", ())
            if result["record"]["id"] == record_id
            and result["record"]["snapshot"]["basis"]["matchId"] == match_id]
    if len(rows) != 1:
        reject("INVALID-INPUT", "/recordId", "找不到唯一和牌计分记录")
    return rows[0]


def history(runtime, match_id, record_id):
    """Read the retained result without evaluating against current rules or state."""
    try:
        return deepcopy(_history(runtime, match_id, record_id))
    except HandScoreError as error:
        return error.result


def run_query(runtime, request, *, record_id=None, scope_id=None):
    """Dispatch the formal QueryInput. Supplied snapshots are verified against the live read."""
    try:
        invalid = shape_problem(request, "QueryInput")
        if invalid is not None:
            reject("INVALID-INPUT", invalid, "输入不符合和牌计分契约")
        if request["mode"] == "history":
            return history(runtime, request["matchId"], request["recordId"])
        plan, dictionary = _find_plans(runtime, request["rule"]["id"])
        if request["dictionary"] != plan["dictionary"]:
            reject("DICTIONARY-STALE", "/dictionary", "牌型字典依据已改变")
        if request["rule"] != rule_ref(plan):
            reject("RULE-STALE", "/rule", "和牌规则依据已改变")
        offered = request["snapshot"]
        winning = offered["winning"]
        actual = _freeze(runtime, plan, [row["card"]["instanceId"] for row in offered["cards"]],
                         winning["card"]["instanceId"], winning["source"]["recordId"])
        if offered["basis"] != actual["basis"]:
            reject("BASIS-STALE", "/snapshot/basis", "冻结依据已改变")
        # JSON boolean and integer facts carry distinct rule types, even for False and 0.
        ordered = dict(offered, cards=sorted(offered["cards"], key=lambda row: row["card"]["instanceId"]))
        if digest(ordered) != digest(actual):
            reject("INVALID-INPUT", "/snapshot", "冻结成员或和牌事实与权威读取不符")
        return evaluate_frozen(plan, dictionary, dict(request, snapshot=actual),
                               record_id=record_id or uuid4().hex, scope_id=scope_id or uuid4().hex)
    except HandScoreError as error:
        return error.result


def score_source(runtime, request, *, round_id, player_id, authorized):
    """Resolve an explicitly adopted interpretation at its trusted round read point."""
    try:
        invalid = shape_problem(request, "ScoreSourceInput")
        if invalid is not None:
            reject("INVALID-INPUT", invalid, "分数来源请求不符合契约")
        if authorized is not True or request["roundId"] != round_id:
            reject("INVALID-INPUT", "/roundId", "当前结算点未授权采用这个和牌解释")
        result = _history(runtime, request["matchId"], request["recordId"])
        record = result["record"]
        candidate = next((row for row in result["candidates"] if row["ref"] == request["explanation"]), None)
        if candidate is None:
            reject("NOT-A-CANDIDATE", "/explanation", "记录中没有该作用域的和牌解释")
        if candidate["status"] != "scored":
            reject("INELIGIBLE", "/explanation", "该解释不具备结算资格")
        output = next((row for row in candidate["outputs"] if row["id"] == request["output"]), None)
        if output is None:
            reject("INVALID-INPUT", "/output", "解释没有所请求的具名输出")
        if output["unit"] != request["unit"]:
            reject("UNIT-MISMATCH", "/unit", "来源单位与结算单位不一致")
        snapshot = record["snapshot"]
        winning = snapshot["winning"]
        player = winning["player"]
        if player["instanceId"] != player_id or player_id not in runtime.state.participating_players:
            reject("INVALID-INPUT", "/explanation", "解释不属于当前结算玩家")
        plan, _ = _find_plans(runtime, record["rule"]["id"])
        if record["dictionary"] != plan["dictionary"]:
            reject("DICTIONARY-STALE", "/dictionary", "牌型字典依据已改变")
        if record["rule"] != rule_ref(plan):
            reject("RULE-STALE", "/rule", "和牌规则依据已改变")
        current = _freeze(runtime, plan, [row["card"]["instanceId"] for row in snapshot["cards"]],
                          winning["card"]["instanceId"], winning["source"]["recordId"])
        if digest(current) != digest(snapshot):
            reject("BASIS-STALE", "/snapshot/basis", "结算采用时冻结依据已改变")
        read_id = digest([record["id"], request["explanation"], output["id"], round_id, player])
        return deepcopy(dict(kind="hand-score-source/1", recordId=record["id"], explanation=candidate["ref"],
                             output=output["id"], player=player, roundId=round_id, readId=read_id,
                             unit=output["unit"], value=output["value"]))
    except HandScoreError as error:
        return error.result
