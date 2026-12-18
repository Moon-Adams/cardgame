"""Resolve the supported 0.2.12 sources for a player's saved event before planning."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

from rules_v1.domain.errors import BusinessFailure
from rules_v1.domain.region import allows_observation

from .region_event_plan import RegionEventPlan
from .region_segment_execution import RegionMethodCall
from .wiring import declared_parameters

if TYPE_CHECKING:
    from rules_v1.model.instance import MatchState
    from .match_runtime import MatchRuntime


_SOURCE_FIELDS = {
    "actor": ("source",),
    "lockedInput": ("source", "roundId", "field"),
    "query": ("source", "queryId"),
    "stepResult": ("source", "stepId", "output"),
}
_SLOTS = {
    ("O.OWNER", "owner"): {"actor"},
    ("Z.FACE", "member"): {"lockedInput"},
    ("Z.TRANSFER", "members"): {"query", "stepResult"},
}


@dataclass(frozen=True)
class _DependentTransfer(RegionMethodCall):
    producer_id: str = ""


def _is_source(value: object) -> bool:
    return isinstance(value, Mapping) and "$source" in value


def has_sources(compiled: Any, event_id: str) -> bool:
    """Detect a source marker in calls belonging to the event's saved slots."""
    event = (getattr(compiled, "eventIndex", None) or {}).get(event_id, {})
    segments = event.get("segments") if isinstance(event, Mapping) else None
    if not isinstance(segments, Mapping):
        return False
    ids = {key for name in ("paymentInvocationIds", "resultInvocationIds")
           for key in (segments.get(name) or ()) if isinstance(key, str)}
    return any(
        isinstance(row, Mapping) and isinstance(row.get("id"), str) and row["id"] in ids
        and any(_is_source(value) for value in declared_parameters(row).values())
        for row in compiled.methodBindings
    )


def _fail(path: str, reason: str) -> BusinessFailure:
    return BusinessFailure("BUSINESS-001", f"{path} · {reason}")


def _identifier(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _source(call: RegionMethodCall, name: str, path: str) -> Mapping:
    wrapper = call.params[name]
    source = wrapper["$source"]
    if set(wrapper) != {"$source"} or not isinstance(source, Mapping):
        raise _fail(path, "动态参数来源格式无效")
    kind = source.get("source")
    if not isinstance(kind, str) or kind not in _SLOTS.get((call.method_id, name), ()):
        raise _fail(path, "此方法参数不支持指定来源")
    fields = _SOURCE_FIELDS[kind]
    if source.keys() != set(fields) or not all(_identifier(source[key]) for key in fields):
        raise _fail(path, "动态参数来源缺少有效的定位字段")
    return source


def _members(value: object, path: str) -> tuple[str, ...]:
    if (not isinstance(value, (list, tuple)) or not value
            or not all(_identifier(member) for member in value) or len(set(value)) != len(value)):
        raise _fail(path, "需要不重复的本局成员")
    return tuple(value)


def _target(call: RegionMethodCall, path: str) -> str:
    target = call.params.get("target")
    region = target.get("region") if isinstance(target, Mapping) else None
    if not _identifier(region) or region == call.receiver_id:
        raise _fail(path, "转移需要不同的目标区域")
    return region


def can_commit_step(
    call: RegionMethodCall, prior: Sequence[tuple[RegionMethodCall, MatchState, MatchState]],
) -> bool:
    """Check the promised output against the earlier successful step in this attempt."""
    if not isinstance(call, _DependentTransfer):
        return True
    found = [(producer, before, after) for producer, before, after in prior
             if producer.invocation_id == call.producer_id]
    if len(found) != 1:
        return False
    producer, before, after = found[0]
    target = producer.params.get("target")
    members = producer.params.get("members")
    if (producer.method_id != "Z.TRANSFER" or not isinstance(target, Mapping)
            or target.get("region") != call.receiver_id or not isinstance(members, (tuple, list))
            or tuple(members) != tuple(call.params["members"])):
        return False
    return all(
        (old := before.placements.get(member)) is not None
        and (new := after.placements.get(member)) is not None
        and old.region_id == producer.receiver_id and new.region_id == call.receiver_id
        for member in call.params["members"]
    )


def _query_members(runtime: MatchRuntime, query_id: str, region_id: str, path: str) -> list[str]:
    compiled = runtime.compiled
    queries = [row for row in compiled.expressions if row.get("id") == query_id
               and row.get("collection") == "queries"]
    if len(queries) != 1:
        raise _fail(path, "授权查询需要唯一的编译查询")
    query = queries[0]
    graph = query.get("graph") or {}
    nodes = graph.get("nodes") or ()
    if (query.get("basis") != "committed_state" or graph.get("basis") != "committed_state"
            or graph.get("exits") or len(nodes) != 1):
        raise _fail(path, "授权查询需要无出口的已提交状态单节点")
    node = nodes[0]
    type_ = node.get("type") or {}
    if (node.get("kind") != "read" or node.get("readFrom") != region_id
            or node.get("readField") != "members" or type_.get("type") != "bounded_set"
            or type_.get("itemType") != "text"):
        raise _fail(path, "授权查询只能读取本调用来源区的成员标识")
    if not any(row.get("expressionId") == query_id and row.get("collection") == "queries"
               and row.get("nodeId") == node.get("id") and row.get("definitionId") == region_id
               and row.get("field") == "members" for row in compiled.readPlans):
        raise _fail(path, "授权查询缺少编译读取计划")
    region = runtime.state.regions.get(region_id)
    if region is None or region.match_id != runtime.state.match_id or any(
            region.policy.visibility.get(facet, "public") != "public"
            for facet in ("existence", "identity", "order")):
        raise _fail(path, "来源区的成员及顺序必须公开")
    members = _members(region.members, path)
    if len(members) < type_.get("minCount", 0) or len(members) > type_.get("maxCount", len(members)):
        raise _fail(path, "已授权的成员数量超出查询范围")
    return list(members)


def _locked_member(runtime: MatchRuntime, plan: RegionEventPlan, player: str,
                   source: Mapping, region_id: str, path: str) -> str:
    declaration = runtime._input_declaration(plan.flow_id, plan.source_state) or {}
    choice = declaration.get("cardChoice") or {}
    binding = runtime.input_binding or {}
    round_ = runtime.input_round
    first_id = plan.result_calls[0].invocation_id
    if (not round_ or not round_.locked or not runtime.input_sealed
            or binding.get("invocationSpecId") != first_id or not first_id
            or binding.get("roundId") != round_.round_id
            or player not in (binding.get("participantRefs") or ())
            or declaration.get("id") != source["roundId"] or choice.get("inputField") != source["field"]
            or (choice.get("regionByPlayer") or {}).get(player) != region_id):
        raise _fail(path, "需要当前入口和该玩家已封口的本区选牌输入")
    selected = runtime.locked_snapshot(plan.flow_id).get(player, {}).get(source["field"])
    cards = (runtime.compiled.cardIndex or {}).get("instances", {})
    placement = runtime.state.placements.get(selected) if _identifier(selected) else None
    if (placement is None or selected not in cards or placement.region_id != region_id):
        raise _fail(path, "封口选牌在当前来源区不可用")
    return selected


class _Binding:
    def __init__(self, runtime: MatchRuntime, plan: RegionEventPlan, player: str) -> None:
        self.runtime = runtime
        self.plan = plan
        self.player = player
        self.state = runtime.state
        self.calls = {row["id"]: row for row in runtime.compiled.methodBindings
                      if isinstance(row, Mapping) and _identifier(row.get("id"))}
        self.prior: dict[str, list[RegionMethodCall]] = {}
        self.positions: dict[str, str] = {}

    def _control(self, kind: str, key: str, path: str) -> None:
        allowed = self.state.controllers.get((kind, key))
        if allowed is not None and self.player not in allowed:
            raise _fail(path, "该玩家无权操作实际对象")

    def _region(self, key: str, path: str, *, identity: bool = False) -> None:
        region = self.state.regions.get(key)
        if (region is None or region.match_id != self.state.match_id
                or not allows_observation(self.state, region, self.player, "existence")
                or (identity and not allows_observation(self.state, region, self.player, "identity"))):
            raise _fail(path, "相关区域不属于本局或对该玩家不可见")
        self._control("region", key, path)

    def _material(self, key: str, path: str, *, region: str | None = None) -> str:
        self._control("material", key, path)
        placement = self.state.placements.get(key)
        actual = self.positions.get(key, placement.region_id if placement else None)
        if (placement is None or not placement.region_id or not actual
                or (region is not None and actual != region)
                or (self.runtime.visibility is not None and not self.runtime.visibility(self.player, key))):
            raise _fail(path, "该成员在本局实际来源区不可读取或操作")
        self._region(placement.region_id, path, identity=True)
        if actual != placement.region_id:
            self._region(actual, path, identity=True)
        return actual

    def _invocation(self, call: RegionMethodCall, path: str) -> None:
        row = self.calls.get(call.invocation_id)
        if (row is None or row.get("eventId") != self.plan.event_id or row.get("flowId") != self.plan.flow_id
                or (row.get("methodBinding") or {}).get("methodId") != call.method_id
                or (row.get("receiverBinding") or {}).get("instanceId") != call.receiver_id):
            raise _fail(path, "调用与编译后的固定接收者或事件不一致")
        check = self.runtime.invocation_visibility
        if check is not None and not check(self.player, {**row, "parameters": deepcopy(dict(call.params))}):
            raise _fail(path, "该玩家无权执行实际调用")

    def _check_writes(self, call: RegionMethodCall, path: str) -> None:
        method = call.method_id
        if method in ("Z.TRANSFER", "Z.FACE"):
            self._region(call.receiver_id, path)
            if method == "Z.FACE":
                member = call.params.get("member")
                if not _identifier(member):
                    raise _fail(path, "需要有效的成员实例")
                self._material(member, path, region=call.receiver_id)
            else:
                members = _members(call.params.get("members"), path)
                target = _target(call, path)
                self._region(target, path)
                for member in members:
                    self._material(member, path, region=call.receiver_id)
                self.positions.update(dict.fromkeys(members, target))
        elif method == "T.CARD_FLIP":
            self._material(call.receiver_id, path)
        elif method == "O.OWNER":
            kind, key = call.receiver_kind, call.receiver_id
            if (not self.state.relation_actions or kind not in ("region", "material")
                    or call.params.get("target") != {"kind": kind, "instanceId": key}
                    or (kind, key) not in self.state.owners and (kind, key) not in self.state.controllers):
                raise _fail(path, "归属动作需要同一实际接收者及已声明关系")
            if kind == "region":
                self._region(key, path)
            else:
                self._material(key, path)
        else:
            raise _fail(path, "动态事件包含未接入写入权限的伴随方法")

    def resolve(self, call: RegionMethodCall) -> RegionMethodCall:
        path = f"{self.plan.event_id}.result.{call.invocation_id}"
        params = deepcopy(dict(call.params))
        producer_id = ""
        for name, value in call.params.items():
            if not _is_source(value):
                continue
            field_path = f"{path}.parameters.{name}"
            source = _source(call, name, field_path)
            kind = source["source"]
            if kind == "actor":
                params[name] = self.player
            elif kind == "lockedInput":
                params[name] = _locked_member(
                    self.runtime, self.plan, self.player, source, call.receiver_id, field_path)
            elif kind == "query":
                params[name] = _query_members(self.runtime, source["queryId"], call.receiver_id, field_path)
            else:
                producer_id = source["stepId"]
                prior = self.prior.get(producer_id, ())
                if (source["output"] != "movedMembers" or len(prior) != 1 or prior[0].method_id != "Z.TRANSFER"
                        or _target(prior[0], field_path) != call.receiver_id):
                    raise _fail(field_path, "需要同段唯一前序转移至本区域的 movedMembers 输出")
                params[name] = list(_members(prior[0].params["members"], field_path))

        bound = replace(call, params=params)
        if producer_id:
            bound = _DependentTransfer(**vars(bound), producer_id=producer_id)
        self._invocation(bound, path)
        self._check_writes(bound, path)
        self.prior.setdefault(call.invocation_id, []).append(bound)
        return bound


def bind_plan(runtime: MatchRuntime, plan: RegionEventPlan, player_id: str) -> RegionEventPlan:
    """Bind and authorize the entire saved player event without installing a plan or spending RNG."""
    calls = (*plan.payment_calls, *plan.result_calls)
    if plan.flow_control_call is not None:
        calls = (*calls, plan.flow_control_call)
    if not any(_is_source(value) for call in calls for value in call.params.values()):
        return plan
    compiled = runtime.compiled
    event = (compiled.eventIndex or {}).get(plan.event_id) or {}
    matches = (getattr(compiled, "actionExpansionIndex", None) or {})
    if (compiled.schemaVersion != "0.2.12" or compiled.semanticVersion != "0.2.12"
            or compiled.authorDigest != plan.author_digest or plan.event_id in matches
            or plan.payment_calls or not plan.result_calls or plan.match_end_call is not None
            or event.get("flowId") != plan.flow_id
            or (event.get("binding") or {}).get("state") != plan.source_state
            or any(name in event for name in ("trigger", "condition", "conditionGraph"))):
        raise _fail(plan.event_id, "动态参数只支持 0.2.12 人工入口的普通结果段")

    slots = (event.get("segments") or {})
    payment_ids = slots.get("paymentInvocationIds")
    result_ids = slots.get("resultInvocationIds")
    if (not isinstance(payment_ids, (list, tuple)) or payment_ids or not isinstance(result_ids, (list, tuple))
            or list(result_ids) != [call.invocation_id for call in calls]):
        raise _fail(plan.event_id, "动态参数与保存的调用顺序不一致")
    instance = runtime.flow_instance(plan.flow_id)
    start = runtime._start
    controls = runtime._flow_controls
    bound_entry = (runtime.input_binding or {}).get("invocationSpecId")
    if (not instance or not start or runtime.is_flow_start_event(plan.event_id)
            or not runtime.is_active_flow(plan.flow_id) or runtime.flow_states.get(plan.flow_id) != plan.source_state
            or not _identifier(player_id) or player_id not in runtime.state.players or runtime.awaits_input_lock()
            or (bound_entry is not None and bound_entry != plan.result_calls[0].invocation_id)
            or not start.can_input(runtime, plan.flow_id, player_id,
                                   explicitly_open=instance in controls.input_openings)):
        raise _fail(plan.event_id, "缺少当前人工入口及其本局操作者")
    if instance in controls.input_locks and not any(
            _is_source(call.params.get("member")) and call.method_id == "Z.FACE"
            for call in plan.result_calls):
        raise _fail(plan.event_id, "封口批次只供当前绑定的选牌提交")

    resolver = _Binding(runtime, plan, player_id)
    result = tuple(resolver.resolve(call) for call in plan.result_calls)
    control = plan.flow_control_call
    if control is not None:
        if (control.method_id != "F.TRANSITION" or control.receiver_id != "$flow"
                or any(_is_source(value) for value in control.params.values())):
            raise _fail(plan.event_id, "动态参数事件只支持普通末尾流程跳转")
        resolver._invocation(control, f"{plan.event_id}.result.{control.invocation_id}")
    return replace(plan, result_calls=result)
