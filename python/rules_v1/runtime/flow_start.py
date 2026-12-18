"""Configured start checkpoints for an initialized match."""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from copy import deepcopy
from dataclasses import dataclass, field, replace
from typing import Any

from rules_v1.domain.errors import BusinessFailure
from rules_v1.model import expression as expression_model
from rules_v1.runtime.exit_eval import Snapshot, evaluate_exits
from rules_v1.runtime.flow_control import publish_flow_runtime, register_flow, stage_flow_runtime
from rules_v1.runtime.host_runtime import HostLifecycle, HostState
from rules_v1.runtime.region_segment_execution import execute_region_segments
from rules_v1.runtime.saved_region_event_plan import build_saved_region_event_plan

FLOW_START_VERSION = "flow-start/1"
START_PATH = "initialSetup.flowStart"


def _get(item: Any, key: str, default: Any = None) -> Any:
    return item.get(key, default) if isinstance(item, Mapping) else getattr(item, key, default)


def _identifier(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip()) and value == value.strip()


def check_flow_start(version: str, semantic: str, setup: Mapping | None,
                     flows: Iterable, events: Iterable, players: Iterable[str]
                     ) -> list[tuple[str, str]]:
    """Validate authored configuration before it reaches a start checkpoint."""
    if not isinstance(setup, Mapping) or "flowStart" not in setup:
        return []
    config = setup["flowStart"]
    if version not in ("0.2.11", "0.2.12") or semantic != version:
        return [(START_PATH, "流程开局需要规则与语义版本 0.2.11")]
    config_keys = {"version", "flowId", "entryState", "groups", "startEvents", "states"}
    if not isinstance(config, Mapping) or set(config) != config_keys:
        return [(START_PATH, "需要版本、入口流程、入口实状态、分组、开局事件及实状态规则")]
    problems: list[tuple[str, str]] = []

    def issue(key: str, reason: str) -> None:
        problems.append((f"{START_PATH}.{key}", reason))

    def rows(value: Any, key: str) -> tuple | list:
        if not isinstance(value, (tuple, list)):
            issue(key, "需要列表")
            return ()
        return value

    def ids(value: Any, key: str) -> list[str]:
        result: list[str] = []
        seen: set[str] = set()
        for index, identifier in enumerate(rows(value, key)):
            if not _identifier(identifier) or identifier in seen:
                issue(f"{key}[{index}]", "需要不重复的非空标识")
                continue
            seen.add(identifier)
            result.append(identifier)
        return result

    if config["version"] != FLOW_START_VERSION:
        issue("version", f"需要 {FLOW_START_VERSION}")
    flow_id = config["flowId"]
    matching = [flow for flow in flows if _get(flow, "id") == flow_id]
    if not _identifier(flow_id) or len(matching) != 1:
        issue("flowId", "请选择唯一声明的流程")
    flow = matching[0] if len(matching) == 1 else {}
    leaves = {leaf for leaf in (_get(flow, "states") or ()) if _identifier(leaf)}
    entry = config["entryState"]
    if not _identifier(entry) or entry not in leaves:
        issue("entryState", "入口必须是所选流程的实状态")

    grouped: set[str] = set()
    groups: set[str] = set()
    for index, group in enumerate(rows(config["groups"], "groups")):
        key = f"groups[{index}]"
        if not isinstance(group, Mapping) or set(group) != {"id", "states"}:
            issue(key, "需要组标识和实状态列表")
            continue
        group_id = group["id"]
        if not _identifier(group_id) or group_id in leaves or group_id in groups:
            issue(f"{key}.id", "虚父标识须唯一，且不能占用实状态标识")
        else:
            groups.add(group_id)
        for state in ids(group["states"], f"{key}.states"):
            if state not in leaves or state in grouped:
                issue(f"{key}.states", f"{state} 必须是尚未分组的实状态")
            grouped.add(state)

    event_index: dict[str, list[Any]] = {}
    for event in events:
        event_id = _get(event, "id")
        if _identifier(event_id):
            event_index.setdefault(event_id, []).append(event)
    used_events: set[str] = set()
    all_players = set(players)

    def check_events(raw: Any, key: str, leaf: str | None = None,
                     previous: set[str] | None = None) -> set[str]:
        predecessors = set(previous or ())
        for event_id in ids(raw, key):
            path = f"{key}[{event_id}]"
            matches = event_index.get(event_id, [])
            if len(matches) != 1:
                issue(path, "请选择唯一声明的事件")
                continue
            if event_id in used_events:
                issue(path, "同一事件只能配置到一个开局步骤")
            used_events.add(event_id)
            event = matches[0]
            binding = _get(event, "binding") or {}
            binding_state = _get(binding, "state")
            if (_get(event, "flowId") != flow_id or not _identifier(binding_state)
                    or binding_state not in leaves or (leaf is not None and binding_state != leaf)):
                issue(path, "事件须绑定当前流程的实状态，入场事件须绑定其所属实状态")
            segments = _get(event, "segments")
            if (not isinstance(_get(segments, "paymentInvocationIds"), (list, tuple))
                    or not isinstance(_get(segments, "resultInvocationIds"), (list, tuple))):
                issue(path, "请先保存该事件的支付段与结果段")
            elif leaf is not None and _get(segments, "paymentInvocationIds"):
                issue(path, "实状态进入使用一个结果段，入场事件不能包含支付")
            control = _get(event, "control") or {}
            if _get(control, "transition") or _get(control, "target"):
                issue(path, "开局事件不能跳转，请在之后的普通流程事件设置出口")
            trigger = _get(event, "trigger")
            if trigger is not None and (_get(trigger, "kind") != "region_segment_committed"
                                        or not _identifier(_get(trigger, "eventId"))
                                        or _get(trigger, "eventId") not in predecessors
                                        or _get(trigger, "segment") not in ("payment", "result")):
                issue(path, "订阅须引用全局开局或本实状态中更早配置的事件段")
            predecessors.add(event_id)
        return predecessors

    global_events = check_events(config["startEvents"], "startEvents")
    states: set[str] = set()
    for index, rule in enumerate(rows(config["states"], "states")):
        key = f"states[{index}]"
        if not isinstance(rule, Mapping) or set(rule) != {"id", "actors", "input", "enterEvents"}:
            issue(key, "需要实状态、行动者、输入方式与入场事件")
            continue
        leaf = rule["id"]
        if not _identifier(leaf) or leaf not in leaves or leaf in states:
            issue(f"{key}.id", "需要唯一声明的实状态")
            continue
        states.add(leaf)
        if rule["input"] not in ("open", "locked"):
            issue(f"{key}.input", "选择开放或锁定")
        actors = set(ids(rule["actors"], f"{key}.actors"))
        for actor in sorted(actors - all_players):
            issue(f"{key}.actors", f"{actor} 尚未声明为玩家")
        for input_round in _get(flow, "inputRounds", ()) or ():
            if _get(input_round, "stateId") != leaf:
                continue
            participants = set(_get(input_round, "participantRefs", ()) or ())
            if actors and participants - actors:
                issue(f"{key}.actors", "此实状态的输入轮参与者也须在行动者名单内")
        check_events(rule["enterEvents"], f"{key}.enterEvents", leaf, global_events)
    return problems


@dataclass(frozen=True)
class FlowStartProgress:
    requestId: str
    phase: str
    index: int
    eventId: str | None = None
    segment: str | None = None
    diagnostic: str | None = None
    instanceId: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "requestId": self.requestId, "phase": self.phase, "index": self.index,
            "eventId": self.eventId, "segment": self.segment, "diagnostic": self.diagnostic,
            "instanceId": self.instanceId,
        }


@dataclass
class FlowStart:
    config: Mapping
    progress: FlowStartProgress | None = None
    schedule: tuple[str, ...] = ()
    event_ids: frozenset[str] = frozenset()
    states: dict[str, Mapping] = field(default_factory=dict)
    committed: set[tuple[str, str]] = field(default_factory=set)
    selected_global: set[str] = field(default_factory=set)

    @classmethod
    def read(cls, runtime: Any, config: Mapping) -> FlowStart:
        problems = check_flow_start(
            runtime.compiled.schemaVersion, runtime.compiled.semanticVersion,
            {"flowStart": config}, (runtime.compiled.flowIndex or {}).values(),
            (runtime.compiled.eventIndex or {}).values(), runtime.state.players)
        if problems:
            path, message = problems[0]
            raise BusinessFailure("BUSINESS-001", f"{path}：{message}")
        frozen = deepcopy(dict(config))
        schedule = tuple(frozen["startEvents"])
        states = {rule["id"]: rule for rule in frozen["states"]}
        event_ids = frozenset(schedule).union(*(rule["enterEvents"] for rule in states.values()))
        return cls(frozen, schedule=schedule, event_ids=event_ids, states=states)

    def can_input(self, runtime: Any, flow_id: str,
                  player_id: str | None = None, *, explicitly_open: bool = False) -> bool:
        if self.progress is None or self.progress.phase != "ready":
            return False
        if runtime.state.lifecycle != "active" or flow_id not in runtime.flow_states:
            return False
        rule = self.states.get(runtime.flow_states[flow_id], {}) if flow_id == self.config["flowId"] else {}
        if rule.get("input") == "locked" and not explicitly_open:
            return False
        actors = rule.get("actors") or runtime.state.players
        participation = getattr(runtime.state, "participation", {})
        eligible = (actor for actor in actors if actor in runtime.state.players
                    and participation.get(actor, "playing") == "playing")
        return any(eligible) if player_id is None else player_id in eligible

    def _event(self, runtime: Any, event_id: str, committed: set[tuple[str, str]],
               *, entry: bool = False) -> tuple[str | None, str | None]:
        event = runtime.compiled.eventIndex[event_id]
        trigger = event.get("trigger")
        if trigger and (trigger["eventId"], trigger["segment"]) not in committed:
            return None, None
        condition = (event.get("condition") or {}).get("graph")
        if condition is not None and (entry or event_id not in self.selected_global):
            try:
                graph = expression_model.from_dict(condition)
                outcome = evaluate_exits(graph, Snapshot(values=runtime.condition_values()))
            except (BusinessFailure, KeyError, TypeError, ValueError) as exc:
                return "condition", str(exc)
            if outcome.kind == "hold":
                return None, None
            if outcome.kind != "candidate":
                return "condition", "；".join(map(str, outcome.diagnostics)) or outcome.kind
        try:
            plan = build_saved_region_event_plan(runtime.compiled, event_id, allow_no_transition=True)
            if getattr(plan, "flow_control_call", None) is not None:
                return "plan", "开局或入场事件不能发布流程控制"
            if entry and plan.match_end_call is not None:
                return "plan", "开局终结须放在全局开局事件"
            if not entry:
                self.selected_global.add(event_id)
            result = execute_region_segments(
                runtime, () if (event_id, "payment") in committed else plan.payment_calls,
                plan.result_calls, match_end_call=plan.match_end_call)
        except BusinessFailure as exc:
            return "plan", str(exc)
        if result.paymentCommitted:
            committed.add((event_id, "payment"))
        if result.resultCommitted:
            committed.add((event_id, "result"))
        if result.diagnostic:
            return result.diagnostic["segment"], result.diagnostic["reason"]
        return None, None

    def apply_leaf_entry(self, runtime: Any, flow_id: str, leaf: str) -> None:
        """Run later entry rules on the caller's provisional state."""
        if flow_id != self.config["flowId"]:
            return
        staged = set(self.committed)
        for event_id in self.states.get(leaf, {}).get("enterEvents", ()):
            segment, diagnostic = self._event(runtime, event_id, staged, entry=True)
            if segment is not None:
                raise BusinessFailure("BUSINESS-001", f"进入 {leaf} · {event_id} · {segment}：{diagnostic}")

    def advance(self, runtime: Any, request_id: str, *, retry: bool) -> FlowStartProgress:
        if not _identifier(request_id):
            raise BusinessFailure("BUSINESS-001", "需要开局请求标识")
        progress = self.progress
        if progress is None:
            if retry:
                raise BusinessFailure("BUSINESS-001", "本局尚未请求开始")
            progress = FlowStartProgress(request_id, "global", 0)
            self.progress = progress
        elif progress.requestId != request_id:
            raise BusinessFailure("BUSINESS-001", "开局请求标识与本局已保存的标识不一致")
        elif not retry or progress.phase in ("ready", "ended"):
            return progress

        if runtime.state.lifecycle != "active":
            raise BusinessFailure("BUSINESS-001", "开局前必须完成初始化")
        if not hasattr(runtime, "host"):
            runtime.host = HostState(lifecycle=HostLifecycle(runtime.state.match_id))

        if progress.phase == "global":
            limit = runtime.compiled.autoChainStepLimit or 1000
            for index in range(progress.index, len(self.schedule)):
                event_id = self.schedule[index]
                if index - progress.index >= limit:
                    self.progress = FlowStartProgress(
                        request_id, "global", index, event_id, "budget",
                        "开局事件达到本次处理上限，可沿原请求继续")
                    return self.progress
                segment, diagnostic = self._event(runtime, event_id, self.committed)
                if segment is not None:
                    self.progress = FlowStartProgress(request_id, "global", index, event_id,
                                                      segment, diagnostic)
                    return self.progress
                if runtime.host.lifecycle.lifecycle == "ended":
                    runtime.state = replace(runtime.state, lifecycle="ended")
                    self.progress = FlowStartProgress(request_id, "ended", index + 1, event_id)
                    return self.progress
                self.progress = FlowStartProgress(request_id, "global", index + 1)
            self.progress = FlowStartProgress(request_id, "entry", 0)

        # Plan entry methods against a candidate leaf. Discard the leaf and all
        # its effects if any entry method fails. The global checkpoints stay live.
        candidate = stage_flow_runtime(runtime)
        flow_id, leaf = self.config["flowId"], self.config["entryState"]
        candidate.flow_states[flow_id] = leaf
        instance_id = candidate._mint_instance(flow_id)
        staged = set(self.committed)
        for index, event_id in enumerate(self.states.get(leaf, {}).get("enterEvents", ())):
            segment, diagnostic = self._event(candidate, event_id, staged, entry=True)
            if segment is not None:
                self.progress = FlowStartProgress(request_id, "entry", index, event_id,
                                                  segment, diagnostic)
                return self.progress
        revision = runtime.revision + 1
        publish_flow_runtime(runtime, candidate, committed_revision=revision)
        runtime.revision = revision
        self.committed = staged
        register_flow(runtime, flow_id)
        self.progress = FlowStartProgress(request_id, "ready", len(self.schedule),
                                          instanceId=instance_id)
        return self.progress
