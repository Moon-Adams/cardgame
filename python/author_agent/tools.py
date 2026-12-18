"""Explicit dispatch only. No file or host operations are model-callable."""
from copy import deepcopy
from collections.abc import Mapping
from ..native_author.rules_invocation import edit_invocation
from ..native_author.game_export import project_digest
from .context import read_context, methods
from . import creation, turn_parameters
from .cycle_play import play_rounds
from .validation import validate_candidate, compile_candidate, playtest, play_choices

STRING = {"type": "string", "minLength": 1}
FACING = {"type": "string", "enum": ["face_up", "face_down"]}


def params(fields, *required):
    return dict(type="object", properties=fields, required=list(required), additionalProperties=False)


SETUP = params({"regions": {"type": "array", "items": params({
    "id": STRING, "ordered": {"type": "boolean"},
    "members": {"type": "array", "items": STRING}}, "id", "members", "ordered")}})
SPECS = {
    **creation.SPECS,
    "list_turn_parameters": ("列出工程已启用的轮流行动数值、中文名称和参数 ID。", params({})),
    "edit_turn_parameter": ("用 list_turn_parameters 列出的参数 ID 修改一项数值。修改后请编译并预览。",
                            params({"parameter_id": STRING, "value": {"type": "integer"}},
                                   "parameter_id", "value")),
    "edit_finish_order": ("设置地图已有排名中是否自动排定最后一组，保留棋子与终点。",
                          params({"map_id": STRING, "rank_last": {"type": "boolean"}}, "map_id", "rank_last")),
    "edit_landing": ("替换已有碰撞规则的普通格清单，保留分组。未选的地点免撞。",
                     params({"map_id": STRING, "locations": {"type": "array", "minItems": 1,
                             "uniqueItems": True, "items": STRING}}, "map_id", "locations")),
    "play_rounds": ("用当前候选实际开局并按轮发牌、选牌与结算。可填预期胜分检查是否达标。",
        params({"flow_id":STRING, "max_rounds":{"type":"integer","minimum":1,"maximum":128},
                "target_score":{"type":"integer","minimum":1}}, "flow_id")),
    "play_choices": ("按玩家 ID 提交所选牌 ID，比较真实结算", params({
        "flow_id": STRING, "choices": {"type": "object", "minProperties": 1,
                                       "additionalProperties": STRING},
        "expected": params({"exit": STRING, "lifecycle": STRING,
                            "scores": {"type": "object", "additionalProperties": {"type": "integer"}}},
                           "exit", "scores", "lifecycle")}, "flow_id", "choices", "expected")),
    "validate": ("校验当前候选", params({})),
    "compile": ("装配、编译并临时开局", params({"setup": SETUP})),
    "playtest": ("执行已保存事件并核对结果，可指定 preceding 前序事件 ID 列表", params({
        "setup": SETUP, "expected": params({"eventId": STRING, "member": STRING,
        "preceding": {"type": "array", "items": STRING},
        "facing": FACING, "region": STRING, "exit": STRING, "lifecycle": STRING,
        "scores": {"type": "object", "additionalProperties": {"type": "integer"}}},
        "eventId")}, "setup", "expected")),
    "get_project": ("读取已授权规则与调用参数", params({})),
    "list_objects": ("按 ID 查定义或实例", params({"id": STRING})),
    "list_methods": ("按创建或更新列出支持的方法与参数", params({"operation": {"enum": ["create", "update"], "type": "string"}})),
    "edit_invocation": ("仅修改已有 Z.FACE 调用的朝向", params({
        "invocation_id": STRING, "bindings": params({"facing": FACING}, "facing")},
        "invocation_id", "bindings")),
    "preview_changes": ("查看相对原件的差异", params({})),
}


def list_tools(session):
    return [dict(name=k, description=d, parameters=deepcopy(p), version="author-tools/1",
                 returns=["ok", "revision", "changes", "data", "diagnostics"])
            for k, (d, p) in SPECS.items()]


def update(project, invocation_id, bindings):
    doc = project["document"]
    matches = [v for v in doc.get("invocations", []) if v["id"] == invocation_id]
    if len(matches) != 1:
        raise ValueError("invocation_id 不存在或重复")
    op = matches[0]
    if op["methodBinding"]["methodId"] not in {m["methodId"] for m in methods()}:
        raise ValueError("只允许修改 Z.FACE")
    owners = [e for e in doc.get("events", [])
              for segment in ("paymentInvocationIds", "resultInvocationIds")
              for ref in (e.get("segments") or {}).get(segment, []) if ref == invocation_id]
    if (len(owners) != 1 or owners[0]["id"] != op.get("eventId")
            or owners[0].get("flowId") != op.get("flowId")):
        raise ValueError("调用与事件或流程归属不一致")
    return edit_invocation(project, invocation_id, op["receiverBinding"]["instanceId"],
                           "Z.FACE", bindings, operation="update")


def _edit_map(project, tool, args):
    from ..native_author import movement_rules as move
    if tool == "edit_finish_order":
        key, collection, patch = "finishOrders", "finish", {"rankLast": args["rank_last"]}
    else:
        key, collection, patch = "landingRules", "landing", {"locations": list(args["locations"])}
    targets = [r for r in (project["document"].get("initialSetup") or {}).get(key, [])
               if r["mapId"] == args["map_id"]]
    if len(targets) != 1:
        raise creation.EditError("$.args.map_id", "请选择已有对应设置的地图")
    edit = move.MoveRuleEdit(collection, args["map_id"], {**targets[0], **patch})
    result = move.apply_movement_rules(project, edit)
    if not result.ok:
        problem = result.diagnostics[0]
        raise creation.EditError(problem.path, problem.message.removeprefix(problem.path + " · "))
    return result.package


def call_tool(session, request):
    from jsonschema import Draft202012Validator
    s = session
    name, args, path = "", {}, "$"
    data = None
    errors = []
    try:
        path = "$.version"
        if not isinstance(request, Mapping):
            raise ValueError("请求必须是对象")
        name, args = request.get("tool"), request.get("args")
        if request.get("version") != "author-tools/1":
            raise ValueError("协议版本错误")
        path = "$.generation"
        if s.cancelled or request.get("generation") != s.generation:
            raise ValueError("已取消或替换工程")
        path = "$.revision"
        if type(request.get("revision")) is not int or request["revision"] != s.revision:
            raise ValueError("候选已过期")
        path = "$.baseline"
        if project_digest(s.original) != s.baseline:
            raise ValueError("基线已更改")
        path = "$.tool"
        if name not in SPECS:
            raise ValueError("未知工具")
        path = "$.args"
        error = next(Draft202012Validator(SPECS[name][1]).iter_errors(args), None)
        if error:
            path = "$.args" + error.json_path[1:]
            raise ValueError(error.message)
        if name in ("validate", "compile", "playtest", "play_choices", "play_rounds"):
            fn = {"validate": validate_candidate, "compile": compile_candidate, "playtest": playtest, "play_choices": play_choices, "play_rounds": play_rounds}[name]
            s.validation = None
            data = fn(s.candidate, **args)
            errors = data["diagnostics"]
            if not errors:
                s.validation = project_digest(s.candidate)
        elif name == "get_project":
            data = read_context(s.candidate)
        elif name == "list_objects":
            data = [o for o in read_context(s.candidate)["objects"]
                    if "id" not in args or o["id"] == args["id"]]
        elif name == "list_methods":
            if args.get("operation") == "create":
                from ..native_author.rules_invocation import editable_methods, author_params
                data = [dict(m, authorParameters=author_params(m))
                        for m in editable_methods(creation.method_catalog(s.candidate), creation.INVOCATION_METHODS)
                        if m["methodId"] != "M.END" or s.candidate["document"]["schemaVersion"] in ("0.2.11", "0.2.12")]
            else:
                data = methods()
        elif name == "list_turn_parameters":
            data = {"parameters": turn_parameters.parameters(s.candidate)}
        elif name == "edit_turn_parameter":
            s.replace(turn_parameters.edit(s.candidate, **args))
        elif name in ("edit_finish_order", "edit_landing"):
            s.replace(_edit_map(s.candidate, name, args))
        elif name in creation.SPECS:
            s.replace(creation.edit(s.candidate, name, args))
            if name == "new_project":
                s.new_document = True
        elif name == "preview_changes":
            s.preview = project_digest(s.candidate)
        elif name == "edit_invocation":
            path = "$.document.invocations"
            result = update(s.candidate, **args)
            if result.ok:
                s.replace(result.package)
            else:
                raise ValueError(str(result.diagnostics))
    except (ValueError, TypeError, KeyError, IndexError, AttributeError) as exc:
        errors = [dict(stage=str(name) or "request", objectId=next((v for k, v in args.items() if k.endswith("_id")), None)
                       if isinstance(args, dict) else None, fieldPath=getattr(exc, "path", path), message=str(exc))]
    return deepcopy(dict(ok=not errors, revision=s.revision, changes=s.changes(),
                         diagnostics=errors, data=data))
