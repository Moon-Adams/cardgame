"""Undoable author operations and choices for 0.2.12 response windows."""
from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass

from rules_v1.compiler.host_fields import FieldError, LIMIT
from rules_v1.compiler.response_windows import KIND as VERSION, PATH, compile_responses

from .host_rules import supported
from .material_document import Diagnostic, EditResult
from .rules_document import validate_rules_project


OUTCOMES = {"resume": "继续原事项", "cancel": "阻止原事项"}
EXITS = {"discard": "丢弃", "global": "转为全局投递"}


@dataclass(frozen=True)
class ResponseEdit:
    rule_id: str
    value: Mapping | None
    create: bool = False


def _setup(project):
    return project["document"].get("initialSetup") or {}


def _root_flow(project):
    return (_setup(project).get("flowStart") or {}).get("flowId")


def response_rules(project):
    config = _setup(project).get("responseRules")
    if not isinstance(config, Mapping) or config.get("version") != VERSION:
        return ()
    rows = config.get("windows")
    if not isinstance(rows, list):
        return ()
    return tuple(row for row in rows if isinstance(row, Mapping) and isinstance(row.get("id"), str))


def player_ids(project):
    return tuple(row["id"] for row in project["document"].get("definitions", ())
                 if row.get("kind") == "player")


def _events_at_states(project, flow_id, states):
    return tuple(row for row in project["document"].get("events", ())
                 if row.get("flowId") == flow_id and (row.get("binding") or {}).get("state") in states)


def root_events(project):
    root = _root_flow(project)
    states = next((row["states"] for row in project["document"].get("flows", ())
                   if row["id"] == root), ())
    return _events_at_states(project, root, states)


def child_flows(project):
    root = _root_flow(project)
    if not root:
        return ()
    return tuple(row["id"] for row in project["document"].get("flows", ())
                 if row["id"] != root and row.get("states"))


def response_events(project, child_id):
    if child_id not in child_flows(project):
        return ()
    states = next(row["states"] for row in project["document"]["flows"] if row["id"] == child_id)
    calls = {row["id"]: row for row in project["document"].get("invocations", ())}
    return tuple(row for row in _events_at_states(project, child_id, states[:1])
                 if not any(row.get(key) for key in ("control", "trigger", "condition", "conditionGraph"))
                 and any((row.get("segments") or {}).values())
                 and all(_ordinary_call(calls.get(call, {}))
                         for group in (row.get("segments") or {}).values() for call in group))


def _ordinary_call(call):
    method = (call.get("methodBinding") or {}).get("methodId", "")
    return bool(method and not method.startswith(("F.", "M.END"))
                and not any(isinstance(value, Mapping) and "$source" in value
                            for value in (call.get("parameters") or {}).values()))


def _validate_rule(project, row, others):
    source = row.get("eventId")
    if not any(event["id"] == source for event in root_events(project)):
        raise FieldError(PATH + "/eventId", "请选择根流程中绑定到实状态的原事件。")
    if any(other.get("eventId") == source for other in others):
        raise FieldError(PATH + "/eventId", "此原事件已有响应窗口。")
    child = row.get("childFlowId")
    if child not in child_flows(project):
        raise FieldError(PATH + "/childFlowId", "请选择有入口状态的子流程。")
    players = row.get("players")
    known_players = player_ids(project)
    if (not isinstance(players, list) or not players
            or any(not isinstance(player, str) or player not in known_players for player in players)
            or len(set(players)) != len(players)):
        raise FieldError(PATH + "/players", "请至少选择一名不同的已声明玩家。")
    options = row.get("options")
    if not isinstance(options, list) or not options:
        raise FieldError(PATH + "/options", "请添加至少一个响应选项。")
    available = {event["id"] for event in response_events(project, child)}
    used = set()
    for index, option in enumerate(options):
        path = f"{PATH}/options/{index}"
        event = option.get("eventId") if isinstance(option, Mapping) else None
        if not isinstance(event, str) or event not in available or event in used:
            raise FieldError(path + "/eventId", "请选择子流程入口中不同的普通事件。")
        used.add(event)
        priority = option.get("priority")
        if type(priority) is not int or abs(priority) > LIMIT:
            raise FieldError(path + "/priority", f"响应优先级需要安全整数（±{LIMIT}）。")
        if option.get("outcome") not in tuple(OUTCOMES):
            raise FieldError(path + "/outcome", "请选择继续或阻止原事项。")
    if row.get("onExit") not in tuple(EXITS):
        raise FieldError(PATH + "/onExit", "请选择父流程退出时的待投递去向。")


def apply_response_rule(project: Mapping, edit: ResponseEdit) -> EditResult:
    """Return a validated candidate.  The caller adopts it as one history step."""
    if not supported(project):
        return EditResult(None, [Diagnostic("$.document.schemaVersion", "响应窗口需要双 0.2.12 工程。")])
    candidate = deepcopy(dict(project))
    try:
        setup = _setup(candidate)
        config = setup.get("responseRules", {"version": VERSION, "windows": []})
        if (not isinstance(config, Mapping) or config.get("version") != VERSION
                or not isinstance(config.get("windows"), list)):
            raise FieldError(PATH, "已有响应声明使用不支持的格式。")
        rows = config["windows"]
        positions = [index for index, row in enumerate(rows)
                     if isinstance(row, Mapping) and row.get("id") == edit.rule_id]
        if (not isinstance(edit.rule_id, str) or not edit.rule_id.strip()
                or (edit.create and (positions or edit.value is None))
                or (not edit.create and len(positions) != 1)):
            raise FieldError(PATH + "/id", "请输入唯一的窗口编号，或选择一个已有窗口。")
        index = positions[0] if positions else None
        if edit.value is None:
            rows.pop(index)
        else:
            if not isinstance(edit.value, Mapping) or edit.value.get("id") != edit.rule_id:
                raise FieldError(PATH + "/id", "已有窗口使用原来的编号。")
            row = deepcopy(dict(edit.value))
            _validate_rule(candidate, row, (value for i, value in enumerate(rows)
                                            if i != index and isinstance(value, Mapping)))
            if index is None:
                rows.append(row)
            else:
                rows[index] = row
        if rows:
            candidate["document"].setdefault("initialSetup", {})["responseRules"] = config
        else:
            setup.pop("responseRules", None)
        diagnostics = validate_rules_project(candidate)
        if diagnostics:
            return EditResult(None, diagnostics)
        compile_responses(candidate["document"])
    except FieldError as error:
        return EditResult(None, [Diagnostic(error.path, str(error).partition(" · ")[2])])
    return EditResult(candidate, detail={"changed": candidate != project})

