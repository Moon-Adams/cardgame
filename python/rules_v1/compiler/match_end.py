"""E08b • bind each finite worklist to one real final invocation."""
from functools import cache
from copy import deepcopy
import json

from jsonschema import Draft202012Validator

from .host_fields import FieldError
from ..model.loader import schema_dir_for_version


@cache
def validator():
    path = schema_dir_for_version("0.2.12") / "match-end-v1.schema.json"
    return Draft202012Validator(json.loads(path.read_bytes()))


def compile_end_rules(doc, fields):
    setup = doc.get("initialSetup") or {}
    rows = setup.get("endRules", [])
    error = next(validator().iter_errors(rows), None)
    if error:
        raise FieldError("/initialSetup/endRules" + error.json_path[1:], error.message)
    events = {e["id"]:e for e in doc["events"]}
    calls = {c["id"]:c for c in doc["invocations"]}
    plans, ids, endings = [], set(), set()
    names = {(f["target"]["instanceId"], f["field"]):f["id"] for f in fields
             if f["target"]["kind"] == "player" and f["type"] == "integer"}
    for i, spec in enumerate(rows):
        path = f"/initialSetup/endRules/{i}"
        key = spec["endInvocationId"]
        entry = calls.get(key, {})
        source = entry.get("eventId")
        results = (events.get(source, {}).get("segments") or {}).get("resultInvocationIds", [])
        if (entry.get("methodBinding", {}).get("methodId") != "M.END" or results[-1:] != [key]
                or key in endings or spec["id"] in ids):
            raise FieldError(path, "请为每套终局规则选择一个独立的结束调用和编号")
        ids.add(spec["id"])
        endings.add(key)
        field_ids, work, steps = [], {}, set()
        for row in spec["resultFields"]:
            ref = names.get((row["playerId"], row["field"]))
            if not ref or ref in field_ids:
                raise FieldError(path+"/resultFields", "请选择不同的玩家整数属性")
            field_ids.append(ref)
        for j, step in enumerate(spec["steps"]):
            pos = path + f"/steps/{j}"
            alt = step.get("alternativeEventId")
            if (step["id"] in steps or (step["onFailure"] == "replace") != bool(alt)
                    or alt == step["eventId"]):
                raise FieldError(pos, "检查步骤编号和失败时的替代事件")
            steps.add(step["id"])
            for event_id in filter(None, (step["eventId"], alt)):
                event = events.get(event_id, {})
                parts = event.get("segments") or {}
                body = parts.get("resultInvocationIds", [])
                if (not body or parts.get("paymentInvocationIds") or event.get("trigger")
                        or event.get("control") or event.get("conditionGraph") or event.get("condition")
                        or any(r.get("eventId") == event_id for r in (setup.get("responseRules") or {}).get("windows", []))):
                    raise FieldError(pos, "终结步骤请选择仅有结果段的独立事件")
                for invocation in body:
                    call = calls.get(invocation, {})
                    if (call.get("methodBinding", {}).get("methodId") not in ("H.WRITE", "Z.TRANSFER")
                            or call.get("eventId") != event_id or call.get("flowId") != event["flowId"]
                            or "$source" in json.dumps(call.get("parameters"))):
                        raise FieldError(pos, "终结步骤只可改写属性或转移已有成员，请直接指定目标")
                work[event_id] = dict(flowId=event["flowId"], calls=list(body))
        for definition in (setup.get("markerRules") or {}).get("rules", []):
            action = definition.get("endAction")
            if action and not any(s["eventId"] == action["eventId"] and (not action["required"] or s["required"])
                                  for s in spec["steps"]):
                raise FieldError(path + "/steps", "请按标记的必需状态安排标记结束事件")
        for register in (setup.get("hostLifecycle") or {}).get("registers", []):
            extra = register.get("endEventId")
            if extra and sum(s["eventId"] == extra for s in spec["steps"]) != 1:
                raise FieldError(path + "/steps", f"请为寄存结束事件 {extra} 安排一个终结步骤")
        plans.append(dict(deepcopy(spec), kind="match-end/1", sourceEventId=source,
                          work=work, fieldIds=field_ids))
    return plans
