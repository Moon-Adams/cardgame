"""Candidate-only rule authoring through the native editor operations."""

from collections.abc import Mapping
from copy import deepcopy
import json

from jsonschema import Draft202012Validator

from ..native_author import material_document as md
from ..native_author import material_families, material_maps, material_pawns, material_sites
from ..native_author import rules_cards, rules_definitions, rules_document as rd
from ..native_author import rules_event, rules_flow, rules_flow_authoring, rules_invocation
from ..native_author import rules_material_instances, rules_placement, rules_query, rules_result, rules_subscription


DEFAULT_VERSION = "0.2.9"
SEMANTIC_VERSIONS = {DEFAULT_VERSION: DEFAULT_VERSION, "0.2.11": "0.2.10", "0.2.12": "0.2.12"}
from .parameters import STRING, OBJECT, _enum, _array, _params

IDS = _array(STRING)
SEGMENT_IDS = {"type": "array", "items": STRING}
MATERIAL_KINDS = ("card", "map", "pawn", "site_piece", *material_families.FAMILY_KINDS)
INVOCATION_METHODS = (
    "Z.TRANSFER", "Z.FLIP_BATCH", "Z.ORDER", "Z.ADJUST", "Z.SPATIAL",
    "Z.INSERT", "Z.EXCHANGE", "Z.FACE", "Z.SHUFFLE", "T.CARD_FLIP",
    "T.FORM", "M.END",
)
SPECS = {
    "new_project": ("生成空白候选工程，默认 0.2.9；0.2.11 和 0.2.12 支持末尾结束本局", _params({
        "package_id": STRING, "name": {"type": "string"},
        "schema_version": _enum(*SEMANTIC_VERSIONS)}, "package_id")),
    "create_material": ("在指定快照创建物料模板。首个快照可用 package_id 命名；"
                        "新增地图必须给 locations", _params({
        "material_id": STRING, "kind": _enum(*MATERIAL_KINDS),
        "import_id": STRING, "package_id": STRING, "locations": IDS},
        "material_id", "kind")),
    "edit_attribute": ("新增、改值或删除快照内的卡牌模板属性。add/set 给 type 和 value，"
                       "枚举成员、集合容量等写入 declaration_patch", _params({
        "material_id": STRING, "import_id": STRING, "name": STRING,
        "operation": _enum("add", "set", "remove"),
        "type": _enum("integer", "enum", "bool", "ref", "bounded_set"),
        "value": {}, "declaration_patch": _params({
            "enumValues": IDS, "itemType": STRING, "refKind": STRING,
            "minCount": {"type": "integer"}, "maxCount": {"type": "integer"}}),
        "remove_min_count": {"type": "boolean"}}, "material_id", "name", "operation")),
    "edit_definition": ("新建、改名、设容量或移除玩家/区域；"
                        "draft 支持 fields、capacity、toId", _params({
        "kind": _enum(*rules_definitions.DEFINITION_KINDS), "definition_id": STRING,
        "operation": _enum(*rules_definitions.OPERATIONS),
        "draft": _params({"fields": IDS, "capacity": {"type": "integer"}, "toId": STRING})},
        "kind", "definition_id", "operation")),
    "edit_instances": ("批量登记或移除开局实例；卡实例和其他物料实例沿用原生的独立清单",
                       _params({"definition_id": STRING, "instance_ids": IDS,
                                "kind": _enum("card", "material"),
                                "operation": _enum("append", "remove")},
                               "definition_id", "instance_ids", "kind", "operation")),
    "edit_card_override": ("设置开局卡牌的字段覆盖，inherit 恢复继承，null 写入显式空值",
                           _params({"card_id": STRING, "field": STRING,
                                    "mode": _enum(*rules_cards.OVERRIDE_MODES), "value": {}},
                                   "card_id", "field", "mode")),
    "edit_placement": ("设置或清除成员开局摆放；设置时给 region_id，可选 facing",
                       _params({"member_id": STRING, "region_id": STRING,
                                "facing": _enum(*rules_placement.FACINGS),
                                "operation": _enum(*rules_placement.PLACEMENT_OPERATIONS)},
                               "member_id", "operation")),
    "edit_flow": ("编辑流程；create/add_state/remove_state/reorder_states 给 states，"
                  "rename 给含新流程 ID 的单项 states", _params({
        "flow_id": STRING, "operation": _enum(*rules_flow.FLOW_OPERATIONS), "states": IDS},
        "flow_id", "operation")),
    "edit_input_round": ("设置流程中的输入轮及可选选牌位置", _params({
        "flow_id": STRING, "declaration": _params({
            "id": STRING, "stateId": STRING, "participants": IDS,
            "cardChoice": {"anyOf": [_params({
                "inputField": STRING, "regionByPlayer": {
                    "type": "object", "additionalProperties": STRING}},
                "inputField", "regionByPlayer"), {"type": "null"}]},
        }, "id", "stateId", "participants")}, "flow_id", "declaration")),
    "edit_event": ("新建、改名、移除事件或更新支付和结果段。create 的 trigger 给 flowId、"
                   "binding.state、状态迁移给 control.transition 和 priority；rename 给 trigger.id", _params({
        "event_id": STRING, "operation": _enum("create", "rename", "remove", "update_segments"),
        "trigger": _params({"id": STRING, "flowId": STRING,
                            "binding": _params({"state": STRING}, "state"),
                            "control": _params({"transition": STRING}, "transition"),
                            "priority": {"type": "integer"}, "quota": OBJECT}),
        "payment": SEGMENT_IDS, "result": SEGMENT_IDS}, "event_id", "operation")),
    "edit_event_subscription": ("设置或清除事件段订阅、限次或工程自动推进预算", _params({
        "event_id": STRING, "operation": _enum(*rules_subscription.EVENT_OPERATIONS),
        "trigger": _params({"eventId": STRING, "segment": _enum(*rules_subscription.TRIGGER_SEGMENTS)},
                           "eventId", "segment"),
        "quota": _params({"max": {"type": "integer"}, "period": _enum(*rules_subscription.QUOTA_PERIODS),
                          "owner": {"anyOf": [_enum(*rules_subscription.QUOTA_OWNERS),
                                             _params({"playerExpr": STRING}, "playerExpr")]}},
                         "max", "period"),
        "step_limit": {"type": "integer"}}, "operation")),
    "edit_query": ("编辑查询图。create 的 draft 给 basis、nodes、exits，"
                   "rename 给 toId；增删节点或出口给 node/nodeId/exit/exitId", _params({
        "query_id": STRING, "operation": _enum(*rules_query.OPERATIONS),
        "draft": _params({"basis": STRING, "nodes": _array(OBJECT), "exits": _array(OBJECT),
                          "toId": STRING, "node": OBJECT, "nodeId": STRING,
                          "exit": OBJECT, "exitId": STRING})}, "query_id", "operation")),
    "edit_condition": ("复制查询布尔出口、清空条件，或在 0.2.11 或 0.2.12 提供锁定输入分支图",
                       _params({"event_id": STRING,
                                "operation": _enum("copy", "clear", "set_input_graph"),
                                "collection": _enum("queries", "patterns"), "query_id": STRING,
                                "exit_id": STRING, "condition": STRING,
                                "graph": _params({"basis": _enum("locked_input"),
                                                  "nodes": _array(OBJECT), "exits": _array(OBJECT)},
                                                 "basis", "nodes", "exits")}, "event_id", "operation")),
    "create_invocation": ("新建对象方法调用，将它追加到所属事件的支付或结果段。"
                          "bindings 传目录中的作者参数；M.END 仅可用于 0.2.11 或 0.2.12 结果段末尾",
                          _params({"invocation_id": STRING, "receiver_id": STRING,
                                   "method_id": _enum(*INVOCATION_METHODS),
                                   "bindings": OBJECT, "event_id": STRING,
                                   "segment": _enum("payment", "result")},
                                  "invocation_id", "receiver_id", "method_id", "bindings",
                                  "event_id", "segment")),
    "edit_result_view": ("配置或清除已提交终局的展示字段", _params({
        "operation": _enum("apply", "remove"), "fields": _array(_params({
            "source": _enum(*rules_result.RESULT_SOURCES), "visibleTo": STRING,
            "regionId": STRING}, "source", "visibleTo"))}, "operation")),
}


class EditError(ValueError):
    """A native authoring diagnostic with its original field location."""

    def __init__(self, path, message):
        super().__init__(f"{path} {message}")
        self.path = path


def _require(diagnostics):
    if diagnostics:
        issue = diagnostics[0]
        if isinstance(issue, Mapping):
            raise EditError(issue.get("path", "$"), issue["message"])
        raise EditError(issue.path, issue.message)


def _accept(result):
    _require(result.diagnostics)
    if not result.ok:
        raise ValueError("编辑未生成候选")
    return result.package


def _new_project(_project, package_id, name=None, schema_version=DEFAULT_VERSION):
    # 新工程使用所选发布目录的语义版本；旧工程的兼容组合在 edit() 中保留。
    document = dict(schemaVersion=schema_version, semanticVersion=schema_version,
                    packageId=package_id, revision=0, definitions=[])
    if name is not None:
        document["metadata"] = {"name": name}
    candidate = rd.empty_rules_project(document)
    _require(rd.validate_rules_project(candidate))
    return candidate


def _material_package(project, import_id, package_id=None):
    snapshots = project.get("materialImports") or []
    if not snapshots and import_id is None:
        return md.empty_material_package(
            package_id or f"{project['document']['packageId']}-materials"), None

    selected = [snapshot for snapshot in snapshots if snapshot["importId"] == import_id]
    if import_id is None and len(snapshots) == 1:
        selected = snapshots
    if len(selected) != 1:
        raise EditError("$.materialImports", "请提供可唯一定位物料快照的 import_id")
    snapshot = selected[0]
    if package_id is not None and package_id != snapshot["packageId"]:
        raise EditError("$.package_id", "package_id 与所选快照不一致")
    package = md.empty_material_package(snapshot["packageId"], snapshot["revision"])
    for key in ("materials", "assets", "files", "dependencies"):
        package[key] = deepcopy(snapshot[key])
    return package, snapshot


def _save_material(project, package, snapshot):
    if snapshot is None:
        outcome = rd.import_material_snapshot(project, md.write_material_package(package))
    else:
        if all(snapshot[key] == package[key]
               for key in ("materials", "assets", "files", "dependencies")):
            return deepcopy(project)
        package = _accept(md.prepare_next_revision(package))
        outcome = rd.update_material_snapshot(
            project, snapshot["importId"], md.write_material_package(package))
    _require(outcome.diagnostics)
    if not outcome.ok:
        raise ValueError("编辑未生成物料快照")
    if snapshot is not None:
        # The native update owns the new content and digest. Retain any envelope
        # metadata the current project already carried.
        for index, previous in enumerate(project["materialImports"]):
            if previous["importId"] == snapshot["importId"]:
                outcome.project["materialImports"][index] = {
                    **deepcopy(previous), **outcome.snapshot}
                break
    return outcome.project


def _create_material(project, material_id, kind, import_id=None, package_id=None,
                     locations=None):
    if kind != "map" and locations is not None:
        raise EditError("$.locations", "locations 只用于地图")
    if any(item["id"] == material_id
           for item in project["document"].get("definitions", [])):
        raise EditError("$.material_id", f"定义 ID 已存在：{material_id}")
    if any(md.find_material(snapshot, material_id)
           for snapshot in project.get("materialImports", [])):
        raise EditError("$.material_id", f"物料 ID 已存在：{material_id}")
    package, snapshot = _material_package(project, import_id, package_id)
    if kind == "card":
        result = md.add_card_material(package, material_id)
    elif kind == "map":
        result = material_maps.edit_map(package, material_id, locations or [], "create")
    elif kind == "pawn":
        result = material_pawns.edit_pawn(package, material_id, operation="create")
    elif kind == "site_piece":
        result = material_sites.edit_site(package, material_id, operation="create")
    else:
        result = material_families.edit_family(package, material_id, kind, operation="create")
    return _save_material(project, _accept(result), snapshot)


def _edit_attribute(project, material_id, name, operation, import_id=None, **fields):
    package, snapshot = _material_package(project, import_id)
    material = md.find_material(package, material_id)
    if not material or "cardAttributes" not in material.get("body", {}):
        raise EditError("$.material_id", f"{material_id} 不是所选快照中的卡牌模板")
    if operation == "remove":
        if fields:
            raise EditError("$.operation", "remove 仅使用属性名称")
        change = md.FieldChange(operation, name)
    else:
        if "type" not in fields or "value" not in fields:
            raise EditError("$.value", "add/set 必须提供 type 和 value")
        patch = fields.get("declaration_patch")
        remove_keys = ("minCount",) if fields.get("remove_min_count") else ()
        change = md.FieldChange(operation, name, fields["type"], typed_value=fields["value"],
                                declaration_patch=patch, declaration_remove_keys=remove_keys)
    result = md.apply_card_field_changes(package, material_id, [change])
    return _save_material(project, _accept(result), snapshot)


def _edit_definition(project, kind, definition_id, operation, draft=None):
    if operation in ("create", "rename"):
        target = definition_id if operation == "create" else (draft or {}).get("toId")
        if any(md.find_material(snapshot, target) for snapshot in project.get("materialImports", [])):
            raise EditError("$.definition_id", f"物料定义 ID 已存在：{target}")
    return _accept(rules_definitions.edit_definition(project, kind, definition_id, draft, operation))


def _edit_instances(project, definition_id, instance_ids, kind, operation):
    edit_instances = (rules_cards.edit_cards if kind == "card"
                      else rules_material_instances.edit_instances)
    return _accept(edit_instances(project, definition_id, instance_ids, operation))


def _edit_override(project, card_id, field, mode, **fields):
    if (mode == "set") != ("value" in fields):
        raise EditError("$.value", "只有 set 需要 value")
    return _accept(rules_cards.edit_override(project, card_id, field, mode, fields.get("value")))


def _edit_placement(project, member_id, operation, region_id=None, facing=None):
    if operation == "clear":
        if region_id is not None or facing is not None:
            raise EditError("$.operation", "clear 仅使用成员 ID")
        return _accept(rules_placement.clear_placement(project, member_id))
    if region_id is None:
        raise EditError("$.region_id", "set 必须指定区域")
    return _accept(rules_placement.set_placement(project, member_id, region_id, facing))


def _edit_flow(project, flow_id, operation, states=None):
    return _accept(rules_flow.edit_flow(project, flow_id, operation, states))


def _edit_input_round(project, flow_id, declaration):
    players = set(rules_result.declared_player_ids(project))
    for index, player in enumerate(declaration["participants"]):
        if player not in players:
            raise EditError(f"$.declaration.participants[{index}]", f"玩家未声明：{player}")
    return _accept(rules_flow_authoring.edit_input_round(project, flow_id, declaration))


def _by_id(document, collection, identity):
    matches = [one for one in document.get(collection, []) if one["id"] == identity]
    if len(matches) != 1:
        raise EditError(f"$.document.{collection}", f"ID {identity!r} 不存在或重复")
    return matches[0]


def _edit_event(project, event_id, operation, trigger=None, payment=None, result=None):
    document = project["document"]
    if operation == "create":
        trigger = trigger or {}
        flow = _by_id(document, "flows", trigger.get("flowId"))
        state = trigger.get("binding", {}).get("state")
        if state not in flow["states"]:
            raise EditError("$.trigger.binding.state", "状态必须属于所指定流程")
        target = trigger.get("control", {}).get("transition")
        if target is None and document["schemaVersion"] == DEFAULT_VERSION:
            raise EditError("$.trigger.control.transition", "0.2.9 事件必须指定末尾目标")
        if target is not None:
            if target not in flow["states"]:
                raise EditError("$.trigger.control.transition", "末尾目标必须属于所指定流程")
            if "priority" not in trigger:
                raise EditError("$.trigger.priority", "声明状态迁移必须提供优先级")
    for ids in (payment or [], result or []):
        for invocation_id in ids:
            call = _by_id(document, "invocations", invocation_id)
            event = _by_id(document, "events", event_id)
            if call.get("eventId") != event_id or call.get("flowId") != event["flowId"]:
                raise EditError("$.document.invocations", f"{invocation_id} 不属于事件 {event_id}")
    candidate = _accept(rules_event.edit_event(
        project, event_id, operation, trigger=trigger, payment=payment, result=result))
    if operation == "update_segments":
        _validate_end_order(candidate["document"], event_id)
    return candidate


def _edit_event_subscription(project, operation, event_id=None, **fields):
    if not operation.endswith("_step_limit") and event_id is None:
        raise EditError("$.event_id", "此操作需要事件 ID")
    return _accept(rules_subscription.edit_subscription(project, event_id, operation, **fields))


def _edit_query(project, query_id, operation, draft=None):
    return _accept(rules_query.edit_query(project, query_id, operation, draft))


def _edit_condition(project, event_id, operation, **fields):
    if operation == "set_input_graph":
        if set(fields) != {"graph"}:
            raise EditError("$.graph", "set_input_graph 只接收完整的锁定输入图")
        return _set_input_graph(project, event_id, fields["graph"])
    if operation == "clear":
        if fields:
            raise EditError("$.operation", "clear 仅使用事件 ID")
        return _accept(rules_event.edit_event(project, event_id, "clear_condition"))
    if "graph" in fields:
        raise EditError("$.graph", "请用 set_input_graph 编辑锁定输入图")
    if "query_id" not in fields:
        raise EditError("$.query_id", "copy 必须指定查询图")
    trigger = {"collection": fields.get("collection", "queries"), "queryId": fields["query_id"]}
    if "exit_id" in fields:
        trigger["exitId"] = fields["exit_id"]
    if "condition" in fields:
        trigger["condition"] = fields["condition"]
    return _accept(rules_event.edit_event(project, event_id, "copy_condition", trigger=trigger))


def _set_input_graph(project, event_id, graph):
    document = project["document"]
    if document["schemaVersion"] not in ("0.2.11", "0.2.12"):
        raise EditError("$.document.schemaVersion", "本工具的锁定输入图需要 0.2.11")
    event = _by_id(document, "events", event_id)
    flow_id = event["flowId"]
    state = event["binding"]["state"]
    flow = _by_id(document, "flows", flow_id)
    rounds = [entry for entry in flow.get("inputRounds", [])
              if entry["stateId"] == state and entry.get("cardChoice")]
    if len(rounds) != 1:
        raise EditError("$.graph.basis", "事件绑定的状态需要唯一的选牌输入轮")
    choice = rounds[0]["cardChoice"]
    for index, node in enumerate(graph["nodes"]):
        reference = node.get("readFrom")
        if isinstance(reference, Mapping):
            player = reference.get("selectedCardOf")
            if (set(reference) != {"selectedCardOf", "inputField"} or not isinstance(player, str)
                    or player not in choice["regionByPlayer"]
                    or reference["inputField"] != choice["inputField"]):
                raise EditError(f"$.graph.nodes[{index}].readFrom", "选牌来源须绑定该轮参与者和输入字段")
    for index, branch in enumerate(graph["exits"]):
        if (branch.get("flow") != flow_id or branch.get("state") != state
                or branch.get("target") not in flow["states"]):
            raise EditError(f"$.graph.exits[{index}]", "出口的流程、状态或目标与事件不符")
    event["condition"] = {**event.get("condition", {}), "graph": graph}
    _require(rd.validate_rules_project(project))
    # The native query editor checks readFrom against static IDs. Reuse its
    # expression compiler check for the input selector syntax without that index.
    _require(rules_query._compiler_problems(graph, "$.graph", document["schemaVersion"]))
    return project


def _validate_end_order(document, event_id):
    event = _by_id(document, "events", event_id)
    segments = event.get("segments", {})
    end_ids = {one["id"] for one in document.get("invocations", [])
               if one.get("eventId") == event_id
               and one["methodBinding"]["methodId"] == "M.END"}
    if end_ids:
        result = segments.get("resultInvocationIds", [])
        occurrences = [index for index, identity in enumerate(result) if identity in end_ids]
        if (len(end_ids) != 1 or occurrences != [len(result) - 1]
                or end_ids.intersection(segments.get("paymentInvocationIds", []))
                or event.get("control", {}).get("transition")):
            raise EditError("$.document.events.segments",
                            "M.END 必须是所属事件结果段唯一的最后一项，事件不能同时声明状态迁移")


def method_catalog(project):
    version = project["document"]["schemaVersion"]
    if version not in SEMANTIC_VERSIONS:
        raise EditError("$.document.schemaVersion", "工程版本没有可用作者方法目录")
    path = rd.document_schema_dir(version) / "method-catalog.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _create_invocation(project, invocation_id, receiver_id, method_id, bindings,
                       event_id, segment):
    from rules_v1.runtime.wiring import EXECUTABLE_METHODS

    document = project["document"]
    event = _by_id(document, "events", event_id)
    version = document["schemaVersion"]
    if method_id == "M.END" and version not in ("0.2.11", "0.2.12"):
        raise EditError("$.method_id", "M.END 需要 0.2.11 规则工程")
    catalog = method_catalog(project)
    method = rules_invocation.find_method(catalog, method_id)
    if method is None or method_id not in EXECUTABLE_METHODS:
        raise EditError("$.method_id", f"运行端没有接入 {method_id}")
    missing = set(rules_invocation.author_params(method)) - bindings.keys()
    if missing:
        raise EditError("$.bindings", f"缺少参数：{', '.join(sorted(missing))}")
    if "facing" in bindings and bindings["facing"] not in rules_placement.FACINGS:
        raise EditError("$.bindings.facing", "朝向须为 face_up 或 face_down")
    if method_id == "M.END":
        if bindings["source"] != event_id:
            raise EditError("$.bindings.source", "结束来源须为所属事件")
        if not isinstance(bindings["reason"], str) or not bindings["reason"].strip():
            raise EditError("$.bindings.reason", "结束原因须为非空文本")
    candidate = _accept(rules_invocation.edit_invocation(
        project, invocation_id, receiver_id, method_id, bindings,
        catalog=catalog, executable=EXECUTABLE_METHODS))
    call = _by_id(candidate["document"], "invocations", invocation_id)
    call.update(eventId=event_id, flowId=event["flowId"])
    key = "paymentInvocationIds" if segment == "payment" else "resultInvocationIds"
    ids = [*event.get("segments", {}).get(key, []), invocation_id]
    return _edit_event(candidate, event_id, "update_segments", **{segment: ids})


def _edit_result_view(project, operation, fields=None):
    return _accept(rules_result.edit_result(
        project, operation, display={"fields": fields} if fields is not None else None))


EDITORS = {
    "new_project": _new_project,
    "create_material": _create_material,
    "edit_attribute": _edit_attribute,
    "edit_definition": _edit_definition,
    "edit_instances": _edit_instances,
    "edit_card_override": _edit_override,
    "edit_placement": _edit_placement,
    "edit_flow": _edit_flow,
    "edit_input_round": _edit_input_round,
    "edit_event": _edit_event,
    "edit_event_subscription": _edit_event_subscription,
    "edit_query": _edit_query,
    "edit_condition": _edit_condition,
    "create_invocation": _create_invocation,
    "edit_result_view": _edit_result_view,
}


# Load after the elementary editing functions are defined.
from . import round_author
SPECS.update(round_author.SPECS)
EDITORS.update(round_author.EDITORS)


def edit(project, name, args):
    """Return a separate candidate or raise ValueError. Never adopt or save."""
    if not isinstance(name, str) or name not in SPECS:
        raise EditError("$.tool", f"未知创作工具 {name!r}")
    invalid = next(Draft202012Validator(SPECS[name][1]).iter_errors(args), None)
    if invalid is not None:
        raise EditError(invalid.json_path, invalid.message)
    if name != "new_project":
        if not isinstance(project, Mapping):
            raise EditError("$", "工程必须是对象")
        if (project.get("format"), project.get("formatVersion")) != (rd.RULES_FORMAT, "1.0.0"):
            raise EditError("$.formatVersion", "创作工具需要规则工程格式 1.0.0")
        document = project.get("document") or {}
        version = document.get("schemaVersion")
        if (version not in SEMANTIC_VERSIONS or document.get("semanticVersion")
                not in (version, SEMANTIC_VERSIONS[version])):
            raise EditError("$.document.schemaVersion", "创作工具支持 0.2.9/0.2.9 和 0.2.11/0.2.10、0.2.11/0.2.11、0.2.12/0.2.12")
        _require(rd.validate_rules_project(project))
    return EDITORS[name](deepcopy(project), **deepcopy(args))

