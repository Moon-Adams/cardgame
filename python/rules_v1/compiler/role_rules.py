"""Resolve secret role stages against authoritative flow leaves and input rounds."""
from collections.abc import Mapping
from copy import deepcopy

from .host_fields import KIND as FIELD_KIND, LIMIT, FieldError, compile_fields
from .instance_markers import marker_fields
from .vote_result import input_options

KIND = "roles/1"
FREE_KIND = "free-roles/1"
PATH = "/initialSetup/roleRules"
AUDIENCES = {"self": "仅本人", "faction": "本人及同阵营"}
OPPOSITION_WINS = {"eliminate": "另一阵营全部出局", "parity": "存活人数不少于另一阵营"}
FACTION_WINS = {"none": "交通用终局判断", "eliminate": "其他阵营全部出局",
                "parity": "存活人数不少于其他阵营合计", "groups": "任一目标组全部出局"}
ACTION_EFFECT = "actions"
ACTION_TARGETS = {"selected": "所选席位", "actor": "行动席位"}
ACTION_OPERATIONS = {"add": "增加", "subtract": "减少"}
PHASES = {"skill": "夜间技能", "vote": "白天匿名投票", "death": "死亡触发"}
EFFECTS = {"inspect": "私下查验阵营", "eliminate": "选择一席出局"}
DEFERRED_EFFECTS = {"defer": "暂记出局目标", "protect": "保护目标并结算出局"}
TIES = {"skip": "同票不出局", "seat": "同票按初始席序"}
VOTE_TIES = {**TIES, "revote": "全体存活玩家只对并列者再投一次"}
_PROFILE_KEYS = {"version", "flowId", "assignEventId", "roles", "factions", "phases",
                 "oppositionWin", "revealOnDeath"}


def _name(value):
    return isinstance(value, str) and bool(value) and value.strip() == value and len(value) <= 128


def _in(value, options):
    return _name(value) and value in options


def players(doc):
    """Seat numbers use author declaration order and stay stable after elimination."""
    return [row["id"] for row in doc.get("definitions", ()) if row["kind"] == "player"]


def flow_options(doc):
    opening = (doc.get("initialSetup") or {}).get("flowStart") or {}
    return {row["id"]: row for row in doc.get("flows", ())
            if row["id"] == opening.get("flowId") and not row.get("cardCycle")}


def assignment_options(doc, flow_id):
    opening = (doc.get("initialSetup") or {}).get("flowStart") or {}
    entry = opening.get("entryState")
    if any(flow_id == flow and item["stateId"] == entry
           for (flow, _), item in input_options(doc).items()):
        return {}
    return {event_id: row for event_id, row in role_events(doc, flow_id).items()
            if row["binding"]["state"] == entry}


def role_events(doc, flow_id):
    setup = doc.get("initialSetup") or {}
    opening = setup.get("flowStart") or {}
    occupied = {
        row.get("eventId") for key in ("voteRules", "compareRules", "penaltyRules", "branchRules")
        for row in setup.get(key, ()) if isinstance(row, Mapping)
    }
    # Fixed transfers and ownership changes do not consume a private selection.
    # A departure would bypass the role death sequence; an auction needs its own input.
    for contract in (setup.get("tradeRules") or {}).get("contracts", ()):
        if not isinstance(contract, Mapping):
            continue
        steps = contract.get("steps")
        if (contract.get("action") in ("auction", "liquidate")
                or isinstance(steps, list) and any(isinstance(step, Mapping) and step.get("kind") == "leave"
                                                  for step in steps)):
            occupied.add(contract.get("eventId"))
    occupied.update(row.get("eventId") for row in opening.get("startEvents", ()) if isinstance(row, Mapping))
    occupied.update(row for row in opening.get("startEvents", ()) if isinstance(row, str))
    for state in opening.get("states", ()):
        occupied.update(row for row in state.get("enterEvents", ()) if isinstance(row, str))
    result = {}
    for event in doc.get("events", ()):
        segments = event.get("segments") or {}
        binding = event.get("binding") or {}
        if (event["flowId"] == flow_id and event["id"] not in occupied and _name(binding.get("state"))
                and segments.get("resultInvocationIds") == []
                and not any(segments.get(key) for key in ("paymentInvocationIds", "controlInvocationId"))
                and not any(event.get(key) for key in ("condition", "trigger", "quota", "subscriptionScope", "control"))):
            result[event["id"]] = event
    return result


def phase_input_options(doc, flow_id):
    seats = set(players(doc))
    opening = (doc.get("initialSetup") or {}).get("flowStart") or {}
    states = {row["id"]: row for row in opening.get("states", ())}
    return {identifier: item for (flow, identifier), item in input_options(doc).items()
            if flow_id == flow and item["stateId"] != opening.get("entryState") and item["mode"] == "all"
            and set(item["participantRefs"]) == seats
            and states.get(item["stateId"], {}).get("input") == "open"
            and set(states[item["stateId"]].get("actors", ())) == seats
            and item["collection"].get("default") in (0, None)
            and not any(key in item["collection"] for key in ("onTimeout", "onMissing", "onEmpty"))}


def phase_event_options(doc, flow_id, input_id):
    item = phase_input_options(doc, flow_id).get(input_id)
    return {key: event for key, event in role_events(doc, flow_id).items()
            if item and event["binding"]["state"] == item["stateId"]}


def marker_options(doc):
    setup = doc.get("initialSetup") or {}
    markers = (setup.get("markerRules") or {}).get("rules", ())
    declared = {row["definitionId"] for row in markers}
    result = {}
    for definition in doc.get("definitions", ()):
        if definition["kind"] != "material" or definition["id"] not in declared:
            continue
        body = marker_fields(definition.get("body") or {})
        uses = body.get("defaultUses")
        if (body.get("materialKind") == "marker" and "player" in (body.get("attachmentKinds") or ())
                and type(uses) is int and uses > 0):
            result[definition["id"]] = uses
    return result


def _faction_names(profile):
    factions = profile["factions"]
    if profile["version"] == FREE_KIND:
        if not isinstance(factions, list) or not factions:
            raise FieldError(PATH + "/factions", "请至少配置一个阵营。")
        names = set()
        for index, row in enumerate(factions):
            path = f"{PATH}/factions/{index}"
            if (not isinstance(row, dict) or not _name(row.get("name")) or row["name"] == "draw"
                    or row["name"] in names or not _in(row.get("win"), FACTION_WINS)):
                raise FieldError(path, "请填写唯一阵营名并选择胜利条件。")
            expected = {"name", "win", "targetGroups"} if row["win"] == "groups" else {"name", "win"}
            if set(row) != expected:
                raise FieldError(path + "/targetGroups", "仅使用目标组胜利条件的阵营需要配置目标组。")
            names.add(row["name"])
        return names
    if (not isinstance(factions, dict) or set(factions) != {"majority", "opposition"}
            or not all(_name(name) and name != "draw" for name in factions.values())
            or factions["majority"] == factions["opposition"]):
        raise FieldError(PATH + "/factions", "请填写两个不同的阵营名称。")
    return set(factions.values())


def _role_table(profile, seats):
    factions = _faction_names(profile)
    if not isinstance(profile["roles"], list) or not profile["roles"]:
        raise FieldError(PATH + "/roles", "请配置角色与人数。")
    roles = {}
    for index, role in enumerate(profile["roles"]):
        path = f"{PATH}/roles/{index}"
        if (not isinstance(role, dict) or set(role) != {"id", "count", "faction", "audience"}
                or not _name(role["id"]) or role["id"] in roles or type(role["count"]) is not int
                or not 1 <= role["count"] <= len(seats)
                or not _in(role["faction"], factions) or not _in(role["audience"], AUDIENCES)):
            raise FieldError(path, "请填写唯一角色名、正整数人数、阵营及秘密受众。")
        roles[role["id"]] = role
    if sum(row["count"] for row in roles.values()) != len(seats):
        raise FieldError(PATH + "/roles", f"角色人数合计应为 {len(seats)} 席。")
    if (profile["version"] != "assignment/1"
            and {role["faction"] for role in roles.values()} != factions):
        raise FieldError(PATH + "/roles", "每个阵营都需要至少一个角色。" if profile["version"] == FREE_KIND
                         else "两个阵营都需要角色。")
    return roles


def _validate_target_groups(factions, roles):
    for index, spec in enumerate(factions):
        if spec["win"] != "groups":
            continue
        path = f"{PATH}/factions/{index}/targetGroups"
        groups = spec["targetGroups"]
        if not isinstance(groups, list) or not groups:
            raise FieldError(path, "请配置至少一个目标组。")
        eligible = {name for name, role in roles.items() if role["faction"] != spec["name"]}
        seen = set()
        for group_index, group in enumerate(groups):
            position = f"{path}/{group_index}"
            if not isinstance(group, list) or not group or not all(_in(name, eligible) for name in group):
                raise FieldError(position, "每组请至少选择一个已声明的其他阵营角色。")
            members = frozenset(group)
            if len(members) != len(group) or members in seen:
                raise FieldError(position, "角色不能在组内重复，各目标组也不能相同。")
            seen.add(members)


def role_write_options(doc, fields=None):
    """Operations independently authorized on every seat without exposing its choice."""
    if fields is None:
        fields, _ = compile_fields(doc)
    seats = set(players(doc))
    by_field = {}
    for field in fields:
        target = field["target"]
        if (field.get("kind") == FIELD_KIND and target["kind"] == "player"
                and target["instanceId"] in seats and field["type"] == "integer"
                and field["view"] == "rule" and field["source"] == "instance"):
            by_field.setdefault(field["field"], {})[target["instanceId"]] = set(field["writes"])
    return {
        name: tuple(operation for operation in ACTION_OPERATIONS if operation in common)
        for name, permissions in by_field.items() if seats and permissions.keys() == seats
        if (common := set.intersection(*permissions.values()) & ACTION_OPERATIONS.keys())
    }


def _validate_effects(effects, path, options):
    if not isinstance(effects, list) or not effects:
        raise FieldError(path, "请至少添加一个技能动作。")
    for index, row in enumerate(effects):
        position = f"{path}/{index}"
        if not isinstance(row, dict) or set(row) != {"target", "field", "operation", "value"}:
            raise FieldError(position, "请选择目标、整数属性和增减操作，并填写变化量。")
        if not _in(row["target"], ACTION_TARGETS):
            raise FieldError(position + "/target", "请选择行动席位或所选席位。")
        if not _in(row["field"], options) or not _in(row["operation"], options[row["field"]]):
            raise FieldError(position + "/field", "请为所有席位声明同名、仅规则可见且开放相应增减操作的实例整数属性。")
        if type(row["value"]) is not int or not 1 <= row["value"] <= LIMIT:
            raise FieldError(position + "/value", "变化量需要是安全范围内的正整数。")


def _consumed_inputs(doc, flow):
    """Private choices cannot also feed unrelated tally, bidding or auction results."""
    setup = doc.get("initialSetup") or {}
    events = {row["id"]: row["flowId"] for row in doc.get("events", ())}
    return {
        row["inputId"]
        for rows in (setup.get("voteRules") or (), setup.get("compareRules") or (),
                     (setup.get("tradeRules") or {}).get("contracts", ()))
        for row in rows
        if isinstance(row, Mapping) and _name(row.get("inputId"))
        and _name(row.get("eventId")) and events.get(row["eventId"]) == flow
    }


def _phase_rows(doc, profile, roles, fields):
    flow = profile["flowId"]
    rows = profile["phases"]
    if not isinstance(rows, list) or not rows:
        raise FieldError(PATH + "/phases", "请按执行顺序配置昼夜阶段。")
    inputs = phase_input_options(doc, flow)
    markers = marker_options(doc)
    consumed = _consumed_inputs(doc, flow)
    plans, used_states, used_events = [], set(), {profile["assignEventId"]}
    deferred_path = None
    for index, phase in enumerate(rows):
        path = f"{PATH}/phases/{index}"
        if not isinstance(phase, dict) or not _in(phase.get("kind"), PHASES):
            raise FieldError(path, "请选择夜间技能、白天投票或死亡触发。")
        kind = phase["kind"]
        action = {"roleId", "effect", "markerDef"} if kind in ("skill", "death") else set()
        effects = bool(action and profile["version"] == FREE_KIND and phase.get("effect") == ACTION_EFFECT)
        deferred_effect = (kind == "skill" and profile["version"] == FREE_KIND
                           and _in(phase.get("effect"), DEFERRED_EFFECTS))
        expected = {"inputId", "eventId", "kind", "tie"} | action
        if effects:
            expected.add("effects")
        if "choiceGroup" in phase:
            if kind != "skill" or profile["version"] != FREE_KIND or not _name(phase["choiceGroup"]):
                raise FieldError(path + "/choiceGroup", "自由阵营的夜间技能可填写非空的同轮互斥组名称。")
            expected.add("choiceGroup")
        if "opponentsOnly" in phase:
            if not deferred_effect or phase["effect"] != "defer" or phase["opponentsOnly"] is not True:
                raise FieldError(path + "/opponentsOnly", "仅暂记出局技能可限制目标为其他阵营。")
            expected.add("opponentsOnly")
        if set(phase) != expected:
            raise FieldError(path, "请检查阶段字段。")
        source, event = phase["inputId"], phase["eventId"]
        if not _in(source, inputs) or inputs[source]["stateId"] in used_states:
            raise FieldError(path + "/inputId", "请选择独立的整数输入轮。开放实状态和输入席位需覆盖全部玩家，并收齐可用席位。锁定后由角色阶段推进，输入轮出口请留空。")
        if source in consumed:
            raise FieldError(path + "/inputId", "秘密角色输入轮不可同时给其他玩法结算读取。")
        if not _in(event, phase_event_options(doc, flow, source)) or event in used_events:
            raise FieldError(path + "/eventId", "请选择该输入实状态中未占用的空结果段事件。")
        ties = VOTE_TIES if kind == "vote" and profile["version"] == FREE_KIND else TIES
        if not _in(phase["tie"], ties):
            raise FieldError(path + "/tie", "请选择同票规则。")
        if action:
            if not _in(phase["roleId"], roles) or not (
                    effects or deferred_effect or _in(phase["effect"], EFFECTS)):
                raise FieldError(path + "/roleId", "请选择已声明的角色和技能。")
            if phase["markerDef"] is not None and not _in(phase["markerDef"], markers):
                raise FieldError(path + "/markerDef", "请选择可附着于玩家、具备初始次数的标记。")
        if effects:
            _validate_effects(phase["effects"], path + "/effects", role_write_options(doc, fields))
        effect = phase.get("effect")
        if effect == "protect":
            if deferred_path is None:
                raise FieldError(path + "/effect", "保护结算之前需要先暂记出局目标。")
            deferred_path = None
        elif deferred_path is not None:
            if kind != "skill" or effect not in ("inspect", ACTION_EFFECT):
                raise FieldError(path, "暂记出局后只能执行非致死技能或保护结算。")
        elif effect == "defer":
            deferred_path = path
        if kind == "death" and (not plans or (
                plans[-1]["phase"] != "vote" and plans[-1].get("effect") not in ("eliminate", "protect"))):
            raise FieldError(path, "死亡触发需要紧接能造成出局的阶段。")
        item = inputs[source]
        used_states.add(item["stateId"])
        used_events.add(event)
        plans.append(dict(deepcopy(phase), kind=KIND, phase=kind, flowId=flow, phaseIndex=index,
                          inputField=item["collection"]["field"], stateId=item["stateId"], sourcePath=path))
    if deferred_path is not None:
        raise FieldError(deferred_path + "/effect", "暂记出局后需要配置保护结算。")
    if profile["version"] == KIND and not any(row["phase"] == "vote" for row in plans):
        raise FieldError(PATH + "/phases", "请至少配置一个白天匿名投票阶段。")
    return plans


def compile_roles(plan, fields=None):
    """Compile one assignment event and the ordered results of its locked rounds."""
    setup = plan.get("initialSetup") or {}
    if "roleRules" not in setup:
        return []
    profile = setup["roleRules"]
    version = profile.get("version") if isinstance(profile, dict) else None
    free = version == FREE_KIND
    assign_only = version == "assignment/1" or free and profile.get("phases") == []
    expected = _PROFILE_KEYS - {"oppositionWin"} if free else _PROFILE_KEYS
    if assign_only:
        expected = expected | {"nextState"}
    if (version not in (FREE_KIND, KIND, "assignment/1", "stages/1")
            or set(profile) != expected or not free and not _in(profile["oppositionWin"], OPPOSITION_WINS)
            or type(profile["revealOnDeath"]) is not bool):
        raise FieldError(PATH, "请检查角色流程、阵营胜负和死亡披露设置。")
    flow = profile["flowId"]
    if not _in(flow, flow_options(plan)):
        raise FieldError(PATH + "/flowId", "请选择已配置开局的主流程。")
    assign = profile["assignEventId"]
    if not _in(assign, assignment_options(plan, flow)):
        raise FieldError(PATH + "/assignEventId", "请选择入口实状态中独立的空结果段事件，并关闭入口的输入轮。")
    seats = players(plan)
    roles = _role_table(profile, seats)
    if free:
        _validate_target_groups(profile["factions"], roles)
    if assign_only:
        target = profile["nextState"]
        allowed = {row["id"] for row in setup["flowStart"]["states"]}
        if profile["phases"] != [] or (target is not None and not _in(target, allowed)):
            raise FieldError(PATH + "/nextState", "只分配身份时，请选择发放后进入的流程状态或保持原状态")
        plans = []
    else:
        plans = _phase_rows(plan, profile, roles, fields)
    states = [row["stateId"] for row in plans]
    compiled_profile = dict(roles=deepcopy(roles), seats=seats, phases=states,
                            factions=deepcopy(profile["factions"]), revealOnDeath=profile["revealOnDeath"])
    if free:
        compiled_profile["version"] = FREE_KIND
    else:
        compiled_profile["oppositionWin"] = profile["oppositionWin"]
    grants = sorted({(row["roleId"], row["markerDef"]) for row in plans if row.get("markerDef")})
    first = dict(kind=KIND, phase="assign", flowId=flow, eventId=assign, phaseIndex=-1,
                 nextState=profile["nextState"] if assign_only else states[0], grants=[list(pair) for pair in grants],
                 profile=compiled_profile, sourcePath=PATH)
    for index, row in enumerate(plans):
        next_index = (index + 1) % len(plans)
        row.update(profile=compiled_profile, nextState=states[next_index],
                   nextIsDeath=plans[next_index]["phase"] == "death")
    return [first, *plans]
