"""Run saved author events in a private, short-lived debug session."""
from ..native_author.rules_document import validate_rules_project
from ..native_author.rules_assembly import assemble_project
from .creation import method_catalog
from ..native_author.debug_adapter import compile_and_start
from ..native_author.debug_session import DebugSession, CommandResult


def report(stage, errors=(), **data):
    diagnostics = []
    for err in errors:
        item = dict(err) if isinstance(err, dict) else dict(
            message=getattr(err, "message", str(err)), fieldPath=getattr(err, "path", "$"))
        source = item.get("source")
        if isinstance(source, dict):
            item.setdefault("fieldPath", source.get("fieldPath", "$"))
            item.setdefault("objectId", source.get("definitionId"))
        item.setdefault("fieldPath", "$")
        item.setdefault("stage", stage)
        item.setdefault("objectId", data.get("expected", {}).get("eventId"))
        diagnostics.append(item)
    return dict(ok=not diagnostics, stage=stage, diagnostics=diagnostics, **data)


def validate_candidate(project):
    return report("validate", validate_rules_project(project))


def compile_candidate(project, setup=None):
    return _run(project, setup or {}, None)


def playtest(project, setup, expected):
    if not expected or not expected.get("eventId"):
        return report("expected", ["请指定事件 ID"])
    if ("region" in expected or "facing" in expected) and not expected.get("member"):
        return report("expected", ["核对位置或朝向需要指定成员"], expected=expected)
    return _run(project, setup, expected)


def _run(project, setup, expected):
    from region_event_session import RegionEventSessionManager
    checked = validate_candidate(project)
    if not checked["ok"]:
        return checked
    assembled = assemble_project(project, include_dependencies=True)
    if not assembled.ok:
        return report("assemble", assembled.diagnostics or ["无法装配"])
    events = assembled.document.get("events", [])
    if expected:
        ids = expected.get("preceding", []) + [expected["eventId"]]
        by_id = {e["id"]: e for e in events}
        if len(by_id) != len(events) or not all(i in by_id for i in ids):
            return report("event", ["事件不存在或重复"], expected=expected)
        events = [by_id[i] for i in ids]
    if not expected and any(f.get("inputRounds") for f in assembled.document.get("flows", [])):
        events = []
    manager = RegionEventSessionManager()
    opened = compile_and_start(assembled.document, setup=setup, manager=manager,
                               entries=[dict(eventId=e["id"]) for e in events[:1]],
                               plan_source="author", method_catalog=method_catalog(project),
                               flow_id=events[0].get("flowId") if events else None)
    if not opened.ok:
        for issue in opened.diagnostics:
            if opened.stage == "open":
                issue["message"] += "。调试 setup.regions 接纳定义和卡牌实例，物件实例见 initialSetup.materials 与 placements"
        return report(opened.stage, opened.diagnostics, started=False)
    session = DebugSession(manager, opened.session["sessionId"])
    try:
        if expected is None:
            return report("open", started=True)
        schedule = None
        if expected.get("preceding") or any(k in expected for k in ("lifecycle", "scores", "exit")):
            # A transition retires its source. Seed only the first event; the
            # scheduler must discover subsequent subscriptions on its own.
            reply = manager.schedule_command(opened.session["sessionId"], "chain", "run")
            cmd = CommandResult("run", "chain", reply["ok"], reply, reply.get("error"))
            trace = reply.get("traceAll", [])
            schedule = reply.get("schedule", {})
        else:
            cmd = session.step()
            trace = cmd.executed()
        actual = cmd.regions().get("placements", {}).get(expected.get("member"), {})
        settled = cmd.value("result")
        if not settled:
            # A direct M.END commits host state without a player round record.
            # Read the authoritative session before closing it, never infer a win.
            runtime = manager.sessions[opened.session["sessionId"]].runtime
            life = getattr(getattr(runtime, "host", None), "lifecycle", None)
            regions = cmd.regions().get("regions", {})
            settled = dict(source="runtime", lifecycle=getattr(life, "lifecycle", None),
                           scores={key: regions[key]["balances"].get("score", 0)
                                   for key in manager._score_regions(runtime.compiled) if key in regions})
        details = dict(schedule=schedule, settlement=settled, started=True, commandOk=cmd.ok, executed=trace,
                       actual=actual, expected=expected)
        if not cmd.ok or not trace:
            return report("step", [cmd.error or "未执行事件"], **details)
        if schedule is not None and schedule.get("phase") != "quiescent":
            return report("schedule", [schedule.get("stopReason") or "调度暂停"], **details)
        event = next((e for e in trace if e["phase"] == "failed"), trace[-1])
        if event["phase"] != "failed" and [e["eventId"] for e in trace] != ids:
            return report("expected", ["实际执行顺序与预期不符"], **details)
        if (event["eventId"] != expected["eventId"] or event["phase"] != "completed"
                or not any(f["kind"] == "result_committed" for f in event["facts"])):
            reason = event.get("diagnostic") or {}
            return report(event.get("segmentStatus", "event"),
                          [reason.get("reason", "事件没有提交结果")], **details)
        if any(k in expected and expected[k] != actual.get(k) for k in ("facing", "region")):
            return report("expected", ["位置或朝向与目标不符"], **details)
        if any(k in expected and expected[k] != settled.get(k)
               for k in ("exit", "lifecycle", "scores")):
            return report("expected", ["已提交的结算与目标不符"], **details)
        return report("completed", **details)
    finally:
        session.close()

def play_choices(project, flow_id, choices, expected):
    """Submit actual player choices, then compare the committed round, not a predicted branch."""
    from region_event_session import RegionEventSessionManager
    checked = validate_candidate(project)
    if not checked["ok"]:
        return checked
    built = assemble_project(project, include_dependencies=True)
    if not built.ok:
        return report("assemble", built.diagnostics or ["无法装配"])
    manager = RegionEventSessionManager()
    opened = compile_and_start(built.document, entries=[], manager=manager,
                               plan_source="author", flow_id=flow_id, method_catalog=method_catalog(project))
    if not opened.ok:
        return report(opened.stage, opened.diagnostics, started=False)
    sid = opened.session["sessionId"]
    session = DebugSession(manager, sid)
    try:
        waiting = opened.session.get("waiting") or {}
        if waiting.get("flowId") != flow_id or set(choices) != set(waiting.get("waitingFor", [])):
            return report("choices", ["所选流程或参与者与当前输入轮不符"])
        identity = {k: waiting[k] for k in ("flowId", "roundId", "roundGeneration")}
        for index, (player, card) in enumerate(choices.items()):
            sent = manager.command(sid, f"choice-{index}", "submitCardChoice",
                                   dict(identity, player=player, cardId=card))
            receipt = sent.get("inputReceipt") or {}
            if not sent.get("ok") or receipt.get("status") != "accepted":
                return report("choices", [dict(objectId=player, fieldPath=f"$.choices.{player}",
                                                message=receipt.get("reason") or sent.get("error") or "选牌未接纳")])
        result = manager.command(sid, "compare", "chooseAndCompare", identity)
        settled = result.get("result") or {}
        if not result.get("ok") or not settled:
            return report("settle", [result.get("error") or "未产生已提交的结算"], expected=expected)
        errors = [] if all(settled.get(k) == v for k, v in expected.items()) else ["结算与预期不符"]
        return report("settle", errors, settlement=settled, expected=expected)
    finally:
        session.close()
