"""Validate per-host lifecycle declarations and their actual event calls."""
from functools import cache
import json
from jsonschema import Draft202012Validator

from .host_fields import FieldError, LIMIT, _targets, key
from ..model.loader import schema_dir_for_version

KIND = "host-lifecycle/1"
PATH = "/initialSetup/hostLifecycle"


@cache
def validator(name):
    schema = schema_dir_for_version("0.2.12") / "host-lifecycle-v1.schema.json"
    return Draft202012Validator({**json.loads(schema.read_text(encoding="utf-8")), "$ref": "#/$defs/" + name})


def check(name, obj, path):
    error = next(validator(name).iter_errors(obj), None)
    if error:
        raise FieldError(path + error.json_path[1:], error.message)


def check_type(row, value, path):
    typ = row["type"]
    if typ == "enum":
        valid = value in row.get("enumValues", ())
    elif typ == "reference":
        valid = isinstance(value, dict) and validator("Atom").is_valid(value)
    else:
        valid = type(value) is {"integer": int, "string": str, "bool": bool,
                               "record": dict, "list": list}[typ]
    if not valid:
        raise FieldError(path, "请按寄存类型填写内容")


def check_op(row, params, path):
    timer = "timerId" in row
    check("TimerCall" if timer else "RegisterCall", params, path)
    op = params["slotRef"]["operation"]
    if op not in row["allowed"]:
        raise FieldError(path, "此宿主没有开放该操作")
    if timer:
        if op not in ("start", "adjust") and params["deadline"] or op == "start" and params["deadline"] < 0:
            raise FieldError(path, "启动需填非负截止刻，调整填增减量，其他操作填 0")
    elif op == "write":
        check_type(row, params["value"], path)
    elif params["value"] is not None:
        raise FieldError(path, "封存或释放时请留空")


def compile_lifecycle(doc):
    setup = doc.get("initialSetup") or {}
    events = {e["id"]: e for e in doc.get("events", ())}
    rows = {}
    plans = []
    if "hostLifecycle" in setup:
        rules = setup["hostLifecycle"]
        check("AuthorLifecycle", rules, PATH)
        targets = _targets(doc) | {("material", c["id"], None) for c in setup.get("cards", ())}
        inputs = {r if isinstance(r, str) else r.get("id") for flow in doc.get("flows", ())
                  for r in flow.get("inputRounds", ())}
        serviced = set()
        for group, field in (("registers", "registerId"), ("timers", "timerId")):
            for i, row in enumerate(rules[group]):
                path = f"{PATH}/{group}/{i}"
                host = key(row["target"])
                index = host, field, row[field]
                if host not in targets or index in rows:
                    raise FieldError(path, "宿主不存在或编号重复")
                rows[index] = row
                for name in ("eventId", "endEventId"):
                    if name in row and row[name] not in events:
                        raise FieldError(path, "找不到附带事件")
                if group == "registers":
                    if "default" in row:
                        check_type(row, row["default"], path)
                    continue
                if row["duration"] * (1000 if row["unit"] == "second" else 1) > LIMIT:
                    raise FieldError(path, "时长过大")
                service = row["service"]
                if service["kind"] == "register":
                    ref = host, "registerId", service.get("id")
                    if ref not in rows or rows[ref]["release"] != "deadline":
                        raise FieldError(path, "请指定同一宿主的到期释放寄存")
                    serviced.add(ref)
                if service["kind"] == "input" and service.get("id") not in inputs:
                    raise FieldError(path, "请选择已声明的输入轮")
        if any(index not in serviced and row.get("release") == "deadline" for index, row in rows.items()):
            raise FieldError(PATH, "请为到期释放寄存指定计时器")
        plans.append({"kind": KIND, "rules": rules, "sourcePath": PATH})
    calls = set()
    for i, call in enumerate(doc.get("invocations", ())):
        method = call.get("methodBinding", {}).get("methodId")
        if method not in ("H.TIMER", "H.REGISTER"):
            continue
        path = f"/invocations/{i}"
        params = call.get("parameters")
        field = "timerId" if method == "H.TIMER" else "registerId"
        check("TimerCall" if field == "timerId" else "RegisterCall", params, path)
        row = rows.get((key(call["receiverBinding"]), field, params["slotRef"][field]))
        if not row:
            raise FieldError(path, "找不到该宿主的声明")
        check_op(row, params, path)
        segments = events.get(call.get("eventId"), {}).get("segments") or {}
        if not any(call["id"] in segments.get(k, ()) for k in ("paymentInvocationIds", "resultInvocationIds")):
            raise FieldError(path, "请将操作加入支付或结果段")
        calls.add(call["id"])
    return plans, calls
