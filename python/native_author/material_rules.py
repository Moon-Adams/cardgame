"""Native author transactions for 0.2.12 regional resources."""
from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass

from rules_v1.domain.resource_rules import ResourceError, validate_resources
from rules_v1.runtime.wiring import declared_parameters

from . import material_document as md
from . import rules_document as rd
from .action_groups import SEGMENTS, VERSION, insertion_limit
from .match_options import match_option_definitions

PROFILE = "resource-rules/1"
PATH = "$.document.initialSetup.resourceRules"
CONVERSION_LIMIT = 100
KINDS = {"balance": "余额", "stock": "库存"}
METHODS = {"Z.QUANTITY", "Z.STOCK", "Z.ADJUST", "T.RECYCLE"}


@dataclass(frozen=True)
class StoreEdit:
    definition: str
    region: str
    kind: str
    unit: str = ""
    precision: int = 0
    initial: int = 0
    minimum: int = 0
    maximum: int | None = None
    remove: bool = False


@dataclass(frozen=True)
class ResourceAction:
    name: str
    event: str
    segment: str
    position: int
    operation: str
    kind: str = "stock"
    definition: str | None = None
    source: str | None = None
    target: str | None = None
    amount: int = 0
    member: str | None = None


@dataclass(frozen=True)
class RemoveResourceAction:
    name: str
    event: str
    segment: str


def resource_profile(project: Mapping) -> Mapping:
    return (project["document"].get("initialSetup") or {}).get("resourceRules") or {}


def resource_choices(project: Mapping) -> tuple[dict, dict, dict]:
    doc = project["document"]
    definitions = match_option_definitions(project)
    regions = {row["id"]: row for row in definitions if row["kind"] == "region"}
    templates = {row["id"]: (row.get("body") or {}).get("materialKind")
                 for row in definitions if row["kind"] == "material"}
    setup = doc.get("initialSetup") or {}
    members = {row["id"]: row["definitionId"] for key in ("cards", "materials")
               for row in setup.get(key, ())}
    return regions, templates, members


def _fail(path: str, message: str) -> None:
    raise ResourceError(path, message)


def _store_limits(document: Mapping, region: Mapping, kind: str, key: str,
                  store: Mapping) -> tuple[int, int]:
    setup = document.get("initialSetup") or {}
    policy = (setup.get("matchOptions") or {}).get("regions", {}).get(region["id"], {})
    body = region.get("body") or {}
    permitted = policy.get(kind + "Kinds")
    if permitted is not None and key not in permitted:
        _fail(PATH, f"区域 {region['id']} 的{KINDS[kind]}规则不接受 {key}")
    configured_cap = policy.get(kind + "Caps", {}).get(key, md.SAFE_INTEGER)
    region_cap = (body.get("capacities") or {}).get(key, md.SAFE_INTEGER)
    return store.get("min", 0), min(region_cap, configured_cap, store.get("max", md.SAFE_INTEGER))


def _edit_store(candidate: dict, profile: dict, edit: StoreEdit) -> None:
    regions, templates, _ = resource_choices(candidate)
    if edit.definition not in templates or edit.region not in regions or edit.kind not in KINDS:
        _fail(PATH, "请选择已有物料模板、区域和存储方式")
    rows = profile["resources"]
    resource = next((row for row in rows if row["definitionId"] == edit.definition), None)
    if resource is None:
        if edit.remove:
            _fail(PATH, "找不到要删除的区域配置")
        resource = {"definitionId": edit.definition, "stores": []}
        rows.append(resource)
    stores = resource["stores"]
    previous = next((row for row in stores if (row["region"], row["kind"]) ==
                     (edit.region, edit.kind)), None)
    if edit.remove:
        if previous is None:
            _fail(PATH, "找不到要删除的区域配置")
        stores.remove(previous)
        if not stores:
            rows.remove(resource)
        return
    resource.update(unit=edit.unit.strip(), precision=edit.precision)
    store = {"region": edit.region, "kind": edit.kind, "initial": edit.initial, "min": edit.minimum}
    if edit.maximum is not None:
        store["max"] = edit.maximum
    low, high = _store_limits(candidate["document"], regions[edit.region], edit.kind,
                              edit.definition, store)
    if not 0 <= low <= edit.initial <= high:
        _fail(PATH, f"初始量须在有效额度内（下限 {low}，上限 {high}）")
    if previous is None:
        stores.append(store)
    else:
        stores[stores.index(previous)] = store


def _event_segment(document: Mapping, event_id: str, segment: str):
    event = next((row for row in document.get("events", ()) if row["id"] == event_id), None)
    if event is None or segment not in SEGMENTS:
        _fail("$.document.events", "请选择已有事件的支付段或结果段")
    segments = event.setdefault("segments", {key: [] for key in SEGMENTS.values()})
    return event, segments[SEGMENTS[segment]]


def _action_calls(candidate: dict, profile: dict, event: dict, edit: ResourceAction) -> list[dict]:
    regions, templates, members = resource_choices(candidate)
    path = "$.document.invocations"
    calls = []

    def add(name, method, receiver_kind, receiver, parameters):
        calls.append({
            "id": name, "flowId": event["flowId"], "eventId": event["id"],
            "receiverBinding": {"kind": receiver_kind, "instanceId": receiver},
            "methodBinding": {"methodId": method}, "parameters": parameters,
        })

    if edit.operation == "recycle":
        if edit.member not in members or edit.target not in regions:
            _fail(path, "请选择已登记的实例和回收区")
        add(edit.name, "T.RECYCLE", "material", edit.member, {"target": {"region": edit.target}})
        return calls
    if edit.kind not in KINDS or edit.definition not in templates or edit.source not in regions:
        _fail(path, "请选择有效的存储方式、模板和来源区域")
    if edit.kind == "balance" and templates[edit.definition] != "resource":
        _fail(path, "余额需要资源类型的模板")
    if type(edit.amount) is not int or not 0 < abs(edit.amount) <= md.SAFE_INTEGER:
        _fail(path, "数量请按最小单位填写非零整数")
    denomination = next((row for row in profile["resources"]
                         if row["definitionId"] == edit.definition), {})
    stores = {row["region"]: row for row in denomination.get("stores", ()) if row["kind"] == edit.kind}

    def check_quota(region_id):
        low, high = _store_limits(candidate["document"], regions[region_id], edit.kind,
                                  edit.definition, stores.get(region_id, {}))
        if abs(edit.amount) > high - low:
            _fail(path, f"所填数量超出区域 {region_id} 的可变额度（{low} 至 {high}）")

    check_quota(edit.source)
    if edit.operation == "transfer":
        if edit.amount < 1 or edit.target not in regions or edit.target == edit.source:
            _fail(path, "转移须为正整数，来源和目标须为不同区域")
        check_quota(edit.target)
        method, field, amount = (("Z.QUANTITY", "resource", "quantity") if edit.kind == "balance"
                                 else ("Z.STOCK", "definition", "count"))
        add(edit.name, method, "region", edit.source,
            {field: edit.definition, amount: edit.amount, "target": {"region": edit.target}})
    elif edit.operation in ("adjust", "convert"):
        conversion = edit.operation == "convert"
        if conversion and (edit.kind != "stock" or edit.target not in regions or edit.source not in stores
                           or not 1 <= edit.amount <= CONVERSION_LIMIT):
            _fail(path, f"请选择已配置的库存及放入区域，每次生成 1 至 {CONVERSION_LIMIT} 件")
        add(edit.name, "Z.ADJUST", "region", edit.source,
            {"kind": edit.kind, "key": edit.definition, "delta": -edit.amount if conversion else edit.amount})
        if conversion:
            for index in range(1, edit.amount + 1):
                add(f"{edit.name}.create.{index}", "M.CREATE_T", "match", "$match",
                    {"definitionId": edit.definition, "regionId": edit.target})
            profile["conversions"].append({"debit": edit.name, "create": [row["id"] for row in calls[1:]]})
    else:
        _fail(path, "请选择资源动作")
    return calls


def _edit_action(candidate: dict, profile: dict, edit: ResourceAction | RemoveResourceAction) -> None:
    document = candidate["document"]
    if not edit.name.strip() or edit.name != edit.name.strip() or len(edit.name) > 128:
        _fail("$.document.invocations", "请填写 1 至 128 字的调用名称，首尾无需空格")
    event, ids = _event_segment(document, edit.event, edit.segment)
    invocations = document.setdefault("invocations", [])
    if isinstance(edit, RemoveResourceAction):
        calls = {row["id"]: row for row in invocations}
        if edit.name not in ids or calls.get(edit.name, {}).get("methodBinding", {}).get("methodId") not in METHODS:
            _fail("$.document.invocations", "请选择此事件段的资源动作")
        group = next((row for row in profile["conversions"] if row["debit"] == edit.name), None)
        removed = {edit.name, *(group["create"] if group else ())}
        segments = [row for item in document.get("events", ()) for row in (item.get("segments") or {}).values()]
        if any(sum(row.count(name) for row in segments) != 1 for name in removed):
            _fail("$.document.events", "这些调用在多个位置被引用，请先理清原事件引用")
        ids[:] = [name for name in ids if name not in removed]
        invocations[:] = [row for row in invocations if row["id"] not in removed]
        if group is not None:
            profile["conversions"].remove(group)
        return
    if type(edit.position) is not int or not 0 <= edit.position <= insertion_limit(candidate, ids):
        _fail("$.document.events", "请选择合法的插入位置，流程末尾动作保留在最后")
    if any(isinstance(value, Mapping) and "$source" in value
           for row in invocations if row.get("eventId") == edit.event
           for value in declared_parameters(row).values()):
        _fail("$.document.events", "该玩家事件的动态参数只接收指定动作，请选择其他事件")
    calls = _action_calls(candidate, profile, event, edit)
    names = [row["id"] for row in calls]
    duplicates = set(names).intersection(row["id"] for row in invocations)
    if duplicates:
        _fail("$.document.invocations", f"调用名称重复：{min(duplicates)}")
    invocations.extend(calls)
    ids[edit.position:edit.position] = names


def apply_resource_rules(project: Mapping, edit: StoreEdit | ResourceAction | RemoveResourceAction) -> md.EditResult:
    """Apply a store or a complete event operation to a copy."""
    candidate = deepcopy(dict(project))
    document = candidate["document"]
    if document.get("schemaVersion") != VERSION or document.get("semanticVersion") != VERSION:
        return md.EditResult(None, [md.Diagnostic("$.document.schemaVersion", "请先另存为 0.2.12 工程")])
    setup = document.get("initialSetup")
    profile = deepcopy(resource_profile(candidate)) or {"version": PROFILE, "resources": [], "conversions": []}
    try:
        if isinstance(edit, StoreEdit):
            _edit_store(candidate, profile, edit)
        else:
            _edit_action(candidate, profile, edit)
        if profile["resources"] or profile["conversions"]:
            if setup is None:
                setup = document["initialSetup"] = {}
            setup["resourceRules"] = profile
        elif setup is not None:
            setup.pop("resourceRules", None)
        diagnostics = rd.validate_rules_project(candidate)
        if diagnostics:
            return md.EditResult(None, diagnostics)
        validate_resources({**document, "definitions": match_option_definitions(candidate)})
    except ResourceError as error:
        return md.EditResult(None, [md.Diagnostic(
            "$.document" + error.path if error.path.startswith("/") else error.path,
            str(error).split(" · ", 1)[-1])])
    return md.EditResult(candidate)

