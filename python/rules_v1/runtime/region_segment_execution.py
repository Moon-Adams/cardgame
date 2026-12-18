"""R168 后置 67：三个区域方法的支付/结果分段真实提交。

PLAN 67 的范围（**内核内部段入口**）：
> 本片是**内核内部段入口**，尚未接作者事件配置/裁决队列/调试按钮，**不冒充完整事件执行**。

PLAN 67 明确的术语：
> **支付段失败整段不变**；**支付已提交而结果失败时保支付、丢结果候选**；
> **事件是否结清包括成功/已确定失败等终态，不能用"所有段成功"作为唯一结束条件**。
> 本片**只返回段执行结果**，**不消费 `EventQueue`**、**不产生 `event-completed` 标志**、
> **不处理末尾 `control`**；完整事件适配必须后续把结果与末尾 control 共同提交后再接调试暂停。

PLAN 67① 的接口：
> 拟建内部不可变 `RegionMethodCall(method_id, receiver_id, params)` 和
> `execute_region_segments(runtime, payment_calls, result_calls) -> RegionSegmentResult`。
> **两列表次序是调用方显式给出的段次序**；**不从全局 `invocations` 排序推断**，
> **不引入作者 `invocation.segment`/`segmentOrder` 或改 schema**。
> **只支持 66 三方法**，**进入前核全部 method_id 受支持**，避免不支持的方法**在成本后才报能力错误**。
> 此内部入口**不承担外部请求幂等**，**不从 HTTP/DebugPort 直接暴露**；
> 后续权威事件边界负责实例、资格、重放与控制。
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence

from rules_v1.domain.errors import BusinessFailure
from rules_v1.model.instance import MatchState
from rules_v1.runtime import host_end, region_method_plan
from rules_v1.runtime import wiring
from rules_v1.runtime.region_occurrence import (
    RegionCommitRecord,
    RegionRecordContext,
    build_commit_record, global_targets,
    record_to_json,
)

__all__ = ["RegionCommitRecord", "RegionFlowControl", "RegionMethodCall",
           "RegionRecordContext", "RegionSegmentResult",
           "execute_region_segments", "record_to_json"]


@dataclass(frozen=True)
class RegionMethodCall:
    """一次**段内**方法调用（调用方按显式段次序给出）。

    `params` 与 66 规划器同一套意义：TRANSFER 的 `members`/`target.region`、
    FACE 的 `member`/`facing`、ADJUST 的 `kind`/`key`/`delta`。
    """
    method_id: str
    receiver_id: str
    params: Mapping[str, Any] = field(default_factory=dict)
    #: 这次调用来自**哪个已匹配的 invocation**（`binding.id`，产物里的可信标识）。
    #: **R270-1**：`reset` 的取值按它查字段声明的 `resets`，**不读作者参数**
    #: 里的 `invocationId`——那是不受信的输入。人工显式调用（作者在页面上
    #: 手点某方法）没有来源，保持 `None`。
    invocation_id: str | None = None
    receiver_kind: str | None = None


@dataclass(frozen=True)
class RegionFlowControl:
    """**末尾跳转**（R169-68①）。

    `source_instance` 是调用方**明确给出**的当前流程实例身份；
    校验时会与 runtime 当前活实例比对 —— **不从 `eventId` 或全局排序猜测**。

    **只支持当前已有的末尾跳转**；挂起/恢复等能力**不在此假装已实现**。
    """
    flow_id: str
    source_instance: str
    target_state: str
    action: RegionMethodCall | None = None


@dataclass(frozen=True)
class RegionSegmentResult:
    """一次两段执行的结果。

    `facts` 里可能出现的 `control_committed` 记录**真实跳转**（flow/源实例/新实例），
    但**不要**把它读成"事件已结清"。

    `status` 在普通步进时有三种，支付断点额外返回 payment_pause，且**都不表示完整事件结束**：
    - `segments_completed` —— 两段都按调用方次序跑完（可能只有其中一段真的提交）；
    - `payment_error` —— 支付段失败，**整段不变**，结果段未执行；
    - `result_error` —— 结果段失败，**支付保留**、结果候选全丢。

    **不能**把这个 `status` 当成"事件结清"：事件是否结清还要看末尾 control 等后置部分。
    """
    status: str
    beforeRevision: int
    afterRevision: int
    paymentCommitted: bool
    resultCommitted: bool
    facts: tuple[Mapping[str, Any], ...] = ()
    diagnostic: Mapping[str, Any] | None = None
    state: MatchState | None = None





def _card_field_decl(card_index: Mapping[str, Any] | None, instance_id: str,
                     field_name: object) -> tuple[str | None, Mapping[str, Any] | None]:
    """取该实例的模板定义 id 与**该字段的声明**（`cardIndex.definitions`）。"""
    if not isinstance(card_index, Mapping):
        return None, None
    instances = card_index.get("instances")
    one = instances.get(instance_id) if isinstance(instances, Mapping) else None
    definition_id = one.get("definitionId") if isinstance(one, Mapping) else None
    if not isinstance(definition_id, str):
        return None, None
    definitions = card_index.get("definitions")
    fields = definitions.get(definition_id) if isinstance(definitions, Mapping) else None
    decl = fields.get(str(field_name)) if isinstance(fields, Mapping) else None
    return definition_id, (decl if isinstance(decl, Mapping) else None)

def _method_facts(steps: Sequence[tuple[Any, MatchState, MatchState]],
                  ) -> list[Mapping[str, Any]]:
    """按每次调用自己的前后候选生成已提交的动作事实。

    **R269-2**：不能用"段首 vs 段尾"推算——同一张牌在同一段里连续操作
    （如先翻下再翻上）会被压成 `up→up`，丢掉中间那一步。这里逐步对比，
    并保留该步的**调用来源**。
    """
    facts: list[Mapping[str, Any]] = []
    for call, before, after in steps:
        instance = call.receiver_id
        if call.method_id == "T.CARD_FLIP":
            old_rec = (getattr(before, "placements", None) or {}).get(instance)
            new_rec = (getattr(after, "placements", None) or {}).get(instance)
            facts.append({
                "kind": "card_facing_set",
                "invocation": getattr(call, "invocation_id", None),
                "instance": instance,
                "region": new_rec.region_id if new_rec is not None else None,
                "beforeFacing": getattr(old_rec, "facing", None),
                "afterFacing": getattr(new_rec, "facing", None),
            })
        elif call.method_id == "T.FORM":
            before_forms = getattr(before, "cardForms", None) or {}
            after_forms = getattr(after, "cardForms", None) or {}
            before_values = getattr(before, "cardValues", None) or {}
            after_values = getattr(after, "cardValues", None) or {}
            facts.append({
                "kind": "card_form_set",
                "invocation": getattr(call, "invocation_id", None),
                "instance": instance,
                "beforeForm": before_forms.get(instance),
                "afterForm": after_forms.get(instance),
                "beforeValues": dict(before_values.get(instance) or {}),
                "afterValues": dict(after_values.get(instance) or {}),
            })
        elif call.method_id == "M.SEAT":
            for player in after.players:
                old_seat = before.seats.get(player)
                new_seat = after.seats.get(player)
                if old_seat != new_seat:
                    facts.append({"kind": "player_seat_changed", "invocation": call.invocation_id,
                                  "player": player, "beforeSeat": old_seat, "afterSeat": new_seat})
        elif call.method_id == "P.PARTICIPATE":
            old_status = before.participation_of(instance)
            new_status = after.participation_of(instance)
            if old_status != new_status:
                facts.append({"kind": "player_participation_changed", "invocation": call.invocation_id,
                              "player": instance, "beforeParticipation": old_status,
                              "afterParticipation": new_status})
        elif call.method_id in wiring.REGISTRATION_METHODS:
            zone = call.method_id == "M.CREATE_Z"
            created = (after.regions.keys() - before.regions.keys() if zone else
                       after.material_instances.keys() - before.material_instances.keys())
            for identifier in created:
                facts.append({"kind": "region_created" if zone else "material_created",
                              "invocation": call.invocation_id, "instanceId": identifier,
                              "definitionId": call.params["definitionId"]})
        elif call.method_id == "Z.REMOVE":
            facts.append({"kind": "region_removed", "invocation": call.invocation_id, "instanceId": instance})
        elif call.method_id in wiring.RELATION_METHODS:
            target = (call.receiver_kind, instance)
            old, new = (before.owners, after.owners) if call.method_id == "O.OWNER" else (
                before.controllers, after.controllers)
            if old[target] != new[target]:
                kind = "object_owner_changed" if call.method_id == "O.OWNER" else "object_controllers_changed"
                facts.append({"kind": kind, "invocation": call.invocation_id,
                              "target": {"kind": call.receiver_kind, "instanceId": instance},
                              "before": old[target], "after": new[target]})
    return facts


def _card_field_decl(card_index: Mapping[str, Any] | None, instance_id: str,
                     field_name: object) -> tuple[str | None, Mapping[str, Any] | None]:
    """取该实例的模板定义 id 与**该字段的声明**（`cardIndex.definitions`）。"""
    if not isinstance(card_index, Mapping):
        return None, None
    instances = card_index.get("instances")
    one = instances.get(instance_id) if isinstance(instances, Mapping) else None
    definition_id = one.get("definitionId") if isinstance(one, Mapping) else None
    if not isinstance(definition_id, str):
        return None, None
    definitions = card_index.get("definitions")
    fields = definitions.get(definition_id) if isinstance(definitions, Mapping) else None
    decl = fields.get(str(field_name)) if isinstance(fields, Mapping) else None
    return definition_id, (decl if isinstance(decl, Mapping) else None)

def _card_index(runtime: Any) -> Mapping[str, Any] | None:
    """运行端取编译产物 `cardIndex` 的唯一入口（与 `MatchRuntime` 同一来源）。"""
    compiled = getattr(runtime, "compiled", None)
    index = getattr(compiled, "cardIndex", None)
    return index if isinstance(index, Mapping) else None

def _require_supported(calls: Sequence[RegionMethodCall]) -> None:
    """**进入前**核全部 method_id —— 避免不支持的方法在成本发生之后才报错。"""
    for call in calls:
        # **R267-3**：卡牌实例方法与区域方法同一道门（名单在 wiring，避免漂移）。
        if (call.method_id not in region_method_plan.SUPPORTED_METHODS
                and call.method_id not in wiring.CARD_INSTANCE_METHODS
                and call.method_id not in wiring.REGISTRATION_METHODS
                and call.method_id not in wiring.PLAYER_STATE_METHODS
                and call.method_id not in wiring.RELATION_METHODS
                # **298**：`M.END` 已登记为可执行，但它不是区域方法
                and call.method_id not in ("M.END", "T.RECYCLE", "H.TIMER", "H.REGISTER", "T.MOVE", "T.PLACE", "T.RELOCATE", "T.MAP_FIELD", "F.STEP", "T.ROLL", "T.SET_FACE", "H.GRANT", "T.MARKER_COUNT", "T.MARKER_REMOVE", "T.REATTACH", "T.DESTROY")):
            raise BusinessFailure(
                "BUSINESS-001",
                f"method {call.method_id} is not supported by the segment entry")


def _candidate_rng(runtime: Any) -> Any:
    source = getattr(runtime, "rng", None)
    if any(not callable(getattr(source, name, None)) for name in ("getstate", "setstate", "shuffle")):
        raise BusinessFailure("BUSINESS-001", "需要可捕获游标的本局随机源")
    try:
        candidate = deepcopy(source)
    except (TypeError, ValueError) as error:
        raise BusinessFailure("BUSINESS-001", "本局随机源无法独立规划") from error
    if candidate is source:
        raise BusinessFailure("BUSINESS-001", "本局随机源无法独立规划")
    return candidate


def _publish_random(runtime: Any, candidate_rng: Any, steps: Sequence, revision: int) -> None:
    if candidate_rng is None:
        return
    rng = runtime.rng
    previous = rng.getstate()
    records = []
    for call, _, after in steps:
        if call.method_id == "T.ROLL":
            records.append({"kind": "roll", "revision": revision, "invocationId": call.invocation_id,
                            "recordId": after.facility_dice["records"][-1]["id"]})
        if call.method_id == "Z.SHUFFLE":
            members = list(call.params["members"])
            selected = set(members)
            records.append({
                "kind": "shuffle", "region": call.receiver_id, "members": members,
                "order": [member for member in after.region(call.receiver_id).members if member in selected],
                "revision": revision, "invocationId": call.invocation_id,
            })
    history = runtime.draw_records
    old_length = len(history)
    try:
        rng.setstate(candidate_rng.getstate())
        history.extend(records)
    except BaseException:
        rng.setstate(previous)
        del history[old_length:]
        raise


def result_rules(compiled, event_id):
    """Return the compiled result declarations in execution order."""
    from ..compiler.expanded_package import result_plan_event

    return tuple(row for row in getattr(compiled, "readPlans", ()) or ()
                 if result_plan_event(row) == event_id)


def _plan_all(runtime: Any, calls: Sequence[RegionMethodCall], context=None, segment="result",
              ) -> tuple[MatchState, list[tuple[RegionMethodCall, MatchState, MatchState]], Any]:
    """按**调用方给出的次序**顺序规划；每个调用都读**前序候选**。

    任一步抛 `BusinessFailure` 就原样上抛 —— 调用方据此判定该段失败，
    **已规划的候选全部丢弃**（它们只在局部变量里，没被安装）。

    **R267-3**：卡牌实例方法（`T.CARD_FLIP`/`T.FORM`）委托
    `plan_card_flip`/`plan_card_form`，与 `MatchRuntime` 是**同一套纯计算**；
    形态规则取 `card_index.formRules[definitionId]`。

    **R269-2**：除最终候选外，还返回**每次调用自己的前后候选** `steps`。
    动作事实必须按步生成——用"段首 vs 段尾"推算会把同一张牌的连续操作
    （例如一次结果段里先翻下再翻上）压成 `up→up`，丢掉中间值。
    """
    candidate = runtime.state
    card_index = _card_index(runtime)
    material_index = getattr(getattr(runtime, "compiled", None), "materialIndex", None)
    rng = _candidate_rng(runtime) if any(call.method_id in ("Z.SHUFFLE", "T.ROLL") for call in calls) else None
    steps: list[tuple[RegionMethodCall, MatchState, MatchState]] = []
    rules = result_rules(runtime.compiled, context.event_id) if segment == "result" and context else ()
    for rule in rules:
        kind = rule["kind"]
        if kind == "vote/1":
            from .vote_result import plan_vote
            candidate, changes = plan_vote(runtime, candidate, context, rule)
        elif kind == "compare/1":
            from .compare_rules import plan_compare
            candidate, changes = plan_compare(runtime, candidate, context, rule)
        elif kind == "roles/1":
            from .role_rules import plan_roles
            if rule["phase"] == "assign" and rng is None:
                rng = _candidate_rng(runtime)
            candidate, changes = plan_roles(runtime, candidate, context, rule, rng)
        elif kind == "trade/1":
            from .trade_rules import plan_trade
            candidate, changes = plan_trade(runtime, candidate, context, rule)
        elif kind == "penalty/1":
            from .penalty_rules import plan_penalty
            if rng is None:
                rng = _candidate_rng(runtime)
            candidate, changes = plan_penalty(runtime, candidate, context, rule, rng)
        else:
            from .round_score import plan_round_score
            previous = [row for row in candidate.score_history if row["rule"]["id"] == rule["id"]]
            if any(row["commit"]["occurrenceId"] == context.item_id for row in previous):
                raise BusinessFailure("BUSINESS-001", "该事项已计分，请查看原回执")
            candidate, changes = plan_round_score(runtime, candidate, context, rule, 1 + len(previous))
        steps.extend(changes)
    from .argument_sources import can_commit_step
    from . import instance_markers as markers
    skip = None
    from .collection_batch import actions
    journal = []
    for call in actions(runtime, calls, context, segment, lambda: candidate, journal):
        if skip and call.invocation_id == skip:
            skip = None
            continue
        if any(isinstance(v, Mapping) and "$source" in v for v in call.params.values()):
            raise BusinessFailure("BUSINESS-001", f"{call.invocation_id} 需要代玩家提交以确定参数")
        if not can_commit_step(call, steps):
            raise BusinessFailure("BUSINESS-001", f"{call.invocation_id} 缺少本段已完成的转移结果")
        before_call = candidate
        if call.method_id in ("T.ROLL", "T.RELOCATE", "T.MOVE"):
            from . import movement_turn
            call = movement_turn.before(runtime, candidate, call, context)
        if call.method_id == "Z.TRANSFER" and isinstance(call.params.get("members"), Mapping) and "$wallEnd" in call.params["members"]:
            from dataclasses import replace
            wall = candidate.regions.get(call.receiver_id)
            end = call.params["members"]["$wallEnd"]
            if (runtime.compiled.schemaVersion != "0.2.12" or end not in ("front","back") or not wall
                    or not wall.ordered or not wall.members):
                raise BusinessFailure("BUSINESS-001", "请检查牌堆顺序与剩余牌数")
            key = wall.members[0 if end == "front" else -1]
            if candidate.member_kinds.get(key) != "card":
                raise BusinessFailure("BUSINESS-001", "牌堆端点需要一张牌")
            call = replace(call, params={**call.params, "members": [key]})
        if call.method_id == "T.CARD_FLIP":
            candidate = region_method_plan.plan_card_flip(
                candidate, call.receiver_id, call.params)
            steps.append((call, before_call, candidate))
            continue
        if markers.handles(runtime, call):
            select = next((p["selectors"].get(call.invocation_id) for p in runtime.compiled.readPlans
                           if isinstance(p, dict) and p.get("kind") == "marker-select/1"), None)
            if select and select.get("otherwise"):
                if not markers.selector_matches(runtime, candidate, select):
                    continue
                skip = select["otherwise"]
            call = markers.resolve_marker_call(runtime, candidate, call, context)
            candidate = markers.plan_marker(runtime, candidate, call, context)
            steps.append((call, before_call, candidate))
            continue
        if call.method_id in ("H.TIMER", "H.REGISTER"):
            from .host_lifecycle import plan_host
            candidate = plan_host(runtime, candidate, call, context)
            steps.append((call, before_call, candidate))
            continue
        if call.method_id in ("T.PLACE", "T.RECYCLE", "T.ROLL", "T.SET_FACE"):
            from .facility_dice import handles, plan_facility
            if handles(runtime, call):
                candidate = plan_facility(runtime, candidate, call, context, rng)
                if call.method_id == "T.ROLL":
                    candidate = movement_turn.after(runtime, candidate, call, context)
                steps.append((call, before_call, candidate))
                continue
        if call.method_id in ("T.MOVE", "T.PLACE", "T.RELOCATE", "T.MAP_FIELD", "F.STEP"):
            from .board_movement import plan_movement, relocation_allowed, resolve_move
            if call.method_id == "T.RELOCATE" and not relocation_allowed(runtime, candidate, call, steps):
                continue
            call = resolve_move(runtime, candidate, call, context)
            candidate = plan_movement(runtime, candidate, call, context, segment)
            if call.method_id in ("T.MOVE", "T.RELOCATE"):
                candidate = movement_turn.after(runtime, candidate, call, context)
            steps.append((call, before_call, candidate))
            continue
        if call.method_id == "T.DESTROY":
            candidate = markers.destroy_card(runtime, candidate, call, context)
            steps.append((call, before_call, candidate))
            continue
        if call.method_id == "T.RECYCLE":
            from ..domain.resource_rules import recycle
            if runtime.compiled.schemaVersion != "0.2.12":
                raise BusinessFailure("BUSINESS-001", "回收需要 0.2.12")
            candidate = recycle(candidate, call.receiver_id, call.params)
            steps.append((call, before_call, candidate))
            continue
        if call.method_id == "H.WRITE" and call.receiver_kind:
            from .host_fields import plan_write
            candidate = plan_write(runtime, candidate, call, context, segment)
            steps.append((call, before_call, candidate))
            continue
        if call.method_id == "H.WRITE":
            # **R268-2**：卡牌字段写。`reset` 的取值来自字段声明的
            # `resets[调用 id]`，由编译产物提供；这里只负责把它交给纯规划。
            definition_id, decl = _card_field_decl(
                card_index, call.receiver_id, call.params.get("fieldPath"))
            reset_value = None
            if call.params.get("operation") == "reset" and isinstance(decl, Mapping):
                resets = decl.get("resets")
                # **R270-1**：按**可信来源**取，不读作者参数里的 `invocationId`。
                call_id = call.invocation_id
                if isinstance(resets, Mapping) and isinstance(call_id, str):
                    reset_value = resets.get(call_id)
            candidate = region_method_plan.plan_card_write(
                candidate, call.receiver_id, call.params, decl,
                reset_value,
                card_index=card_index if isinstance(card_index, Mapping) else None,
                definition_id=definition_id)
            steps.append((call, before_call, candidate))
            continue
        if call.method_id == "T.FORM":
            instances = (card_index or {}).get("instances") \
                if isinstance(card_index, Mapping) else None
            one = instances.get(call.receiver_id) \
                if isinstance(instances, Mapping) else None
            definition_id = one.get("definitionId") \
                if isinstance(one, Mapping) else None
            if not isinstance(definition_id, str) or definition_id == "":
                raise BusinessFailure(
                    "BUSINESS-001",
                    f"card {call.receiver_id} is not declared in the compiled cardIndex")
            rules = (card_index or {}).get("formRules") \
                if isinstance(card_index, Mapping) else None
            candidate = region_method_plan.plan_card_form(
                candidate, rules or {}, definition_id, call.receiver_id, call.params)
            steps.append((call, before_call, candidate))
            continue
        if call.method_id == "Z.REMOVE":
            from ..domain.runtime_registration import assert_region_removal_references
            assert_region_removal_references(runtime, call.receiver_id)
            if candidate.marker_data.get("active"):
                candidate = markers.end_host(runtime, candidate,
                    dict(matchId=candidate.match_id, kind="region", instanceId=call.receiver_id),
                    dict(occurrenceId=context.item_id, nodeId=call.invocation_id))
        if call.method_id in wiring.REGISTRATION_METHODS:
            candidate = region_method_plan.plan_registration_method(
                candidate, call.method_id, call.receiver_id, call.params,
                card_index=card_index, material_index=material_index)
            steps.append((call, before_call, candidate))
            continue
        if call.method_id in wiring.PLAYER_STATE_METHODS:
            candidate = region_method_plan.plan_player_state_method(
                candidate, call.method_id, call.receiver_id, call.params)
            steps.append((call, before_call, candidate))
            continue
        if call.method_id in wiring.RELATION_METHODS:
            candidate = region_method_plan.plan_relation_method(
                candidate, call.method_id, call.receiver_id, call.params, receiver_kind=call.receiver_kind)
            steps.append((call, before_call, candidate))
            continue
        candidate = region_method_plan.plan_region_method(
            state=candidate, method_id=call.method_id,
            receiver_id=call.receiver_id, params=call.params, card_index=card_index,
            material_index=material_index, candidate_rng=rng)
        steps.append((call, before_call, candidate))
    if getattr(candidate, "marker_data", None) and context:
        identity = f"{context.item_id}:{segment}"
        candidate = markers.record_segment(candidate, runtime.state, identity, f"{identity}:{runtime.revision}")
    if journal:
        from dataclasses import replace as update
        candidate = update(candidate, batch_history=(*candidate.batch_history, *journal))
    return candidate, steps, rng


def _live_instance(runtime: Any, flow_id: str) -> str | None:
    """该流程当前的**活实例**身份；没有就是 None。"""
    return runtime.flow_instance_ids.get(flow_id)


def _check_result_control(runtime: Any,
                          control: RegionFlowControl) -> str | None:
    """在**结果边界**核末尾跳转的四个前提（PLAN 68②）。

    返回**人类可读的问题描述**（调用方据此回 `result_error`），全部通过返回 `None`。

    **为什么不提前清空输入或建立目标实例**：那会把"核验"变成"副作用"，
    失败时还得回退副作用本身 —— 这里只读不写（PLAN 68② 明确禁止）。
    """
    flow_id = control.flow_id
    # ① flow 存在且有活实例
    if flow_id not in runtime.flow_states:
        return f"unknown flow: {flow_id}"
    current = _live_instance(runtime, flow_id)
    if not current:
        return f"flow {flow_id} has no live instance"
    # ② 源实例等于当前活实例
    if control.source_instance != current:
        return (f"source instance {control.source_instance} is not the live "
                f"instance {current} of flow {flow_id}")
    # ③ 目标状态属于该 flow 的编译 states（与旧 `_method_transfer` 同一依据）
    flow_entry = (runtime.compiled.flowIndex or {}).get(flow_id)
    states = (flow_entry.get("states") if isinstance(flow_entry, Mapping) else None) or []
    if control.action is None and control.target_state not in states:
        return (f"target state {control.target_state} is not in flow {flow_id}")
    # ④ 生命周期未 ended
    lifecycle = getattr(runtime.state, "lifecycle", None)
    if lifecycle == "ended":
        return "match lifecycle is ended"
    return None


def _record_context_problem(runtime: Any,
                            context: RegionRecordContext,
                            *,
                            result_control: RegionFlowControl | None = None,
                            ) -> str | None:
    """**支付前**核记录来源是不是这个局、这个包、这个活实例、这个事件流程。

    QA-EC82-CONTEXT01 的原反例：`foreign-match` / `foreign-digest` /
    `main#999` / `missing-flow` 四种都能真实支付并写出错身份记录。
    这里只用 `runtime` / `runtime.compiled` 能**直接读到**的字段比对，
    **不重复编译、不新增事项注册表**；返回人类可读原因（None = 通过）。
    """
    missing = context.problems()
    if missing:
        return "record context 缺项：" + "、".join(missing)

    # ① 同一局
    state_match = getattr(getattr(runtime, "state", None), "match_id", None)
    if state_match is not None and str(state_match) != context.match_id:
        return (f"record context 的 match_id={context.match_id} 与当前局 "
                f"{state_match} 不一致")

    # ② 同一个作者包
    compiled = getattr(runtime, "compiled", None)
    author_digest = getattr(compiled, "authorDigest", None)
    if author_digest is None:
        author_digest = getattr(compiled, "author_digest", None)
    if author_digest is not None and str(author_digest) != context.author_digest:
        return (f"record context 的 author_digest={context.author_digest} 与当前包 "
                f"{author_digest} 不一致")

    # ③ 流程存在，且**当前活实例**就是 context 的 source_instance
    flow_states = getattr(runtime, "flow_states", {}) or {}
    if context.flow_id not in flow_states:
        return f"record context 的 flow_id={context.flow_id} 不是当前局的流程"
    live = (getattr(runtime, "flow_instance_ids", {}) or {}).get(context.flow_id)
    if not live:
        return f"流程 {context.flow_id} 没有活实例"
    if str(live) != context.source_instance:
        return (f"record context 的 source_instance={context.source_instance} "
                f"不是流程 {context.flow_id} 的当前活实例 {live}")

    # ④ 事件定义存在，且其 flowId 与 context 对应
    event_index = getattr(compiled, "eventIndex", None)
    if isinstance(event_index, Mapping):
        event = event_index.get(context.event_id)
        if event is None:
            return f"record context 的 event_id={context.event_id} 不是当前包的事件"
        if isinstance(event, Mapping):
            event_flow = event.get("flowId") or event.get("flow_id")
        else:
            event_flow = getattr(event, "flowId", None) or getattr(event, "flow_id", None)
        if event_flow is not None and str(event_flow) != context.flow_id:
            return (f"事件 {context.event_id} 属于流程 {event_flow}，"
                    f"与 context 的 flow_id={context.flow_id} 不一致")

    # ⑤ 有末尾控制时，控制的 flow/来源也要与 context 一致
    if result_control is not None:
        if result_control.flow_id != context.flow_id:
            return (f"末尾控制的 flow_id={result_control.flow_id} 与 context 的 "
                    f"{context.flow_id} 不一致")
        if result_control.source_instance != context.source_instance:
            return (f"末尾控制的 source_instance={result_control.source_instance} "
                    f"与 context 的 {context.source_instance} 不一致")
    return None


def execute_region_segments(
    runtime: Any,
    payment_calls: Sequence[RegionMethodCall],
    result_calls: Sequence[RegionMethodCall],
    *,
    result_control: RegionFlowControl | None = None,
    record_context: "RegionRecordContext | None" = None,
    #: **298**：末尾结束控制（`M.END`）。给了就与结果段**共同发布**。
    match_end_call: "RegionMethodCall | None" = None,
    pause_after_payment: bool = False,
) -> RegionSegmentResult:
    """在一个真实 `MatchRuntime` 上执行**显式的支付段与结果段**。

    语义（PLAN 67②③④）：

    1. **支付段**从 `runtime.state` 起顺序规划；**任何 `BusinessFailure`**
       都回 `payment_error` + 具名诊断，**`runtime.state`/`revision` 保持**，**结果段不执行**；
    2. **全部成功且支付调用非空**才**一次**安装候选 state 并 `revision+1`，
       记录**真实的支付提交事实**；
    3. **空支付**直接进入结果段，`payment_committed=False`，**不编造支付事实**；
    4. **结果段**从**已支付状态**起同样顺序规划；失败回 `result_error`，
       **丢本段全部候选**、**已提交支付保留**；
    5. **全部成功且结果调用非空**才**一次**安装 + `revision+1` + 记录**真实结果提交事实**；
       **空结果**明确"无结果调用"、**不造提交**；
    6. **安装只涉及当前内存对象的 `state`/`revision`**；
       `flow_states`/`flow_instance_ids`/`input_round`/`receipts`/`executed_requests`
       **全部不变**；**本片不发布控制/发生记录**；
    7. **不用** `submit_invocation`（那是外部请求幂等入口）、**不借用** `_commit`
       （它会切流程）—— 这里是纯内存安装。

    洗牌在各自段的随机副本上规划，游标与实际洗牌记录随该段发布。
    """
    # ① 进入前核能力，避免"跑完成本才说方法不支持"
    _require_supported(payment_calls)
    _require_supported(result_calls)

    # ①-2 **记录上下文**：缺项与**身份不符**都在**支付之前**拒绝，不留半截记录。
    #
    # QA-EC82-CONTEXT01：以前只查非空，于是 foreign-match / foreign-digest /
    # main#999 / missing-flow 都能**真实支付**并产出错身份记录。
    # 现在按 runtime/compiled 能直接读到的字段逐项比对（不重复编译）。
    # 旧的无 context 调用保持原行为（不产生记录）。
    if record_context is not None:
        problem = _record_context_problem(runtime, record_context,
                                          result_control=result_control)
        from .match_end import rules
        if any(record_context.event_id in r["work"] for r in rules(runtime)):
            problem = "该事件仅用于终结工作"
        if problem is not None:
            return RegionSegmentResult(
                status="payment_error",
                beforeRevision=runtime.revision,
                afterRevision=runtime.revision,
                paymentCommitted=False,
                resultCommitted=False,
                facts=(),
                diagnostic={"segment": "payment", "code": "BUSINESS-001",
                            "reason": problem},
                state=runtime.state,
            )

    before_revision = runtime.revision
    facts: list[Mapping[str, Any]] = []
    # **R269-2**：段为空时 `_plan_all` 不会被调用；两个 steps 必须先有值，
    # 否则后面 `_method_facts(...)` 会 UnboundLocalError。
    payment_steps: list[tuple[Any, MatchState, MatchState]] = []
    result_steps: list[tuple[Any, MatchState, MatchState]] = []
    guarded = False

    # ② 支付段
    payment_committed = False
    from .collection_batch import batches
    payment_batches = batches(runtime, record_context, "payment")
    special_results = result_rules(runtime.compiled, record_context.event_id) if record_context else ()
    result_batches = batches(runtime, record_context, "result") or special_results
    cursor = getattr(runtime, "paid_cursor", None)
    if cursor:
        if (not record_context or cursor["item"] != record_context.item_id
                or cursor["revision"] != runtime.revision or cursor["event"] != record_context.event_id
                or not runtime.region_records or runtime.region_records[-1].id != cursor["record"]):
            raise BusinessFailure("BUSINESS-001", "请先继续已支付的原事件")
        payment_committed = True
        facts.extend(cursor["facts"])
        before_revision = cursor["before"]
    elif payment_calls or payment_batches:
        try:
            payment_candidate, payment_steps, payment_rng = _plan_all(runtime, payment_calls, record_context, "payment")
        except BusinessFailure as failure:
            return RegionSegmentResult(
                status="payment_error",
                beforeRevision=before_revision,
                afterRevision=runtime.revision,
                paymentCommitted=False,
                resultCommitted=False,
                facts=(),
                diagnostic={"segment": "payment", "code": failure.code,
                            "reason": str(failure)},
                state=runtime.state,
            )
        # 全部成功 → **一次**安装（记录与 state/revision/seq 同 try 提交）
        state_before_payment = runtime.state
        seq_before_payment = getattr(runtime, "region_record_seq", 0)
        records_before_payment = getattr(runtime, "region_records", ())
        try:
            runtime.state = payment_candidate
            runtime.revision = before_revision + 1
            if record_context is not None:
                record = build_commit_record(
                    record_context, targets=global_targets(runtime),
                    seq=seq_before_payment + 1,
                    segment="payment",
                    before_revision=before_revision,
                    after_revision=runtime.revision,
                    calls=[{"methodId": call.method_id}
                           for call in ([step[0] for step in payment_steps] if payment_batches else payment_calls)],
                    before_state=state_before_payment,
                    after_state=payment_candidate,
                )
                runtime.region_record_seq = seq_before_payment + 1
                runtime.region_records = records_before_payment + (record,)
            _publish_random(runtime, payment_rng, payment_steps, runtime.revision)
        except BaseException:
            # **任何构造/安装异常恢复支付前全部四项**（state/revision/seq/records）
            runtime.state = state_before_payment
            runtime.revision = before_revision
            if record_context is not None:
                runtime.region_record_seq = seq_before_payment
                runtime.region_records = records_before_payment
            raise
        payment_committed = True
        facts.append({"kind": "payment_committed",
                      "calls": len(payment_steps) if payment_batches else len(payment_calls)})
        # **R268-1**：本段实际发生的卡牌动作，带实例与前后值。
        facts.extend(_method_facts(payment_steps))
        if pause_after_payment and record_context:
            runtime.paid_cursor = dict(item=record_context.item_id, event=record_context.event_id,
                revision=runtime.revision, before=before_revision, record=runtime.region_records[-1].id,
                facts=tuple(facts))
            return RegionSegmentResult("payment_pause", before_revision, runtime.revision, True, False,
                                       facts=tuple(facts), state=runtime.state)

    # ③ 结果段（空支付时从原状态起）
    #
    # R169-68③：**结果调用非空 _或_ 控制非 None** 都算真实结果段。
    # 「空结果 + 控制」是合法的：只做末尾跳转，仍要一次提交。
    result_committed = False
    control_committed = False
    if result_calls or result_batches or result_control is not None or match_end_call is not None:
        # ③-1 结果候选规划（仍从支付后的状态起）
        result_candidate = runtime.state
        result_rng = None
        if result_calls or result_batches:
            # **298**：结束控制**不参与状态规划** —— 它不改 state，改的是宿主。
            # 它已在上面的提交段单独执行；这里只规划真正的状态变换调用。
            plan_calls = [call for call in result_calls
                          if getattr(call, "method_id", "") != "M.END"]
            try:
                result_candidate, result_steps, result_rng = _plan_all(runtime, plan_calls, record_context)
                if getattr(result_candidate, "movement_data", {}).get("turn", {}).get("ended"):
                    match_end_call = RegionMethodCall("M.END", result_candidate.match_id,
                        invocation_id=f"{record_context.item_id}/movement/end", receiver_kind="match")
                # Conditional relocations that did not run must not appear in committed method lists.
                guarded = any(p.get("kind") == "move-guard/1" and
                              any(call.invocation_id in p["guards"] for call in plan_calls)
                              for p in getattr(getattr(runtime, "compiled", None), "readPlans", ()) or () if isinstance(p, dict))
                from ..compiler.expanded_package import automatic_result_control
                automatic = next((rule["kind"] for rule in special_results
                                  if automatic_result_control(rule)), None)
                if automatic == "roles/1":
                    if result_control or match_end_call:
                        raise BusinessFailure("BUSINESS-001", "角色阶段自动轮转，请移除末尾控制")
                    data = result_candidate.role_data
                    if data["winner"]:
                        match_end_call = RegionMethodCall("M.END", result_candidate.match_id,
                            invocation_id=f"{record_context.item_id}/roles/end", receiver_kind="match")
                    elif data["nextState"] is not None:
                        result_control = RegionFlowControl(record_context.flow_id, record_context.source_instance,
                                                           data["nextState"])
                elif automatic == "penalty/1":
                    if result_control or match_end_call:
                        raise BusinessFailure("BUSINESS-001", "罚牌结算自动轮转，请移除末尾控制")
                    from .penalty_rules import reconcile_next_seat
                    play = next(rule for rule in special_results if rule["kind"] == automatic)
                    result_candidate = reconcile_next_seat(result_candidate, play)
                    result_control = RegionFlowControl(record_context.flow_id, record_context.source_instance,
                                                       result_candidate.penalty_history[-1]["nextState"])
            except BusinessFailure as failure:
                # **支付保留**、结果候选全丢
                return RegionSegmentResult(
                    status="result_error",
                    beforeRevision=before_revision,
                    afterRevision=runtime.revision,
                    paymentCommitted=payment_committed,
                    resultCommitted=False,
                    facts=tuple(facts),
                    diagnostic={"segment": "result", "code": failure.code,
                                "reason": str(failure)},
                    state=runtime.state,
                )

        # card-cycle/1 evaluates the threshold on the post-result candidate.
        # Clone the RNG so a rejected move never spends a shuffle.
        cycle = getattr(runtime, "card_cycle", None)
        cycle_fact = None
        if cycle and match_end_call and match_end_call.invocation_id in cycle.end_ids:
            try:
                if runtime.host.lifecycle.lifecycle != "active":
                    raise BusinessFailure("BUSINESS-001", "对局已经结束")
                ownership = host_end.host_ownership_problem(runtime.host, runtime.state.match_id)
                if ownership:
                    raise BusinessFailure("BUSINESS-001", ownership)
                if result_rng is None:
                    result_rng = _candidate_rng(runtime)
                result_candidate, cycle_fact = cycle.finish_round(result_candidate, result_rng)
                if not cycle_fact["ended"]:
                    match_end_call = None
                    result_control = RegionFlowControl(cycle.flow, runtime.flow_instance(cycle.flow), cycle.entry)
            except BusinessFailure as failure:
                return RegionSegmentResult(
                    status="result_error", beforeRevision=before_revision, afterRevision=runtime.revision,
                    paymentCommitted=payment_committed, resultCommitted=False, facts=tuple(facts),
                    diagnostic={"segment": "result", "code": failure.code, "reason": str(failure)},
                    state=runtime.state)

        # ③-2 **结果边界**核控制（规划之后、发布之前；不提前清输入、不建目标实例）
        if result_control is not None:
            problem = _check_result_control(runtime, result_control)
            if problem is not None:
                return RegionSegmentResult(
                    status="result_error",
                    beforeRevision=before_revision,
                    afterRevision=runtime.revision,
                    paymentCommitted=payment_committed,
                    resultCommitted=False,
                    facts=tuple(facts),
                    diagnostic={"segment": "result", "code": "BUSINESS-001",
                                "reason": problem},
                    state=runtime.state,
                )

        # ③-3 **一次提交**：候选 state/revision 与末尾控制同段发布
        #
        # 先存**支付后**的四个可变字段副本，失败时一起恢复。
        paid_state = runtime.state
        paid_revision = runtime.revision
        flow_states_before = dict(runtime.flow_states)
        instance_ids_before = dict(runtime.flow_instance_ids)
        instance_seq_before = dict(runtime.flow_instance_seq)
        # **298**：宿主基线 —— 与分数同段回滚
        host_before_result = getattr(runtime, "host", None)
        # **支付后的记录基线**：结果段失败时**保已付记录**、只回滚本结果
        seq_before_result = getattr(runtime, "region_record_seq", 0)
        records_before_result = getattr(runtime, "region_records", ())

        new_instance = None
        control_detail = None
        checkpoint = runtime.snapshot_flow_control() if hasattr(runtime, "snapshot_flow_control") else None
        responses = getattr(runtime, "responses", None)
        observers = getattr(runtime, "observer_state", None)
        history = getattr(runtime, "input_history", None)
        rng = getattr(runtime, "rng", None)
        rng_state = rng.getstate() if callable(getattr(rng, "getstate", None)) else None
        draws = list(getattr(runtime, "draw_records", ()))

        def restore_paid():
            runtime.state = paid_state
            runtime.revision = paid_revision
            if checkpoint is not None:
                runtime.restore_flow_control(checkpoint)
                if responses is not None:
                    runtime.responses = responses
                if observers is not None:
                    runtime.observer_state = observers
                if history is not None:
                    runtime.input_history = history
            else:
                runtime.flow_states = flow_states_before
                runtime.flow_instance_ids = instance_ids_before
                runtime.flow_instance_seq = instance_seq_before
            if rng_state is not None:
                rng.setstate(rng_state)
            if hasattr(runtime, "draw_records"):
                runtime.draw_records = draws
            runtime.host = host_before_result
            if record_context is not None:
                runtime.region_record_seq = seq_before_result
                runtime.region_records = records_before_result

        try:
            runtime.state = result_candidate
            runtime.revision = paid_revision + 1
            _publish_random(runtime, result_rng, result_steps, runtime.revision)
            if result_control is not None:
                action = result_control.action
                if action is not None:
                    control_detail = runtime.apply_flow_control(
                        action.method_id, result_control.flow_id, result_control.source_instance, action.params)
                    new_instance = control_detail.get("targetInstance")
                else:
                    new_instance = runtime.enter_state(
                        result_control.flow_id, result_control.target_state)
                control_detail = {"flow": result_control.flow_id, "sourceInstance": result_control.source_instance,
                                  "newInstance": new_instance, "targetState": result_control.target_state,
                                  **(control_detail or {})}
            if record_context is not None and responses is not None:
                from . import response_windows
                spec = response_windows.rule(runtime, record_context.event_id)
                if spec and spec.get("timing") == "after":
                    if result_control is not None or match_end_call is not None:
                        raise BusinessFailure("BUSINESS-001", "挂起与其他末尾控制冲突")
                    control_detail = response_windows.start(runtime, spec, record_context.flow_id,
                        record_context.source_instance, record_context.item_id, ())
            # **298**：末尾结束控制与结果段**共同发布**。
            # 先装分数候选（上一行已 `runtime.state = result_candidate`），再结束本局；
            # 任一步抛错走同一个 `except`，把 state/revision/host **一起**恢复。
            if match_end_call is not None:
                host = getattr(runtime, "host", None)
                # **QA-SETTLE-END01**：归属判定**共用** `host_end` 那一处 ——
                # 原来它只写在方法处理器里，结果段这条调用**根本不查**，
                # 于是注入异局宿主时，这里照样把外局结束了。
                ownership = host_end.host_ownership_problem(
                    host, getattr(runtime.state, "match_id", ""))
                if ownership is not None:
                    raise BusinessFailure("BUSINESS-001", ownership)
                from .match_end import begin
                begin(runtime, match_end_call, record_context)
                if getattr(runtime.state, "marker_data", None):
                    from .instance_markers import end_all
                    runtime.state = end_all(runtime, runtime.state,
                        dict(occurrenceId=record_context.item_id, nodeId=match_end_call.invocation_id))
            if getattr(runtime.state, "host_slots", None):
                from .host_lifecycle import synchronize
                synchronize(runtime, ending=match_end_call is not None)
            # 记录与 state/revision/控制**同一 try** 内提交；
            # 控制事实用 `enter_state` 的**真实返回值**，不猜。
            if record_context is not None:
                record = build_commit_record(
                    record_context, targets=global_targets(runtime),
                    seq=seq_before_result + 1,
                    segment="result",
                    before_revision=paid_revision,
                    after_revision=runtime.revision,
                    calls=[{"methodId": call.method_id}
                           for call in ([step[0] for step in result_steps] if result_batches or guarded else result_calls)],
                    before_state=paid_state,
                    after_state=runtime.state, control=control_detail)
                runtime.region_record_seq = seq_before_result + 1
                runtime.region_records = records_before_result + (record,)
        except BusinessFailure as failure:
            restore_paid()
            return RegionSegmentResult(
                status="result_error",
                beforeRevision=before_revision,
                afterRevision=paid_revision,
                paymentCommitted=payment_committed,
                resultCommitted=False,
                facts=tuple(facts),
                diagnostic={"segment": "result", "code": failure.code,
                            "reason": str(failure)},
                state=runtime.state,
            )
        except BaseException:
            # PLAN 68③：**意外异常也先恢复再原样抛出** —— 不假称成功、不吞程序错误
            restore_paid()
            raise

        # R170-68①：**只要进入了这个发布分支并成功**，结果段就真实提交了 ——
        # 无论 `result_calls` 是否为空。`calls` 记的是**普通方法调用数**（控制单独成功时为 0），
        # **不能**把"没有普通结果方法"读成"没有结果段提交"。
        if cycle_fact is not None:
            runtime.cycle_history += (cycle_fact,)
            facts.append(cycle_fact)
        result_committed = True
        facts.append({"kind": "result_committed",
                      "calls": len(result_steps) if result_batches or guarded else len(result_calls)})
        # **R268-1**：结果段的卡牌动作事实。放进**提交成功之后**，
        # 所以结果段失败时（走上面的 `except`）这些事实根本不会被追加 —— 撤回天然成立。
        facts.extend(_method_facts(result_steps))
        if any(rule["kind"] == "round-score/1" for rule in special_results):
            row = runtime.state.score_history[-1]
            facts.append(dict(kind="round_scored", methodId="M.ROUND", round=row["round"],
                              settlement=record_context.flow_id, recordId=row["recordId"]))
        if control_detail is not None:
            control_committed = True
            facts.append({"kind": "control_committed", **control_detail})

    return RegionSegmentResult(
        status="segments_completed",
        beforeRevision=before_revision,
        afterRevision=runtime.revision,
        paymentCommitted=payment_committed,
        resultCommitted=result_committed,
        facts=tuple(facts),
        diagnostic=None,
        state=runtime.state,
    )
