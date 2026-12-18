"""Finite M.END work. Only the current uncommitted result is recoverable."""
from copy import deepcopy
from dataclasses import replace

from ..domain.errors import BusinessFailure
from . import host_end, host_fields
from .region_occurrence import RegionRecordContext, build_commit_record, global_targets


def _fail(message):
    raise BusinessFailure("BUSINESS-001", message)


def rules(runtime):
    return (p for p in getattr(getattr(runtime, "compiled", None), "readPlans", ()) or ()
            if isinstance(p, dict) and p.get("kind") == "match-end/1")


def begin(runtime, call, context):
    rule = next((r for r in rules(runtime) if r["endInvocationId"] == call.invocation_id), None)
    host = runtime.host
    if not rule:
        runtime.host = host_end.finish_match(host, steps=(f"invocation:{call.invocation_id}",)).host
        runtime.state = replace(runtime.state, lifecycle="ended")
        return
    if not context or rule["sourceEventId"] != context.event_id:
        _fail("请通过指定的结束事件启动终结工作")
    ledger = host.escrow
    released = []
    for kind in sorted({row.kind for row in ledger.entries.values()}):
        ledger, entries = ledger.release_kind(kind)
        released.extend(sorted(e.escrow_id for e in entries))
    steps = [dict(s, status="pending", attempts=0, error="") for s in rule["steps"]]
    runtime.host = replace(host, lifecycle=host.lifecycle.end(), escrow=ledger,
                           termination=host.termination.begin([s["id"] for s in steps]))
    data = dict(id=rule["id"], reason=rule["reason"], endInvocationId=call.invocation_id,
                occurrenceId=context.item_id, sourceEventId=context.event_id, released=released,
                steps=steps, sealed=False, currentStepId=steps[0]["id"], results=[])
    runtime.state = replace(runtime.state, lifecycle="ended", ending=data)


def _execute(rt, rule, step, event_id):
    from .region_event_plan import _resolve_call
    from .region_segment_execution import _plan_all
    plan = rule["work"][event_id]
    flow = plan["flowId"]
    data = rt.state.ending
    context = RegionRecordContext(rt.state.match_id, rt.compiled.authorDigest,
        data["occurrenceId"] + "/end/" + step["id"], event_id, flow, rt.flow_instance(flow) or data["occurrenceId"])
    calls = [_resolve_call(rt.compiled, key, event_id, flow) for key in plan["calls"]]
    if any(c.method_id not in ("H.WRITE", "Z.TRANSFER") for c in calls):
        _fail("终结步骤仅可使用已有对象")
    board, changes, _ = _plan_all(rt, calls, context)
    record = build_commit_record(context, targets=global_targets(rt), seq=rt.region_record_seq + 1,
        segment="result", before_revision=rt.revision, after_revision=rt.revision + 1,
        calls=[{"methodId": c.method_id} for c, _, _ in changes], before_state=rt.state, after_state=board,
        control={"endRule":rule["id"], "stepId":step["id"]})
    return board, record


def command(session, op, args):
    rt = session.runtime
    info = deepcopy(rt.state.ending)
    if op == "view":
        return info
    if not info or op not in ("advance", "recover", "seal"):
        _fail("请先执行结束对局的事件")
    if info["sealed"]:
        if op == "seal" and not args:
            return info
        _fail("结果已封存")
    rule = next(r for r in rules(rt) if r["id"] == info["id"])
    host, board = rt.host, rt.state
    term = host.termination
    record = None
    if op == "seal":
        if args or not term.is_complete() or any(s["required"] and s["status"] != "done" for s in info["steps"]):
            _fail("请先完成终结工作")
        values = [host_fields.read_field(rt, key, internal=True) for key in rule["fieldIds"]]
        if any(type(v) is not int for v in values):
            _fail("结果缺少必要的整数值")
        info.update(sealed=True, sealedRevision=rt.revision + 1,
                    results=[dict(row, value=v) for row, v in zip(rule["resultFields"], values, strict=True)])
        host = replace(host, termination=term.finish(), marks=host.marks.grant(board.match_id, host_end.SEAL_MARK))
    else:
        current = info["currentStepId"]
        if not current or args != {"stepId":current}:
            _fail("请按最新的工作顺序选择当前步骤")
        step = next(s for s in info["steps"] if s["id"] == current)
        if (step["status"] == "failed") != (op == "recover"):
            _fail("只有未提交的故障步骤可恢复")
        event = step.get("alternativeEventId", step["eventId"]) if op == "recover" else step["eventId"]
        step.update(attempts=step["attempts"] + 1, executedEventId=event)
        try:
            board, record = _execute(rt, rule, step, event)
            step.update(status="done", error="", revision=rt.revision + 1)
        except BusinessFailure as exc:
            step.update(status="failed" if step["required"] else "skipped", error=str(exc))
            step.setdefault("failures", []).append(dict(eventId=event, error=str(exc)))
        if step["status"] != "failed":
            term, completed = term.run_next()
            if completed != current:
                _fail("步骤与原工作单不一致")
            info["currentStepId"] = next((s["id"] for s in info["steps"] if s["status"] == "pending"), None)
            host = replace(host, termination=term)
    rt.state = replace(board, ending=info)
    rt.host = host
    rt.revision += 1
    if record:
        rt.region_record_seq += 1
        rt.region_records += (record,)
    return deepcopy(info)
