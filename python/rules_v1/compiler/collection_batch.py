"""Typed collection queries, finite method templates and per-segment bounds."""
from collections import Counter, defaultdict
from copy import deepcopy
from functools import cache
from hashlib import sha256
import json

from jsonschema import Draft202012Validator

from .host_fields import FieldError
from ..model.loader import schema_dir_for_version

KIND = "collectionPipeline"
BATCH_METHODS = frozenset({"H.WRITE", "T.CARD_FLIP", "Z.ADJUST"})


@cache
def validator(name):
    path = schema_dir_for_version("0.2.12") / "collection-pipeline-v1.schema.json"
    schema = json.loads(path.read_bytes())
    # Pick the operator family before checking recursive arguments. Otherwise
    # each invalid sibling schema walks the whole nested expression again.
    choices = schema["$defs"]["Expression"]["oneOf"]
    for i, branch in enumerate(choices):
        tag = branch["properties"].get("op")
        if tag:
            choices[i] = {"if": {"type": "object", "required": ["op"], "properties": {"op": tag}},
                          "then": branch, "else": False}
    return Draft202012Validator({**schema, "$ref": "#/$defs/" + name})


def digest(row):
    return sha256(json.dumps(row, sort_keys=True, allow_nan=False, separators=(",", ":")).encode()).hexdigest()


def field_types(definitions, fields, regions):
    """Only explicit fixed region links are exposed as region references."""
    result = {}

    def register(key, typ):
        if key in result and result[key] != typ:
            result[key] = None
        else:
            result[key] = typ

    for definition in definitions:
        for name, field in ((definition.get("body") or {}).get("cardAttributes") or {}).items():
            typ = {k: field[k] for k in ("type", "refKind", "enumValues", "unit", "scale") if k in field}
            register(("card", name), typ)
    for row in fields:
        kind = row["target"]["kind"]
        typ = dict(type=row["type"])
        if row.get("unit"):
            typ["unit"] = row["unit"]
        if row["type"] == "string":
            typ = dict(type="text")
            if row["source"] == "fixed" and row.get("default") in regions:
                typ = dict(type="ref", refKind="region")
        register((kind, row["field"]), typ)
    return result


def walk(value):
    if isinstance(value, list):
        for item in value:
            yield from walk(item)
    elif isinstance(value, dict):
        yield value
        for item in value.values():
            yield from walk(item)


def check_batch(batch, query, types, outputs, event, fields, definitions):
    placement = batch["placement"]
    segment = placement["segment"]
    ids = (event.get("segments") or {}).get(segment + "InvocationIds")
    if ids is None or (placement["at"] == "afterInvocation" and placement["invocationId"] not in ids):
        raise ValueError("请选择已保存的事件段及该段的步骤")
    basis = query["basis"]
    if basis["kind"] == "plan_state":
        if basis["segment"] != segment:
            raise ValueError("批量动作与读取阶段不符")
        if basis["at"] == "afterInvocation":
            anchor = basis["invocationId"]
            if (anchor not in ids or placement["at"] == "start" or
                    placement["at"] == "afterInvocation" and ids.index(placement["invocationId"]) < ids.index(anchor)):
                raise ValueError("只能读取本段已完成的步骤")
    if set(batch["bind"]) != set(query["parameters"]):
        raise ValueError("请绑定全部参数")
    if "guardOutput" in batch and outputs[batch["guardOutput"]]["type"] != "bool":
        raise ValueError("批量前提需要是或否")
    entries = outputs[batch["input"]]
    if entries["type"] != "list" or entries["item"]["type"] != "record":
        raise ValueError("请选择记录列表作为批量来源")
    row = entries["item"]
    receiver = row["fields"][batch["receiver"]["field"]]
    if receiver["type"] != "ref":
        raise ValueError("接收者须为当前行中的对象")
    method, args = batch["methodId"], batch["arguments"]
    if method == "H.WRITE":
        if set(args) != {"fieldPath", "operation", "value"}:
            raise ValueError("请设置写入字段、操作及值")
        op = args["operation"].get("value")
        path = args["fieldPath"]
        names = ([path["value"]] if path["source"] == "literal" else
                 outputs[path["output"]]["candidates"])
        for name in names:
            if receiver["refKind"] == "card":
                declared = [(d.get("body") or {}).get("cardAttributes", {}).get(name) for d in definitions]
            else:
                declared = [r for r in fields if r["field"] == name and r["target"]["kind"] == receiver["refKind"]]
            if not any(r and op in ((r.get("writes") or {}).get("H.WRITE", ()) if receiver["refKind"] == "card" else r.get("writes", ())) for r in declared):
                raise ValueError(f"请先为 {name} 开放写入操作 {op}")
    elif method == "T.CARD_FLIP":
        if receiver["refKind"] != "card" or set(args) != {"facing"}:
            raise ValueError("翻牌需要卡牌和朝向")
    elif method == "Z.ADJUST":
        if receiver["refKind"] != "region" or set(args) != {"kind", "key", "delta"}:
            raise ValueError("更改数量需要区域、资源与变化量")
    else:
        raise ValueError("批量动作支持写属性、翻牌及区域余额")
    for binding in args.values():
        if binding["source"] == "row":
            row["fields"][binding["field"]]
        if binding["source"] == "query" and (binding.get("queryId") != query["id"] or binding["output"] not in outputs):
            raise ValueError("请选择本查询的输出")
    if any(v["source"] != "receiver" or v["valueType"] != receiver for v in batch["outputs"].values()):
        raise ValueError("请绑定真实接收者的输出类型")
    return dict(batch=batch, rowType=row, returns={k: receiver for k in batch["outputs"]},
                maxRows=query["limits"]["batchRows"], leavesPerRow=1, visitsPerRow=1)


def compile_batches(doc, fields):
    queries = doc.get("queries", ())
    if not any(q.get("kind") == KIND for q in queries):
        return []
    from ..query.collection import compile_query
    definitions = doc["definitions"]
    types = field_types(definitions, fields, {d["id"] for d in definitions if d["kind"] == "region"})
    groups = {r["id"] for r in (doc.get("initialSetup") or {}).get("observerRules", ()) if r["kind"] == "group"}
    events = {e["id"]: e for e in doc["events"]}
    counts = Counter(q.get("id") for q in queries)
    plans, envelopes = [], {}
    for index, original in enumerate(queries):
        if original.get("kind") != KIND:
            continue
        path = f"/queries/{index}"
        q = deepcopy(original)
        error = next(validator("AuthorPipeline").iter_errors(q), None)
        if error:
            raise FieldError(path + error.json_path[1:], error.message)
        try:
            if counts[q["id"]] != 1:
                raise ValueError("查询编号重复")
            compiled = compile_query(q, field_type=lambda kind, name: types.get((kind, name)))
            outputs = compiled.pop("outputs")
            reads = [dict(nodePath=[n["id"]], field=r["read"]["field"], access="restricted")
                     for n in q["nodes"] for r in walk(n) if "read" in r and isinstance(r["read"], dict)]
            compiled.update(reads=reads, batchTemplates=[], segmentEnvelopes=[])
            for b in q.pop("batches", []):
                p = b["placement"]
                ev, seg = p["eventId"], p["segment"]
                event = events[ev]
                template = check_batch(b, q, types, outputs, event, fields, definitions)
                count = len(event["segments"][seg + "InvocationIds"])
                env = envelopes.setdefault((ev, seg), dict(eventId=ev, segment=seg, staticLeaves=count,
                    staticVisits=count, batchIds=[], maxLeaves=count, maxVisits=count))
                if b["id"] in env["batchIds"]:
                    raise ValueError("同段批量编号重复")
                env["batchIds"].append(b["id"])
                env["maxLeaves"] += template["maxRows"]
                env["maxVisits"] += template["maxRows"] + 1
                if env["maxLeaves"] > 128 or env["maxVisits"] > 256:
                    raise ValueError("段内展开超过 128 个动作或 256 次访问")
                compiled["batchTemplates"].append(template)
                if env not in compiled["segmentEnvelopes"]:
                    compiled["segmentEnvelopes"].append(env)
            for entry in q.get("disclosures", ()):
                if (entry["audience"]["declarationId"] not in groups
                        or entry["batchId"] not in [t["batch"]["id"] for t in compiled["batchTemplates"]]
                        or "when" in entry and outputs[entry["when"]]["type"] != "bool"):
                    raise ValueError("请检查披露受众、批量编号及条件")
                for spec in entry["fields"].values():
                    typ = q["parameters"][spec["name"]] if spec["source"] == "parameter" else outputs[spec["output"]]
                    if "ref" in str(typ).lower() or typ.get("type") == "record":
                        raise ValueError("披露请使用位置或公开值，不能包含实例身份")
            plans.append(dict(q, compiled=compiled))
        except (ValueError, TypeError, KeyError) as exc:
            raise FieldError(path, f"集合查询 {q['id']} · {exc}") from exc
    for plan in plans:
        plan["compiled"]["digest"] = digest(plan)
        error = next(validator("CompiledPipeline").iter_errors(plan), None)
        if error:
            raise FieldError("/queries/" + plan["id"] + error.json_path[1:], error.message)
    return plans
