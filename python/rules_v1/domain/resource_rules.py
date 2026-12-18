"""Versioned quantity limits, denomination metadata and linked stock conversion."""
from dataclasses import replace
from functools import cache
import json
from jsonschema import Draft202012Validator

from ..model.loader import schema_dir_for_version
from .errors import BusinessFailure


class ResourceError(ValueError):
    def __init__(self, path, message):
        self.path = path
        super().__init__(f"{path} · {message}")


@cache
def validator():
    file = schema_dir_for_version("0.2.12") / "resource-rules-v1.schema.json"
    return Draft202012Validator(json.loads(file.read_text(encoding="utf-8")))


def _converted(rows, index, calls, segments, stores, used):
    path = f"/initialSetup/resourceRules/conversions/{index}"
    names = [rows["debit"], *rows["create"]]
    if len(names) != len(set(names)) or used.intersection(names) or not set(names) <= calls.keys():
        raise ResourceError(path, "转换中的每次扣减和创建必须引用不同的已有动作")
    used.update(names)
    if not any(ids[i:i+len(names)] == names for ids in segments for i in range(len(ids))) or any(
            sum(ids.count(name) for ids in segments) != 1 for name in names):
        raise ResourceError(path, "扣减与创建请在同一事件段连续排列，每项执行一次")
    debit = calls[rows["debit"]]
    params = debit.get("parameters")
    region = debit["receiverBinding"]["instanceId"]
    if (debit["methodBinding"].get("methodId") != "Z.ADJUST" or not isinstance(params, dict)
            or params.get("kind") != "stock" or type(params.get("delta")) is not int
            or not isinstance(params.get("key"), str) or not isinstance(region, str)
            or params["delta"] != -len(rows["create"]) or (region, "stock", params.get("key")) not in stores):
        raise ResourceError(path + "/debit", "请按生成件数从已配置的库存中扣减")
    for name in rows["create"]:
        call = calls[name]
        arg = call.get("parameters")
        if (call["methodBinding"].get("methodId") != "M.CREATE_T" or not isinstance(arg, dict)
                or not arg.get("regionId") or arg.get("definitionId") != params["key"]):
            raise ResourceError(path + "/create", "请选择库存对应的生成模板和放入区域")


def validate_resources(doc):
    """Validate the complete lowered event order. Existing ordinary quantities need no profile."""
    setup = doc.get("initialSetup") or {}
    calls = {c["id"]: c for c in doc.get("invocations", ())}
    segments = [e["segments"].get(name, []) for e in doc.get("events", ()) if e.get("segments")
                for name in ("paymentInvocationIds", "resultInvocationIds")]
    members = {c["id"] for key in ("cards", "materials") for c in setup.get(key, ())}
    regions = {d["id"] for d in doc["definitions"] if d["kind"] == "region"}
    recycle = set()
    for name, call in calls.items():
        if (call.get("methodBinding") or {}).get("methodId") != "T.RECYCLE":
            continue
        target = call.get("parameters")
        ref = call.get("receiverBinding") or {}
        if (ref.get("kind") != "material" or ref.get("instanceId") not in members
                or not isinstance(target, dict) or set(target) != {"target"} or
                not isinstance(target["target"], dict) or set(target["target"]) != {"region"}
                or not isinstance(target["target"]["region"], str)
                or target["target"]["region"] not in regions
                or not any(name in ids for ids in segments)):
            raise ResourceError(f"/invocations/{name}", "回收需要已登记的物件、回收区和事件段")
        recycle.add(name)
    if "resourceRules" not in setup:
        return recycle
    config = setup["resourceRules"]
    path = "/initialSetup/resourceRules"
    error = next(validator().iter_errors(config), None)
    if error:
        raise ResourceError(path + error.json_path[1:], error.message)
    definitions = {d["id"]: (d.get("body") or {}).get("materialKind")
                   for d in doc["definitions"] if d["kind"] == "material"}
    seen, stores = set(), set()
    for i, row in enumerate(config["resources"]):
        item, location = row["definitionId"], f"{path}/resources/{i}"
        if item in seen or item not in definitions or not row["unit"].strip() or type(row["precision"]) is not int:
            raise ResourceError(location, "同一物料只能有一套单位和精度，请检查物料与单位")
        seen.add(item)
        for j, store in enumerate(row["stores"]):
            ref = (store["region"], store["kind"], item)
            if (ref in stores or store["region"] not in regions
                    or store["kind"] == "balance" and definitions[item] != "resource"):
                raise ResourceError(f"{location}/stores/{j}", "请检查重复区域、物料类型和存储方式")
            if (any(type(store.get(k, 0)) is not int for k in ("initial", "min", "max"))
                    or not store["min"] <= store["initial"] <= store.get("max", 2**53 - 1)):
                raise ResourceError(f"{location}/stores/{j}", "初始数量须在允许范围内，按最小单位填写整数")
            stores.add(ref)
    used = set()
    for i, conversion in enumerate(config["conversions"]):
        _converted(conversion, i, calls, segments, stores, used)
    return recycle


def initialize(state, config):
    from .region import adjust_quantity
    for row in config["resources"]:
        name = row["definitionId"]
        for entry in row["stores"]:
            zone = state.region(entry["region"])
            kind = entry["kind"]
            policy = zone.policy
            caps = dict(getattr(policy, kind + "_caps"))
            caps[name] = min(caps.get(name, 2**53 - 1), entry.get("max", 2**53 - 1))
            minimums = {**getattr(policy, kind + "_minimums"), name: entry["min"]}
            updated = replace(policy, **{kind + "_caps": caps, kind + "_minimums": minimums})
            state = state.with_region(adjust_quantity(replace(zone, policy=updated), kind, name,
                                                       entry["initial"], attachments=state.attachments))
    return state


def recycle(state, member, params):
    from .match import transfer_members
    source = state.placements.get(member)
    target = params["target"]["region"]
    if not source or target not in state.regions:
        raise BusinessFailure("BUSINESS-001", "请先放置待回收实例并指定可用的回收区")
    return transfer_members(state, source.region_id, target, (member,))
