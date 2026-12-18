"""Multiplayer collection on the live input round and the same locked snapshot as rules."""
from copy import deepcopy
from ..compiler.host_fields import LIMIT
from ..domain.errors import BusinessFailure
from ..domain.region import allows_observation
from .input_request import InputRequest


def reject(reason):
    raise BusinessFailure("BUSINESS-001", reason)


def declaration(runtime):
    binding = runtime.input_binding or {}
    return runtime._input_declaration(binding.get("flowId"), binding.get("stateId")) or {}


def role_phase(runtime):
    binding = runtime.input_binding or {}
    if binding.get("collection") and getattr(runtime.compiled, "readPlans", None):
        from .role_rules import phase_for_input
        return phase_for_input(runtime, binding["flowId"], binding["collection"])


def eligible(runtime, player):
    binding = runtime.input_binding or {}
    return (player in binding.get("participantRefs", ()) and
            runtime.can_accept_flow_input(binding["flowId"], player))


def choices(runtime, spec, player):
    if not eligible(runtime, player) or not spec.get("regionId"):
        return []
    region = runtime.state.region(spec["regionId"])
    if not all(allows_observation(runtime.state, region, player, k) for k in ("existence", "identity")):
        return []
    result = []
    for member in region.members:
        if runtime.visibility and not runtime.visibility(player, member):
            continue
        if spec["kind"] == "pattern" and member not in runtime.state.cardValues:
            continue
        if spec["kind"] == "piece":
            if runtime.state.member_kinds.get(member) != "pawn":
                continue
            key = "material", member
            owner = runtime.state.owners.get(key) or runtime.state.owners.get(("pawn", member))
            control = runtime.state.controllers.get(key, runtime.state.controllers.get(("pawn", member)))
            if (control is not None and player not in control) or (not control and owner and owner != player):
                continue
        result.append(member)
    return result


def previous_choice(runtime, members, dictionary):
    for record in reversed(runtime.input_history):
        for player in record["order"]:
            for value in record["values"].get(player, {}).values():
                if (isinstance(value, dict) and "choice" in value and isinstance(value["choice"], dict)
                        and value.get("dictionary") == dictionary and set(value.get("members", [])) == set(members)
                        and value.get("cards") == {k: runtime.state.cardValues[k] for k in members}):
                    return value["choice"]["ref"]["explanationId"]


def card_basis(runtime, members):
    return [[k, runtime.state.placements[k].membership_revision, runtime.state.cardValues[k]] for k in members]


def explain(runtime, spec, player, members):
    from ..query.pattern_session import PatternSession
    if (not isinstance(members, list) or not members or not all(isinstance(k, str) for k in members)
            or not set(members) <= set(choices(runtime, spec, player))):
        reject("请从自己的候选中选择卡牌")
    trial = PatternSession(runtime)
    flow = runtime.input_binding["flowId"]
    access = dict(actor_id=player, flow_id=flow)
    def query(cards, **options):
        request = dict(mode="recognize", dictionary=spec["dictionary"], basis=trial.committed_basis(),
                       members=[dict(kind="card", matchId=runtime.state.match_id, instanceId=k) for k in cards])
        return trial.query({**request, **options}, **access, table_context_id=spec.get("tableRegionId"))

    options = {}
    table = spec.get("tableRegionId")
    baseline = []
    if table:
        visible = choices(runtime, dict(spec, regionId=table), player)
        if len(visible) != len(runtime.state.region(table).members):
            reject("桌面基准需要完整可见")
        if visible:
            result = query(visible)
            candidates = result.get("candidates", [])
            if len(candidates) != 1:
                selected = previous_choice(runtime, visible, result.get("context", {}).get("dictionary"))
                candidates = [c for c in candidates if c["ref"]["explanationId"] == selected]
            if len(candidates) != 1:
                reject("请用上一轮已锁定的牌型作为桌面基准")
            ref = candidates[0]["ref"]
            baseline = [ref["explanationId"], card_basis(runtime, visible)]
            options = dict(mode="against_table", acceptedRelations=["greater"],
                           table=trial.set_table(table, ref, **access))
    result = query(members, **options)
    if not result.get("legalExplanationIds"):
        if result.get("status") == "unmatched":
            reject("这些牌未组成可用牌型，请重新选牌")
        if result.get("status") == "matched" and result.get("candidates"):
            if all(c.get("relation") == "incomparable" for c in result["candidates"]):
                reject("所选牌型和桌面牌型不可比，请换一种牌型")
            reject("所选牌组未压过桌面，请重新选牌")
        reject("找不到当前牌组的合法解释，请重新选牌")
    from ..compiler.pattern_config import digest
    def token(candidate):
        return digest([runtime.input_round.round_id, player, baseline, card_basis(runtime, members),
                       result["context"]["dictionary"], candidate["ref"]["explanationId"]])
    return [{"id": token(c), "label": c["patternId"] + " · " +
             " / ".join("、".join(m["instanceId"] for m in g) for g in c["groups"]),
             "choice": c, "dictionary": result["context"]["dictionary"]}
            for c in result["candidates"] if c["ref"]["explanationId"] in result["legalExplanationIds"]]


def validate(runtime, player, value):
    spec = declaration(runtime)["collection"]
    kind = spec["kind"]
    available = choices(runtime, spec, player)
    if not eligible(runtime, player):
        reject("该玩家已失去本轮资格")
    if kind == "integer":
        if type(value) is not int or abs(value) > LIMIT:
            reject("请输入安全整数")
        if phase := role_phase(runtime):
            from .role_rules import check_choice
            check_choice(runtime, phase, player, value)
        binding = runtime.input_binding
        for row in getattr(runtime.compiled, "readPlans", ()) or ():
            if (isinstance(row, dict) and row.get("kind") == "compare/1" and row.get("operation") == "bid"
                    and (row["flowId"], row["inputId"]) == (binding["flowId"], binding["collection"])
                    and not row["minBid"] <= value <= row["maxBid"]):
                reject(f"请输入 {row['minBid']} 至 {row['maxBid']} 之间的叫分")
    elif kind == "permutation":
        if not available or not isinstance(value, list) or len(value) != len(available) or (
                not all(isinstance(i, str) for i in value) or set(value) != set(available)):
            reject("请将所有当前候选各排列一次")
    elif kind == "allocation":
        if (not available or not isinstance(value, dict) or not set(value) <= set(available) or
                any(type(n) is not int or n < 0 for n in value.values()) or sum(value.values()) != spec["total"]):
            reject("分配对象或合计不符合规则")
        value = {k: value.get(k, 0) for k in available}
    elif kind == "piece":
        if value not in available:
            reject("请重新选择可控制的棋子")
    elif kind == "pattern":
        if not isinstance(value, dict):
            reject("请明确选择牌型解释")
        members = value.get("members")
        selected = next((x for x in explain(runtime, spec, player, members)
                         if x["id"] == value.get("explanationId")), None)
        if not selected:
            reject("牌型解释已失效")
        value = dict(members=members, explanationId=selected["id"], choice=selected["choice"],
                     dictionary=selected["dictionary"], cards={m: runtime.state.cardValues[m] for m in members})
    return deepcopy(value)


def submit(runtime, request):
    item = declaration(runtime)
    spec = item["collection"]
    batch = runtime.input_round
    player = request.player
    if batch.locked or deadlines(runtime, item):
        reject("本轮已截止")
    if request.op == "withdraw":
        if not spec["allowWithdraw"] or player not in batch.responses:
            reject("没有可以撤回的提交")
        batch.withdraw(player)
        batch.evidence.pop(player, None)
    else:
        field = spec["field"]
        if not isinstance(request.payload, dict) or set(request.payload) != {field}:
            reject("请输入本轮要求的内容")
        value = validate(runtime, player, request.payload[field])
        if player in batch.responses:
            if not spec["allowReplace"] or not eligible(runtime, player):
                reject("本轮不允许替换提交")
            batch.responses[player] = {field: value}
        else:
            batch.submit(player, {field: value})
        batch.evidence[player] = basis(runtime, spec, player)
    batch.view_generation += 1


def basis(runtime, spec, player):
    members = choices(runtime, spec, player)
    return [[m, runtime.state.placements[m].membership_revision] for m in members]


def deadlines(runtime, item):
    """One expired timer generation closes at most one occurrence of a declaration."""
    slots = runtime.state.host_slots
    used = [identity for record in runtime.input_history for identity in record.get("deadlines", ())]
    due = []
    for timer in slots.get("timers", ()):
        service = timer["service"]
        if service.get("kind") != "input" or service.get("id") != item["id"]:
            continue
        identity = [timer["hostRef"], timer["timerId"], timer["generation"]]
        if identity not in used and (timer["status"] == "expired" or
                timer["status"] == "running" and timer["deadline"] <= slots["now"]):
            due.append(identity)
    return due


def can_choose(runtime, spec, player):
    available = choices(runtime, spec, player)
    if not available or spec["kind"] != "pattern" or not spec.get("onEmpty"):
        return bool(available)
    from itertools import combinations
    from ..query.pattern_session import PatternSession
    dictionary = PatternSession(runtime)._dictionary(spec["dictionary"])
    sizes = sorted({row["memberCount"] for row in dictionary["definitions"]})
    searched = 0
    for size in sizes:
        for group in combinations(available, size):
            searched += 1
            if searched > 4096:
                reject("判断空选项需要尝试太多组合，请缩小候选区或手动提交")
            try:
                explain(runtime, spec, player, list(group))
                return True
            except BusinessFailure:
                continue
    return False


def seal(runtime):
    batch = runtime.input_round
    binding = runtime.input_binding
    if (binding["instanceId"] != runtime.flow_instance(binding["flowId"])
            or binding["stateId"] != runtime.flow_states.get(binding["flowId"])):
        reject("该输入轮所属的状态已结束")
    item = declaration(runtime)
    spec = item["collection"]
    field = spec["field"]
    refs = binding["participantRefs"]
    players = [p for p in refs if eligible(runtime, p)]
    missing = len(players) < len(refs)
    expired = deadlines(runtime, item)
    for player, payload in list(batch.responses.items()):
        try:
            if basis(runtime, spec, player) != batch.evidence.get(player):
                reject("候选成员有变化")
            current = validate(runtime, player, payload[field])
            if spec["kind"] == "pattern" and (current["cards"] != payload[field]["cards"] or
                                               current["dictionary"] != payload[field]["dictionary"]):
                reject("历史依据已改变")
        except BusinessFailure:
            batch.withdraw(player)
            batch.evidence.pop(player, None)
            batch.view_generation += 1
    reason = "onTimeout" if expired else "onMissing" if missing else None
    if (not reason and spec["kind"] != "integer" and not batch.responses
            and not any(can_choose(runtime, spec, p) for p in players)):
        reason = "onEmpty"
    if not batch.is_complete() and not (expired or spec.get(reason)):
        return {}
    output = {}
    for p in players:
        value = batch.responses.get(p, {}).get(field, spec.get("default"))
        output[p] = {field: deepcopy(value)}
    batch.lock()
    runtime.input_sealed = True
    runtime.sealed_values = output
    runtime.input_history.append(dict(roundId=batch.round_id, flowId=binding["flowId"], stateId=binding["stateId"],
        executionId=runtime.flow_execution_id(binding["flowId"]),
        declaration=item["id"], deadlines=deepcopy(expired), reason=reason or "complete", order=list(batch.responses), values=deepcopy(output),
        generation=batch.view_generation, instanceId=binding["instanceId"], nextState=spec.get(reason)))
    if reason and spec.get(reason):
        runtime.enter_state(binding["flowId"], spec[reason])
        runtime.input_history[-1]["resultInstanceId"] = runtime.flow_instance(binding["flowId"])
        runtime.revision += 1
    return deepcopy(output)


def view(runtime, player=None):
    batch, binding = runtime.input_round, runtime.input_binding or {}
    spec = declaration(runtime).get("collection")
    if not spec or not batch:
        reject("请先开放当前状态的输入轮")
    players = [p for p in binding["participantRefs"] if eligible(runtime, p)]
    player = player or next(iter(players), None)
    extras = {}
    if phase := role_phase(runtime):
        from .role_rules import choice_options
        extras["roleChoices"] = choice_options(runtime, phase, player) if player else []
    return dict(**extras, flowId=binding["flowId"], stateId=binding["stateId"], roundId=batch.round_id,
                generation=batch.view_generation, players=players, kind=spec["kind"], field=spec["field"],
                allowReplace=spec["allowReplace"], allowWithdraw=spec["allowWithdraw"], total=spec.get("total"),
                choices=choices(runtime, spec, player), order=list(batch.responses), complete=batch.is_complete(),
                locked=batch.locked, history=deepcopy(runtime.input_history))


def after_clock(runtime):
    """Input deadlines only take effect on a committed due round."""
    binding = runtime.input_binding or {}
    if not binding.get("collection") or runtime.input_sealed:
        return
    item = declaration(runtime)
    if not item.get("collection") or binding.get("instanceId") != runtime.flow_instance(binding["flowId"]):
        return
    if deadlines(runtime, item):
        runtime.seal_input_round()


def command(runtime, command_id, op, args):
    if op == "open":
        flow = args.get("flowId")
        item = runtime._input_declaration(flow, runtime.flow_states.get(flow)) or {}
        if not item.get("collection") or runtime.bind_input_round(flow) is None:
            reject("当前流程状态没有可开放的多人输入")
    actor = args.get("player")
    result = view(runtime, actor)
    if op == "explain":
        spec = declaration(runtime)["collection"]
        if spec["kind"] != "pattern":
            reject("本轮未使用牌型")
        result["explanations"] = explain(runtime, spec, actor, args.get("members"))
    elif op in ("submit", "withdraw", "lock"):
        if (result["roundId"], result["generation"]) != (args.get("roundId"), args.get("generation")):
            reject("输入轮已变，请刷新")
        if op == "lock":
            if not runtime.input_sealed:
                batch = runtime.input_round
                runtime.seal_input_round()
                if batch.locked and batch is not runtime.input_round:
                    return dict(result, history=deepcopy(runtime.input_history), locked=True,
                                order=list(batch.responses), generation=batch.view_generation)
                if not runtime.input_sealed:
                    reject("提交尚未收齐或有候选失效，请重新核对")
        else:
            request = InputRequest(command_id, runtime.state.match_id, result["flowId"], result["stateId"],
                                   actor, {result["field"]: args.get("value")} if op == "submit" else {},
                                   op, result["roundId"], result["generation"])
            reply = runtime.submit_input(request)
            if reply.status != "accepted":
                reject(reply.publicReason.removeprefix("BUSINESS-001: "))
        result = view(runtime, actor)
    elif op not in ("open", "view"):
        reject("不支持的输入操作")
    return result
