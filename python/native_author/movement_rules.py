"""Author transactions for linear and circular movement in 0.2.12."""

from collections.abc import Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass
from typing import Any

from .host_rules import SEGMENTS, FieldError, _result_controls, _row_index, _set_row, supported, write_placements
from .material_document import Diagnostic, EditResult
from .match_options import match_option_definitions
from .rules_document import validate_rules_project
from .rules_locations import _definitions_by_id, location_candidates
from .rules_spatial import region_ids


PATH = "/initialSetup/movementRules"
VERSION = "movement/1"
METHODS = {
    "T.MOVE": "沿路径移动",
    "T.RELOCATE": "直接移送",
    "T.PLACE": "放置并设置朝向",
    "F.STEP": "继续移动",
    "Z.SPATIAL": "设置区域空间映射",
    "T.MAP_FIELD": "写入地点字段",
}
QUERIES = {"neighbor": "相邻地点", "path": "行经地点", "distance": "距离", "contents": "地点内容"}
FACINGS = {"face_up": "正面朝上", "face_down": "背面朝上"}


@dataclass(frozen=True)
class MovementCall:
    event_id: str
    segment: str
    method_id: str
    receiver: str
    parameters: Mapping[str, Any]
    binding: Mapping[str, str] | None = None


@dataclass(frozen=True)
class MoveRuleEdit:
    collection: str
    identifier: str
    value: Mapping[str, Any] | MovementCall | None
    create: bool = False


def routes(project):
    setup = project["document"].get("initialSetup") or {}
    return (setup.get("movementRules") or {}).get("routes", ())


def calls(project):
    facilities = set(_material_instances(project, "site_piece"))
    return [row for row in project["document"].get("invocations", ()) if (
        row.get("methodBinding", {}).get("methodId") in METHODS
        and (row["methodBinding"]["methodId"] != "T.PLACE"
             or row.get("receiverBinding", {}).get("instanceId") not in facilities)
    )]


def piece_ids(project):
    return _material_instances(project, "pawn")


def _material_instances(project, material_kind):
    doc = project["document"]
    definitions = _definitions_by_id(doc, project)
    return [
        row["id"] for row in (doc.get("initialSetup") or {}).get("materials", ())
        if (definitions.get(row.get("definitionId"), {}).get("body") or {}).get("materialKind") == material_kind
    ]


def location_ids(project, map_id):
    return [row["locationId"] for row in location_candidates(project, map_id)]


def _validate_route(project, row):
    map_id = row.get("mapId")
    path = f"{PATH}/routes/{map_id}"
    locations = location_ids(project, map_id)
    stops = row.get("stops") or ()
    if not isinstance(row.get("ring"), bool):
        raise FieldError(path, "请选择直线或环形。")
    if (len(locations) < 2 or len(set(locations)) != len(locations)
            or [stop.get("locationId") for stop in stops] != locations):
        raise FieldError(path, "至少需要两个地点，并按地图定义的顺序为每个地点配置用途区域。")
    known_regions = set(region_ids(project))
    used_regions = set()
    events = {event["id"] for event in project["document"].get("events", ())}
    for stop in stops:
        location = stop["locationId"]
        region = stop.get("regionId")
        if region not in known_regions:
            raise FieldError(path, f"请为地点 {location} 选择用途区域。")
        if region in used_regions:
            raise FieldError(path, f"区域 {region} 已用于这条路线上的另一个地点。")
        used_regions.add(region)
        if "eventId" in stop and stop["eventId"] not in events:
            raise FieldError(path, f"地点 {location} 的到达事件已失效，请重新选择。")
    allowed = set(piece_ids(project))
    pieces = row.get("pieces", [])
    if not pieces:
        raise FieldError(path, "请至少选择一枚棋子。")
    if any(piece not in allowed for piece in pieces) or len(set(pieces)) != len(pieces):
        raise FieldError(path, "请选择仍在开局中的棋子实例，每枚棋子只能选择一次。")


def _stage_route(project, edit):
    setup = project["document"].setdefault("initialSetup", {})
    config = setup.get("movementRules") or {"version": VERSION, "routes": []}
    rows = config["routes"]
    positions = [index for index, row in enumerate(rows) if row["mapId"] == edit.identifier]
    if (edit.create and positions) or (not edit.create and len(positions) != 1):
        raise FieldError(PATH, "地图已有一条路线，或原路线已经不存在。")
    value = edit.value
    if value is not None:
        if not isinstance(value, Mapping) or value.get("mapId") != edit.identifier:
            raise FieldError(PATH, "请选择地图实例。")
        _validate_route(project, value)
        value = deepcopy(dict(value))
    _set_row(rows, positions[0] if positions else None, value)
    if rows:
        setup["movementRules"] = config
    else:
        setup.pop("movementRules", None)


def _check_call(project, call, event, *, check_route=False):
    path = "/invocations"
    method, receiver, params = call.method_id, call.receiver, call.parameters
    if method not in METHODS or not isinstance(params, Mapping):
        raise FieldError(path, "请选择移动或地图操作并填写参数。")
    maps = [row["mapId"] for row in routes(project)]
    pieces = [piece for row in routes(project) for piece in row["pieces"]] if check_route else piece_ids(project)
    if method == "F.STEP":
        if receiver != event["flowId"] or params.get("stepKey") not in pieces:
            raise FieldError(path, "续步需要所属流程和有效的棋子实例。")
    elif method == "T.MAP_FIELD":
        if check_route and receiver not in maps:
            raise FieldError(path, f"请先为地图 {receiver} 配置移动路线。")
        locations = location_ids(project, receiver)
        if (params.get("locationId") not in locations or not isinstance(params.get("fieldPath"), str)
                or not params["fieldPath"] or "value" not in params):
            raise FieldError(path, "写入地点字段需要选择地点，并填写字段路径和值。")
    elif method == "Z.SPATIAL":
        if receiver not in region_ids(project) or "spaceRef" not in params:
            raise FieldError(path, "请选择区域和空间映射。")
        space = params["spaceRef"]
        if space is not None and (not isinstance(space, Mapping)
                                  or space.get("locationId") not in location_ids(project, space.get("mapId"))):
            raise FieldError(path, "请选择对应地图的地点。")
    else:
        if receiver not in pieces:
            raise FieldError(path, f"请将棋子 {receiver} 绑定到一条移动路线。" if check_route else "请选择有效的棋子实例。")
        if method == "T.MOVE":
            steps = params.get("steps")
            if type(steps) is not int or not 1 <= steps <= 10000:
                raise FieldError(path, "步数需要 1–10000 的整数。")
        else:
            target = params.get("target")
            if not isinstance(target, Mapping) or target.get("region") not in region_ids(project):
                raise FieldError(path, "请选择明确的目标区域。")
            if method == "T.PLACE" and params.get("facing") not in FACINGS:
                raise FieldError(path, "请选择放置后的朝向。")


def _stage_call(project, edit):
    doc = project["document"]
    rows = doc.setdefault("invocations", [])
    editable = {row["id"] for row in calls(project)}
    index = _row_index(rows, edit.identifier, lambda row: row["id"] in editable,
                       edit.create, "/invocations")
    existing = rows[index] if index is not None else {}
    if existing.get("expansionBinding"):
        raise FieldError("/invocations", "请先在组合动作中解除绑定。")
    placements = list(write_placements(doc, edit.identifier))
    if len(placements) > 1 or (edit.create and placements):
        raise FieldError("/events", "该动作编号已被其他事件段引用。")

    call = edit.value
    row, destination = None, None
    if call is not None:
        if not isinstance(call, MovementCall):
            raise FieldError("/invocations", "请选择事件及动作。")
        event = next((item for item in doc.get("events", ()) if item["id"] == call.event_id), None)
        if event is None or call.segment not in SEGMENTS or not isinstance(event.get("segments"), dict):
            raise FieldError("/events", "请选择带支付段或结果段的事件。")
        _check_call(project, call, event)
        method = call.method_id
        binding = existing.get("methodBinding", {})
        kind = {"F.STEP": "flow", "Z.SPATIAL": "region"}.get(method, "material")
        row = {
            **existing, "id": edit.identifier, "eventId": event["id"], "flowId": event["flowId"],
            "receiverBinding": {"kind": kind, "instanceId": call.receiver},
            "methodBinding": binding if binding.get("methodId") == method else {"methodId": method},
            "parameters": deepcopy(dict(call.parameters)),
        }
        destination = event["segments"].setdefault(SEGMENTS[call.segment], [])

    if placements:
        old_event, old_segment, old_position = placements[0]
        source = old_event["segments"][SEGMENTS[old_segment]]
        if source is not destination:
            source.pop(old_position)
    else:
        source = None
    if destination is not None and source is not destination:
        position = len(destination)
        if call.segment == "result" and destination:
            tail = next((item for item in rows if item["id"] == destination[-1]), {})
            if tail.get("methodBinding", {}).get("methodId") in _result_controls() or "expansionBinding" in tail:
                position -= 1
        destination.insert(position, edit.identifier)
    _set_row(rows, index, row)
    config = (doc.get("initialSetup") or {}).get("movementRules", {})
    bindings = [b for b in config.get("bindings", ()) if b["invocationId"] != edit.identifier]
    if call and call.binding and call.method_id == "T.MOVE":
        bindings.append(dict(call.binding, invocationId=edit.identifier))
    if bindings:
        config["bindings"] = bindings
    else:
        config.pop("bindings", None)


def stage_movement_edit(project, edit):
    """Apply one edit to the dialog's private draft."""
    if not supported(project):
        raise FieldError("/schemaVersion", "移动规则需要 0.2.12 工程。请先另存升级。")
    if not edit.identifier or (edit.create and edit.value is None):
        raise FieldError(PATH, "请填写编号和配置。")
    if edit.collection == "routes":
        _stage_route(project, edit)
    elif edit.collection == "calls":
        _stage_call(project, edit)
    else:
        raise FieldError(PATH, "请选择地图路线或事件动作。")


def apply_movement_rules(
    project: Mapping[str, Any], edit: MoveRuleEdit | Sequence[MoveRuleEdit],
) -> EditResult:
    """Validate a group of author changes as one undoable draft transaction."""
    candidate = deepcopy(dict(project))
    try:
        for change in (edit,) if isinstance(edit, MoveRuleEdit) else edit:
            stage_movement_edit(candidate, change)
        used_regions, used_pieces = set(), set()
        for row in routes(candidate):
            _validate_route(candidate, row)
            regions = {stop["regionId"] for stop in row["stops"]}
            pieces = set(row["pieces"])
            duplicates = (used_regions & regions) | (used_pieces & pieces)
            if duplicates:
                names = "、".join(sorted(duplicates))
                raise FieldError(PATH, f"路线 {row['mapId']} 的区域或棋子已用于其他路线：{names}。")
            used_regions.update(regions)
            used_pieces.update(pieces)
        events = {event["id"]: event for event in candidate["document"].get("events", ())}
        for row in calls(candidate):
            method = row["methodBinding"]["methodId"]
            if method == "Z.SPATIAL":
                continue
            event = events.get(row.get("eventId"))
            if event:
                receiver = row.get("receiverBinding", {}).get("instanceId")
                call = MovementCall(event["id"], "", method, receiver, row.get("parameters"))
                _check_call(candidate, call, event, check_route=True)
        if candidate["document"].get("initialSetup", {}).get("movementRules", {}).get("bindings"):
            from rules_v1.compiler.board_movement import compile_movement
            compile_movement(dict(candidate["document"], definitions=match_option_definitions(candidate)))
        diagnostics = validate_rules_project(candidate)
        if diagnostics:
            return EditResult(None, diagnostics)
    except ValueError as error:
        return EditResult(None, [Diagnostic(getattr(error, "path", PATH), str(error))])
    return EditResult(candidate, detail={"changed": candidate != project})