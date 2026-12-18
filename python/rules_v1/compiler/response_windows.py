"""Response declarations use ordinary author events and a declared child flow."""
from copy import deepcopy
from .host_fields import FieldError

PATH = "/initialSetup/responseRules"
KIND = "response/1"


def deadline_ids(doc, child):
    host = (doc.get("initialSetup") or {}).get("hostLifecycle") or {}
    start = next((f["states"][0] for f in doc["flows"] if f["id"] == child and f["states"]), None)
    return [r["timerId"] for r in host.get("timers", ())
            if r["target"] == dict(kind="flow", instanceId=child, stateId=start)
            and r["start"] == "automatic" and r.get("while") == "always"]


def compile_responses(doc):
    setup = doc.get("initialSetup") or {}
    if "responseRules" not in setup:
        return []
    config = setup["responseRules"]
    main = (setup.get("flowStart") or {}).get("flowId")
    if (not main or not isinstance(config, dict) or config.get("version") != KIND
            or not isinstance(config.get("windows"), list)):
        raise FieldError(PATH, "请设置流程开局并检查响应窗口版本")
    flows = {f["id"]: f["states"] for f in doc.get("flows", ())}
    events = {e["id"]: e for e in doc["events"]}
    players = {d["id"] for d in doc["definitions"] if d["kind"] == "player"}
    calls = {i["id"]: i for i in doc.get("invocations", ())}
    rules = {}
    for i, window in enumerate(config["windows"]):
        path = f"{PATH}/windows/{i}"
        if not isinstance(window, dict):
            raise FieldError(path, "请检查响应窗口")
        key, source, child = window.get("id"), window.get("eventId"), window.get("childFlowId")
        if (not isinstance(key, str) or not key.strip() or not isinstance(source, str) or not isinstance(child, str) or source in rules
                or any(v["id"] == key for v in rules.values())
                or events.get(source, {}).get("flowId") != main or child == main or not flows.get(child)):
            raise FieldError(path, "请选择主流程事件、单独的响应子流程和唯一的窗口编号")
        order = window.get("players")
        if (not order or not isinstance(order, list) or not all(isinstance(p, str) for p in order) or len(set(order)) != len(order)
                or not set(order) <= players or window.get("onExit") not in ("global", "discard")):
            raise FieldError(path, "请选择响应玩家顺序和原流程退出时的处理")
        if not isinstance(window.get("options"), list) or not window["options"]:
            raise FieldError(path, "请添加响应动作")
        mode = window.get("mode", "all")
        count = window.get("required")
        if mode not in ("all", "first", "fixed-count") or (
                mode == "fixed-count" and (type(count) is not int or not 1 <= count <= len(order))):
            raise FieldError(path, "请检查响应方式和收集人数")
        timing = window.get("timing", "before")
        if timing not in ("before", "after"):
            raise FieldError(path, "请选择响应时机")
        for branch in [window, *window["options"]]:
            if isinstance(branch, dict) and "nextState" in branch and (
                    timing != "after" or branch["nextState"] not in flows[main]):
                raise FieldError(path, "请选择完成后响应的主流程后续状态")
        if timing == "after":
            original = events[source]
            if (original.get("control") or any(calls.get(k, {}).get("methodBinding", {}).get("methodId", "").startswith(("F.", "M.END"))
                    for k in (original.get("segments") or {}).get("resultInvocationIds", ()))):
                raise FieldError(path, "完成后挂起占用末尾控制，请移除原事件的跳转或结束")
        if "deadlineTimerId" in window and window["deadlineTimerId"] not in deadline_ids(doc, child):
            raise FieldError(path, "截止计时器须在响应子流程首状态自动开始")
        seen = set()
        for option in window["options"]:
            if not isinstance(option, dict) or not isinstance(option.get("eventId"), str):
                raise FieldError(path, "请选择响应事件")
            event = events.get(option.get("eventId"), {})
            if (event.get("flowId") != child or event["id"] in seen or event.get("control")
                    or not any((event.get("segments") or {}).values())
                    or any(event.get(k) for k in ("trigger", "condition", "conditionGraph"))
                    or (event.get("binding") or {}).get("state") != flows[child][0]
                    or type(option.get("priority")) is not int or option.get("outcome") not in ("cancel", "resume")):
                raise FieldError(path, "请使用子流程首状态的普通响应事件，设置优先级和续点")
            if timing == "after" and option["outcome"] != "resume":
                raise FieldError(path, "完成后响应只能继续，无法阻止已经提交的事件")
            seen.add(event["id"])
            for field in ("paymentInvocationIds", "resultInvocationIds"):
                for action in (event.get("segments") or {}).get(field, ()):
                    call = calls.get(action, {})
                    if (not call.get("methodBinding") or call["methodBinding"]["methodId"].startswith(("F.", "M.END"))
                            or any(isinstance(p, dict) and "$source" in p for p in call["parameters"].values())):
                        raise FieldError(path, "响应动作不接管流程跳转，请直接选择是否继续原动作")
        rules[source] = deepcopy(window)
    return [dict(kind=KIND, sourcePath=PATH, rules=rules)]
