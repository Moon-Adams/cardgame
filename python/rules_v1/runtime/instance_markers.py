"""Plan marker mutations on a candidate MatchState and share the host clock."""
from copy import deepcopy
from dataclasses import replace
import json

from ..compiler.host_fields import FieldError
from ..compiler.instance_markers import KIND, METHODS, SELECT_KIND, check, marker_params
from ..domain import attach, region
from ..domain.errors import BusinessFailure
from ..domain.runtime_registration import create_runtime_material
from . import host_lifecycle as lifecycle


def _fail(message):
    raise BusinessFailure("BUSINESS-001", message)


def _check(schema, value):
    try:
        check(schema, value, "")
    except FieldError as error:
        _fail(str(error))


def _plans(runtime, kind):
    return next((p for p in runtime.compiled.readPlans if isinstance(p, dict) and p.get("kind") == kind), {})


def _rules(runtime):
    return {p["rule"]["definitionId"]: p for p in _plans(runtime, KIND).get("rules", ())}


def handles(runtime, call):
    return call.method_id in METHODS and bool(_plans(runtime, KIND))


def _data(board):
    return {**dict(active={}, byHost={}, ended={}, changes=[], receipts={}, results=[]),
            **deepcopy(board.marker_data)}


def _slots(board):
    return deepcopy(board.host_slots) or dict(
        now=0, until=0, timers=[], registers=[], rounds=[], releases=[], records=[], pending=[])


def _ref(board, kind, instance):
    return dict(matchId=board.match_id, kind=kind, instanceId=instance)


def _local_ref(board, value, schema="AttachmentTarget"):
    _check(schema, value)
    if value["matchId"] not in (board.match_id, "$match"):
        _fail("引用必须属于当前对局")
    instance = value["instanceId"]
    if value["kind"] == "match" and instance == "$match":
        instance = board.match_id
    return _ref(board, value["kind"], instance)


def _live_host(runtime, board, ref):
    kind, identifier = ref["kind"], ref["instanceId"]
    if kind == "match":
        return identifier == board.match_id
    if kind == "player":
        return identifier in board.players
    if kind == "region":
        return identifier in board.regions
    if kind in ("flow", "real_state"):
        lookup = (runtime.flow_execution_id if kind == "flow" else runtime.flow_instance)
        return any(runtime.is_active_flow(flow) and lookup(flow) == identifier
                   for flow in runtime.flow_states)
    return (board.member_kinds.get(identifier) == kind
            or kind == "card" and identifier in board.cardValues)


def _canonical_host(runtime, board, raw):
    host = _local_ref(board, raw)
    identifier = host["instanceId"]
    if host["kind"] == "flow" and identifier in runtime.flow_states:
        active = runtime.flow_execution_id(identifier)
        if active:
            return dict(host, instanceId=active)
    if host["kind"] == "real_state":
        active = [runtime.flow_instance(flow) for flow, state in runtime.flow_states.items()
                  if state == identifier and runtime.is_active_flow(flow)]
        if len(active) == 1 and active[0]:
            return dict(host, instanceId=active[0])
    return host


def _host(runtime, board, raw, config):
    ref = _canonical_host(runtime, board, raw)
    if ref["kind"] not in config["attachmentKinds"] or not _live_host(runtime, board, ref):
        _fail("宿主当前不可用，或此类对象不能附加该标记")
    return ref


def _source(runtime, board, call):
    kind, instance = call.receiver_kind, call.receiver_id
    if kind == "material":
        kind = board.member_kinds.get(instance) or ("card" if instance in board.cardValues else None)
    if kind == "match" and instance == "$match":
        instance = board.match_id
    if kind == "flow":
        instance = runtime.flow_execution_id(instance)
    if not kind or not instance or not _live_host(runtime, board, _ref(board, kind, instance)):
        _fail("授予动作的接收者当前不可用")
    return _ref(board, kind, instance)


def _cause(runtime, board, call, context):
    occurrence = getattr(context, "occurrence_id", None) or getattr(context, "item_id", None)
    cause = {"occurrenceId": occurrence, "nodeId": call.invocation_id}
    receiver = _source(runtime, board, call) if call.method_id == "H.GRANT" else None
    source = getattr(context, "source_ref", None)
    if source is not None:
        cause["sourceRef"] = _local_ref(board, source)
    elif receiver is not None:
        cause["sourceRef"] = receiver
    _check("Cause", cause)
    return cause


def _key(host, definition_id):
    return json.dumps([host["kind"], host["instanceId"], definition_id], ensure_ascii=False,
                      separators=(",", ":"))


def _add_index(data, row):
    key = _key(row["host"], row["definitionId"])
    data["byHost"].setdefault(key, []).append(row["markerRef"]["instanceId"])
    data["byHost"][key].sort()


def _remove_index(data, row):
    key = _key(row["host"], row["definitionId"])
    data["byHost"][key].remove(row["markerRef"]["instanceId"])
    if not data["byHost"][key]:
        del data["byHost"][key]


def _change(data, cause, operation, previous, current, **extra):
    row = dict(operation=operation, previous=previous, current=current, **extra)
    data["changes"].append({"cause": cause, "change": row})
    return row


def active_markers(board, host=None, definition_id=None):
    """Return live rows for trusted rules. Apply visibility before displaying them."""
    if host is not None:
        host = _local_ref(board, host)
    if host is not None and definition_id is not None:
        ids = board.marker_data.get("byHost", {}).get(_key(host, definition_id), ())
        rows = (board.marker_data["active"][marker] for marker in ids)
    else:
        rows = board.marker_data.get("active", {}).values()
    return deepcopy(sorted((row for row in rows if (host is None or row["host"] == host)
                            and (definition_id is None or row["definitionId"] == definition_id)),
                           key=lambda row: row["markerRef"]["instanceId"]))


def selector_matches(runtime, board, selector):
    host = _canonical_host(runtime, board, selector["host"]) if "host" in selector else None
    return [row for row in active_markers(board, host)
            if row["grantedBy"]["nodeId"] == selector["grantInvocationId"]]


def resolve_marker_call(runtime, board, call, context=None):
    """Resolve an authored selector to exactly one actual live marker."""
    if call.method_id not in ("T.MARKER_COUNT", "T.MARKER_REMOVE", "T.REATTACH"):
        return call
    if call.receiver_id != "$selected":
        return call
    selector = _plans(runtime, SELECT_KIND).get("selectors", {}).get(call.invocation_id)
    if selector is None:
        _fail("缺少已编译的标记实例选择")
    matches = selector_matches(runtime, board, selector)
    if len(matches) != 1:
        _fail("该授予来源必须恰好匹配一个有效标记实例")
    ref = matches[0]["markerRef"]
    params = call.params
    if call.method_id == "T.MARKER_COUNT":
        placeholder = dict(ref, instanceId="$selected")
        if _local_ref(board, params.get("markerRef"), "MarkerRef") != placeholder:
            _fail("计次引用与占位接收者不一致")
        params = {**params, "markerRef": ref}
    return replace(call, receiver_id=ref["instanceId"], params=params)


def _attachment(board, member, host):
    identifier = host["instanceId"]
    # The common attachment graph uses raw member IDs. Reject an ambiguous non-material host
    # before projecting this edge into the shared position and capacity representation.
    if host["kind"] in ("match", "player", "region", "flow", "real_state") and (
            identifier in board.member_kinds or identifier in board.cardValues):
        _fail("宿主编号与物料实例重复，无法登记附着")
    relations = attach.reattach(board.attachments, member, identifier)
    for target in board.regions.values():
        if not target.include_attached_capacity:
            continue
        limit = target.capacities.get("members")
        if limit is not None and region.capacity_member_count(target, relations) > limit:
            _fail(f"区域 {target.region_id} 的物料及附着件超过成员容量 {limit}")
        region.check_region_contents(target, attachments=relations)
    return replace(board, attachments=relations)


def _timer(slots, board, marker, spec):
    row = dict(markerExpiry=True, target=None, hostRef=_ref(board, "material", marker), timerId=spec["timerId"],
               generation=1, schedule=0, output="empty", service={"kind": "none"})
    lifecycle._schedule(slots, row, "running", spec["duration"])
    slots["timers"].append(row)
    lifecycle._record(slots, "start", **lifecycle.notice(row))
    return lifecycle.notice(row)


def _new_row(board, data, marker, host, config, params, cause):
    spec = config["rule"]
    slots = _slots(board)
    expiry = _timer(slots, board, marker, spec["timer"]) if "timer" in spec else None
    row = dict(markerRef=_ref(board, "marker", marker), definitionId=spec["definitionId"], host=host,
               grantedBy=cause, params=params, remaining=config["defaultUses"], expiry=expiry)
    data["active"][marker] = row
    _add_index(data, row)
    _change(data, cause, "grant", None, row)
    return replace(board, marker_data=data, host_slots=slots if expiry is not None else board.host_slots)


def initialize_markers(runtime, board):
    """Use existing opening attachment IDs and initialize the logical clock."""
    rules = _rules(runtime)
    if not rules or board.marker_data.get("initialized"):
        return board
    data = _data(board)
    data["initialized"] = True
    board = replace(board, marker_data=data, host_slots=_slots(board))
    for marker, child_of in sorted(board.attachments.items()):
        definition = board.material_instances.get(marker)
        config = rules.get(definition)
        if config is None or board.member_kinds.get(marker) != "marker" or marker in data["active"]:
            continue
        kind = board.member_kinds.get(child_of)
        if kind is None:
            kind = "card" if child_of in board.cardValues else "region" if child_of in board.regions else None
        if kind is None:
            _fail("开局标记的附着宿主不存在")
        host = _host(runtime, board, _ref(board, kind, child_of), config)
        if config["rule"]["repeat"] != "multiple" and data["byHost"].get(_key(host, definition)):
            _fail("开局有不允许并存的同类标记")
        cause = {"occurrenceId": "$setup", "nodeId": marker}
        board = _new_row(board, data, marker, host, config, deepcopy(config["rule"]["defaults"]), cause)
    return board


def _remember(board, data, cause, ref):
    data["results"].append({"cause": cause, "markerRef": ref})
    return replace(board, marker_data=data)


def marker_result(board, occurrence_id, node_id):
    """Find the marker returned by a grant, including a keep-policy grant."""
    for result in reversed(board.marker_data.get("results", ())):
        cause = result["cause"]
        if (cause["occurrenceId"], cause["nodeId"]) == (occurrence_id, node_id):
            return deepcopy(result["markerRef"])
    return None


def _grant(runtime, board, params, cause):
    config = _rules(runtime).get(params["markerDef"])
    if config is None:
        _fail("找不到已编译的标记规则")
    spec = config["rule"]
    host = _host(runtime, board, params["host"], config)
    try:
        merged = marker_params(spec["defaults"], params["params"], "/params")
    except FieldError as error:
        _fail(str(error))
    data = _data(board)
    prior = data["byHost"].get(_key(host, spec["definitionId"]), ())
    if prior and spec["repeat"] == "keep":
        return _remember(board, data, cause, data["active"][prior[0]]["markerRef"])
    if prior and spec["repeat"] == "replace":
        for marker in prior:
            board = _end(runtime, board, data["active"][marker]["markerRef"], cause, "replaced")
        data = _data(board)
    candidate = create_runtime_material(board, spec["definitionId"], "marker", None)
    identifier = f"runtime-{candidate.next_instance_number - 1}"
    if identifier in data["ended"]:
        _fail("标记实例编号不可复用")
    board = _new_row(_attachment(candidate, identifier, host), data, identifier, host, config, merged, cause)
    return _remember(board, data, cause, _ref(board, "marker", identifier))


def _cancel_slots(slots, marker_host):
    timers, registers = [], []
    for timer in list(slots["timers"]):
        if timer["hostRef"] != marker_host:
            continue
        if timer["status"] not in ("expired", "cancelled"):
            lifecycle._schedule(slots, timer, "cancelled", 0)
            stamp = lifecycle.notice(timer)
            lifecycle._record(slots, "cancel", **stamp)
            timers.append(dict(stamp, status="cancelled", remaining=0, startedAt=timer["startedAt"]))
        slots["timers"].remove(timer)
    for row in list(slots["registers"]):
        if row["hostRef"] == marker_host:
            release = lifecycle._release(slots, row, "end")
            if release["reason"] == "end":
                registers.append(release)
            slots["registers"].remove(row)
    return timers, registers


def _end_one(runtime, board, data, slots, marker, cause, reason, *, remaining_after=None, notice=None):
    row = data["active"].pop(marker)
    _remove_index(data, row)
    marker_host = _ref(board, "material", marker)
    timers, registers = _cancel_slots(slots, marker_host)
    end = dict(reason=reason, cancelledTimers=timers, releases=registers)
    if notice is not None:
        end["notice"] = notice
    spec = _rules(runtime)[row["definitionId"]]["rule"]
    if "endAction" in spec:
        action = spec["endAction"]
        lifecycle._emit(slots, {"hostRef": marker_host}, action["eventId"],
                        {"marker": row, "reason": reason})
        work = slots["pending"][-1]
        work["required"] = action["required"]
        end["endWorkId"] = work["id"]
    if remaining_after is None:
        change = _change(data, cause, "end", row, None, end=end)
    else:
        change = _change(data, cause, "consume", row, None, end=end,
                         remainingBefore=row["remaining"], remainingAfter=remaining_after)
    data["ended"][marker] = change


def _depth(attachments, member):
    return len(attach.attachment_chain(attachments, member))


def _descendants(board, root):
    identifier = root["instanceId"]
    live = board.marker_data["active"]
    descendants = []
    material_root = root["kind"] not in ("match", "player", "region", "flow", "real_state")
    for marker in attach.attachment_closure(board.attachments, identifier):
        chain = attach.attachment_chain(board.attachments, marker)
        # Use the edge immediately below the root, even if the root has its own host.
        direct = live.get(chain[chain.index(identifier) - 1])
        belongs = material_root if direct is None else direct["host"] == root
        if belongs:
            if marker not in live or direct is None:
                _fail("附着后代尚未登记为可结束的标记实例")
            descendants.append(marker)
    return descendants


def _cleanup(board, data, slots, ids):
    if any(child not in ids and host in ids for child, host in board.attachments.items()):
        _fail("附着后代未共同结束，无法完成宿主销毁")
    if any(getattr(board.placements.get(identifier), "region_id", None) is not None for identifier in ids):
        _fail("无法结束仍被直接摆放的附着实例")
    return replace(board, marker_data=data, host_slots=slots,
                   attachments={k: v for k, v in board.attachments.items() if k not in ids},
                   placements={k: v for k, v in board.placements.items() if k not in ids},
                   material_instances={k: v for k, v in board.material_instances.items() if k not in ids},
                   member_kinds={k: v for k, v in board.member_kinds.items() if k not in ids},
                   owners={k: v for k, v in board.owners.items() if k[0] != "material" or k[1] not in ids},
                   controllers={k: v for k, v in board.controllers.items()
                                if k[0] != "material" or k[1] not in ids})


def _end(runtime, board, root, cause, reason, *, remaining_after=None, notice=None):
    data = _data(board)
    if not data["active"]:
        return board
    marker = root["instanceId"]
    descendants = _descendants(board, root)
    includes_root = root["kind"] == "marker" and marker in data["active"]
    if not descendants and not includes_root:
        return board
    slots = _slots(board)
    for identifier in sorted(descendants, key=lambda m: (-_depth(board.attachments, m), m)):
        _end_one(runtime, board, data, slots, identifier, cause, "ancestorEnded")
    if includes_root:
        _end_one(runtime, board, data, slots, marker, cause, reason,
                 remaining_after=remaining_after, notice=notice)
        descendants.append(marker)
    return _cleanup(board, data, slots, set(descendants))


def end_host(runtime, board, host_ref, cause):
    """Return a marker cleanup candidate for an ending host."""
    _check("Cause", cause)
    host = _canonical_host(runtime, board, host_ref)
    return _end(runtime, board, host, deepcopy(cause), "removed")


def end_all(runtime, board, cause):
    """Close every live marker in depth and stable ID order."""
    if not board.marker_data.get("active"):
        return board
    _check("Cause", cause)
    data, slots = _data(board), _slots(board)
    ids = sorted(data["active"], key=lambda m: (-_depth(board.attachments, m), m))
    for marker in ids:
        _end_one(runtime, board, data, slots, marker, deepcopy(cause), "matchEnded")
    return _cleanup(board, data, slots, set(ids))


def ended_change(board, marker_ref):
    ref = _local_ref(board, marker_ref, "MarkerRef")
    return deepcopy(board.marker_data.get("ended", {}).get(ref["instanceId"]))


def due_receipt(board, notice):
    """Find a previous deadline result only for the original complete notice."""
    if not isinstance(notice, dict) or not isinstance(notice.get("hostRef"), dict):
        return None
    result = board.marker_data.get("ended", {}).get(notice["hostRef"].get("instanceId"))
    if result and result["end"].get("notice") == notice:
        return deepcopy(result)
    return None


def expire_markers(runtime, board, notices):
    """Apply the current clock round to its live markers in deepest-first order."""
    live = board.marker_data.get("active", {})
    if not live:
        return board
    completed = [lifecycle.notice(timer) for timer in board.host_slots.get("timers", ())
                 if timer.get("markerExpiry") and timer["status"] == "expired"]
    now = board.host_slots["now"]
    due = {}
    for notice in notices:
        if notice not in completed or notice["deadline"] != now:
            continue
        marker = notice["hostRef"]["instanceId"]
        if marker in live and live[marker]["expiry"] == notice:
            due[marker] = notice
    for marker in sorted(due, key=lambda m: (-_depth(board.attachments, m), m)):
        notice = due[marker]
        cause = {"occurrenceId": f"marker-deadline-{marker}-{notice['generation']}-{notice['schedule']}",
                 "nodeId": notice["timerId"]}
        board = _end(runtime, board, live[marker]["markerRef"], cause, "deadline", notice=notice)
    return board


def _count(runtime, board, data, row, config, call, cause):
    params = call.params
    ref = _local_ref(board, params["markerRef"], "MarkerRef")
    if ref != row["markerRef"]:
        _fail("计次引用与接收者必须为同一活动标记")
    before, amount = row["remaining"], params["count"]
    if type(amount) is not int:
        _fail("标记次数必须为整数")
    operation = params.get("operation", "consume")
    if before is None:
        _fail("该标记的定义不计次")
    if operation == "consume":
        after = before - amount
        if after < 0:
            _fail("标记剩余次数不足")
        if after == 0 and config["rule"]["endOnExhaustion"]:
            return _end(runtime, board, ref, cause, "depleted", remaining_after=after)
    else:
        limit = config["rule"].get("maxUses")
        after = before + amount
        if limit is None or after > limit:
            _fail("定义未开放补充或补充超过上限")
    updated = dict(row, remaining=after)
    data["active"][call.receiver_id] = updated
    _change(data, cause, operation, row, updated, remainingBefore=before, remainingAfter=after)
    return replace(board, marker_data=data)


def _reattach(runtime, board, data, row, config, call, cause):
    host = _host(runtime, board, call.params["host"], config)
    if host == row["host"]:
        return board
    spec = config["rule"]
    existing = data["byHost"].get(_key(host, row["definitionId"]), ())
    if existing and spec["repeat"] != "multiple":
        _fail("改挂目标已有同类标记，定义不允许并存")
    candidate = _attachment(board, call.receiver_id, host)
    updated = dict(row, host=host)
    _remove_index(data, row)
    _add_index(data, updated)
    data["active"][call.receiver_id] = updated
    _change(data, cause, "reattach", row, updated)
    return replace(candidate, marker_data=data)


def plan_marker(runtime, board, call, context):
    """Plan the next trusted event call. Failure leaves the segment candidate unpublished."""
    if not handles(runtime, call):
        _fail("该动作需要已编译的实例标记规则")
    call = resolve_marker_call(runtime, board, call, context)
    schema = METHODS[call.method_id]
    if schema is not None:
        _check(schema, call.params)
    elif call.params != {}:
        _fail("标记移除使用实际实例接收者")
    cause = _cause(runtime, board, call, context)
    if call.method_id == "H.GRANT":
        return _grant(runtime, board, call.params, cause)
    if call.receiver_kind != "material":
        _fail("请选择标记物料实例接收者")
    data = _data(board)
    row = data["active"].get(call.receiver_id)
    if row is None:
        if call.method_id == "T.MARKER_REMOVE" and call.receiver_id in data["ended"]:
            return board
        _fail("标记实例已结束或不存在")
    config = _rules(runtime)[row["definitionId"]]
    if call.method_id == "T.MARKER_COUNT":
        return _count(runtime, board, data, row, config, call, cause)
    if call.method_id == "T.REATTACH":
        return _reattach(runtime, board, data, row, config, call, cause)
    return _end(runtime, board, row["markerRef"], cause, "removed")


def record_segment(board, before, segment_id, attempt_id):
    """Freeze this segment's marker changes using the enclosing store's identities."""
    existing = segment_receipt(board, segment_id)
    if existing:
        return board
    changes = board.marker_data.get("changes", ())[len(before.marker_data.get("changes", ())):]
    if not changes and len(board.marker_data.get("results", ())) == len(before.marker_data.get("results", ())):
        return board
    receipt = dict(receiptId=segment_id, matchId=board.match_id, segmentId=segment_id,
                   attemptId=attempt_id, changes=deepcopy(list(changes)))
    _check("SegmentReceipt", receipt)
    data = _data(board)
    data.setdefault("receiptOrder", list(data["receipts"])).append(segment_id)
    data["receipts"][segment_id] = receipt
    return replace(board, marker_data=data)


def segment_receipt(board, segment_id):
    return deepcopy(board.marker_data.get("receipts", {}).get(segment_id))


def destroy_card(runtime, board, call, context):
    """End descendants in current tree order, then remove this card from the board."""
    card = call.receiver_id
    if (not context or call.params or call.receiver_kind != "material" or card not in board.cardValues
            or board.member_kinds.get(card, "card") != "card"):
        _fail("请选择仍在局内的卡牌实例")
    cause = dict(occurrenceId=context.item_id, nodeId=call.invocation_id)
    if board.marker_data.get("active"):
        board = end_host(runtime, board, _ref(board, "card", card), cause)
    if card in board.attachments.values():
        _fail("请为附着标记设置结束规则")
    placement = board.placements.get(card)
    if placement and placement.region_id is not None:
        from ..domain.match import _with_members
        region = board.region(placement.region_id)
        if card not in region.members:
            _fail("卡牌位置已改变")
        members = tuple(i for i in region.members if i != card)
        remaining = _with_members(board, region, members, "members")
        board = board.with_region(replace(remaining, order_version=region.order_version + 1))
    def remaining_rows(rows):
        return {i:v for i,v in rows.items() if i != card}
    return replace(board, cardValues=remaining_rows(board.cardValues), cardForms=remaining_rows(board.cardForms),
        member_kinds=remaining_rows(board.member_kinds), material_instances=remaining_rows(board.material_instances),
        placements=remaining_rows(board.placements), owners={k:v for k,v in board.owners.items() if k != ("material",card)},
        controllers={k:v for k,v in board.controllers.items() if k != ("material",card)},
        reserved_instance_ids=tuple(dict.fromkeys((*board.reserved_instance_ids, card))))
