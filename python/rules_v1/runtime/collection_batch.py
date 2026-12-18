"""Freeze row sources once per placement, plan writes against the evolving candidate."""
from dataclasses import replace
from ..compiler.collection_batch import KIND, field_types
from ..domain.errors import BusinessFailure
from .host_fields import fields, read_field


def batches(runtime, context, segment):
    if context is None:
        return []
    pairs = [(q, b["batch"]) for q in getattr(runtime.compiled, "readPlans", ()) or ()
             if isinstance(q, dict) and q.get("kind") == KIND
             for b in q["compiled"]["batchTemplates"]
             if b["batch"]["placement"]["eventId"] == context.event_id
             and b["batch"]["placement"]["segment"] == segment]
    return sorted(pairs, key=lambda pair: (pair[0]["id"], pair[1]["id"]))


def evaluate_graph(runtime, board, query, params, meter, sources):
    from ..query.collection import evaluate
    cards = runtime.compiled.cardIndex or {}
    hosts = fields(runtime.compiled)
    definitions = [{"body": {"cardAttributes": attrs}} for attrs in cards.get("definitions", {}).values()]
    types = field_types(definitions, hosts.values(), set(board.regions))

    def ref(kind, key):
        return dict(kind=kind, instanceId=key, matchId=board.match_id)

    def identity(obj):
        if obj["matchId"] != board.match_id:
            raise ValueError("对象来自另一局")
        return obj["instanceId"]

    def source(spec, _):
        kind = spec["kind"]
        if kind == "participants":
            rows = [dict(playerRef=ref("player", p)) for p in board.participating_players]
        elif kind == "regionMembers":
            zone = board.regions[identity(spec["region"])]
            sources.add(zone.region_id)
            if not zone.ordered and "position" in spec["itemType"].get("fields", {}):
                raise ValueError("位置查询需要有序区域")
            rows = []
            for slot, key in enumerate(zone.members, 1):
                member = board.member_kinds.get(key)
                if member != spec["memberKind"]:
                    raise ValueError("区域成员种类与读取声明不符")
                value = ref(member, key)
                row = {member + "Ref": value, "memberRef": value, "position": slot, "regionRef": spec["region"]}
                definition = cards.get("instances", {}).get(key, {}).get("definitionId") or board.material_instances.get(key)
                if definition:
                    row["definitionRef"] = dict(kind="definition", definitionId=definition)
                rows.append(row)
        elif kind == "attachedMarkers":
            host = identity(spec["host"])
            rows = [dict(markerRef=ref("marker", key), hostRef=spec["host"]) for key, target in
                    sorted(board.attachments.items()) if target == host and board.member_kinds.get(key) == "marker"]
        else:
            anchor = spec["anchor"]
            seq = next(i for i, item in enumerate(runtime.region_records) if item.id == anchor)
            records = (runtime.region_records[max(0, seq-spec["maximum"]):seq] if spec["direction"] == "before"
                       else runtime.region_records[seq+1:seq+1+spec["maximum"]])
            rows = [dict(recordId=r.id, eventId=r.eventId, segment=r.segment) for r in records]
        return [{name: row[name] for name in spec["itemType"]["fields"]} for row in rows]

    def read(obj, name):
        key = identity(obj)
        kind = obj["kind"]
        if kind == "card":
            return board.cardValues[key][name]
        row = next(item for item in hosts.values() if item["target"]["kind"] == kind and
                   item["target"]["instanceId"] == key and item["field"] == name)
        value = read_field(runtime, row["id"], state=board, internal=True)
        if types[kind, name]["type"] == "ref":
            return ref(types[kind, name]["refKind"], value)
        return value

    return evaluate(query, params, source, read, field_type=lambda k, f: types.get((k, f)), meter=meter)


def actions(runtime, calls, context, segment, candidate, journal):
    from .region_segment_execution import RegionMethodCall
    templates = batches(runtime, context, segment)
    if not templates:
        yield from calls
        return
    frozen = {"start": runtime.state}
    prior = {}

    def locked(spec):
        binding = runtime.input_binding or {}
        declaration = runtime._input_declaration(binding.get("flowId"), binding.get("stateId")) or {}
        if (not runtime.input_sealed or declaration.get("id") != spec["roundId"] or
                binding.get("instanceId") != context.source_instance):
            raise ValueError("请先锁定本状态指定输入轮")
        values = runtime.sealed_values
        player = context.actor_id or (next(iter(values)) if len(values) == 1 else None)
        return values[player][spec["field"]]

    def bind(spec, item=None, results=None):
        source = spec["source"]
        if source == "literal":
            return spec["value"]
        if source == "actor":
            if context.actor_id not in runtime.state.players:
                raise ValueError("请从玩家操作提交")
            return dict(kind="player", instanceId=context.actor_id, matchId=runtime.state.match_id)
        if source == "lockedInput":
            return locked(spec)
        if source == "row":
            return item[spec["field"]]
        if source == "query":
            return results[spec["output"]]
        if source == "batchResult":
            column = [r[spec["output"]] for r in prior[spec["batchId"]]]
            return column[spec["rowIndex"]] if "rowIndex" in spec else column
        raise ValueError("无法读取参数")

    def emit(at, anchor=None):
        for query, batch in templates:
            p = batch["placement"]
            if p["at"] != at or p.get("invocationId") != anchor:
                continue
            try:
                params = {k: bind(v) for k, v in batch["bind"].items()}
                for key, typ in query["parameters"].items():
                    if typ["type"] == "ref":
                        obj = params[key]
                        if isinstance(obj, str):
                            obj = dict(instanceId=obj, kind=typ["refKind"])
                        params[key] = {"matchId": runtime.state.match_id, **obj}
                        if params[key]["matchId"] != runtime.state.match_id:
                            raise ValueError("引用来自另一局")
                basis = query["basis"]
                if basis["kind"] == "locked_input":
                    if not runtime.input_sealed or (runtime.input_binding or {}).get("instanceId") != context.source_instance:
                        raise ValueError("读取输入前须锁定当前轮")
                elif basis["kind"] not in ("plan_state", "committed_state"):
                    raise ValueError("该事件缺少相应快照")
                board = frozen[basis.get("invocationId", "start")]
                meter = {}
                sources = set()
                values = evaluate_graph(runtime, board, query, params, meter, sources)
                rows = values[batch["input"]]
                if "guardOutput" in batch and not values[batch["guardOutput"]]:
                    raise ValueError("未满足批量前提，本段未提交")
                for limit, used in (("batchRows", len(rows)), ("operations", meter["operations"] + len(rows))):
                    permitted = query["limits"][limit]
                    if used > permitted:
                        raise ValueError(f"批量操作超限 · {limit} {used} > {permitted}")
                actual = []
                for i, item in enumerate(rows):
                    receiver = bind(batch["receiver"], item)
                    key, kind = receiver["instanceId"], receiver["kind"]
                    if receiver["matchId"] != board.match_id:
                        raise ValueError("接收者来自另一局")
                    current = candidate()
                    controllers = current.controllers.get(("material" if kind == "card" else kind, key))
                    if context.actor_id and controllers is not None and context.actor_id not in controllers:
                        raise ValueError("此玩家无法操作目标")
                    args = {n: bind(v, item, values) for n, v in batch["arguments"].items()}
                    if isinstance(args.get("value"), dict) and "instanceId" in args["value"]:
                        args["value"] = args["value"]["instanceId"]
                    yield RegionMethodCall(batch["methodId"], key, args,
                        f'{context.item_id}/{segment}/{batch["id"]}/{i}', None if kind == "card" else kind)
                    actual.append({k: receiver for k in batch["outputs"]})
                prior[batch["id"]] = actual
                shown = []
                for disclose in query.get("disclosures", ()):
                    if disclose["batchId"] == batch["id"] and ("when" not in disclose or values[disclose["when"]]):
                        shown.append(dict(id=disclose["id"], group=disclose["audience"]["declarationId"],
                            fields={key: params[v["name"]] if v["source"] == "parameter" else values[v["output"]]
                                    for key,v in disclose["fields"].items()}))
                journal.append(dict(itemId=context.item_id, segment=segment, eventId=context.event_id,
                    queryId=query["id"], batchId=batch["id"], revision=runtime.revision,
                    operations=meter["operations"]+len(rows), outputs=actual, regions=sorted(sources), disclosures=shown))
            except (ValueError, LookupError, TypeError, StopIteration, AttributeError) as exc:
                raise BusinessFailure("BUSINESS-001", f'{query["id"]}/{batch["id"]} · {exc}') from exc

    yield from emit("start")
    for call in calls:
        yield call
        frozen[call.invocation_id] = candidate()
        yield from emit("afterInvocation", call.invocation_id)
    yield from emit("end")
