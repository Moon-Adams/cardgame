"""Authority checks for the fixed, visible action-expansion/1 player entry."""
from hashlib import sha256
import json
from ..domain.errors import BusinessFailure
from ..domain.region import allows_observation
from .wiring import declared_parameters


def plan_digest(compiled):
    """Bind the derived calls and qualification paths to the trusted I1 output."""
    data = [compiled.authorDigest, compiled.eventIndex, compiled.methodBindings,
            compiled.actionExpansionIndex]
    from .argument_sources import has_sources
    if (any("collection" in item for flow in (compiled.flowIndex or {}).values()
            for item in flow.get("inputRounds", ()) if isinstance(item, dict))
            or any(has_sources(compiled, event) for event in (compiled.eventIndex or {}))
            or any(isinstance(row, dict) and row.get("kind") in ("pattern-dictionary/1", "host-field/1", "host-lifecycle/1", "movement/1", "facility-dice/1", "response/1", "observer/1", "collectionPipeline", "marker/1", "marker-select/1", "match-end/1", "branch/1", "vote/1", "compare/1", "penalty/1", "trade/1", "roles/1")
                   for row in compiled.readPlans)):
        data.extend((compiled.expressions, compiled.readPlans, compiled.flowIndex))
    return sha256(json.dumps(data, sort_keys=True, separators=(",", ":"),
                             allow_nan=False).encode()).hexdigest()


def validate_index(compiled):
    """Reject a detached or misordered plan before starting a match."""
    for i, row in enumerate(getattr(compiled, "readPlans", ()) or ()):
        if isinstance(row, dict) and row.get("kind") == "marker/1":
            from ..compiler.instance_markers import validator as marker_validator
            if compiled.schemaVersion != "0.2.12" or not marker_validator("CompiledMarkers").is_valid(row):
                raise BusinessFailure("BUSINESS-001", f"readPlans[{i}]：实例标记声明无效")
        if isinstance(row, dict) and row.get("kind") == "hand-score/1":
            from ..compiler.hand_score import validate_compiled_hand_score
            try:
                dictionary = next(d for d in compiled.readPlans if isinstance(d, dict)
                    and d.get("kind") == "pattern-dictionary/1" and d["id"] == row["dictionary"]["id"])
                validate_compiled_hand_score(row, dictionary)
                if compiled.schemaVersion != "0.2.12":
                    raise ValueError("版本不符")
            except (ValueError, KeyError, TypeError, StopIteration) as exc:
                raise BusinessFailure("BUSINESS-001", f"readPlans[{i}]：请重新编译和牌规则") from exc
        if isinstance(row, dict) and row.get("kind") == "round-score/1":
            from ..compiler.round_score import validator, digest
            meta = dict(row.get("compiled") or {})
            signature = meta.pop("planDigest", None)
            if (compiled.schemaVersion != "0.2.12" or not validator("CompiledRoundScore").is_valid(row)
                    or digest(dict(row, compiled=meta)) != signature):
                raise BusinessFailure("BUSINESS-001", f"readPlans[{i}]：请重新编译轮次积分")
        if isinstance(row, dict) and row.get("kind") == "host-lifecycle/1":
            from ..compiler.host_lifecycle import validator
            if compiled.schemaVersion != "0.2.12" or not validator("CompiledLifecycle").is_valid(row):
                raise BusinessFailure("BUSINESS-001", f"readPlans[{i}]：计时和寄存声明无效")
        if isinstance(row, dict) and (row.get("kind") == "collectionPipeline"
                                      or row.get("version") == "collection-pipeline/1"):
            from ..compiler.collection_batch import validator, digest
            meta = dict(row.get("compiled") or {})
            signature = meta.pop("digest", None)
            if (compiled.schemaVersion != "0.2.12" or not validator("CompiledPipeline").is_valid(row)
                    or digest(dict(row, compiled=meta)) != signature):
                raise BusinessFailure("BUSINESS-001", f"readPlans[{i}]：请重新编译集合查询")
        if (isinstance(row, dict) and compiled.schemaVersion != "0.2.12"
                and row.get("kind") in ("host-field/1", "pattern-dictionary/1", "movement/1", "facility-dice/1", "match-end/1", "branch/1", "vote/1", "compare/1", "penalty/1", "trade/1", "roles/1")):
            raise BusinessFailure("BUSINESS-001", f"readPlans[{i}]：请使用 0.2.12 工程")
    if compiled.schemaVersion != "0.2.12":
        return
    index = compiled.actionExpansionIndex
    if compiled.semanticVersion != "0.2.12" or not isinstance(index, dict):
        raise BusinessFailure("BUSINESS-001", "组合动作缺少相应版本的执行索引")
    if (compiled.sourceMap or {}).get("actionExpansion/1") != plan_digest(compiled):
        raise BusinessFailure("BUSINESS-001", "组合动作与编译时的事件和权限不一致，请重新编译")
    from ..compiler.pattern_config import DICTIONARY_KIND, validate_compiled_dictionary
    seen = set()
    for row in compiled.readPlans:
        if isinstance(row, dict) and row.get("kind") == DICTIONARY_KIND:
            try:
                validate_compiled_dictionary(row)
                if row["id"] in seen:
                    raise ValueError("重名")
                seen.add(row["id"])
            except ValueError as exc:
                raise BusinessFailure("BUSINESS-001", "牌型字典已更改，请重新编译") from exc
    events = compiled.eventIndex or {}
    by_id = {row["id"]: row for row in compiled.methodBindings}
    for event_id, plan in index.items():
        event = events.get(event_id)
        if not event:
            raise BusinessFailure("BUSINESS-001", f"组合动作缺少对应事件 · {event_id}")
        for segment in ("payment", "result"):
            ids = event["segments"][segment + "InvocationIds"]
            leaves = plan[segment]
            if len(ids) != len(leaves):
                raise BusinessFailure("BUSINESS-001", f"组合动作数量不符 · {event_id}")
            for key, leaf in zip(ids, leaves):
                call = by_id.get(key)
                if (not call or leaf["eventId"] != event_id or leaf["segment"] != segment
                        or call["eventId"] != event_id or call["flowId"] != event["flowId"]
                        or call["methodBinding"]["methodId"] != leaf["methodId"]
                        or call["receiverBinding"] != leaf["receiver"]["value"]
                        or declared_parameters(call) != {
                            name: arg["value"] for name, arg in leaf["arguments"].items()}):
                    raise BusinessFailure("BUSINESS-001", f"组合动作与调用不一致 · {event_id}/{key}")


def permits(runtime, player, event, plan):
    """Check every direct recipient, including leaves used after the payment."""
    state = runtime.state
    if not player or player not in state.players:
        return False

    def allowed(ref):
        key = ref.get("instanceId")
        kind = ref.get("kind")
        if not kind:
            if key in state.regions:
                kind = "region"
            elif key in state.placements:
                kind = "material"
            else:
                return False
        controllers = state.controllers.get((kind, key))
        if controllers is not None and player not in controllers:
            return False
        if kind == "region":
            return key in state.regions and allows_observation(state, state.regions[key], player, "existence")
        if kind == "material":
            placement = state.placements.get(key)
            if not placement or placement.region_id not in state.regions:
                return False
            region = state.regions[placement.region_id]
            return (all(allows_observation(state, region, player, facet)
                        for facet in ("existence", "identity"))
                    and (runtime.visibility is None or runtime.visibility(player, key)))
        return True

    for grant in (plan or {}).get("qualifications", ()):
        ref = grant["receiver"]["value"]
        card = (runtime.compiled.cardIndex or {}).get("instances", {}).get(ref["instanceId"])
        if not card or grant["ownerDefinitionId"] != card["definitionId"] or not allowed(ref):
            return False
    for segment in ("payment", "result"):
        for key in event["segments"].get(segment + "InvocationIds", ()):
            call = runtime._find_invocation(key)
            if not call:
                return False
            receiver = call["receiverBinding"]
            if receiver.get("instanceId") == "$selected":
                selector = next((p["selectors"].get(key) for p in runtime.compiled.readPlans
                                 if isinstance(p, dict) and p.get("kind") == "marker-select/1"), None)
                if not selector:
                    return False
                grant = runtime._find_invocation(selector["grantInvocationId"])
                receiver = selector.get("host") or grant["parameters"]["host"]
                if receiver["kind"] in ("card", "pawn", "site_piece", "die", "map", "marker"):
                    receiver = dict(receiver, kind="material")
            if not allowed(receiver):
                return False
            if runtime.invocation_visibility and not runtime.invocation_visibility(player, call):
                return False
            params = declared_parameters(call)
            method = call["methodBinding"]["methodId"]
            if (not plan and event["segments"].get("paymentInvocationIds") and method not in
                    {"H.TIMER", "H.REGISTER", "H.GRANT", "T.MARKER_COUNT", "T.MARKER_REMOVE", "T.REATTACH", "H.WRITE", "T.FORM", "T.CARD_FLIP", "Z.TRANSFER", "Z.FACE", "Z.QUANTITY", "Z.STOCK", "Z.REMOVE", "F.TRANSITION"}):
                return False
            if method == "M.CREATE_T" and params.get("regionId") and not allowed(
                    {"kind": "region", "instanceId": params["regionId"]}):
                return False
            if method in ("Z.QUANTITY", "Z.STOCK", "T.RECYCLE", "T.PLACE", "T.RELOCATE"):
                target = params.get("target")
                if not isinstance(target, dict) or not allowed({"kind": "region", "instanceId": target.get("region")}):
                    return False
            if method in ("Z.TRANSFER", "Z.FACE"):
                members = params.get("members") if method == "Z.TRANSFER" else [params.get("member")]
                if isinstance(members, dict) and "$wallEnd" in members:
                    # The player acts on a wall, without seeing the drawn identity.
                    wall = state.regions.get(receiver.get("instanceId"))
                    target = params.get("target")
                    if (not wall or not wall.ordered or not wall.members or not isinstance(target, dict)
                            or not allowed({"kind": "region", "instanceId": target.get("region")})):
                        return False
                    continue
                if not isinstance(members, (tuple, list)) or not members or not all(
                        isinstance(target, str) and allowed({"kind": "material", "instanceId": target})
                        for target in members):
                    return False
                if method == "Z.TRANSFER":
                    target = params.get("target")
                    if (not isinstance(target, dict) or not isinstance(target.get("region"), str)
                            or not allowed({"kind": "region", "instanceId": target["region"]})):
                        return False
    return True
