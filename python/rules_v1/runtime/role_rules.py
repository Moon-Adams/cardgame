"""Plan hidden identities, stage consequences and anonymous votes on the result candidate."""
from copy import deepcopy
from dataclasses import replace

from ..compiler.collection_batch import digest
from ..compiler.role_rules import ACTION_EFFECT, FREE_KIND, KIND
from ..domain.errors import BusinessFailure
from . import host_fields, instance_markers
from .region_segment_execution import RegionMethodCall
from .response_priority import tally
from .secret_roles import SecretRoles, assign_roles
from .vote_result import _locked_round

_PENDING_ELIMINATION = "pendingElimination"
_USED_CHOICE_GROUPS = "usedChoiceGroups"
_REVOTE_CANDIDATES = "revoteCandidates"


def _plans(runtime):
    return (row for row in runtime.compiled.readPlans
            if isinstance(row, dict) and row.get("kind") == KIND)


def rule_for(runtime, context):
    if context is None:
        return None
    return next((row for row in _plans(runtime)
                 if row["flowId"] == context.flow_id and row["eventId"] == context.event_id), None)


def phase_for_input(runtime, flow_id, input_id):
    if input_id is None:
        return None
    return next((row for row in _plans(runtime)
                 if row["flowId"] == flow_id and row.get("inputId") == input_id), None)


def _fail():
    raise BusinessFailure("BUSINESS-001", "操作不适用于当前阶段，请刷新或核对本轮锁定结果。")


def _roles(board):
    return SecretRoles.from_payload(board.role_data.get("roles"))


def _marker(board, player, definition):
    ref = board.role_data.get("markers", {}).get(player, {}).get(definition)
    if ref is None:
        return None
    row = board.marker_data.get("active", {}).get(ref["instanceId"])
    if (row and row["host"] == _ref(board, "player", player)
            and row["markerRef"] == ref and row["remaining"] > 0):
        return row
    return None


def _eligible(board, rule, refs):
    data = board.role_data
    if data.get("winner") or data.get("nextState") != rule["stateId"]:
        return []
    roles = _roles(board)
    dead = set(data["dead"])
    new_deaths = set(data["pendingDeaths"])
    used_group = data.get(_USED_CHOICE_GROUPS, {}).get(rule.get("choiceGroup"), ())
    eligible = []
    for player in refs:
        if rule["phase"] == "vote":
            if player not in dead:
                eligible.append(player)
            continue
        candidates = new_deaths if rule["phase"] == "death" else set(rule["profile"]["seats"]) - dead
        if player in candidates and player not in used_group and roles.role_of(player) == rule["roleId"]:
            marker = rule["markerDef"]
            if marker is None or _marker(board, player, marker):
                eligible.append(player)
    return eligible


def eligible_players(runtime, rule, refs):
    return _eligible(runtime.state, rule, refs) if rule is not None else list(refs)


def _choices(board, rule, player):
    if player not in _eligible(board, rule, [player]):
        return []
    seats = rule["profile"]["seats"]
    if rule.get("effect") == "protect":
        target = board.role_data.get(_PENDING_ELIMINATION)
        if target is None:
            return [("弃权", 0)]
        seat = seats.index(target) + 1
        return [("弃权", 0), (f"保护 {seat} 席 · {target}", seat)]
    data = board.role_data
    excluded = {*data["dead"], player}
    if rule.get("opponentsOnly"):
        roles = _roles(board)
        specs = rule["profile"]["roles"]
        faction = specs[roles.role_of(player)]["faction"]
        excluded.update(seat for seat in seats if specs[roles.role_of(seat)]["faction"] == faction)
    candidates = data.get(_REVOTE_CANDIDATES, seats) if rule["phase"] == "vote" else seats
    return [("弃权", 0), *((f"{index} 席 · {seat}", index)
              for index, seat in enumerate(seats, 1)
              if seat in candidates and seat not in excluded)]


def choice_options(runtime, rule, player):
    """Trusted seat options, to be published only through that player's invocation."""
    return _choices(runtime.state, rule, player)


def check_choice(runtime, rule, player, value):
    if type(value) is not int or not any(value == number for _, number in choice_options(runtime, rule, player)):
        _fail()
    return value


def _ref(board, kind, identifier):
    return dict(kind=kind, matchId=board.match_id, instanceId=identifier)


def _record(board, key, fields, player=None):
    """A record key derives only from public context or the receiving player's own action."""
    record_id = digest([board.match_id, KIND, *key])
    return dict(player=player, record={"recordId": record_id, "eventCode": KIND,
              "fields": [{"fieldId": name, "value": value} for name, value in fields.items()]})


def visible_roles(runtime, player):
    """Project only records and roles authorized for the observer."""
    board = runtime.state
    data = board.role_data
    if not data:
        return []
    profile = next((row["profile"] for row in _plans(runtime) if row["phase"] == "assign"), None)
    if profile is None:
        return []
    roles = _roles(board)
    config = profile["roles"]
    faction = config[roles.role_of(player)]["faction"] if player in profile["seats"] else None
    revealed = roles.public_payload()["revealed"]
    records = []
    for item in roles.assignments:
        spec = config[item.role]
        if (item.player in revealed or item.player == player
                or spec["audience"] == "faction" and spec["faction"] == faction):
            row = _record(board, ["identity", item.player],
                          dict(playerId=item.player, role=item.role, faction=spec["faction"]))
            records.append(row["record"])
    records.extend(deepcopy(row["record"]) for row in data["records"]
                   if row["player"] is None or row["player"] == player)
    return records


def _assignment(runtime, board, context, rule, rng):
    if board.role_data or rng is None:
        _fail()
    seats = rule["profile"]["seats"]
    role_table = rule["profile"]["roles"]
    if set(seats) != set(board.players):
        _fail()
    bag = [name for name, spec in role_table.items() for _ in range(spec["count"])]
    roles = assign_roles(rng, seats, bag)
    data = dict(roles=roles.to_payload(), dead=[], pendingDeaths=[], records=[], markers={},
                settled=[], nextState=rule["nextState"], winner=None)
    changes = []
    updated = board
    for player in seats:
        for role, definition in rule["grants"]:
            if roles.role_of(player) != role:
                continue
            call = RegionMethodCall(
                method_id="H.GRANT", receiver_kind="player", receiver_id=player,
                invocation_id=f"{context.item_id}/role-grant/{len(changes)}",
                params=dict(host=_ref(board, "player", player), markerDef=definition, params={}),
            )
            prior = updated
            updated = instance_markers.plan_marker(runtime, updated, call, context)
            marker = instance_markers.marker_result(updated, context.item_id, call.invocation_id)
            data["markers"].setdefault(player, {})[definition] = marker
            changes.append((call, prior, updated))
    return replace(updated, role_data=data), changes


def _consume(runtime, board, context, marker, index):
    ref = marker["markerRef"]
    call = RegionMethodCall(
        method_id="T.MARKER_COUNT", receiver_kind="material", receiver_id=ref["instanceId"],
        invocation_id=f"{context.item_id}/role-use/{index}",
        params=dict(markerRef=ref, count=1),
    )
    updated = instance_markers.plan_marker(runtime, board, call, context)
    return updated, (call, board, updated)


def _selected(runtime, board, snapshot, rule):
    """Decode only the frozen legal seats and exclude abstentions from the tally."""
    seats = rule["profile"]["seats"]
    submitted = []
    for actor, payload in snapshot["values"].items():
        value = payload.get(rule["inputField"])
        if value is None:
            continue
        check_choice(runtime, rule, actor, value)
        if value:
            submitted.append((actor, seats[value - 1]))
    return submitted


def _death(board, data, target, round_id, profile):
    data["dead"].append(target)
    data["pendingDeaths"].append(target)
    if profile["revealOnDeath"]:
        data["roles"] = _roles(board).reveal(target).to_payload()
    data["records"].append(_record(board, [round_id, "death"], dict(eliminated=target)))


def _free_winner(factions, counts, living_roles):
    total = sum(counts.values())
    if not any(spec["win"] != "none" for spec in factions):
        return None
    if not total:
        return "draw"
    winners = []
    for spec in factions:
        name = spec["name"]
        surviving = counts[name]
        others = total - surviving
        win = spec["win"]
        if surviving and (
                win == "eliminate" and not others
                or win == "parity" and surviving >= others
                or win == "groups" and any(living_roles.isdisjoint(group) for group in spec["targetGroups"])):
            winners.append(name)
    if len(winners) == 1:
        return winners[0]
    return winners or None


def _winner(board, profile):
    roles = _roles(board)
    dead = set(board.role_data["dead"])
    factions = profile["factions"]
    free = profile.get("version") == FREE_KIND
    names = (row["name"] for row in factions) if free else factions.values()
    counts = dict.fromkeys(names, 0)
    living_roles = set()
    for player in profile["seats"]:
        if player not in dead:
            role = roles.role_of(player)
            living_roles.add(role)
            counts[profile["roles"][role]["faction"]] += 1
    if free:
        return _free_winner(factions, counts, living_roles)
    majority, opposition = factions["majority"], factions["opposition"]
    if counts[opposition] == counts[majority] == 0:
        return "draw"
    if counts[opposition] == 0:
        return majority
    if counts[majority] == 0 or profile["oppositionWin"] == "parity" and counts[opposition] >= counts[majority]:
        return opposition
    return None


def _plan_effects(runtime, candidate, context, rule, submitted):
    targets = dict(submitted)
    changes = []
    for actor in rule["profile"]["seats"]:
        if actor not in targets:
            continue
        for effect in rule["effects"]:
            receiver = targets[actor] if effect["target"] == "selected" else actor
            call = RegionMethodCall(
                method_id="H.WRITE", receiver_kind="player", receiver_id=receiver,
                invocation_id=f"{context.item_id}/result/role-effect/{len(changes)}",
                params=dict(fieldPath=effect["field"], operation=effect["operation"], value=effect["value"]),
            )
            updated = host_fields.plan_write(runtime, candidate, call, context, "result")
            changes.append((call, candidate, updated))
            candidate = updated
    return candidate, changes


def _record_vote(board, data, rule, round_id, counts, tied, selected):
    fields = {f"votes:{seat}": counts[seat] for seat in rule["profile"]["seats"] if seat in counts}
    fields["tie"] = len(tied) > 1
    if rule["tie"] == "revote":
        second_ballot = data.pop(_REVOTE_CANDIDATES, None) is not None
        fields["ballot"] = 2 if second_ballot else 1
        if not second_ballot and len(tied) > 1:
            data[_REVOTE_CANDIDATES] = tied
    if selected is not None:
        fields["chosen"] = selected
    data["records"].append(_record(board, [round_id, "vote"], fields))


def plan_roles(runtime, candidate, context, rule, rng=None):
    """Return candidate role and marker work from the authorized lock, with no live mutation."""
    if rule["phase"] == "assign":
        return _assignment(runtime, candidate, context, rule, rng)
    data = deepcopy(candidate.role_data)
    if data.get("winner") or data.get("nextState") != rule["stateId"]:
        _fail()
    effect = rule.get("effect")
    pending = _PENDING_ELIMINATION in data
    if effect == "protect":
        if not pending or data[_PENDING_ELIMINATION] in data["dead"]:
            _fail()
    elif pending and (rule["phase"] != "skill" or effect not in ("inspect", ACTION_EFFECT)):
        _fail()
    snapshot = _locked_round(runtime, context, rule)
    round_id = snapshot["roundId"]
    if round_id in data["settled"]:
        _fail()
    profile = rule["profile"]
    submitted = _selected(runtime, candidate, snapshot, rule)
    changes = []
    for actor, _ in submitted:
        definition = rule.get("markerDef")
        if definition is not None:
            marker = _marker(candidate, actor, definition)
            if marker is None:
                _fail()
            candidate, change = _consume(runtime, candidate, context, marker, len(changes))
            changes.append(change)
    if rule["phase"] == "vote" or effect in ("eliminate", "defer"):
        counts = tally([target for _, target in submitted])
        tied = [seat for seat in profile["seats"] if seat in counts.tied]
        selected = tied[0] if tied and (len(tied) == 1 or rule["tie"] == "seat") else None
        if rule["phase"] == "vote":
            _record_vote(candidate, data, rule, round_id, counts.counts, tied, selected)
        if effect == "defer":
            # Keep a pending window even when the tally selected no seat.
            data[_PENDING_ELIMINATION] = selected
        elif _REVOTE_CANDIDATES not in data:
            # The next death phase reacts only to the deaths just produced by this phase.
            data["pendingDeaths"] = []
            if selected is not None:
                _death(candidate, data, selected, round_id, profile)
    elif effect == "protect":
        selected = data.pop(_PENDING_ELIMINATION)
        data["pendingDeaths"] = []
        if selected is not None and not submitted:
            _death(candidate, data, selected, round_id, profile)
    elif effect == ACTION_EFFECT:
        candidate, effects = _plan_effects(runtime, candidate, context, rule, submitted)
        changes.extend(effects)
    else:
        roles = _roles(candidate)
        for actor, target in submitted:
            faction = profile["roles"][roles.role_of(target)]["faction"]
            row = _record(candidate, [round_id, "inspect", actor], dict(inspected=target, faction=faction), actor)
            data["records"].append(row)
    revote = _REVOTE_CANDIDATES in data
    group = rule.get("choiceGroup")
    if not revote and rule["nextState"] == profile["phases"][0]:
        data.pop(_USED_CHOICE_GROUPS, None)
    elif group is not None and submitted:
        used = data.setdefault(_USED_CHOICE_GROUPS, {}).setdefault(group, [])
        used.extend(actor for actor, _ in submitted)
    data["settled"].append(round_id)
    candidate = replace(candidate, role_data=data)
    waiting = revote or rule["nextIsDeath"] or _PENDING_ELIMINATION in data
    winner = None if waiting else _winner(candidate, profile)
    data["winner"] = winner
    next_state = rule["stateId"] if revote else rule["nextState"]
    data["nextState"] = None if winner else next_state
    if winner:
        data["records"].append(_record(candidate, [round_id, "end"], dict(winner="、".join(winner) if isinstance(winner, list) else winner)))
    return candidate, changes
