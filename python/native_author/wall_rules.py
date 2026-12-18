"""Author a wall cycle as ordinary calls and a response window."""
from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass

from rules_v1.compiler.host_fields import FieldError

from .host_rules import supported
from .material_document import Diagnostic, EditResult
from .response_rules import ResponseEdit, apply_response_rule, child_flows, response_rules, root_events

PATH = "$.wall"
_RESULT = "resultInvocationIds"
ENDS = {"front": "从首端取", "back": "从尾端取"}


@dataclass(frozen=True)
class WallDraw:
    event_id: str
    source: str
    end: str = "front"


@dataclass(frozen=True)
class DrawResponseRule:
    draw: WallDraw
    hand: str
    discard_event: str
    discard_region: str
    discard_member: str
    response: Mapping
    replacement: WallDraw | None = None


@dataclass(frozen=True)
class DrawResponseEdit:
    rule_id: str
    value: DrawResponseRule | None
    create: bool = False


def root_states(project):
    doc = project["document"]
    start = (doc.get("initialSetup") or {}).get("flowStart") or {}
    return next((tuple(row["states"]) for row in doc.get("flows", ())
                 if row["id"] == start.get("flowId")), ())


def ordered_regions(project):
    setup = project["document"].get("initialSetup") or {}
    options = (setup.get("matchOptions") or {}).get("regions") or {}
    return tuple(region for region, policy in options.items() if policy.get("ordered") is True)


def regions(project):
    return tuple(row["id"] for row in project["document"].get("definitions", ())
                 if row.get("kind") == "region")


def cards(project):
    setup = project["document"].get("initialSetup") or {}
    return tuple(row["id"] for row in setup.get("cards") or ())


def _call_ids(rule_id):
    return tuple(f"{rule_id}.wall.{part}" for part in ("draw", "discard", "replacement"))


def wall_rule_ids(project):
    calls = {row["id"] for row in project["document"].get("invocations", ())}
    return tuple(row["id"] for row in response_rules(project) if _call_ids(row["id"])[1] in calls)


def read_draw_response_rule(project, rule_id):
    """Reconstruct the form from the actual saved event arguments."""
    if rule_id not in wall_rule_ids(project):
        return None
    calls = {row["id"]: row for row in project["document"].get("invocations", ())}
    draw_id, discard_id, replacement_id = _call_ids(rule_id)
    response = next(row for row in response_rules(project) if row["id"] == rule_id)

    def take(call):
        return WallDraw(call["eventId"], call["receiverBinding"]["instanceId"],
                        call["parameters"]["sourceEnd"])

    try:
        draw, discard = calls[draw_id], calls[discard_id]
        replacement = take(calls[replacement_id]) if replacement_id in calls else None
        value = DrawResponseRule(take(draw), draw["parameters"]["target"]["region"],
                                 discard["eventId"], discard["parameters"]["target"]["region"],
                                 discard["parameters"]["members"][0], deepcopy(response), replacement)
        rebuild = _build_calls(project, rule_id, value)
    except (KeyError, IndexError, TypeError, AttributeError, FieldError):
        return None
    if any(call != calls[call["id"]] for call in rebuild):
        return None
    return value


def _need(test, field, message):
    if not test:
        raise FieldError(f"{PATH}.{field}", message)


def _transfer(call_id, event, source, target, **parameters):
    return {"id": call_id, "eventId": event["id"], "flowId": event["flowId"],
            "receiverBinding": {"kind": "region", "instanceId": source},
            "methodBinding": {"methodId": "Z.TRANSFER"},
            "parameters": {**parameters, "target": {"region": target}}}


def _build_calls(project, rule_id, value):
    declared_regions = regions(project)
    _need(value.hand in declared_regions, "hand", "请选择手牌区。")
    _need(value.discard_region in declared_regions and value.discard_region != value.hand,
          "discardRegion", "请选择与手牌区不同的弃置区。")
    _need(value.discard_member in cards(project), "discardMember", "请选择开局已声明的卡牌实例。")
    _need(isinstance(value.response, Mapping), "response", "请设置响应窗口。")
    _need(value.response.get("id") == rule_id and value.response.get("eventId") == value.discard_event
          and value.response.get("timing") == "after",
          "response", "响应须在本弃置事件完成后开启，并使用相同窗口编号。")
    original = {event["id"]: event for event in root_events(project)}
    _need(isinstance(value.discard_event, str) and value.discard_event in original, "discardEvent", "请选择根流程弃置事件。")
    _need(isinstance(value.draw, WallDraw), "draw", "请设置有序抽牌。")
    _need(isinstance(value.draw.event_id, str) and value.draw.event_id in original
          and value.draw.event_id != value.discard_event,
          "draw.event", "请选择与弃置不同的根流程抽牌事件。")
    draw_id, discard_id, replacement_id = _call_ids(rule_id)
    ordered = ordered_regions(project)

    def ordered_call(call_id, specification, event, field):
        _need(specification.source in ordered and specification.source not in (value.hand, value.discard_region),
              f"{field}.source", "请选择「对局参数与区域约束」中设为有序的独立牌源。")
        _need(specification.end in tuple(ENDS), f"{field}.end", "请选择从来源首端或尾端抽取。")
        return _transfer(call_id, event, specification.source, value.hand,
                         sourceEnd=specification.end, count=1)

    calls = [ordered_call(draw_id, value.draw, original[value.draw.event_id], "draw"),
             _transfer(discard_id, original[value.discard_event], value.hand, value.discard_region,
                       members=[value.discard_member])]
    if value.replacement is not None:
        replacement = value.replacement
        _need(isinstance(replacement, WallDraw), "replacement", "请设置补牌来源与事件。")
        _need(replacement.event_id not in (value.draw.event_id, value.discard_event),
              "replacement.event", "请选择与抽牌、弃置不同的补牌事件。")
        child = value.response.get("childFlowId")
        options = value.response.get("options")
        option_ids = [option.get("eventId") for option in options
                      if isinstance(option, Mapping)] if isinstance(options, list) else []
        event = next((row for row in project["document"].get("events", ())
                      if row["id"] == replacement.event_id
                      and (row["id"] in original or (
                          row["flowId"] == child and row["id"] in option_ids))), None)
        _need(event is not None, "replacement.event", "请选择根流程事件或本窗口中的响应选项作为补牌事件。")
        calls.append(ordered_call(replacement_id, replacement, event, "replacement"))
    return calls


def _edit_calls(document, ids, new_calls, create):
    existing = {row["id"]: row for row in document["invocations"] if row["id"] in ids}
    if create:
        _need(not existing, "id", "这个编号与已有调用冲突，请另选编号。")
    new = {row["id"]: row for row in new_calls}
    placed = set()
    for event in document["events"]:
        segments = event.get("segments") or {}
        references = [key for group in segments.values() for key in group if key in ids]
        for key in references:
            _need(key in existing and key not in placed and existing[key]["eventId"] == event["id"]
                  and key in segments.get(_RESULT, ()),
                  "id", "牌墙调用的结果段关联已被其他编辑改动，请在事件表中核对。")
            placed.add(key)
        if references:
            segments[_RESULT] = [key for key in segments[_RESULT]
                                 if key not in existing or (key in new and new[key]["eventId"] == event["id"])]
        for call in new_calls:
            if call["eventId"] == event["id"]:
                segments = event.setdefault("segments", {"paymentInvocationIds": [], _RESULT: []})
                result = segments.setdefault(_RESULT, [])
                if call["id"] not in result:
                    result.insert(0, call["id"])
    _need(placed == set(existing), "id", "牌墙调用已脱离原事件的结果段，请在事件表中核对。")
    document["invocations"] = [new.get(row["id"], row) for row in document["invocations"]
                               if row["id"] not in existing or row["id"] in new]
    document["invocations"].extend(call for call in new_calls if call["id"] not in existing)


def apply_draw_response_rule(project: Mapping, edit: DrawResponseEdit) -> EditResult:
    """Validate and return a single candidate containing the calls and response edits."""
    if not supported(project):
        return EditResult(None, [Diagnostic("$.document.schemaVersion", "牌墙配置需要双 0.2.12 工程。")])
    candidate = deepcopy(dict(project))
    try:
        rule_id, value = edit.rule_id, edit.value
        _need(isinstance(rule_id, str) and bool(rule_id.strip()) and len(rule_id) <= 100,
              "id", "请输入 1 至 100 个字符的唯一窗口编号。")
        if edit.create:
            _need(isinstance(value, DrawResponseRule), "id", "新建时需要填写牌墙操作。")
            _need(not any(row["id"] == rule_id for row in response_rules(candidate)),
                  "id", "该窗口编号已存在。")
        else:
            _need(read_draw_response_rule(candidate, rule_id) is not None,
                  "id", "未找到完整的原牌墙配置。请核对原事件与牌墙调用。")
            _need(value is None or isinstance(value, DrawResponseRule), "id", "请填写牌墙操作。")
        new_calls = _build_calls(candidate, rule_id, value) if value is not None else []
        other_ids = {call_id for other in wall_rule_ids(candidate) if other != rule_id
                     for call_id in _call_ids(other)}
        occupied = {call["eventId"] for call in candidate["document"]["invocations"]
                    if call["id"] in other_ids}
        _need(not any(call["eventId"] in occupied for call in new_calls), "event",
              "该事件已绑定其他牌墙配置，请选择不同事件。")
        _edit_calls(candidate["document"], _call_ids(rule_id), new_calls, edit.create)
        result = apply_response_rule(candidate, ResponseEdit(
            rule_id, value.response if value is not None else None, edit.create))
        if result.ok:
            result.detail["changed"] = result.package != project
        return result
    except FieldError as error:
        return EditResult(None, [Diagnostic(error.path, str(error).partition(" · ")[2])])
