"""Validate a saved flow action before an event can take payment."""
from collections.abc import Mapping


def control_problem(inv, method, values, flows, events, setup):
    flow_id, event_id = inv.get("flowId"), inv.get("eventId")
    start = setup.get("flowStart")
    if not isinstance(start, Mapping):
        return "请先配置开局流程"
    if not isinstance(flow_id, str) or flow_id not in flows or not isinstance(event_id, str):
        return "请将流程动作关联到一个事件"
    event = events.get(event_id, {})
    segments = event.get("segments")
    if not isinstance(segments, Mapping) or event.get("flowId") != flow_id:
        return "请先把动作放入同一流程事件的结果"
    payments, results = segments.get("paymentInvocationIds"), segments.get("resultInvocationIds")
    if (not isinstance(results, (list, tuple)) or not results or results[-1] != inv.get("id")
            or results.count(inv["id"]) != 1 or not isinstance(payments, (list, tuple))
            or inv["id"] in payments or event.get("control")):
        return "流程动作请只放在结果最后一步，并清空事件的另一个跳转目标"
    if event_id in (start.get("startEvents") or []) or any(
            isinstance(rule, Mapping) and event_id in (rule.get("enterEvents") or [])
            for rule in start.get("states") or []):
        return "开局和入场事件不能再启动或切换流程"
    if method in ("F.ENTER", "F.TRANSITION"):
        key = "stateId" if method == "F.ENTER" else "targetState"
        if values.get(key) not in (flows[flow_id].get("states") or ()):
            return "请选择当前流程的目标状态"
    if method == "F.START_CHILD":
        child = values.get("childFlow")
        if not (isinstance(child, str) and child != flow_id and child in flows
                and flows[child].get("states") and isinstance(values.get("params"), Mapping)):
            return "请选择另一个有入口状态的流程并填写有效的参数"
    return None
