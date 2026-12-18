"""Suspend a real work item before its payment. Preserve the same port and queue."""
from copy import deepcopy
from dataclasses import replace

from ..domain.errors import BusinessFailure
from .host_runtime import HostLifecycle
from .host_lifecycle import synchronize
from .notices import NoticeMailbox
from .response_priority import adjudicate


def fail(reason):
    raise BusinessFailure("BUSINESS-001", reason)


def rule(rt, event):
    return next((p["rules"].get(event) for p in getattr(rt.compiled, "readPlans", ()) or ()
                 if isinstance(p, dict) and p.get("kind") == "response/1"), None)


def pending(rt):
    return getattr(rt, "responses", {}).get("current")


def ready(row, players):
    needed = {"all": len(players), "first": 1}.get(row.get("mode", "all"), row.get("required", 1))
    return sum(p in row["answers"] for p in players) >= min(needed, len(players))


def view(rt):
    row = deepcopy(pending(rt))
    if row:
        row["players"] = [p for p in row["players"] if rt.state.participation.get(p, "playing") == "playing"]
        row["ready"] = ready(row, row["players"])
    return dict(current=row, history=deepcopy(rt.responses.get("history", [])))


def should_pause(port):
    rt = port.runtime
    if pending(rt):
        return any(key in pending(rt)["saved"] for key in port.queue.pending)
    if not getattr(rt, "responses", None) and not any(isinstance(p, dict) and p.get("kind") == "response/1" for p in getattr(getattr(rt,"compiled",None),"readPlans",()) or ()):
        return False
    if not port.queue.pending or port.queue.active or not getattr(rt, "compiled", None):
        return False
    item = port.item(port.queue.pending[0])
    if not item or not rule(rt, item.plan.event_id):
        return False
    if rule(rt, item.plan.event_id).get("timing") == "after":
        return False
    return item.instance_id not in rt.responses.get("released", {}) and not port._check_item(item)


def suspend(port):
    rt = port.runtime
    if not should_pause(port) or pending(rt):
        return
    item = port.item(port.queue.pending[0])
    spec = rule(rt, item.plan.event_id)
    start(rt, spec, item.plan.flow_id, item.source_instance, item.instance_id, port.queue.pending)
    rt.revision += 1


def start(rt, spec, parent, source, key, saved):
    if pending(rt):
        fail("当前响应尚未结束")
    players = [p for p in spec["players"] if rt.state.participation.get(p, "playing") == "playing"]
    base = HostLifecycle(rt.state.match_id, instance_id=source).suspend(key)
    window = dict(windowId=f"response:{key}", ruleId=spec["id"], eventId=spec["eventId"],
                  itemId=key, parent=parent, sourceInstance=source,
                  players=players, options=deepcopy(spec["options"]), phase="collect", answers={},
                  child=spec["childFlowId"], onExit=spec["onExit"], saved=list(saved),
                  notice=NoticeMailbox().post(base.notices[-1]).to_payload())
    child = rt.apply_flow_control("F.START_CHILD", window["parent"], source,
                                  dict(childFlow=window["child"], params={"window": window["windowId"]}))
    window["childInstance"] = child["targetInstance"]
    if spec.get("nextState"):
        window["nextState"] = spec["nextState"]
    window.update(timing=spec.get("timing", "before"), mode=spec.get("mode","all"),
                  required=spec.get("required", 1))
    rt.responses = {**rt.responses, "current": window}
    synchronize(rt)
    if "deadlineTimerId" in spec:
        window["deadlineTimerId"] = spec["deadlineTimerId"]
    return dict(flow=parent, sourceInstance=source, methodId="F.SUSPEND",
                child=window["child"], targetInstance=window["childInstance"])


def after_clock(session, notices):
    row = pending(session.runtime)
    if not row or row["phase"] != "collect" or not row.get("deadlineTimerId"):
        return
    if any(n["hostRef"]["instanceId"] == row["childInstance"] and
           n["timerId"] == row["deadlineTimerId"] for n in notices):
        row["timeout"] = [p for p in row["players"] if p not in row["answers"]]
        row["answers"].update(dict.fromkeys(row["timeout"], ""))
        command(session, "resolve", dict(windowId=row["windowId"]))


def finish(session, current, outcome):
    rt = session.runtime
    parent = current["parent"]
    original = current["sourceInstance"]
    notice = NoticeMailbox.from_payload(current["notice"])
    [(index, sent)] = notice.pending()
    if sent.instance_id != original or sent.reason != current["itemId"]:
        fail("响应没有对应的原事项")
    same = original == rt.flow_instance(parent)
    rt.apply_flow_control("F.FINISH", current["child"], current["childInstance"], {})
    if same:
        host = HostLifecycle(rt.state.match_id, lifecycle="suspended", instance_id=original).resume()
        current["resumed"] = host.instance_id
        current["notice"] = notice.deliver(index).to_payload()
        next_state = current.get("nextState")
        if next_state:
            current["continuedInstance"] = rt.enter_state(parent, next_state)
    else:
        current["exitDelivery"] = current["onExit"]
        outcome = "expired"
        if current["onExit"] == "global":
            rt.responses.setdefault("global", []).append(dict(windowId=current["windowId"], reason="parentExit"))
    queue = session.port.queue.pending
    saved = [k for k in current["saved"] if k in queue]
    queue[:] = saved + [k for k in queue if k not in saved]
    current.update(phase="closed", outcome=outcome)
    rt.responses.setdefault("released", {})[current["itemId"]] = outcome
    rt.responses.setdefault("history", []).append(current)
    rt.responses["current"] = None
    rt.revision += 1
    synchronize(rt)
    if session.schedule and session.schedule.phase == "response":
        session.schedule.phase, session.schedule.stop_reason = "ready", None
        session.schedule.next_position = {"kind":"execute", "id":current["itemId"]}


def command(session, op, args):
    rt = session.runtime
    if op == "view":
        return view(rt)
    row = pending(rt)
    if not row or row["windowId"] != args.get("windowId") or rt.flow_instance(row["child"]) != row["childInstance"]:
        fail("该响应窗口已结束，请刷新")
    if rt.flow_instance(row["parent"]) != row["sourceInstance"]:
        finish(session, row, "expired")
        return view(rt)
    if op == "recover" and row["phase"] == "failed":
        row["recovered"] = True
        finish(session, row, "resume")
        return view(rt)
    if row["phase"] != "collect":
        fail("响应执行失败，请恢复原事项")
    choices = {c["eventId"]: c for c in row["options"]}
    players = [p for p in row["players"] if rt.state.participation.get(p, "playing") == "playing"]
    if op == "submit":
        if ready(row, players):
            fail("已收齐响应，请裁决")
        player, key = args.get("player"), args.get("eventId")
        if (player not in row["players"] or player in row["answers"] or not isinstance(key, str)
                or (key and key not in choices) or rt.state.participation.get(player, "playing") != "playing"):
            fail("请用尚未提交的有效席位选择响应或放弃")
        row["answers"][player] = key
        rt.revision += 1
        return view(rt)
    if op != "resolve":
        fail("请选择响应操作")
    if not ready(row, players):
        fail("还有玩家没有选择响应或放弃")
    priorities = {p: choices[row["answers"][p]]["priority"] for p in players if row["answers"].get(p)}
    result = adjudicate(list(priorities), priorities)
    row["order"] = list(result.order)
    row["winner"] = next((p for p in players if p in result.tied), None)
    outcome = "resume"
    if row["winner"]:
        from .region_event_debug import RegionEventItem, RegionEventDebugPort
        from .saved_region_event_plan import build_saved_region_event_plan
        key = row["answers"][row["winner"]]
        from .expanded_actions import permits
        event = rt.compiled.eventIndex[key]
        if not permits(rt, row["winner"], event, {"qualifications": []}):
            row.update(phase="failed", error="获选玩家无权执行响应，请检查目标的控制权和可见范围")
            rt.revision += 1
            return view(rt)
        plan = build_saved_region_event_plan(rt.compiled, key, allow_no_transition=True)
        item = RegionEventItem(row["windowId"], rt.state.match_id, row["childInstance"], plan, actor_id=row["winner"])
        trace = RegionEventDebugPort.attach(rt, [item]).step()
        session.port.trace.append(trace)
        row["responseItem"] = trace.instance_id
        row["status"] = trace.segment_status
        if trace.phase != "completed":
            row["phase"] = "failed"
            row["error"] = str(trace.diagnostic or trace.segment_status)
            return view(rt)
        if choices[key].get("nextState"):
            row["nextState"] = choices[key]["nextState"]
        outcome = choices[key]["outcome"]
    finish(session, row, outcome)
    return view(rt)


def resumed_request(rt, request, key):
    """Keep the admitted request unchanged; recheck its live permissions on the resumed revision."""
    outcome = getattr(rt, "responses", {}).get("released", {}).get(key)
    if outcome == "resume":
        return replace(request, inputVersion=rt.revision, viewGeneration=rt.revision)
    return request
