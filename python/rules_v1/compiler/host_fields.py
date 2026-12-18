"""Compile typed per-host fields before ordinary invocation resolution."""
from collections import Counter
from copy import deepcopy
from functools import cache
import json
from jsonschema import Draft202012Validator

from ..model.loader import schema_dir_for_version

KIND = "host-field/1"
LIMIT = 2 ** 53 - 1
TYPES = {"string": str, "integer": int, "bool": bool}


class FieldError(ValueError):
    def __init__(self, path, message):
        self.path = path
        super().__init__(f"{path} · {message}")


@cache
def _validator():
    path = schema_dir_for_version("0.2.12") / "host-field-v1.schema.json"
    return Draft202012Validator(json.loads(path.read_text(encoding="utf-8")))


def check_value(row, value, path):
    if value is None and row.get("nullable"):
        return
    if type(value) is not TYPES[row["type"]]:
        raise FieldError(path, "请按字段类型填值")
    if type(value) is int and not row.get("min", -LIMIT) <= value <= row.get("max", LIMIT):
        raise FieldError(path, "数值超出字段范围")


def _targets(doc):
    result = {("match", "$match", None)}
    result.update((row["kind"], row["id"], None) for row in doc["definitions"]
                  if row["kind"] in ("player", "region"))
    setup = doc.get("initialSetup") or {}
    result.update(("material", entry["id"], None) for entry in setup.get("materials", ()))
    for flow in doc.get("flows", ()):
        result.add(("flow", flow["id"], None))
        for state in flow["states"]:
            result.add(("flow", flow["id"], state))
    return result


def key(target):
    return (target.get("kind"), target.get("instanceId"), target.get("stateId"))


def _validate(row, path, targets):
    error = next(_validator().iter_errors(row), None)
    if error:
        raise FieldError(path + error.json_path[1:], error.message)
    if key(row["target"]) not in targets:
        raise FieldError(path + "/target", "请选择已定义的宿主或流程中的实状态")
    if any(not row[k].strip() for k in ("field", "id")):
        raise FieldError(path, "字段名称和编号不能为空")
    if (any(k in row for k in ("min", "max", "unit")) or
            set(row["writes"]) & {"add", "subtract"}) and row["type"] != "integer":
        raise FieldError(path, "范围、单位和增减仅用于整数")
    lower, upper = row.get("min", -LIMIT), row.get("max", LIMIT)
    if not (type(lower) is type(upper) is int and -LIMIT <= lower <= upper <= LIMIT):
        raise FieldError(path, "检查最小值和最大值")
    if row["source"] != "instance" and (row["writes"] or "initial" in row or "reset" in row):
        raise FieldError(path, "只有实例字段可以覆写或重置")
    if ("reset" in row["writes"]) != ("reset" in row):
        raise FieldError(path, "重置权限和重置值请一起设置")
    if row["source"] == "difference":
        if row["type"] != "integer" or "default" in row or not {"left", "right"} <= row.keys():
            raise FieldError(path, "差值需要两个整数字段")
    elif "default" not in row or "left" in row or "right" in row:
        raise FieldError(path, "请设置默认值，移除差值公式")
    for name in ("default", "initial", "reset"):
        if name in row:
            check_value(row, row[name], path + "/" + name)


def _check_links(rows, paths):
    done = set()
    def visit(name, chain):
        if name in done:
            return
        row = rows[name]
        if name in chain or len(chain) >= 64:
            raise FieldError(paths[name], "字段依赖成环或超过 64 层：" + " → ".join((*chain, name)))
        if row["source"] == "difference":
            for ref in (row["left"], row["right"]):
                other = rows.get(ref)
                if not other or other["type"] != "integer" or other.get("unit") != row.get("unit"):
                    raise FieldError(paths[name], f"字段 {ref} 不存在或类型、单位不一致")
                if (row["view"] != "rule" and other["view"] != "public"
                        and (row["view"] != other["view"] or row["target"] != other["target"])):
                    raise FieldError(paths[name], "差值的查看范围超过了来源字段")
                visit(ref, (*chain, name))
        done.add(name)
    for name in rows:
        visit(name, ())


def compile_fields(doc):
    """Return authoritative readPlans and invocation ids checked here."""
    queries = doc.get("queries", ())
    declarations = [(i, row) for i, row in enumerate(queries) if row.get("kind") == KIND]
    if not declarations:
        return [], set()
    counts = Counter(row.get("id") for row in queries)
    rows, paths, bindings = {}, {}, {}
    targets = _targets(doc)
    for i, row in declarations:
        path = f"/queries/{i}"
        _validate(row, path, targets)
        binding = (key(row["target"]), row["field"])
        if counts[row["id"]] != 1 or binding in bindings:
            raise FieldError(path, "查询编号或同一宿主内的字段名称重复")
        rows[row["id"]] = bindings[binding] = deepcopy(row)
        paths[row["id"]] = path
    _check_links(rows, paths)
    calls = set()
    cards = {c["id"] for c in (doc.get("initialSetup") or {}).get("cards", ())}
    for i, call in enumerate(doc.get("invocations", ())):
        if call.get("methodBinding", {}).get("methodId") != "H.WRITE":
            continue
        receiver = call.get("receiverBinding", {})
        if receiver.get("kind") in ("material", "card") and receiver.get("instanceId") in cards:
            continue
        path = f"/invocations/{i}"
        params = call.get("parameters")
        if not isinstance(params, dict):
            raise FieldError(path, "请选择字段和操作")
        row = bindings.get((key(receiver), params.get("fieldPath")))
        if not row:
            raise FieldError(path + "/receiverBinding", "此宿主没有该字段")
        op = params.get("operation")
        if op not in row["writes"]:
            raise FieldError(path + "/parameters/operation", "字段没有开放此操作")
        if set(params) != ({"fieldPath", "operation"} if op == "reset" else {"fieldPath", "operation", "value"}):
            raise FieldError(path + "/parameters", "请检查参数数量和名称")
        if op == "set":
            check_value(row, params["value"], path + "/parameters/value")
        if op in ("add", "subtract") and (type(params["value"]) is not int or abs(params["value"]) > LIMIT):
            raise FieldError(path + "/parameters/value", "增减值需要安全整数")
        segments = next((e.get("segments") for e in doc.get("events", ()) if e["id"] == call.get("eventId")), None)
        if not segments or not any(call["id"] in segments.get(k, ()) for k in ("paymentInvocationIds", "resultInvocationIds")):
            raise FieldError(path, "请把写入动作加入事件的支付或结果段")
        calls.add(call["id"])
    return list(rows.values()), calls
