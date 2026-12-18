"""Resolve write paths from the saved, expanded calls at a region checkpoint.

These are the proposed writes at the frozen bindings. The segment planner still
validates preconditions and resolves mutable relationships against the live state.
Neither permissions nor random results are obtained by this inspection.
"""

from collections.abc import Mapping
from typing import Any

from ..domain.errors import BusinessFailure
from . import branch_routes
from .region_event_plan import RegionEventPlan
from .region_segment_execution import RegionMethodCall, result_rules
from .saved_region_event_plan import build_saved_region_event_plan

WritePath = tuple[str, str, str, tuple[str, ...]]
UnresolvedWrite = tuple[str, str]


def planned_region_writes(
    runtime: Any, plan: RegionEventPlan, source_instance: str,
) -> tuple[tuple[WritePath, ...], tuple[UnresolvedWrite, ...]]:
    state = runtime.state
    match_id = state.match_id
    locations = {member: placement.region_id
                 for member, placement in state.placements.items()}
    forms = dict(state.cardForms)
    owners = dict(state.owners)
    potential_regions: dict[str, set[str]] = {}
    writes: dict[WritePath, None] = {}
    unresolved: list[UnresolvedWrite] = []

    def segment_records(segment: str) -> None:
        for field in ("revision", "region_record_seq", "region_records"):
            writes[(segment, "match", match_id, (field,))] = None

    def call_writes(segment: str, call: RegionMethodCall) -> None:
        method, receiver, params = call.method_id, call.receiver_id, call.params

        def add(kind: str, owner: str, *path: str) -> None:
            writes[(segment, kind, owner, path)] = None

        def moving(member: str, target: str) -> None:
            add("placement", member, "region_id")
            add("placement", member, "membership_revision")
            locations[member] = target

        def membership(*regions: str) -> None:
            for region in regions:
                add("region", region, "members")

        if method in {"Z.TRANSFER", "Z.QUANTITY", "Z.STOCK"}:
            target = params["target"]["region"]
            if receiver == target:
                return
            if method == "Z.TRANSFER":
                members = params["members"]
                if members:
                    membership(receiver, target)
                    for member in members:
                        moving(member, target)
            else:
                field, key = ("balances", "resource") if method == "Z.QUANTITY" else ("stocks", "definition")
                for region in (receiver, target):
                    add("region", region, field, params[key])
        elif method == "T.RECYCLE":
            target = params["target"]["region"]
            if locations[receiver] != target:
                membership(locations[receiver], target)
                moving(receiver, target)
        elif method == "Z.EXCHANGE":
            peer = params["peerRegion"]
            if params["members"] or params["peerMembers"]:
                membership(receiver, peer)
                for member in params["members"]:
                    moving(member, peer)
                for member in params["peerMembers"]:
                    moving(member, receiver)
        elif method == "Z.INSERT":
            membership(receiver)
            moving(params["member"], receiver)
            add("placement", params["member"], "facing")
        elif method in {"Z.FACE", "Z.FLIP_BATCH", "T.CARD_FLIP"}:
            if method == "T.CARD_FLIP":
                region, members = locations.get(receiver), (receiver,)
                if not region:
                    raise KeyError(receiver)
            else:
                region = receiver
                members = (params["member"],) if method == "Z.FACE" else params["members"]
            add("region", region, "facing_version")
            if segment == "result" and method == "T.CARD_FLIP":
                for possible in potential_regions.get(receiver, ()):
                    add("region", possible, "facing_version")
            for member in members:
                add("placement", member, "facing")
        elif method in {"Z.ORDER", "Z.SHUFFLE"}:
            membership(receiver)
            add("region", receiver, "order_version")
            if method == "Z.SHUFFLE":
                add("match", match_id, "rng")
                add("match", match_id, "draw_records")
        elif method == "Z.ADJUST":
            field = {"balance": "balances", "stock": "stocks"}[params["kind"]]
            add("region", receiver, field, params["key"])
        elif method == "Z.SPATIAL":
            add("region", receiver, "space_ref")
            add("region", receiver, "mapping_revision")
        elif method == "T.DESTROY":
            for name in ("marker_data", "host_slots", "attachments", "reserved_instance_ids"):
                add("match", match_id, name)
            add("material", receiver, "cardValues")
            if locations.get(receiver):
                membership(locations[receiver])
            moving(receiver, "")
        elif method in ("H.GRANT", "T.MARKER_COUNT", "T.MARKER_REMOVE", "T.REATTACH"):
            add("match", match_id, "marker_data")
        elif method in ("T.ROLL", "T.SET_FACE"):
            add("material", receiver, "current")
            add("match", match_id, "facility_dice")
        elif method in ("T.MOVE", "T.PLACE", "T.RELOCATE", "T.MAP_FIELD", "F.STEP"):
            binding = next((row.get("bindings", {}).get(call.invocation_id) for row in runtime.compiled.readPlans
                            if isinstance(row, dict) and row.get("kind") == "movement/1"), None)
            if binding and binding.get("kind") == "piece":
                receiver = runtime.locked_snapshot(plan.flow_id).get(binding["player"], {}).get(binding["field"])
                if not receiver:
                    raise BusinessFailure("BUSINESS-001", "请先锁定要移动的棋子")
            piece = params.get("stepKey", receiver)
            add("match", match_id, "movement", piece)
            if method == "T.MOVE":
                branch = branch_routes.rule_for(runtime, call.invocation_id)
                owner = branch_routes.owner_of(owners, piece)
            elif method == "F.STEP":
                branch = state.movement_data.get("active", {}).get(piece, {}).get("branch")
                owner = branch["owner"] if branch and branch["exact"] else None
            else:
                branch, owner = None, None
            if branch and owner and branch.get("finishField"):
                add("player", owner, "host_values", branch["finishField"])
                add("match", match_id, "host_history")
        elif method in ("H.TIMER", "H.REGISTER"):
            slot = params["slotRef"]
            add(call.receiver_kind, receiver, method, slot.get("timerId") or slot.get("registerId"))
        elif method == "H.WRITE":
            if call.receiver_kind:
                add(call.receiver_kind, receiver, "host_values", params["fieldPath"])
                add("match", match_id, "host_history")
            else:
                add("material", receiver, "cardValues", params["fieldPath"])
        elif method == "T.FORM":
            index = runtime.compiled.cardIndex
            definition = index["instances"][receiver]["definitionId"]
            target = params["form"]
            transition = next((row for row in index["formRules"][definition]["transitions"]
                               if row["from"] == forms.get(receiver) and row["to"] == target), None)
            if transition is None:
                raise KeyError(receiver)
            add("material", receiver, "cardForms")
            for field in transition.get("set", {}):
                add("material", receiver, "cardValues", field)
            forms[receiver] = target
        elif method in {"O.OWNER", "O.CONTROL"}:
            add(call.receiver_kind, receiver, "owners" if method == "O.OWNER" else "controllers")
            if method == "O.OWNER":
                owners[(call.receiver_kind, receiver)] = params["owner"]
        elif method == "M.SEAT":
            for player in params["assignments"]:
                add("player", player, "seats")
        elif method == "P.PARTICIPATE":
            add("player", receiver, "participation")
        elif method in {"M.CREATE_Z", "M.CREATE_T"}:
            add("match", match_id, "next_instance_number")
            if method == "M.CREATE_T" and params.get("regionId"):
                membership(params["regionId"])
            # The identifier is allocated only when the winning segment executes.
            raise KeyError(method)
        elif method == "Z.REMOVE":
            add("match", match_id, "regions", receiver)
            add("match", match_id, "retired_region_ids")
            for field in ("owners", "controllers"):
                add("region", receiver, field)
        elif method == "M.END":
            add("match", match_id, "host", "lifecycle")
            # Host work and optional card-cycle effects are resolved by result execution.
            raise KeyError(method)
        else:
            raise KeyError(method)

    def resolve_calls(segment: str, calls: tuple[RegionMethodCall, ...]) -> None:
        for call in calls:
            try:
                if any(isinstance(value, Mapping) and "$source" in value
                       for value in call.params.values()):
                    raise KeyError(call.invocation_id)
                call_writes(segment, call)
            except KeyError:
                unresolved.append((segment, call.invocation_id or call.method_id))

    resolve_calls("payment", plan.payment_calls)
    if plan.payment_calls:
        segment_records("payment")

    def mark(domain, owner, *path):
        writes[("result", domain, owner, path)] = None

    for row in result_rules(runtime.compiled, plan.event_id):
        kind = row["kind"]
        segment_records("result")
        if kind == "vote/1":
            target = row["target"]
            mark(target["kind"], target["instanceId"], "host_values", row["field"])
            mark("match", match_id, "host_history")
            mark("match", match_id, "vote_history")
        elif kind == "round-score/1":
            for player in state.players:
                mark("player", player, "host_values", row["scoreField"])
            mark("match", match_id, "host_history")
            mark("match", match_id, "score_history")
        regions = set()
        if kind == "roles/1":
            for field in ("role_data", "marker_data", "host_slots", "input_binding", "input_round"):
                mark("match", match_id, field)
            if row["phase"] == "assign":
                mark("match", match_id, "rng")
            else:
                mark("match", match_id, "host", "lifecycle")
            if row.get("effects"):
                mark("match", match_id, "host_history")
                for player in row["profile"]["seats"]:
                    for effect in row["effects"]:
                        mark("player", player, "host_values", effect["field"])
            for field in ("flow_states", "flow_instance_ids", "flow_instance_seq"):
                mark("flow", plan.flow_id, field)
            for field in ("input_locks", "input_openings"):
                mark("state", source_instance, field)
        elif kind == "penalty/1":
            mark("match", match_id, "penalty_history")
            regions = {row["discard"], *(seat["handId"] for seat in row["seats"])}
            mark("region", row["discard"], "facing_version")
            if row["deck"] is not None:
                regions.add(row["deck"])
            if row["shortage"] == "recycle":
                mark("match", match_id, "rng")
                mark("match", match_id, "draw_records")
                if row["deck"] is not None:
                    mark("region", row["deck"], "facing_version")
            for field in ("flow_states", "flow_instance_ids", "flow_instance_seq"):
                mark("flow", plan.flow_id, field)
            for field in ("input_locks", "input_openings"):
                mark("state", source_instance, field)
            for field in ("input_binding", "input_round"):
                mark("match", match_id, field)
        elif kind == "trade/1":
            mark("match", match_id, "trade_history")
            if row["action"] == "custom":
                for step in row["steps"]:
                    if step["kind"] == "pay":
                        for party in (step["payer"], step["payee"]):
                            region = row["bank"] if party is None else row["wallets"][party]
                            mark("region", region, "balances", row["currency"])
                    elif step["kind"] == "owner":
                        mark("region", step["region"], "owners")
                    elif step["kind"] == "leave":
                        mark("player", step["player"], "participation")
            else:
                for region in (row["bank"], *row["wallets"].values()):
                    mark("region", region, "balances", row["currency"])
                if row["action"] in ("sale", "auction", "liquidate"):
                    for region in (row["lots"] if row["action"] == "liquidate" else row["regions"]):
                        mark("region", region, "owners")
                if row["action"] == "liquidate":
                    mark("player", row["actor"], "participation")
        elif kind == "compare/1":
            mark("match", match_id, "compare_history")
            if row["operation"] == "award":
                for player in state.players:
                    mark("player", player, "host_values", row["scoreField"])
                mark("match", match_id, "host_history")
            if row["operation"] == "play" or row.get("clearTable"):
                regions.add(row["discardRegion"])
                if row.get("clearTable"):
                    regions.add(row["clearTable"])
                else:
                    regions.update((row["inputSpec"]["tableRegionId"], row["inputSpec"]["regionId"]))
        for region in sorted(regions):
            mark("region", region, "members")
            mark("region", region, "order_version")
        for member, location in locations.items():
            possible = potential_regions.get(member, {location})
            if possible.isdisjoint(regions):
                continue
            potential_regions[member] = possible | regions
            mark("placement", member, "region_id")
            mark("placement", member, "membership_revision")
            if kind == "penalty/1":
                mark("placement", member, "facing")

    resolve_calls("result", plan.result_calls)
    if plan.result_calls:
        segment_records("result")

    control = plan.flow_control_call
    if control is not None or plan.target_state:
        method = control.method_id if control is not None else "F.TRANSITION"
        if method in {"F.ENTER", "F.TRANSITION", "F.FINISH"}:
            for field in ("flow_states", "flow_instance_ids"):
                writes[("result", "flow", plan.flow_id, (field,))] = None
            for field in ("input_locks", "input_openings"):
                writes[("result", "state", source_instance, (field,))] = None
            if method != "F.FINISH":
                writes[("result", "flow", plan.flow_id, ("flow_instance_seq",))] = None
                start = getattr(runtime, "_start", None)
                if start is not None and plan.flow_id == start.config["flowId"]:
                    key = "stateId" if method == "F.ENTER" else "targetState"
                    target = plan.target_state if control is None else control.params[key]
                    for event_id in start.states.get(target, {}).get("enterEvents", ()):
                        event = runtime.compiled.eventIndex[event_id]
                        trigger = event.get("trigger")
                        if trigger and (trigger["eventId"], trigger["segment"]) not in start.committed:
                            continue
                        if (event.get("condition") or {}).get("graph") is not None:
                            unresolved.append(("result", event_id))
                            continue
                        try:
                            entry_plan = build_saved_region_event_plan(
                                runtime.compiled, event_id, allow_no_transition=True)
                        except BusinessFailure:
                            unresolved.append(("result", event_id))
                            continue
                        if (event_id, "payment") not in start.committed:
                            resolve_calls("result", entry_plan.payment_calls)
                        resolve_calls("result", entry_plan.result_calls)
            for field in ("input_binding", "input_round"):
                writes[("result", "match", match_id, (field,))] = None
        if method in {"F.START_CHILD", "F.FINISH"}:
            # The stack and suspended input also participate in the result commit.
            writes[("result", "match", match_id, ("_flow_controls", "active"))] = None
        if method == "F.START_CHILD":
            child = control.params["childFlow"]
            for field in ("flow_states", "flow_instance_ids", "flow_instance_seq"):
                writes[("result", "flow", child, (field,))] = None
            for field in ("input_binding", "input_round"):
                writes[("result", "match", match_id, (field,))] = None
            writes[("result", "match", match_id, ("_flow_controls", "sequence"))] = None
        segment_records("result")

    return tuple(writes), tuple(unresolved)
