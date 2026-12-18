"""Compile marker/1 declarations and validate the supported event calls."""
from copy import deepcopy
from functools import cache
import json
import re

from jsonschema import Draft202012Validator
from referencing import Registry, Resource

from ..domain.match_options import opening_member_kinds
from ..model.loader import schema_dir_for_version
from .host_fields import FieldError

KIND = "marker/1"
SELECT_KIND = "marker-select/1"
PATH = "/initialSetup/markerRules"
METHODS = {
    "H.GRANT": "GrantCall",
    "T.MARKER_COUNT": "CountCall",
    "T.MARKER_REMOVE": None,
    "T.REATTACH": "ReattachCall",
}


@cache
def validator(name):
    root = schema_dir_for_version("0.2.12")
    schemas = [json.loads((root / file).read_text(encoding="utf-8")) for file in (
        "marker-v1.schema.json", "identity.schema.json", "host-lifecycle-v1.schema.json",
    )]
    registry = Registry().with_resources(
        (schema["$id"], Resource.from_contents(schema)) for schema in schemas
    )
    return Draft202012Validator({"$ref": schemas[0]["$id"] + "#/$defs/" + name}, registry=registry)


def check(name, value, path):
    error = next(validator(name).iter_errors(value), None)
    if error:
        raise FieldError(path + error.json_path[1:], error.message)


def marker_params(defaults, overrides, path):
    for name, value in overrides.items():
        if name not in defaults or type(value) is not type(defaults[name]):
            raise FieldError(path + "/" + name, "请选择标记已声明且类型一致的参数")
    return {**defaults, **overrides}


def _targets(doc, setup):
    opening = opening_member_kinds(doc.get("definitions", ()), setup)
    refs = {kind: {row["id"] for row in doc.get("definitions", ()) if row["kind"] == kind}
            for kind in ("player", "region")}
    refs["match"] = {"$match"}
    refs["flow"] = {flow["id"] for flow in doc.get("flows", ())}
    refs["real_state"] = {state for flow in doc.get("flows", ()) for state in flow.get("states", ())}
    refs["material"] = set(opening)
    for identifier, kind in opening.items():
        refs.setdefault(kind, set()).add(identifier)
    return refs


def _check_target(ref, targets, path):
    kind, identifier = ref.get("kind"), ref.get("instanceId")
    if not isinstance(kind, str) or not isinstance(identifier, str):
        raise FieldError(path, "请选择实例类型及编号")
    if identifier in targets.get(kind, ()):
        return
    dynamic = (kind not in ("match", "player", "flow", "real_state")
               and re.fullmatch(r"runtime-[1-9][0-9]*", identifier)
               and not any(identifier in ids for ids in targets.values()))
    if not dynamic:
        raise FieldError(path, "请选择已声明且类型一致的实例")


def _integer(value, path):
    if type(value) is not int:
        raise FieldError(path, "请输入整数")


def marker_fields(body):
    """Read an imported profile without modifying its snapshot or older inline definitions."""
    profile = body.get("x-author-profile")
    if not isinstance(profile, dict):
        return body
    return {**body, **{k: profile[k] for k in ("attachmentKinds", "defaultUses") if k in profile}}


def compile_markers(doc):
    setup = doc.get("initialSetup") or {}
    if "markerRules" not in setup:
        if "markerSelectors" in setup:
            raise FieldError("/initialSetup/markerSelectors", "请先声明实例标记规则")
        return [], set()

    author = setup["markerRules"]
    check("AuthorMarkers", author, PATH)
    definitions = {d["id"]: (i, d) for i, d in enumerate(doc.get("definitions", ()))}
    events = {e["id"]: e for e in doc.get("events", ())}
    rules = {}
    targets = _targets(doc, setup)
    for index, spec in enumerate(author["rules"]):
        path = f"{PATH}/rules/{index}"
        definition_id = spec["definitionId"]
        def_index, definition = definitions.get(definition_id, (None, {}))
        body = definition.get("body") or {}
        if definition.get("kind") != "material" or body.get("materialKind") != "marker":
            raise FieldError(path + "/definitionId", "请选择标记物料定义")
        if definition_id in rules:
            raise FieldError(path + "/definitionId", "标记定义只能配置一次")
        if "endAction" in spec and spec["endAction"]["eventId"] not in events:
            raise FieldError(path + "/endAction/eventId", "找不到标记结束事件")

        body_path = f"/definitions/{def_index}/body"
        body = marker_fields(body)
        remaining = body.get("defaultUses")
        if remaining == "":
            remaining = None
        if remaining is not None:
            _integer(remaining, body_path + "/defaultUses")
            check("Count", remaining, body_path + "/defaultUses")
        limit = spec.get("maxUses")
        if limit is not None:
            _integer(limit, path + "/maxUses")
            if remaining is None or remaining > limit:
                raise FieldError(path + "/maxUses", "补充上限需要计次且不能小于初始次数")
        if "timer" in spec:
            _integer(spec["timer"]["duration"], path + "/timer/duration")
        for name, value in spec["defaults"].items():
            if isinstance(value, float):
                raise FieldError(path + "/defaults/" + name, "标记参数数值必须为整数")
        if spec["endOnExhaustion"] and remaining in (None, 0):
            raise FieldError(path + "/endOnExhaustion", "耗尽时结束需要正的初始次数")

        kinds = body.get("attachmentKinds")
        if not isinstance(kinds, list) or not kinds:
            raise FieldError(body_path + "/attachmentKinds", "请至少选择一种允许附着的宿主类型")
        for i, kind in enumerate(kinds):
            check("AttachmentKind", kind, f"{body_path}/attachmentKinds/{i}")
        if len(set(kinds)) != len(kinds):
            raise FieldError(body_path + "/attachmentKinds", "允许附着的宿主类型不能重复")
        rules[definition_id] = {
            "rule": deepcopy(spec), "attachmentKinds": list(kinds), "defaultUses": remaining,
        }

    calls = set()
    selectors = {}
    raw_selectors = setup.get("markerSelectors", [])
    if not isinstance(raw_selectors, list):
        raise FieldError("/initialSetup/markerSelectors", "标记选择须为列表")
    invocations = {row["id"]: row for row in doc.get("invocations", ())}
    for i, selector in enumerate(raw_selectors):
        path = f"/initialSetup/markerSelectors/{i}"
        fields = {"invocationId", "grantInvocationId"}
        if (not isinstance(selector, dict) or not fields <= selector.keys()
                or selector.keys() - (fields | {"host", "otherwise"})):
            raise FieldError(path, "请选择使用动作及对应的授予来源")
        for name in fields:
            check("Id", selector[name], path + "/" + name)
        if "otherwise" in selector:
            check("Id", selector["otherwise"], path + "/otherwise")
        destination = selector["invocationId"]
        grant = invocations.get(selector["grantInvocationId"], {})
        grant_binding = grant.get("methodBinding") or {}
        if destination not in invocations or destination in selectors or grant_binding.get("methodId") != "H.GRANT":
            raise FieldError(path, "标记选择需要唯一的使用动作及已有的授予动作")
        if "otherwise" in selector:
            selected_call = invocations[destination]
            target_binding = selected_call.get("methodBinding") or {}
            params = selected_call.get("parameters")
            action_binding = invocations.get(selector["otherwise"], {}).get("methodBinding") or {}
            if (target_binding.get("methodId") != "T.MARKER_COUNT"
                    or not isinstance(params, dict) or params.get("operation", "consume") != "consume"
                    or action_binding.get("methodId") != "H.WRITE"):
                raise FieldError(path + "/otherwise", "只有消耗标记次数可选择已有的属性写入作为备用动作")
        if "host" in selector:
            check("AttachmentTarget", selector["host"], path + "/host")
            _check_target(selector["host"], targets, path + "/host")
        selectors[destination] = deepcopy(selector)
    selected_calls = set()
    for i, call in enumerate(doc.get("invocations", ())):
        binding = call.get("methodBinding") or {}
        method = binding.get("methodId")
        if method not in METHODS:
            continue
        path = f"/invocations/{i}"
        if method == "T.MARKER_COUNT" and binding.get("version", "0.1.2") != "0.1.2":
            raise FieldError(path + "/methodBinding/version", "标记实例计次需要 T.MARKER_COUNT@0.1.2")
        params = call.get("parameters")
        receiver = call.get("receiverBinding") or {}
        schema = METHODS[method]
        if schema is not None:
            check(schema, params, path + "/parameters")
        elif params != {}:
            raise FieldError(path + "/parameters", "移除操作使用接收者，参数请留空")
        if method == "H.GRANT":
            _check_target(receiver, targets, path + "/receiverBinding")
            _check_target(params["host"], targets, path + "/parameters/host")
            config = rules.get(params["markerDef"])
            if config is None:
                raise FieldError(path + "/parameters/markerDef", "请先配置授予标记的规则")
            if params["host"]["kind"] not in config["attachmentKinds"]:
                raise FieldError(path + "/parameters/host", "该标记不能附加在此类对象")
            marker_params(config["rule"]["defaults"], params["params"], path + "/parameters/params")
        else:
            if receiver.get("kind") != "material":
                raise FieldError(path + "/receiverBinding", "请选择标记物料实例接收者")
            if method == "T.MARKER_COUNT":
                _integer(params["count"], path + "/parameters/count")
                if receiver.get("instanceId") != params["markerRef"]["instanceId"]:
                    raise FieldError(path + "/parameters/markerRef", "计次引用需与接收者一致")
            if method == "T.REATTACH":
                _check_target(params["host"], targets, path + "/parameters/host")
            if receiver.get("instanceId") != "$selected":
                _check_target({**receiver, "kind": "marker"}, targets, path + "/receiverBinding")
            if receiver.get("instanceId") == "$selected":
                if call["id"] not in selectors:
                    raise FieldError(path + "/receiverBinding", "标记占位接收者需要声明实例选择")
                selected_calls.add(call["id"])
        segments = events.get(call.get("eventId"), {}).get("segments") or {}
        if not any(call["id"] in segments.get(k, ()) for k in ("paymentInvocationIds", "resultInvocationIds")):
            raise FieldError(path, "请将动作加入支付或结果段")
        calls.add(call["id"])
    if selectors.keys() - selected_calls:
        raise FieldError("/initialSetup/markerSelectors", "标记选择只能用于标记动作的占位接收者")
    plans = [{"kind": KIND, "sourcePath": PATH, "rules": list(rules.values())}]
    if selectors:
        plans.append({"kind": SELECT_KIND, "sourcePath": "/initialSetup/markerSelectors", "selectors": selectors})
    return plans, calls