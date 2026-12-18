"""单局运行（L0）：I2 输入接纳、I3 对象方法、I5 段提交、I6 投影。

L0 闭环：玩家提交 Q（编译绑定 Z.TRANSFER），执行后物料与流程状态共同提交；
流程位置、接收者与目标来自编译产物（flowIndex/methodBindings/eventIndex），
不按固定样例名称写死。重复请求效果一次；跨局引用拒绝；失败保持前态。
"""
from __future__ import annotations

import json
import dataclasses
from copy import deepcopy
from dataclasses import dataclass, replace, field
from typing import Any, Sequence, Callable, Mapping

from rules_v1.model.instance import MatchState
from rules_v1.model import expression as expression_model
from rules_v1.model.expression import ExpressionGraph
from rules_v1.model.representations import CompiledPackage, PlayerView
from rules_v1.runtime.exit_eval import Snapshot
from rules_v1.runtime import dice
from rules_v1.runtime import draw_atomic
from rules_v1.runtime import matching
from rules_v1.runtime import secret_roles
from rules_v1.runtime import path_rules
from rules_v1.runtime import scoring
from rules_v1.runtime.scoring import ScoreBoard
from rules_v1.runtime import settlement
from rules_v1.runtime.input_round import InputRound, Participant
from rules_v1.runtime.input_request import InputReply, InputRequest
from rules_v1.runtime.exit_eval import ExitOutcome
from rules_v1.domain import region as region_domain
from rules_v1.runtime.competition import Candidate
from rules_v1.runtime.wiring import EXECUTABLE_METHODS
from rules_v1.runtime.exit_flow import (
    evaluate_exits, exit_candidates, freeze_and_select,
)
from rules_v1.runtime.event_batch import (
    EventBatchResult, run_batch, select_events,
)
from rules_v1.runtime.turn_order import TurnOrder
from rules_v1.runtime.exit_flow import ExitBatch, run_exit_flow
from rules_v1.model.identity import ObjectRef
from rules_v1.domain import match as match_domain
from rules_v1.runtime import host_end, region_method_plan
from rules_v1.runtime.flow_start import FlowStart, FlowStartProgress
from rules_v1.runtime import flow_control
from rules_v1.domain.errors import BusinessFailure


@dataclass(frozen=True)
class InvocationRequest:
    requestId: str
    matchId: str
    stateInstance: str
    invocationSpecId: str
    batchId: str | None = None
    inputVersion: int = 0
    params: Mapping[str, Any] | None = None
    viewGeneration: int = 0
    # TASK-14 后续：可选输入轮身份与轮视图代次。配置了输入轮时用于正式提交端核验
    roundId: str | None = None
    roundGeneration: int | None = None
    playerId: str | None = None


@dataclass(frozen=True)
class InputReceipt:
    requestId: str
    status: str  # accepted / rejected / conflict
    acceptedVersion: int = 0
    publicReason: str = ""
    executionRef: str = ""


@dataclass(frozen=True)
class RunOutcome:
    """一次自动推进的**结构化**结果。

    为什么不用抛异常：预算耗尽时异常只能带一句话，**已执行的步骤、真实实例身份
    与 revision 全部丢失**。调用方既无法展示走到了哪里，也无法从断点继续。
    因此把「停止」建模成返回值，进度与原因一起交出去。

    `stop_reason` 的取值固定为下列之一，便于调用方分支判断而不是比对字符串前缀：
    - `"settled"`：本批没有可走的出口——这是**等待/停留**，不是流程终态
    - `"conflict"`：同一状态多个出口同时成立
    - `"error"`：求值出错（字段读不到、工具失败等）
    - `"budget"`：达到步数上限仍未结束
    """
    steps: tuple[Any, ...]
    stop_reason: str
    flow_id: str
    instance: str
    revision: int
    conflicted: tuple[str, ...] = ()
    diagnostics: tuple[str, ...] = ()

    @property
    def exhausted(self) -> bool:
        """是否因预算耗尽而停（调用方据此决定要不要继续下一批）。"""
        return self.stop_reason == "budget"

    @property
    def is_pause(self) -> bool:
        """需要停下并交回调用方处理的停止原因。

        **包含 `budget`**：预算耗尽同样必须结束整批——继续执行第二份输入，
        等于用「第一份没走完」的状态去跑第二份，读者会以为两批都执行过
        （round34 QA-EC04-04 原反例：revision 被推到 6、跳到 main#7）。
        `settled` 不算暂停：那是正常结束。
        """
        return self.stop_reason in ("conflict", "error", "budget")


def _step_summary(batch: Any) -> dict[str, Any]:
    """一步的可读摘要。"""
    outcome = getattr(batch, "outcome", None)
    return {
        "kind": getattr(batch, "kind", None),
        "exitId": getattr(batch, "exit_id", None),
        "selected": list(getattr(batch, "selected", ()) or ()),
        "outcomeKind": getattr(outcome, "kind", None),
        "conflicted": list(getattr(outcome, "conflicted", ()) or ()),
        "diagnostics": [str(item) for item in (getattr(outcome, "diagnostics", ()) or ())],
    }


def _classify(last: Any) -> tuple[str, tuple[str, ...], tuple[str, ...]]:
    """把最后一步翻译成 (停止原因, 冲突出口, 诊断)。"""
    kind = getattr(last, "kind", None)
    outcome = getattr(last, "outcome", None)
    outcome_kind = getattr(outcome, "kind", None)
    conflicted = tuple(getattr(outcome, "conflicted", ()) or ())
    diagnostics = tuple(str(item) for item in (getattr(outcome, "diagnostics", ()) or ()))

    if kind == "awarded":
        return "settled", conflicted, diagnostics
    if kind == "held":
        return "settled", conflicted, diagnostics
    if kind == "paused":
        if outcome_kind == "conflict" or conflicted:
            return "conflict", conflicted, diagnostics
        return "error", conflicted, diagnostics
    return "error", conflicted, diagnostics


@dataclass
class MatchRuntime:
    """单局运行协调：封装 I2/I3/I5/I6 的 L0 实现。"""
    state: MatchState
    compiled: CompiledPackage
    receipts: dict[str, InputReceipt] = field(default_factory=dict)
    # R8-03：协调入口（accept→执行）的最终返回值，成功与执行失败都记录
    submission_results: dict[str, InputReceipt] = field(default_factory=dict)
    execution_traces: dict[str, dict] = field(default_factory=dict)
    deferred_actions: dict[str, InvocationRequest] = field(default_factory=dict)
    flow_states: dict[str, str] = field(default_factory=dict)
    # EC-04 第 3 条：Flow 当前实状态的**运行实例身份**。状态定义与实例身份分开保存；
    # 每次跳转分配新实例（即使目标与源是同一状态定义），恢复则保留已存实例。
    flow_instance_ids: dict[str, str] = field(default_factory=dict)
    flow_instance_seq: dict[str, int] = field(default_factory=dict)
    # 17A「计分/资产排名」：通用整数分账本。模块只记账与排名，
    # 具体分值由规则包（A 决定）在调用处给出，本字段不含任何规则数值。
    scores: "ScoreBoard" = field(default_factory=lambda: scoring.ScoreBoard())
    # 骰子随机源；None 表示由 `dice` 模块按默认策略提供。
    rng: object | None = None
    # 抽取记录：洗牌等随机操作写进这里，与区域顺序、随机游标同段提交
    draw_records: list[dict[str, Any]] = field(default_factory=list)
    revision: int = 0
    # EC-R193-82：**区域保存段的真实提交记录**（内部形状 region-commit-local-v1 候选）。
    #
    # `region_record_seq` 只随**本段成功提交**推进；`region_records` 是**深复制快照**，
    # 序列稳定，对外只返回副本、不反写。**不改作者导出 schema**：
    # 它只活在运行时内存，不冒充 S06 完整 EventOccurrence。
    region_record_seq: int = 0
    region_records: tuple[Any, ...] = ()
    paid_cursor: dict = field(default_factory=dict)
    executed_requests: set[str] = field(default_factory=set)
    request_contents: dict[str, str] = field(default_factory=dict)  # requestId -> params 摘要
    # TASK-14 第二批：观察者可见性策略；默认 None 表示全公开（保持 L0 行为）
    visibility: Callable[[str, str], bool] | None = None
    invocation_visibility: Callable[[str, Mapping[str, Any]], bool] | None = None
    # TASK-14 后续：绑定的输入轮（默认 None 表示不核验轮身份，保持 L0 行为）
    input_round: "InputRound | None" = None
    # TASK-14 S3：结构化绑定（不从 roundId 字符串反推实例）
    input_binding: dict[str, object] | None = None
    # TASK-14 S3：封印标记与本次冻结快照（只进本次 Snapshot，不写业务对象）
    input_sealed: bool = False
    input_history: list[dict] = field(default_factory=list)
    responses: dict = field(default_factory=dict)
    observer_state: dict = field(default_factory=dict)
    sealed_values: dict[str, dict[str, object]] = field(default_factory=dict)
    # R60-03 第3条：**首次回复快照**。重放必须返回首次回复，不能按当前轮状态重建——
    # p1 交完（未齐）→ p2 交完（齐）→ 重放 p1 时当前轮已齐，若重建会报 complete=true，
    # 与 p1 当时看到的 complete=false 不一致。
    reply_snapshots: dict[str, "InputReply"] = field(default_factory=dict)

    flow_start: Mapping[str, Any] | None = None
    _start: FlowStart | None = field(default=None, init=False, repr=False)
    _flow_controls: flow_control.FlowControls = field(
        default_factory=flow_control.FlowControls, init=False, repr=False)

    def __post_init__(self) -> None:
        if getattr(self.compiled, "schemaVersion", None) == "0.2.12" or getattr(self.compiled, "readPlans", None):
            from .expanded_actions import validate_index
            validate_index(self.compiled)
        if self.flow_start is not None:
            self._start = FlowStart.read(self, self.flow_start)
            return
        # R7-01：初始流程位置来自编译 flowIndex 的声明入口状态，不用固定名称。
        flow_index = self.compiled.flowIndex or {}
        for flow_id, flow in flow_index.items():
            states = flow.get("states") if isinstance(flow, Mapping) else None
            if states:
                self.flow_states.setdefault(flow_id, states[0])
                # 初始进入也获得一个实例身份，便于恢复时区分"同一实例"与"重入"
                if flow_id not in self.flow_instance_ids:
                    self._mint_instance(flow_id)

        if not getattr(self.state, "host_slots", None):
            from .host_lifecycle import synchronize
            synchronize(self)
        self._initialize_markers()

    def _initialize_markers(self):
        if any(isinstance(p, dict) and p.get("kind") == "marker/1"
               for p in getattr(self.compiled, "readPlans", ()) or ()):
            from .instance_markers import initialize_markers
            self.state = initialize_markers(self, self.state)

    @property
    def flow_start_progress(self) -> FlowStartProgress | None:
        return self._start.progress if self._start is not None else None

    def start_flow(self, request_id: str) -> FlowStartProgress:
        if self._start is None:
            raise BusinessFailure("BUSINESS-001", "本局没有配置流程开局")
        from .host_lifecycle import synchronize
        result = self._start.advance(self, request_id, retry=False)
        synchronize(self)
        self._initialize_markers()
        return result

    def retry_flow_start(self, request_id: str) -> FlowStartProgress:
        if self._start is None:
            raise BusinessFailure("BUSINESS-001", "本局没有配置流程开局")
        from .host_lifecycle import synchronize
        result = self._start.advance(self, request_id, retry=True)
        synchronize(self)
        self._initialize_markers()
        return result

    def is_active_flow(self, flow_id: str) -> bool:
        controls = self._flow_controls
        if controls.root_finished:
            return False
        return flow_id in self.flow_states and (
            not controls.active or controls.active[-1].definition == flow_id)

    def flow_execution_id(self, flow_id: str) -> str | None:
        return next((flow.instance for flow in self._flow_controls.active
                     if flow.definition == flow_id), None)

    def awaits_input_lock(self) -> bool:
        """An explicitly opened batch must be sealed before running its event."""
        binding = self.input_binding or {}
        return bool((binding.get("invocationSpecId") or binding.get("collection")) and self.input_round is not None
                    and not self.input_sealed)

    def can_accept_flow_input(self, flow_id: str,
                              player_id: str | None = None) -> bool:
        if player_id is not None and getattr(self.state, "participation", {}).get(
                player_id, "playing") != "playing":
            return False
        controls = self._flow_controls
        if self._start is None and not controls.active and not controls.root_finished:
            return True
        if not self.is_active_flow(flow_id):
            return False
        instance = self.flow_instance(flow_id)
        if instance in controls.input_locks:
            return False
        return self._start is None or self._start.can_input(
            self, flow_id, player_id, explicitly_open=instance in controls.input_openings)

    def snapshot_flow_control(self) -> tuple:
        return (*map(dict, (self.flow_states, self.flow_instance_ids, self.flow_instance_seq)),
                self._flow_controls, flow_control.input_snapshot(self))

    def restore_flow_control(self, snapshot: tuple) -> None:
        states, instances, sequences, self._flow_controls, input_state = snapshot
        self.flow_states = dict(states)
        self.flow_instance_ids = dict(instances)
        self.flow_instance_seq = dict(sequences)
        flow_control.restore_input(self, input_state)

    def apply_flow_control(self, method_id: str, flow_id: str, source_instance: str,
                           params: Mapping[str, Any]) -> dict[str, Any]:
        return flow_control.apply_flow_control(self, method_id, flow_id, source_instance, params)

    def is_flow_start_event(self, event_id: str) -> bool:
        return self._start is not None and event_id in self._start.event_ids

    # ---- 配置查询 -------------------------------------------------------

    def _invocations(self) -> list[Mapping[str, Any]]:
        return [inv for inv in self.compiled.methodBindings if isinstance(inv, Mapping)]

    def _find_invocation(self, spec_id: str) -> Mapping[str, Any] | None:
        for inv in self._invocations():
            if inv.get("id") == spec_id:
                return inv
        return None

    def _entry_flow_id(self) -> str | None:
        """本轮 L0 入口流程：调用显式声明的 flowId 优先，其次 flowIndex 首个。"""
        controls = self._flow_controls
        if controls.active:
            return controls.active[-1].definition
        if self._start is not None:
            flow_id = self._start.config["flowId"]
            return flow_id if flow_id in self.flow_states else None
        for inv in self._invocations():
            flow_id = inv.get("flowId")
            if flow_id and flow_id in self.flow_states:
                return flow_id
        return next(iter(self.flow_states), None)

    @property
    def state_instance(self) -> str:
        """当前可调用状态实例（本轮入口流程当前状态）。"""
        flow_id = self._entry_flow_id()
        if flow_id is not None:
            return self.flow_states[flow_id]
        if self._flow_controls.root_finished:
            return "flow-finished"
        if self._start is not None and self.state.lifecycle == "active":
            return "starting"
        return self.state.lifecycle

    def _invocation_callable(self, invocation: Mapping[str, Any],
                             player_id: str | None = None) -> bool:
        """R8-02：调用在其声明事件的入口状态才可调用；投影与新请求共用此判定。"""
        flow_id = invocation.get("flowId")
        if not flow_id or flow_id not in self.flow_states:
            return False
        event_id = invocation.get("eventId")
        from .match_end import rules
        if any(event_id in row["work"] for row in rules(self)):
            return False
        if self.paid_cursor or self.awaits_input_lock() or self.responses.get("current"):
            return False
        from .argument_sources import has_sources
        dynamic = self.compiled.schemaVersion == "0.2.12" and has_sources(self.compiled, event_id)
        if (self.is_flow_start_event(event_id) or
                (not dynamic and not self.can_accept_flow_input(flow_id, player_id))):
            return False
        event = (self.compiled.eventIndex or {}).get(event_id)
        binding = event.get("binding") if isinstance(event, Mapping) else None
        entry_state = binding.get("state") if isinstance(binding, Mapping) else None
        if entry_state is None:
            return False
        method_id = (invocation.get("methodBinding") or {}).get("methodId")
        if method_id in flow_control.FLOW_METHODS:
            return False
        expanded = (getattr(self.compiled, "actionExpansionIndex", None) or {}).get(event_id)
        if (expanded or dynamic) and self._start is None:
            return False
        if self._start is not None:
            # 触发和条件另有调度。组合动作在提交前核定两个段的实际接收者。
            segments = event.get("segments") or {}
            results = segments.get("resultInvocationIds") or ()
            if (not player_id or event.get("flowId") != flow_id or not results
                    or results[0] != invocation.get("id") or method_id == "M.END"
                    or (self.compiled.schemaVersion != "0.2.12" and segments.get("paymentInvocationIds"))
                    or event.get("trigger")
                    or event.get("condition") or event.get("conditionGraph")):
                return False
            if dynamic:
                try:
                    self._bound_player_plan(event_id, player_id)
                except BusinessFailure:
                    return False
            if self.compiled.schemaVersion == "0.2.12" and not dynamic:
                from .expanded_actions import permits
                if not permits(self, player_id, event, expanded):
                    return False
            elif self.invocation_visibility and not self.invocation_visibility(player_id, invocation):
                return False
        if method_id in ("O.OWNER", "O.CONTROL") and not getattr(self.state, "relation_actions", False):
            return False
        binding = self.input_binding or {}
        if (binding.get("instanceId") == self.flow_instance(flow_id)
                and binding.get("invocationSpecId") not in (None, invocation.get("id"))):
            return False
        if self.flow_states[flow_id] != entry_state:
            return False
        from . import movement_turn
        turn = movement_turn.rule(self, flow_id, entry_state)
        if turn:
            return (player_id == movement_turn.current(self.state, turn)
                    and invocation.get("id") in movement_turn.choices(self.state, turn))
        return True

    def _context(self) -> dict[str, Any]:
        """运行端产生的真实上下文；inputVersion/viewGeneration 共用同一来源。"""
        return {
            "stateInstance": self.state_instance,
            "inputVersion": self.revision,
            "viewGeneration": self.revision,
        }

    # ---- I2 输入接纳 ----------------------------------------------------

    @staticmethod
    def _digest(request: "InvocationRequest") -> str:
        payload = {
            "requestId": request.requestId,
            "matchId": request.matchId,
            "stateInstance": request.stateInstance,
            "invocationSpecId": request.invocationSpecId,
            "batchId": request.batchId,
            "inputVersion": request.inputVersion,
            "viewGeneration": request.viewGeneration,
            "roundId": request.roundId,
            "roundGeneration": request.roundGeneration,
            "params": request.params,
        }
        if request.playerId is not None:
            payload["playerId"] = request.playerId
        return json.dumps(payload, ensure_ascii=False, sort_keys=True)

    def _validate_round_context(self, request: object) -> str | None:
        """TASK-14 后续：正式提交端核对输入轮身份与代次（未绑定输入轮时不核验）。

        R62-01：参数从 `InvocationRequest` 放宽为「两种请求**共有字段**」的鸭子类型
        （`roundId`/`roundGeneration`）——`InvocationRequest` 与 `InputRequest` 都带这两项，
        同一个校验直接复用，**不另立第三套轮校验**。
        """
        rnd = self.input_round
        if rnd is None:
            return None
        if isinstance(request, InvocationRequest) and (self._start is not None or self._flow_controls.active):
            invocation = self._find_invocation(request.invocationSpecId)
            flow_id = invocation.get("flowId") if invocation else None
            binding = self.input_binding or {}
            if binding.get("flowId") != flow_id or binding.get("instanceId") != self.flow_instance(flow_id):
                return None
        round_id = getattr(request, "roundId", None)
        generation = getattr(request, "roundGeneration", None)
        if not round_id:
            return "missing round id"
        if round_id != getattr(rnd, "round_id", None):
            return "stale round id"
        if generation != getattr(rnd, "view_generation", None):
            return "stale round generation"
        return None

    @staticmethod
    def _is_match_end_invocation(invocation: Mapping[str, Any]) -> bool:
        """这条调用是不是末尾结束控制（`M.END` + 固定本局接收者）。

        判据与编译器、计划层**同一套**：方法 id 是 `M.END`，
        接收者是 `{kind:"match", instanceId:"$match"}`。
        """
        method = invocation.get("methodBinding")
        if not isinstance(method, Mapping):
            return False
        if str(method.get("methodId") or "") != "M.END":
            return False
        binding = invocation.get("receiverBinding")
        if not isinstance(binding, Mapping):
            return False
        return (str(binding.get("kind") or "") == "match"
                and str(binding.get("instanceId") or "") == "$match")

    def _validate_new_request(self, request: "InvocationRequest") -> str | None:
        """新请求核验：调用存在且当前可调用，状态实例与两个版本吻合。

        R9-01：新请求在接纳前复用固定参数校验；命中已登记原请求时不走此处。
        """
        from .host_lifecycle import next_due
        if next_due(getattr(self.state, "host_slots", {})) is not None:
            return "请先处理到期轮"
        invocation = self._find_invocation(request.invocationSpecId)
        if invocation is None:
            return "unknown invocation"
        if self._start is not None and request.playerId is None:
            return "missing player identity"
        if not self._invocation_callable(invocation, request.playerId):
            return "invocation not callable in current state"
        # **QA-SETTLE-END01**：结束本局**不能**从普通调用入口走。
        #
        # 普通入口不经过计分结果段，却能执行 `M.END` —— 结果是"宿主已结束、
        # MatchState 还 active、分数没加"的半截局面（C299 实测如此）。
        # 结束只由结果段发布（`execute_region_segments(match_end_call=…)`）。
        if self._is_match_end_invocation(invocation):
            return ("match-end invocation must be published by the result segment, "
                    "not submitted as a normal request")
        if request.stateInstance != self.state_instance:
            return "stale state instance"
        if request.inputVersion != self.revision:
            return "stale input version"
        if request.viewGeneration != self.revision:
            return "stale view generation"
        if getattr(self.state, "lifecycle", "") == "ended":
            # R13-03b：结束后不再接受新动作（已完成请求的重放由服务层先处理）
            return "match ended"
        round_reason = self._validate_round_context(request)
        if round_reason is not None:
            return round_reason
        try:
            self._check_param_declarations(invocation, request)
        except BusinessFailure as failure:
            return str(failure)
        return None

    def accept_invocation(self, request: InvocationRequest) -> InputReceipt:
        """I2：同请求同内容复用回执；同请求改意图冲突；跨局拒绝；新请求核验上下文。"""
        # 同局核验在缓存返回之前执行（QA-R3-07）
        if request.matchId != self.state.match_id:
            return InputReceipt(request.requestId, "rejected", self.revision,
                                "cross-match", "")
        digest = self._digest(request)
        if request.requestId in self.receipts:
            if self.request_contents.get(request.requestId) == digest:
                return self.receipts[request.requestId]
            return InputReceipt(request.requestId, "conflict", self.revision,
                                "request content changed", "")
        reason = self._validate_new_request(request)
        if reason is not None:
            return InputReceipt(request.requestId, "rejected", self.revision, reason, "")
        receipt = InputReceipt(request.requestId, "accepted", self.revision, "",
                               f"exec-{request.requestId}")
        self.receipts[request.requestId] = receipt
        self.request_contents[request.requestId] = digest
        return receipt

    def submit_invocation(self, request: InvocationRequest) -> InputReceipt:
        """接纳后驱动结果（R8-03）：输入接纳与执行完成分开记录。

        已形成的协调结果（成功或执行失败）按 requestId 复用；已接纳但尚无执行结果的
        请求继续执行；执行前提（调用可调用性、实例与版本）在执行前再次核对。
        """
        if request.matchId != self.state.match_id:
            return InputReceipt(request.requestId, "rejected", self.revision,
                                "cross-match", "")
        digest = self._digest(request)
        # 1. 已有协调结果：同内容复用，改内容冲突
        if request.requestId in self.submission_results:
            if self.request_contents.get(request.requestId) == digest:
                return self.submission_results[request.requestId]
            return InputReceipt(request.requestId, "conflict", self.revision,
                                "request content changed", "")
        if self.deferred_actions:
            if self.deferred_actions.get("submit-" + request.requestId) == request:
                return self.receipts[request.requestId]
            return InputReceipt(request.requestId, "rejected", self.revision, "请先完成调试器中的玩家操作", "")
        # 2. 已登记的 I2 接纳记录：同内容继续执行，不直接当作执行完成
        admitted = request.requestId in self.receipts
        if admitted and self.request_contents.get(request.requestId) != digest:
            return InputReceipt(request.requestId, "conflict", self.revision,
                                "request content changed", "")
        if not admitted:
            reason = self._validate_new_request(request)
            if reason is not None:
                return InputReceipt(request.requestId, "rejected", self.revision, reason, "")
            self.receipts[request.requestId] = InputReceipt(
                request.requestId, "accepted", self.revision, "", f"exec-{request.requestId}")
            self.request_contents[request.requestId] = digest
        # 3. 执行：前提不满足或计算失败都记为明确失败，并保留业务前态
        reason = self._validate_new_request(request)
        if reason is not None:
            result = InputReceipt(request.requestId, "rejected", self.revision, reason, "")
            self.submission_results[request.requestId] = result
            return result
        try:
            self._execute_invocation(request)
        except BusinessFailure as failure:
            # Once admitted, a failed execution can still own a committed payment.
            ref = self.receipts[request.requestId].executionRef if self.compiled.schemaVersion == "0.2.12" else ""
            result = InputReceipt(request.requestId, "rejected", self.revision, str(failure), ref)
            self.submission_results[request.requestId] = result
            return result
        # R9-01：成功只写协调结果，保留 receipts 中最初接纳回执（不覆盖 acceptedVersion）
        result = InputReceipt(request.requestId, "accepted", self.revision, "",
                              f"exec-{request.requestId}")
        self.submission_results[request.requestId] = result
        return result

    # ---- I3/I5 执行（配置驱动）------------------------------------------

    def _declared_params(self, invocation: Mapping[str, Any]) -> dict[str, Any]:
        """把调用的固定参数绑定摊平成字典。

        **R269-1**：改走 `wiring.declared_parameters` —— 对象与对象数组两种形状
        共用同一套读取规则，不再各处自己写一份（对象形式曾被读成空字典）。
        """
        from rules_v1.runtime.wiring import declared_parameters
        return declared_parameters(invocation)

    def _check_param_declarations(self, invocation: Mapping[str, Any],
                                  request: "InvocationRequest") -> dict[str, Any]:
        """只做**与具体方法无关**的校验：未声明参数、与固定绑定不一致。

        R8-02 的固定绑定语义对所有方法都一样，所以这段必须共享。
        方法特有的形状校验放到各自的处理器里——之前把它硬编码成 transfer 的
        `members`/`target`，结果任何方法都过不了前置校验，等于只有 Z.TRANSFER 能用。
        """
        declared = self._declared_params(invocation)
        supplied = dict(request.params or {})
        unknown = set(supplied) - set(declared)
        if unknown:
            raise BusinessFailure("BUSINESS-001",
                                  f"undeclared parameter(s): {sorted(unknown)}")
        for key, value in supplied.items():
            if value != declared.get(key):
                raise BusinessFailure("BUSINESS-001",
                                      f"parameter {key} does not match fixed binding")
        return declared

    def _resolve_params(self, invocation: Mapping[str, Any],
                        request: "InvocationRequest") -> tuple[tuple[str, ...], str]:
        """转移用的固定参数解析（保留既有签名与行为）。

        R8-02：本轮参数是固定绑定；允许省略或与固定值一致，不一致即拒绝。
        """
        declared = self._check_param_declarations(invocation, request)

        members = declared.get("members")
        if not isinstance(members, (list, tuple)) or not members:
            raise BusinessFailure("BUSINESS-001", "fixed members binding is not a member list")
        for member in members:
            if not isinstance(member, str):
                raise BusinessFailure("BUSINESS-001", "member reference must be a string")
            if member not in self.state.placements:
                raise BusinessFailure("BUSINESS-001", f"unknown member reference {member}")

        target = declared.get("target")
        target_region = target.get("region") if isinstance(target, Mapping) else None
        if not isinstance(target_region, str):
            raise BusinessFailure("BUSINESS-001", "fixed target binding has no region")
        if target_region not in self.state.regions:
            raise BusinessFailure("BUSINESS-001", f"unknown target region {target_region}")
        return tuple(members), target_region

    def _event_target_state(self, event_id: str | None) -> str | None:
        if not event_id:
            return None
        event = (self.compiled.eventIndex or {}).get(event_id)
        if not isinstance(event, Mapping):
            return None
        control = event.get("control")
        if not isinstance(control, Mapping):
            return None
        transition = control.get("transition")
        return str(transition) if transition else None

    def _method_handlers(self) -> dict[str, object]:
        """方法 → 处理器。**与 `runtime/wiring.py` 的登记表同源**。

        这两处曾经各写一份：登记表说 14 个目录方法，分派表只接 7 个，
        于是「编译通过、运行必然失败」成了可能（round35 QA-EC06-03）。
        现在登记表是唯一来源——加方法必须先登记，否则编译期就拒绝可达调用。
        """
        handlers = {
            "Z.TRANSFER": self._method_transfer,
            "Z.FLIP_BATCH": self._method_flip_batch,
            "Z.ORDER": self._method_order,
            "Z.ADJUST": self._method_adjust,
            "Z.QUANTITY": self._method_adjust,
            "Z.STOCK": self._method_adjust,
            "Z.SPATIAL": self._method_spatial,
            "Z.INSERT": self._method_insert,
            "Z.EXCHANGE": self._method_exchange,
            "Z.FACE": self._method_face,
            "Z.SHUFFLE": self._method_shuffle,
            "T.CARD_FLIP": self._method_card_flip,
            **dict.fromkeys(("T.MOVE", "T.PLACE", "T.RELOCATE", "T.MAP_FIELD", "F.STEP", "T.ROLL", "T.SET_FACE", "H.GRANT", "T.MARKER_COUNT", "T.MARKER_REMOVE", "T.REATTACH", "T.DESTROY"), self._method_lifecycle),
            "H.TIMER": self._method_lifecycle,
            "H.REGISTER": self._method_lifecycle,
            "T.RECYCLE": self._method_recycle,
            "T.FORM": self._method_card_form,
            "H.WRITE": self._method_card_write,
            "M.CREATE_Z": self._method_register,
            "M.CREATE_T": self._method_register,
            "Z.REMOVE": self._method_adjust,
            "M.SEAT": self._method_player_state,
            "P.PARTICIPATE": self._method_player_state,
            "O.OWNER": self._method_relation,
            "O.CONTROL": self._method_relation,
            **dict.fromkeys(flow_control.FLOW_METHODS, self._method_flow_control),
            # **298**：末尾结束控制。接收者必须是契约里的固定本局
            # `{kind:"match", instanceId:"$match"}`；别的接收者由处理器显式拒绝。
            "M.END": self._method_match_end,
        }
        # 登记了却没有处理器 = 代码写漏；在这里就炸，不留到运行时
        missing = sorted(set(EXECUTABLE_METHODS) - set(handlers))
        if missing:
            raise RuntimeError(
                f"wiring.registered but no handler: {missing}")
        return handlers

    def _commit(self, candidate: Any, flow_id: str | None,
                target_state: str | None, request: "InvocationRequest") -> None:
        """把候选状态**整体提交**；失败回滚到提交前。

        抽取原因：转移、翻面、排序、数量调整、空间设置都要这同一段
        备份/提交/回滚。内联五份会让「少写一个字段」变成静默的状态损坏。
        """
        backup = (self.state, self.revision, self.executed_requests,
                  dict(self.flow_states), dict(self.flow_instance_ids),
                  dict(self.flow_instance_seq))
        try:
            self.state = candidate
            self.revision += 1
            if flow_id and target_state:
                self.enter_state(flow_id, target_state)
            self.executed_requests.add(request.requestId)
        except Exception:
            (self.state, self.revision, self.executed_requests,
             flow_states, flow_instance_ids, flow_instance_seq) = backup
            self.flow_states = flow_states
            self.flow_instance_ids = flow_instance_ids
            self.flow_instance_seq = flow_instance_seq
            raise

    def _params_for(self, invocation: Mapping[str, Any],
                    request: "InvocationRequest") -> dict[str, Any]:
        """合并视图：**固定绑定为准**，请求可省略或给出相同值（R8-02）。

        为什么不能只读 `request.params`：作者把参数写在调用的 `parameters`
        声明里，请求通常不带它们；只读请求就会看到一片 None，
        于是「没传参数」和「参数是空」变成同一件事。
        """
        merged = dict(self._declared_params(invocation))
        supplied = getattr(request, "params", None)
        if isinstance(supplied, Mapping):
            merged.update(dict(supplied))
        return merged

    def _region_of(self, invocation: Mapping[str, Any],
                   request: "InvocationRequest") -> str:
        """取接收者区域。

        来源是**调用的 `receiverBinding`**（作者声明的固定接收者），不是请求参数——
        请求参数只承载「本次输入」，接收者属于配置的一部分。
        请求里若显式给了 `params.receiver` 且与绑定的固定区域不一致，直接拒绝，
        避免"看起来调 A 实际写了 B"。
        """
        binding = invocation.get("receiverBinding") or {}
        # 0.2.0 的正式写法是 `receiverBinding.instanceId`（与 Z.TRANSFER 一致）。
        # 我先前读的是 `fixed.region`——那是**正式 schema 拒绝的形状**，
        # 于是「作者按规范写，运行时读不到」；而我的测试用非法夹具反而能过
        # （round35 QA-EC06-03）。这里统一到 instanceId，不再有第二套约定。
        declared = binding.get("instanceId") if isinstance(binding, Mapping) else None
        if declared is None and isinstance(binding, Mapping):
            # 兼容历史 `fixed` 形状只为给出**可定位的迁移提示**，不作为可用路径
            legacy = binding.get("fixed")
            if isinstance(legacy, Mapping) and legacy.get("region"):
                raise BusinessFailure(
                    "BUSINESS-001",
                    "receiverBinding.fixed is not the published shape; "
                    "use receiverBinding.instanceId")
        explicit = self._params_for(invocation, request).get("receiver")
        if explicit is not None and explicit != declared:
            raise BusinessFailure(
                "BUSINESS-001",
                f"receiver {explicit!r} does not match the declared binding {declared!r}")
        region = explicit if explicit is not None else declared
        if not isinstance(region, str) or region not in self.state.regions:
            raise BusinessFailure("BUSINESS-001",
                                  f"unknown receiver region {region!r}")
        return region

    def _members_from(self, params: Mapping[str, Any]) -> tuple[str, ...]:
        """取显式成员列表；每一项都必须是已放置对象。"""
        raw = list(params.get("members") or ())
        for member in raw:
            if not isinstance(member, str) or member not in self.state.placements:
                raise BusinessFailure("BUSINESS-001",
                                      f"unknown member reference {member!r}")
        return tuple(raw)

    def _method_lifecycle(self, invocation, request):
        raise BusinessFailure("BUSINESS-001", "请从已配置的事件段执行此动作")

    def _method_recycle(self, invocation, request):
        from ..domain.resource_rules import recycle
        if self.compiled.schemaVersion != "0.2.12":
            raise BusinessFailure("BUSINESS-001", "回收需要 0.2.12")
        candidate = recycle(self.state, invocation["receiverBinding"]["instanceId"],
                            self._params_for(invocation, request))
        self._commit(candidate, *self._flow_target(invocation), request)

    def _method_transfer(self, invocation: Mapping[str, Any],
                         request: "InvocationRequest") -> None:
        """Z.TRANSFER：把成员从接收者区域移到目标区域，并按事件跳到目标状态。

        这是最早接入、也最完整的一条路径；其余处理器都沿用它的形状。
        """
        receiver = (invocation.get("receiverBinding") or {}).get("instanceId")
        if not receiver:
            raise BusinessFailure("BUSINESS-001", "invocation has no receiver")
        flow_id = invocation.get("flowId")
        target_state = self._event_target_state(invocation.get("eventId"))
        if (not flow_id or flow_id not in self.flow_states
                or target_state is None):
            raise BusinessFailure(
                "BUSINESS-001", "invocation has no complete flow/event link")
        states = (self.compiled.flowIndex or {}).get(flow_id, {}).get("states", [])
        if target_state not in states:
            raise BusinessFailure(
                "BUSINESS-001",
                f"target state {target_state} is not in flow {flow_id}")
        params = self._params_for(invocation, request)
        # R167-66③：**候选计算委托规划器**（成员/目标合法性只有一套规则）。
        candidate = region_method_plan.plan_region_method(
            self.state, "Z.TRANSFER", receiver, params)
        self._commit(candidate, flow_id, target_state, request)

    def _method_flip_batch(self, invocation: Mapping[str, Any],
                           request: "InvocationRequest") -> None:
        """Z.FLIP_BATCH：把一批成员翻到指定朝向。"""
        region = self._region_of(invocation, request)
        params = self._params_for(invocation, request)
        members = self._members_from(params)
        if not members:
            raise BusinessFailure("BUSINESS-001", "flip_batch needs members")
        facing = params.get("facing") or "face_down"
        candidate = match_domain.flip_batch(self.state, region, members, str(facing))
        flow_id, target = self._flow_target(invocation)
        self._commit(candidate, flow_id, target, request)

    def _method_order(self, invocation: Mapping[str, Any],
                      request: "InvocationRequest") -> None:
        """Z.ORDER：按给定顺序重排接收者区域。

        顺序必须是该区域成员的**同集合排列**：多一个、少一个都拒绝，
        否则会静默丢牌或塞入不存在的东西。
        """
        region = self._region_of(invocation, request)
        params = self._params_for(invocation, request)
        # R38-03：正式目录里这个参数叫 `order`；先前只读 `members`，
        # 于是作者按目录写的 `order=[c,a,b]` 被读成空序列而拒绝。
        # 两者都接受，但 `order` 优先（正式名）。
        raw = params.get("order")
        if raw is None:
            raw = params.get("members")
        order = list(raw or ())
        state_region = self.state.regions[region]
        if sorted(order) != sorted(state_region.members):
            raise BusinessFailure(
                "BUSINESS-001",
                "order must be a permutation of the region's current members")
        new_region = region_domain.reorder(state_region, order)
        candidate = replace(self.state,
                            regions={**self.state.regions, region: new_region})
        flow_id, target = self._flow_target(invocation)
        self._commit(candidate, flow_id, target, request)

    def _method_match_end(self, invocation: Mapping[str, Any],
                          request: "InvocationRequest") -> None:
        """`M.END`：按契约结束本局（末尾结束控制）。

        契约 `match-end-binding-v1.json`：
        - 固定接收者 `{kind:"match", instanceId:"$match"}`，`lookup` 是
          **current session match_id**；
        - 位置：所属事件 `resultInvocationIds` 的**末项**；
        - 与同一事件的 `control.transition` **互斥**；
        - 失败：**在结果发布之前拒绝**，已提交的支付保留。

        宿主的归属是**会话**（执行单：`open` 为 match_id 建一份、全局共用），
        所以这里从 `self.host` 取；没有宿主就**明确失败**，不造一个假的。
        """
        binding = invocation.get("receiverBinding")
        binding = binding if isinstance(binding, Mapping) else {}
        kind = str(binding.get("kind") or "")
        instance_id = str(binding.get("instanceId") or "")
        if kind != "match" or instance_id != "$match":
            raise BusinessFailure(
                "BUSINESS-001",
                f"M.END 只接固定接收者 {{kind:'match', instanceId:'$match'}}；"
                f"本次是 kind={kind or '（空）'} instanceId={instance_id or '（空）'}")

        host = getattr(self, "host", None)
        # **QA-SETTLE-END01**：归属判定**共用** `host_end` 那一处。
        ownership = host_end.host_ownership_problem(
            host, getattr(self.state, "match_id", ""))
        if ownership is not None:
            raise BusinessFailure("BUSINESS-001", ownership)

        params = self._params_for(invocation, request)
        reason = str(params.get("reason") or "")
        source = str(params.get("source") or "")
        if reason == "":
            raise BusinessFailure("BUSINESS-001",
                                  "M.END 需要 reason（样例为 normal）")
        if source == "":
            raise BusinessFailure(
                "BUSINESS-001", "M.END 需要 source（所属事件 ID）")

        from .match_end import rules
        if any(r["endInvocationId"] == invocation.get("id") for r in rules(self)):
            raise BusinessFailure("BUSINESS-001", "请提交完整结束事件以生成终结工作")
        # **domain 已在**：结束顺序（释放寄存 → 结清工作单 → 宿主结束 → 封存）
        # 由 `finish_match` 负责，这里只把本次步骤与封存目标交给它。
        outcome = host_end.finish_match(
            host, steps=(f"end:{reason}", f"source:{source}"))
        self.host = outcome.host
        # 结束结果留给会话读（`_snapshot` 要读 lifecycle 与终局记录）。
        self.match_end = {"reason": reason, "source": source,
                          "released": list(outcome.released)}

    def _method_register(self, invocation, request):
        candidate = region_method_plan.plan_registration_method(
            self.state, invocation["methodBinding"]["methodId"],
            invocation["receiverBinding"]["instanceId"], self._params_for(invocation, request),
            card_index=self.compiled.cardIndex, material_index=self.compiled.materialIndex)
        self._commit(candidate, *self._flow_target(invocation), request)

    def _method_player_state(self, invocation: Mapping[str, Any],
                             request: InvocationRequest) -> None:
        method_id = invocation["methodBinding"]["methodId"]
        receiver_id = (invocation.get("receiverBinding") or {}).get("instanceId")
        candidate = region_method_plan.plan_player_state_method(
            self.state, method_id, receiver_id, self._params_for(invocation, request))
        self._commit(candidate, *self._flow_target(invocation), request)

    def _method_relation(self, invocation: Mapping[str, Any],
                         request: InvocationRequest) -> None:
        if not getattr(self.state, "relation_actions", False):
            raise BusinessFailure("BUSINESS-001", "本局未启用关系方法")
        method_id = invocation["methodBinding"]["methodId"]
        binding = invocation.get("receiverBinding") or {}
        candidate = region_method_plan.plan_relation_method(
            self.state, method_id, binding.get("instanceId"), self._params_for(invocation, request),
            receiver_kind=binding.get("kind"))
        self._commit(candidate, *self._flow_target(invocation), request)

    def _method_flow_control(self, invocation: Mapping[str, Any],
                             request: InvocationRequest) -> None:
        raise BusinessFailure("BUSINESS-001", "流程控制须通过所属事件边界提交")

    def _method_adjust(self, invocation: Mapping[str, Any],
                       request: "InvocationRequest") -> None:
        """调整、转移数量或清理空区。"""
        region = self._region_of(invocation, request)
        if invocation["methodBinding"]["methodId"] == "Z.REMOVE":
            from ..domain.runtime_registration import assert_region_removal_references
            assert_region_removal_references(self, region)
        params = self._params_for(invocation, request)
        candidate = region_method_plan.plan_region_method(
            self.state, invocation["methodBinding"]["methodId"], region, params,
            card_index=self.compiled.cardIndex, material_index=self.compiled.materialIndex)
        flow_id, target = self._flow_target(invocation)
        self._commit(candidate, flow_id, target, request)

    def _method_spatial(self, invocation: Mapping[str, Any],
                        request: "InvocationRequest") -> None:
        """Z.SPATIAL：设置区域的空间引用。

        `spaceRef` 的正式类型是 `locationRef|null`：
        - **显式 null** → 清空引用（这是作者的明确意图）；
        - **键缺失** → **拒绝**，不能当成清空。

        R41-02①：原实现用 `params.get("spaceRef")`，缺键也得到 `None`，
        于是「少填一个字段」被静默执行成「清除引用」——回执还是 accepted。
        这正是评审说的「缺填仍在运行端变成清除」。
        """
        region = self._region_of(invocation, request)
        params = self._params_for(invocation, request)
        if "spaceRef" not in params:
            raise BusinessFailure(
                "BUSINESS-001",
                "Z.SPATIAL 缺少必填参数 spaceRef；"
                "要清空引用请显式传 null")
        space_ref = params["spaceRef"]
        if space_ref is not None and not isinstance(space_ref, str):
            raise BusinessFailure(
                "BUSINESS-001",
                f"spaceRef 必须是引用或 null，实际 {type(space_ref).__name__}")
        candidate = match_domain.set_region_space(self.state, region, space_ref)
        flow_id, target = self._flow_target(invocation)
        self._commit(candidate, flow_id, target, request)

    def _method_face(self, invocation: Mapping[str, Any],
                     request: "InvocationRequest") -> None:
        """Z.FACE：把**单个**成员翻到指定朝向。

        与 `Z.FLIP_BATCH` 同一个 domain 原语（`flip_batch` 接受成员序列），
        区别只在参数形状：这里 `member` 是一个引用而不是集合。
        """
        region = self._region_of(invocation, request)
        params = self._params_for(invocation, request)
        # R167-66③：候选计算委托规划器（成员/所属/facing 检查只有一套）。
        candidate = region_method_plan.plan_region_method(
            self.state, "Z.FACE", region, params)
        flow_id, target = self._flow_target(invocation)
        self._commit(candidate, flow_id, target, request)

    def _method_card_flip(self, invocation: Mapping[str, Any],
                          request: "InvocationRequest") -> None:
        """`T.CARD_FLIP`：把**指定牌实例**翻到作者声明的朝向。

        与 `Z.FACE` 的区别只在接收者语义：这里 `receiverBinding.instanceId` 是
        `initialSetup.cards` 里的**卡牌实例**，区域由该牌的放置记录决定
        （作者不填区域，运行期也不接受请求覆盖区域）。成员/所属/facing 的检查
        与 `Z.FACE` 共用 `region_method_plan.plan_card_flip`。
        """
        binding = invocation.get("receiverBinding") or {}
        instance = binding.get("instanceId") if isinstance(binding, Mapping) else None
        if not isinstance(instance, str) or instance == "":
            raise BusinessFailure(
                "BUSINESS-001",
                "T.CARD_FLIP needs receiverBinding.instanceId (a card instance)")
        params = self._params_for(invocation, request)
        candidate = region_method_plan.plan_card_flip(self.state, instance, params)
        flow_id, target = self._flow_target(invocation)
        self._commit(candidate, flow_id, target, request)

    def _method_card_write(self, invocation: Mapping[str, Any],
                           request: "InvocationRequest") -> None:
        """`H.WRITE` 且接收者是**卡牌实例**：改该实例的一个字段。

        **R270-2**：与段层 `_plan_all` **共用** `plan_card_write` —— 授权、
        算术、`reset`、终值校验都只有那一份实现。`reset` 的取值按
        **已绑定调用的 id**（`invocation["id"]`）查字段声明 `resets`，
        **不读**作者参数里的 `invocationId`。
        """
        binding = invocation.get("receiverBinding") or {}
        instance = binding.get("instanceId") if isinstance(binding, Mapping) else None
        if not isinstance(instance, str) or instance == "":
            raise BusinessFailure(
                "BUSINESS-001",
                "H.WRITE needs receiverBinding.instanceId (a card instance)")
        index = getattr(self.compiled, "cardIndex", None) or {}
        instances = index.get("instances") if isinstance(index, Mapping) else None
        one = instances.get(instance) if isinstance(instances, Mapping) else None
        definition_id = one.get("definitionId") if isinstance(one, Mapping) else None
        if not isinstance(definition_id, str) or definition_id == "":
            raise BusinessFailure(
                "BUSINESS-001",
                f"card {instance} is not declared in the compiled cardIndex")
        definitions = index.get("definitions") if isinstance(index, Mapping) else None
        fields = definitions.get(definition_id) if isinstance(definitions, Mapping) else None
        params = self._params_for(invocation, request)
        field_name = params.get("fieldPath")
        declaration = fields.get(field_name) if isinstance(fields, Mapping) else None
        if not isinstance(declaration, Mapping):
            raise BusinessFailure(
                "BUSINESS-001",
                f"card {instance} has no field {field_name!r} in the compiled cardIndex")

        reset_value = None
        if params.get("operation") == "reset":
            resets = declaration.get("resets")
            source_id = invocation.get("id")
            if isinstance(resets, Mapping) and isinstance(source_id, str):
                reset_value = resets.get(source_id)

        # **R274-1**：把**实际**的产物索引与已解析的目标身份交过去
        candidate = region_method_plan.plan_card_write(
            self.state, instance, params, declaration, reset_value,
            card_index=index if isinstance(index, Mapping) else None,
            material_index=getattr(self.compiled, "materialIndex", None),
            definition_id=definition_id)
        flow_id, target = self._flow_target(invocation)
        self._commit(candidate, flow_id, target, request)

    def _method_card_form(self, invocation: Mapping[str, Any],
                          request: "InvocationRequest") -> None:
        """`T.FORM`：把指定牌实例切到目标形态，并写入该转换声明的字段。

        形态规则来自编译产物的 `cardIndex.formRules[definitionId]`；
        当前形态取本段候选的 `state.cardForms`（`plan_card_form` 内判缺失即拒绝）。
        只改目标实例，其他牌与其他字段原样。
        """
        binding = invocation.get("receiverBinding") or {}
        instance = binding.get("instanceId") if isinstance(binding, Mapping) else None
        if not isinstance(instance, str) or instance == "":
            raise BusinessFailure(
                "BUSINESS-001",
                "T.FORM needs receiverBinding.instanceId (a card instance)")
        index = getattr(self.compiled, "cardIndex", None) or {}
        instances = index.get("instances") if isinstance(index, Mapping) else None
        one = instances.get(instance) if isinstance(instances, Mapping) else None
        definition_id = one.get("definitionId") if isinstance(one, Mapping) else None
        if not isinstance(definition_id, str) or definition_id == "":
            raise BusinessFailure(
                "BUSINESS-001",
                f"card {instance} is not declared in the compiled cardIndex")
        rules = (index.get("formRules") if isinstance(index, Mapping) else None) or {}
        params = self._params_for(invocation, request)
        candidate = region_method_plan.plan_card_form(
            self.state, rules, definition_id, instance, params)
        flow_id, target = self._flow_target(invocation)
        self._commit(candidate, flow_id, target, request)

    def _method_shuffle(self, invocation: Mapping[str, Any],
                        request: "InvocationRequest") -> None:
        """Z.SHUFFLE：用**本局私有随机源**生成可信候选，随所属段共同提交。

        冻结方法目录要求 `rng_candidate` 前提（round37 QA-EC06-04）。它规定两件事：

        1. **可信随机候选**：排列必须来自本局随机源。若由调用方随手给一个，
           同一 requestId 重放会得到不同结果，既不可复现也无法验收；
        2. **共同提交**：区域顺序、本局随机游标与抽取记录在**同一段**提交，
           段内失败整体回滚——否则会出现「区域已乱序、随机游标没走」的半个状态。

        随机状态用 `getstate`/`setstate` 捕获与恢复，不新建随机框架。
        """
        region = self._region_of(invocation, request)
        params = self._params_for(invocation, request)
        members = list(params.get("members") or ())
        if not members:
            raise BusinessFailure("BUSINESS-001", "shuffle needs members")

        # ---- 作者参数边界（R39-02）----
        # 目录里 `permutation` 是**段内候选**：由本局随机源产生，不是作者输入。
        # 要求作者填一个不会生效的值是不对的；静默忽略也不对。
        # 所以：可以留空（由 RNG 生成）；若显式填了，明确拒绝并说明原因，
        # 不让作者以为它生效了。
        supplied = params.get("permutation")
        if supplied not in (None, (), []):
            raise BusinessFailure(
                "BUSINESS-001",
                "shuffle permutation is produced in-segment from the match RNG; "
                "作者只选择 members，不要填 permutation")
        if len(set(members)) != len(members):
            raise BusinessFailure(
                "BUSINESS-001", "shuffle members must be distinct references")
        current = list(self.state.regions[region].members)
        for member in members:
            if not isinstance(member, str) or member not in self.state.placements:
                raise BusinessFailure("BUSINESS-001",
                                      f"unknown member reference {member!r}")
            if member not in current:
                raise BusinessFailure(
                    "BUSINESS-001",
                    f"member {member} is not in receiver region {region}")

        rng = self.rng
        if rng is None or not hasattr(rng, "getstate"):
            raise BusinessFailure(
                "BUSINESS-001",
                "shuffle needs a capturable random source (rng_candidate)")

        # ---- 段外备份：**必须在第一次抽取之前** ----
        # R38-01：原实现在 `rng.shuffle` 之后才 `getstate()`，失败时恢复的是
        # **抽取后**的游标——失败仍然消耗了一次随机。随机前态只能在这里取。
        rng_state = rng.getstate()
        region_before = self.state.regions[region]
        backup = (
            self.state,
            self.revision,
            # 集合必须**复制**：原实现备份的是原引用，而本段在可能失败的
            # `enter_state` 之前就往里 add，失败时"恢复"的仍是已污染的集合。
            set(self.executed_requests),
            dict(self.flow_states),
            dict(self.flow_instance_ids),
            dict(self.flow_instance_seq),
        )
        draw_index = len(self.draw_records)
        try:
            # ---- 可信随机候选：从本局随机源抽排列（纳入本段） ----
            shuffled = list(members)
            rng.shuffle(shuffled)
            positions = [index for index, value in enumerate(current)
                         if value in set(members)]
            new_order = list(current)
            for slot, value in zip(positions, shuffled):
                new_order[slot] = value
            new_region = region_domain.reorder(region_before, new_order)
            self.state = replace(self.state,
                                 regions={**self.state.regions, region: new_region})
            self.revision += 1
            self.draw_records.append({
                "kind": "shuffle",
                "region": region,
                "members": list(members),
                "order": list(shuffled),
                "revision": self.revision,
                "requestId": request.requestId,
            })
            flow_id, target = self._flow_target(invocation)
            if flow_id and target:
                self.enter_state(flow_id, target)
            # 成功标记放在**最后**：此前任何一步失败都不该留下执行记录
            self.executed_requests.add(request.requestId)
        except Exception:
            (self.state, self.revision, executed_before,
             flow_states, flow_instance_ids, flow_instance_seq) = backup
            self.executed_requests = executed_before
            self.flow_states = flow_states
            self.flow_instance_ids = flow_instance_ids
            self.flow_instance_seq = flow_instance_seq
            # 随机游标回到**抽取前**：否则失败后重试会从已抽过的位置继续
            rng.setstate(rng_state)
            del self.draw_records[draw_index:]
            raise

    def _method_insert(self, invocation: Mapping[str, Any],
                       request: "InvocationRequest") -> None:
        """Z.INSERT：把一个**尚未放置**的对象放进接收者区域。

        和 Z.TRANSFER 的区别是来源：transfer 要求成员已在某处，insert 要求它
        还没有位置。因此这里不能用 `_members_from`（那个校验要求已放置）。
        """
        region = self._region_of(invocation, request)
        params = self._params_for(invocation, request)
        member = params.get("member")
        # 空串不是合法引用：`isinstance(str)` 对 "" 为真，旧写法会放行，
        # 于是空串被当成员塞进区域（R43-01）。
        if not isinstance(member, str) or not member:
            raise BusinessFailure(
                "BUSINESS-001", "insert needs a member reference")
        if member in self.state.placements:
            raise BusinessFailure(
                "BUSINESS-001",
                f"member {member} is already placed; use Z.TRANSFER to move it")
        facing = params.get("facing") or "face_up"
        candidate = match_domain.insert_unplaced(
            self.state, member, region, str(facing))
        flow_id, target = self._flow_target(invocation)
        self._commit(candidate, flow_id, target, request)

    def _method_exchange(self, invocation: Mapping[str, Any],
                         request: "InvocationRequest") -> None:
        """Z.EXCHANGE：接收者区域与同伴区域**双向**交换两组对象。

        两侧成员都必须是**各自区域的当前成员**：跨区直接交换会让「谁的牌」
        变得含糊，也可能突破容量。这里先各自校验归属，再交给 domain。
        """
        region = self._region_of(invocation, request)
        params = self._params_for(invocation, request)
        mine = list(params.get("members") or ())
        peer_members = list(params.get("peerMembers") or ())
        peer = params.get("peerRegion")
        if not isinstance(peer, str) or peer not in self.state.regions:
            raise BusinessFailure("BUSINESS-001", f"unknown peer region {peer!r}")
        if peer == region:
            raise BusinessFailure(
                "BUSINESS-001", "peer region must differ from the receiver")
        if not mine or not peer_members:
            raise BusinessFailure(
                "BUSINESS-001", "exchange needs members on both sides")

        # 逐项校验：每一项必须在**自己那一侧**的区域里
        for member in mine:
            if not isinstance(member, str) or member not in self.state.placements:
                raise BusinessFailure("BUSINESS-001",
                                      f"unknown member reference {member!r}")
            if member not in self.state.regions[region].members:
                raise BusinessFailure(
                    "BUSINESS-001",
                    f"member {member} is not in receiver region {region}")
        for member in peer_members:
            if not isinstance(member, str) or member not in self.state.placements:
                raise BusinessFailure("BUSINESS-001",
                                      f"unknown member reference {member!r}")
            if member not in self.state.regions[peer].members:
                raise BusinessFailure(
                    "BUSINESS-001",
                    f"member {member} is not in peer region {peer}")

        candidate = match_domain.exchange(
            self.state, region, peer, tuple(mine), tuple(peer_members))
        flow_id, target = self._flow_target(invocation)
        self._commit(candidate, flow_id, target, request)

    def _flow_target(self, invocation: Mapping[str, Any]) -> tuple[str | None, str | None]:
        """取这次调用要跳转的流程与目标状态；缺失即 None（不跳）。"""
        flow_id = invocation.get("flowId")
        if not flow_id:
            return None, None
        return flow_id, self._event_target_state(invocation.get("eventId"))

    def _bound_player_plan(self, event_id, player_id):
        from .argument_sources import bind_plan
        from .saved_region_event_plan import build_saved_region_event_plan
        plan = build_saved_region_event_plan(self.compiled, event_id, allow_no_transition=True)
        return bind_plan(self, plan, player_id)

    def _remember_execution(self, request, trace):
        if self.compiled.schemaVersion == "0.2.12":
            self.execution_traces[request.requestId] = {
                "executionRef": self.receipts[request.requestId].executionRef,
                "requestId": request.requestId, "playerId": request.playerId,
                "eventId": trace.event_id, "itemId": trace.instance_id,
                "phase": trace.phase, "segmentStatus": trace.segment_status,
                "diagnostic": dict(trace.diagnostic or {}),
                "beforeRevision": trace.before_revision, "afterRevision": trace.after_revision,
            }

    def defer_action(self, port, request):
        """Admit one player request and hold its actual plan at the debugger boundary."""
        from .region_event_debug import RegionEventItem
        from .region_event_install import append_items, sync_status
        if self.compiled.schemaVersion != "0.2.12" or port.runtime is not self or not self._start:
            return InputReceipt(request.requestId, "rejected", self.revision, "请从 0.2.12 流程开局调试玩家操作")
        if self.deferred_actions or request.requestId in self.receipts:
            if "submit-" + request.requestId in self.deferred_actions or request.requestId in self.submission_results:
                return self.submit_invocation(request)
            return InputReceipt(request.requestId, "rejected", self.revision, "请先执行已接纳的操作")
        if any(port.item(key).awarded for key in port.queue.pending):
            return InputReceipt(request.requestId, "rejected", self.revision, "请先处理已获选的事件")
        reason = self._validate_new_request(request)
        if reason or request.matchId != self.state.match_id:
            return InputReceipt(request.requestId, "rejected", self.revision, reason or "对局已改变")
        event_id = self._find_invocation(request.invocationSpecId)["eventId"]
        plan = self._bound_player_plan(event_id, request.playerId)
        key = "submit-" + request.requestId
        source = self.flow_instance(plan.flow_id)
        if any(port.item(k).source_instance != source or port.item(k).plan.event_id != event_id
               for k in port.queue.pending) or len(port.queue.pending) > 1:
            return InputReceipt(request.requestId, "rejected", self.revision, "请先执行队列中已有的事项")
        reply = self.accept_invocation(request)
        if reply.status == "accepted":
            port.retire_submission(source, event_id)
            append_items(port, [RegionEventItem(key, request.matchId, source, plan, actor_id=request.playerId)])
            sync_status(port)
            self.deferred_actions[key] = request
        return reply

    def finish_action(self, trace):
        request = self.deferred_actions.pop(trace.instance_id)
        self._remember_execution(request, trace)
        ok = trace.phase == "completed"
        self.submission_results[request.requestId] = InputReceipt(
            request.requestId, "accepted" if ok else "rejected", self.revision,
            "" if ok else str((trace.diagnostic or {}).get("reason") or trace.segment_status),
            self.receipts[request.requestId].executionRef)

    def _submit_saved_event(self, request: InvocationRequest, invocation: Mapping[str, Any]) -> None:
        """以保存的结果段为单位提交，动作与流程跳转一起成功或回退。"""
        from .region_event_debug import RegionEventDebugPort, RegionEventItem

        from .response_windows import rule
        if rule(self, invocation["eventId"]):
            raise BusinessFailure("BUSINESS-001", "请从可挂起的调试会话提交响应事件")
        plan = self._bound_player_plan(invocation["eventId"], request.playerId)
        item = RegionEventItem(
            instance_id="submit-" + request.requestId,
            match_id=self.state.match_id,
            actor_id=request.playerId,
            source_instance=self.flow_instance(plan.flow_id),
            plan=plan)
        trace = RegionEventDebugPort.attach(self, [item]).step()
        self._remember_execution(request, trace)
        if trace.phase != "completed":
            diagnostic = trace.diagnostic or {}
            code = diagnostic.get("code") or "BUSINESS-001"
            reason = str(diagnostic.get("reason") or trace.segment_status)
            raise BusinessFailure(code, reason.removeprefix(f"{code}: "))

    def _execute_invocation(self, request: "InvocationRequest") -> None:
        """按**方法目录**分派执行；未知方法明确拒绝，不静默跳过。"""
        invocation = self._find_invocation(request.invocationSpecId)
        if invocation is None:
            raise BusinessFailure("BUSINESS-001", "unknown invocation")
        method_id = (invocation.get("methodBinding") or {}).get("methodId")
        if not method_id:
            raise BusinessFailure("BUSINESS-001", "invocation has no method binding")
        if self._start is not None:
            self._submit_saved_event(request, invocation)
            return
        handler = self._method_handlers().get(str(method_id))
        if handler is None:
            raise BusinessFailure(
                "BUSINESS-001",
                f"method {method_id} is not wired in the method catalog")
        handler(invocation, request)

    def execute_transfer(self, request: InvocationRequest, source_id: str,
                         target_id: str, members: tuple[str, ...],
                         flow_id: str | None = None,
                         target_state: str | None = None) -> MatchState:
        """I3+I5 内核助手：来源区域转移，可选流程状态跳转，共同提交。

        失败抛 BusinessFailure，保持前态（不修改 self.state）。流程状态按
        flow_id → target_state 记录（QA-R3-08：不把目标状态当流程键）。
        业务用户路径应走 submit_invocation；此函数供内核与既有测试直接调用。
        """
        new_state = match_domain.transfer_members(self.state, source_id, target_id, members)
        self.state = new_state
        self.revision += 1
        self.executed_requests.add(request.requestId)
        if flow_id is not None and target_state is not None:
            # 与提交路径一致：跳转即新实例
            self.enter_state(flow_id, target_state)
        return new_state

    def transfer_c9(self, request: InvocationRequest) -> MatchState:
        """兼容助手：委托配置驱动路径，不保留第二套业务实现（R7-03）。"""
        if request.requestId in self.executed_requests:
            return self.state
        self._execute_invocation(request)
        return self.state

    # ---- I6 投影 --------------------------------------------------------

    # ---- EC-04 第 3 条：Flow 实例身份 -----------------------------------

    def _mint_instance(self, flow_id: str) -> str:
        """为流程分配新的实状态实例身份（重入即新实例）。"""
        seq = self.flow_instance_seq.get(flow_id, 0) + 1
        self.flow_instance_seq[flow_id] = seq
        instance_id = f"{flow_id}#{seq}"
        self.flow_instance_ids[flow_id] = instance_id
        return instance_id

    # ---- TASK-14 S3：输入收集（等待门 / 建轮 / 封印）---------------------

    def _input_declarations(self, flow_id: str) -> list[Mapping[str, Any]]:
        """从**既有 flowIndex** 取该流程的输入声明（不加编译产物字段）。"""
        flow = (self.compiled.flowIndex or {}).get(flow_id)
        if not isinstance(flow, Mapping):
            return []
        raw = flow.get("inputRounds")
        if not isinstance(raw, list):
            return []
        return [item for item in raw if isinstance(item, Mapping)]

    def _input_declaration(self, flow_id: str,
                           state_id: str) -> Mapping[str, Any] | None:
        """该 flow/state 上的输入声明；无则 None。"""
        for declaration in self._input_declarations(flow_id):
            if declaration.get("stateId") == state_id:
                return declaration
        return None

    def _card_choice_declaration(self) -> Mapping[str, Any] | None:
        """当前绑定轮上的 `cardChoice` 声明；没有或不合法都给 `None`（不猜）。

        形状（B 已发布的 `input-round-card-choice-v1.schema.json`）：
        `{inputField: "cardId", regionByPlayer: {p1: "tableA", p2: "tableB"}}`
        """
        binding = self.input_binding or {}
        if not binding:
            return None
        declaration = self._input_declaration(
            str(binding.get("flowId") or ""), str(binding.get("stateId") or ""))
        if not isinstance(declaration, Mapping):
            return None
        raw = declaration.get("cardChoice")
        return raw if isinstance(raw, Mapping) else None

    def _region_members(self, region_id: str) -> tuple[str, ...]:
        """某区域当前的成员（**按区域里已有的顺序**，不排序、不去重）。"""
        regions = getattr(self.state, "regions", None)
        if not isinstance(regions, Mapping):
            return ()
        bucket = regions.get(region_id)
        if bucket is None:
            return ()
        if isinstance(bucket, Mapping):
            members = bucket.get("members")
        else:
            members = getattr(bucket, "members", None)
        if not isinstance(members, (list, tuple)):
            return ()
        return tuple(str(one) for one in members)

    def _is_live_card(self, card_id: str) -> bool:
        """本局**真有**这个卡牌实例吗（`cardIndex.instances` 是权威）。

        没有卡牌索引（更早的包）时退回"本局 cardValues 里有它"，
        而不是一律放行 —— 放行会让失效 id 走到下游。
        """
        if self.state.member_kinds.get(card_id) == "card" and card_id in self.state.material_instances:
            return True
        index = getattr(self.compiled, "cardIndex", None)
        if isinstance(index, Mapping):
            instances = index.get("instances")
            if isinstance(instances, Mapping):
                return card_id in instances
        values = getattr(self.state, "cardValues", None)
        if isinstance(values, Mapping):
            return card_id in values
        return False

    def card_choices_for(self, player: str) -> tuple[str, ...]:
        """该玩家**当前可选**的牌实例 id（本批取证范围：公开区域）。

        顺序取区域成员顺序（作者摆牌的顺序）；只保留**本局有效**的卡牌实例。
        没有选牌声明、玩家未参与、或区域不存在时返回空元组 —— 空就是空，
        不退回"全部牌"（那会让越区选择通过）。
        """
        declaration = self._card_choice_declaration()
        if declaration is None:
            return ()
        by_player = declaration.get("regionByPlayer")
        if not isinstance(by_player, Mapping):
            return ()
        region_id = by_player.get(str(player))
        if not isinstance(region_id, str) or region_id == "":
            return ()
        return tuple(one for one in self._region_members(region_id)
                     if self._is_live_card(one))

    def _card_choice_reason(self, player: str,
                            payload: Mapping[str, Any]) -> str | None:
        """该玩家这次提交的牌**是否可选**；可选返回 `None`，否则具名原因。

        `inputField` 决定从 payload 的哪个键取牌 id（声明里给的，不是猜
        `cardId`）。取不到、不是字符串、越区、失效牌都给**各自**的原因。
        """
        declaration = self._card_choice_declaration()
        if declaration is None:
            return None                     # 不是选牌轮：既有行为完全不变
        field_name = declaration.get("inputField")
        if not isinstance(field_name, str) or field_name == "":
            return "cardChoice.inputField 未声明"
        value = payload.get(field_name)
        if not isinstance(value, str) or value == "":
            return f"缺少 {field_name}（需要一张牌的 id）"
        choices = self.card_choices_for(player)
        if value in choices:
            if any(isinstance(r, dict) and r.get("kind") == "penalty/1"
                   for r in getattr(self.compiled, "readPlans", ()) or ()):
                from .penalty_rules import choice_problem
                return choice_problem(self, player, payload)
            return None
        by_player = declaration.get("regionByPlayer") or {}
        region_id = by_player.get(player)
        if not self._is_live_card(value):
            return f"{value} 不是本局有效牌"
        return f"{value} 不在你的取牌区 {region_id} 里"

    def materialize_selected_cards(
            self, values: Mapping[str, Mapping[str, object]]
    ) -> dict[str, dict[str, object]]:
        """把**已封口**选牌的字段物化到 `selected:{玩家}:{输入字段}` 桶下。

        供 `readFrom: {selectedCardOf, inputField}` 的节点读取（PLAN/绑定文档第 3 条）。

        - **不看 basis**：预览、事件批、出口推进三条路都要用同一份；
        - 值直接**复用** `values` 里该卡牌 id 的桶（那里已按本局 `cardValues` +
          派生字段填好）—— 所以"读自己选的牌"与"读一张已知 id 的牌"走
          **同一条**值来源，不新增第二套快照；
        - 没封口、没选、选值不是 id 时**什么都不加**（留空，由下游报缺读取值，
          而不是我猜一个值填进去）。
        """
        base: dict[str, dict[str, object]] = {
            str(key): dict(bucket or {}) if isinstance(bucket, Mapping) else {}
            for key, bucket in (values or {}).items()
        }
        if not self.input_sealed:
            return base
        declaration = self._card_choice_declaration()
        if not isinstance(declaration, Mapping):
            return base
        field_name = declaration.get("inputField")
        if not isinstance(field_name, str) or field_name == "":
            return base
        from rules_v1.runtime.exit_eval import selected_bucket_key
        for ref in (self.input_binding or {}).get("participantRefs") or ():
            player = str(ref)
            sealed = self.sealed_values.get(player) or {}
            card_id = sealed.get(field_name)
            if not isinstance(card_id, str) or card_id == "":
                continue
            bucket = base.get(card_id)
            if isinstance(bucket, Mapping):
                base[selected_bucket_key(player, field_name)] = dict(bucket)
        return base

    def condition_values(self) -> dict[str, dict[str, object]]:
        """**本局已提交的判定值**（区域值 + 卡牌实例值），给判定图与真执行共用。

        **R225/89**：`advance_by_config(self.condition_values())` 就是「真执行」的
        一行写法 —— 与试玩预览走**同一份**取值来源，避免两条路径各取一套值。

        **R288 / C 252 §2**：把产物的 `cardIndex` 也传下去 ——
        派生字段**不落库**，只有传了它才能把派生字段补进这份快照，
        否则**真执行的判定读派生字段会缺键**（621 只接了试玩预览那条路径）。
        """
        from rules_v1.runtime.event_condition import runtime_condition_values
        return runtime_condition_values(
            self.state, card_index=getattr(self.compiled, "cardIndex", None))

    def _declared_fields(self, definition_id: str) -> list[str]:
        """该定义的已声明**物料属性名**（来自编译产物的 `cardIndex`）。

        **R223/89**：`definitionIndex` 只存 `{id: kind}`、不含字段；卡牌属性声明
        现在随产物以 `cardIndex.definitions` 给出（只在 0.2.5 才有）。
        这里按定义取字段名白名单；**没有卡牌索引时返回空列表**（= 不按白名单过滤，
        与旧行为一致，不影响 0.1.x—0.2.4 的任何包）。
        """
        index = getattr(self.compiled, "cardIndex", None)
        if not isinstance(index, Mapping):
            return []
        definitions = index.get("definitions")
        if not isinstance(definitions, Mapping):
            return []
        fields = definitions.get(definition_id)
        if not isinstance(fields, Mapping):
            return []
        return [str(name) for name in fields]

    def card_initial_value(self, card_id: str, field_name: str) -> int | None:
        """按「实例 id + 字段名」取**开局值**（覆盖优先，否则声明的默认值）。

        **R223/89**：这是运行端消费 `cardIndex` 的唯一入口。
        返回 `None` 表示这个实例/字段在产物里不存在 —— 调用方据此报错，
        **不猜**、不静默当 0。
        """
        index = getattr(self.compiled, "cardIndex", None)
        if not isinstance(index, Mapping):
            return None
        instances = index.get("instances")
        definitions = index.get("definitions")
        if not isinstance(instances, Mapping) or not isinstance(definitions, Mapping):
            return None
        # **R224/89**：**本局已提交值优先** —— `state.cardValues` 是建局时从产物
        # 独立拷贝进来的；改牌只改本局，不影响别的局，也不回写产物。
        live = getattr(self.state, "cardValues", None)
        if isinstance(live, Mapping):
            mine = live.get(card_id)
            if isinstance(mine, Mapping) and field_name in mine:
                current = mine[field_name]
                if isinstance(current, bool) or not isinstance(current, int):
                    return None
                return int(current)
        instance = instances.get(card_id)
        if not isinstance(instance, Mapping):
            return None
        initial = instance.get("initialValues")
        if isinstance(initial, Mapping) and field_name in initial:
            value = initial[field_name]
            if isinstance(value, bool) or not isinstance(value, int):
                return None
            return int(value)
        declared = definitions.get(str(instance.get("definitionId", "") or ""))
        if not isinstance(declared, Mapping):
            return None
        decl = declared.get(field_name)
        if not isinstance(decl, Mapping):
            return None
        default = decl.get("default")
        if isinstance(default, bool) or not isinstance(default, int):
            return None
        return int(default)

    def bind_input_round(self, flow_id: str, *,
                         sequence: int | None = None) -> "InputRound | None":
        """按**当前已提交源态**建轮；幂等；换绑定清封印。

        **唯一调用点**：`advance_by_config` 内部入口、取 graph 之前。
        """
        state_id = self.flow_states.get(flow_id)
        if not state_id:
            return None
        if not self.can_accept_flow_input(flow_id):
            return None
        declaration = self._input_declaration(flow_id, state_id)
        if declaration is None:
            # 离开声明态：清轮与封印
            if self.input_round is not None:
                self.input_round = None
                self.input_binding = None
                self.input_sealed = False
                self.sealed_values = {}
            return None
        instance_id = self.flow_instance_ids.get(flow_id) or ""
        binding = self.input_binding or {}
        if (sequence is None and self.input_round is not None
                and binding.get("flowId") == flow_id and binding.get("instanceId") == instance_id
                and binding.get("stateId") == state_id):
            return self.input_round            # 同一轮：幂等，不清封印
        round_id = f"{self.state.match_id}:{instance_id}:{state_id}"
        if sequence is not None:
            round_id = f"{round_id}:{sequence}"
        refs = [str(ref) for ref in (declaration.get("participantRefs") or [])]
        roster = refs
        if declaration.get("collection") and getattr(self.compiled, "readPlans", None):
            from .role_rules import phase_for_input, eligible_players
            phase = phase_for_input(self, flow_id, declaration["id"])
            if phase:
                refs = eligible_players(self, phase, roster)
        self.input_round = InputRound(
            round_id=round_id,
            participants=[Participant(player=ref, handle=ref, eligible=ref in refs) for ref in roster],
            mode=str(declaration.get("mode") or "all"),
            default=declaration.get("default"),
            required=(declaration.get("collection") or {}).get("required"),
        )
        self.input_binding = {
            "flowId": flow_id,
            "stateId": state_id,
            "instanceId": instance_id,
            "roundId": round_id,
            # 覆盖求值桶时要知道「哪些对象是参与者」
            "participantRefs": tuple(refs),
        }
        if declaration.get("collection"):
            self.input_binding["collection"] = declaration["id"]
            self.input_round.evidence = {}
        # 换绑定：清旧封印
        self.input_sealed = False
        self.sealed_values = {}
        return self.input_round

    def submit_input(self, request: InputRequest) -> InputReply:
        """提交一条输入（薄请求边界 + 幂等重放）。

        **五层分工，互不代替：**
        1. 本方法：`requestId` 幂等、同内容复用、换内容 `conflict`（**最先判**，
           重放不能因为轮后来过期而被拒）；
        2. `_validate_round_context`：请求的 `roundId`/`roundGeneration` 必须与**当前**轮一致
           （R62-01：复用既有校验，不另立一套）；缺失轮上下文直接拒绝，不自动填当前轮；
        3. 绑定核对：轮是否属于**当前** flow/state/实例；
        4. `InputRound`：参与者白名单、重复提交、锁后拒绝；
        5. `seal_input_round`：唯一锁定点（本方法**不 lock**）。

        **重放返回首次快照**（`reply_snapshots`），不按当前轮重建。
        """
        if request.matchId != self.state.match_id:
            return InputReply(request.requestId, "rejected", self.revision,
                              "cross-match", False, self.input_sealed)
        digest = self._input_digest(request)
        # ① 幂等：同 id 同内容 → 首次回复原样；同 id 换内容 → conflict
        if request.requestId in self.reply_snapshots:
            if self.request_contents.get(request.requestId) == digest:
                return self.reply_snapshots[request.requestId]
            return InputReply(request.requestId, "conflict", self.revision,
                              "request content changed", False, self.input_sealed)
        if request.requestId in self.receipts:
            if self.request_contents.get(request.requestId) != digest:
                return InputReply(request.requestId, "conflict", self.revision,
                                  "request content changed", False, self.input_sealed)
        # ② 绑定核对 + **轮身份/代次核验**（R62-01）
        # 先看有没有轮，再复用既有 _validate_round_context 核 roundId/generation，
        # 最后核结构化 binding（flow/state/实例）。
        binding = self.input_binding or {}
        reason = None
        if not self.can_accept_flow_input(request.flowId, request.player):
            reason = "flow input closed for player"
        elif self.input_round is None or not binding:
            reason = "no input round bound"
        else:
            # 复用既有轮校验：请求给的轮身份/代次必须与**当前**轮一致。
            # 过期请求（旧轮 id 或旧代次）一律拒绝，**不得写入新轮**。
            reason = self._validate_round_context(request)
        if reason is None and binding:
            if binding.get("flowId") != request.flowId:
                reason = f"bound flow {binding.get('flowId')} != {request.flowId}"
            elif binding.get("stateId") != request.stateId:
                reason = f"bound state {binding.get('stateId')} != {request.stateId}"
            elif binding.get("instanceId") != self.flow_instance_ids.get(request.flowId):
                reason = "round bound to a stale instance"
            elif request.op != "submit" and not (binding.get("collection") and request.op == "withdraw"):
                reason = f"unsupported op {request.op!r}"
        if reason is not None:
            result = InputReply(request.requestId, "rejected", self.revision,
                                reason, False, self.input_sealed)
            self.receipts[request.requestId] = InputReceipt(
                request.requestId, "rejected", self.revision, reason, "")
            self.request_contents[request.requestId] = digest
            self.reply_snapshots[request.requestId] = result
            return result
        # ②b **候选校验**（PLAN 第 2 条）：在**登记响应之前**用同一个候选查询
        # 核这次交的牌是不是该玩家现在能选的。越区/失效牌**拒绝**，
        # 而且**保留他的提交机会** —— 不进 InputRound，等于没提交过。
        choice_reason = self._card_choice_reason(
            request.player, request.payload if isinstance(request.payload, Mapping)
            else {})
        if choice_reason is not None:
            result = InputReply(request.requestId, "rejected", self.revision,
                                choice_reason, False, self.input_sealed)
            self.receipts[request.requestId] = InputReceipt(
                request.requestId, "rejected", self.revision, choice_reason, "")
            self.request_contents[request.requestId] = digest
            self.reply_snapshots[request.requestId] = result
            return result
        # ③ 转调 InputRound：完成/参与者规则不在这里复制
        try:
            if binding.get("collection"):
                from .input_collection import submit
                submit(self, request)
            else:
                self.input_round.submit(request.player, dict(request.payload))
        except BusinessFailure as failure:
            reason = str(failure)
            result = InputReply(request.requestId, "rejected", self.revision,
                                reason, False, self.input_sealed)
            self.receipts[request.requestId] = InputReceipt(
                request.requestId, "rejected", self.revision, reason, "")
            self.request_contents[request.requestId] = digest
            self.reply_snapshots[request.requestId] = result
            return result
        complete = self.input_round.is_complete()
        result = InputReply(request.requestId, "accepted", self.revision, "",
                            complete, self.input_sealed)
        self.receipts[request.requestId] = InputReceipt(
            request.requestId, "accepted", self.revision, "",
            f"exec-{request.requestId}")
        self.request_contents[request.requestId] = digest
        self.reply_snapshots[request.requestId] = result
        return result

    @staticmethod
    def _input_digest(request: "InputRequest") -> str:
        """请求内容摘要（R62-01）：同 id 换内容/换轮上下文/换 op 都要判出 conflict。

        覆盖 PLAN 指定的固定集合：`kind=input`、`matchId`、`flowId`/`stateId`、
        `roundId`/`roundGeneration`、`op`/`player`/`payload`。
        `kind` 固定为 `input`，使**跨请求类型同 id** 的摘要必然不同 → 冲突。
        """
        return json.dumps(
            {"kind": "input", "matchId": request.matchId,
             "flowId": request.flowId, "stateId": request.stateId,
             "roundId": request.roundId,
             "roundGeneration": request.roundGeneration,
             "op": request.op, "player": request.player,
             "payload": request.payload},
            sort_keys=True, ensure_ascii=False, default=str)

    def _withdraw_stale_choices(self) -> list[str]:
        """把**已不在取牌区**的选择退回给该玩家；返回被退回的玩家。

        只动"确实失效"的那些人：其他人已提交的选择**原样保留**。
        `withdraw` 由 `InputRound` 自己实现（不在这里复制完成/参与者规则）。
        """
        if self.input_round is None:
            return []
        round_object = self.input_round
        responses = (round_object.result().get("responses") or {})
        withdrawn: list[str] = []
        for ref in (self.input_binding or {}).get("participantRefs") or ():
            player = str(ref)
            payload = responses.get(player)
            if not isinstance(payload, Mapping):
                continue                     # 还没交的人不在这一步处理
            flow_id = (self.input_binding or {}).get("flowId")
            if (isinstance(flow_id, str) and self.can_accept_flow_input(flow_id, player)
                    and self._card_choice_reason(player, payload) is None):
                continue                     # 仍然有效
            try:
                round_object.withdraw(player)
            except BusinessFailure:
                # 已经锁了/不在名单里 —— 那就不动它（不制造新的失败）
                continue
            withdrawn.append(player)
        return withdrawn

    def seal_input_round(self) -> dict[str, dict[str, object]]:
        """锁定并冻结本次输入。**唯一锁定点**；幂等；未齐不锁。"""
        if self._start is not None or self._flow_controls.active:
            binding = self.input_binding or {}
            flow_id = binding.get("flowId")
            if (not isinstance(flow_id, str) or not self.can_accept_flow_input(flow_id)
                    or binding.get("instanceId") != self.flow_instance(flow_id)):
                return {}
        if self.input_sealed:
            return self.sealed_values
        if self.observer_state.get("selections"):
            from ..application.observer_service import revalidate_observer_inputs
            if revalidate_observer_inputs(self):
                return {}
        if (self.input_binding or {}).get("collection") and self.input_round:
            from .input_collection import seal
            batch = self.input_round
            values = seal(self)
            if batch.locked:
                self._publish_observer_locks(batch)
            return values
        if self.input_round is None or not self.input_round.is_complete():
            return {}
        # ③b **锁前复核资格**（PLAN 第 2 条）：齐备之后到锁定之前，牌可能已被
        # 别的事项移出取牌区；这时**退回该玩家重选**，其他有效输入保留。
        # 这是"让失效选择自己作废"，不是把整轮作废。
        if self._withdraw_stale_choices():
            return {}                    # 不锁、不封印：等被退回的人重选
        self.input_round.lock()
        envelope = self.input_round.result()
        responses = envelope.get("responses") or {}
        binding = self.input_binding or {}
        declaration = self._input_declaration(
            str(binding.get("flowId") or ""), str(binding.get("stateId") or "")) or {}
        projected: dict[str, dict[str, object]] = {}
        for ref in (declaration.get("participantRefs") or []):
            payload = responses.get(str(ref))
            if not isinstance(payload, Mapping):
                continue                      # 缺字段保留缺失，不补 None
            declared = self._declared_fields(str(ref))
            if declared:
                cell = {name: payload[name] for name in declared if name in payload}
            else:
                # 无白名单：直接取该参与者提交的键（未声明键不会被出口读到）
                cell = {str(name): value for name, value in payload.items()}
            if cell:
                projected[str(ref)] = cell
        self.sealed_values = projected
        self.input_sealed = True
        self._publish_observer_locks(self.input_round)
        return self.sealed_values

    def _publish_observer_locks(self, batch):
        if self.observer_state.get("selections"):
            from ..application.observer_service import record_observer_lock
            record_observer_lock(self, batch)

    def public_exit_values(self, values):
        """仅供公开出口与其试算使用。牌移区、翻面后按当前摆放重新判断。"""
        if self.compiled.schemaVersion not in ("0.2.11", "0.2.12"):
            return values
        visible = dict(values)
        for card in (self.compiled.cardIndex or {}).get("instances", {}):
            placement = self.state.placements.get(card)
            if not placement:  # 旧式独立数值牌没有区域
                continue
            region = self.state.regions.get(placement.region_id)
            if (not region or placement.facing != "face_up"
                    or any(region.policy.visibility.get(key, "public") != "public"
                           for key in ("existence", "identity", "front"))
                    or (self.visibility is not None and any(
                        not self.visibility(player, card) for player in self.state.players))):
                visible.pop(card, None)
        return visible

    def locked_snapshot(self, flow_id: str) -> dict[str, dict[str, object]]:
        """仅本次绑定、已经封口的回答可供检查。空回答与未锁定分开。"""
        binding = self.input_binding or {}
        if (not self.input_sealed or binding.get("flowId") != flow_id
                or not self.flow_instance(flow_id)
                or binding.get("instanceId") != self.flow_instance(flow_id)
                or binding.get("stateId") != self.flow_states.get(flow_id)):
            return {}
        return {key: deepcopy(self.sealed_values.get(key, {}))
                for key in binding.get("participantRefs", ())}

    def _values_for_evaluation(
            self,
            scoped: ExpressionGraph,
            values: Mapping[str, Mapping[str, object]],
            flow_id: str) -> dict[str, dict[str, object]]:
        """本次求值用的 values。

        **默认就是调用方传入的 `values`**（既有行为完全不变，旧无声明流程也不受影响）。

        只有同时满足下面三条时，才把**参赛者的桶**覆盖上来：
        ① 判定图的 `basis` 是 `locked_input`；
        ② 当前确有绑定与封印；
        ③ 绑定指向的正是**当前** flow/state/实例（不是过期绑定）。

        **只覆盖参与者桶、保留非输入对象**（R59-01）：整体替换 `values` 会把
        `values` 里其它对象（区域余额、局面变量）一起丢掉，那些对象与输入无关却会被
        出口读到，替换等于凭空清空。这里只把**参与者**的桶换成冻结值。

        **缺字段不从旧值补回**：冻结快照里没有的字段，不拿 `values` 里的同名旧值顶替——
        那会让「本轮没填」被读成「上一轮填过」。
        """
        base: dict[str, dict[str, object]] = {
            str(key): dict(bucket or {}) if isinstance(bucket, Mapping) else {}
            for key, bucket in (values or {}).items()
        }
        # **R227/89**：**本局卡牌值优先于调用方传入的点数**。
        # C 227 报的是「普通执行仍接受外部点数」—— 即调用方可以塞一份 8/5 进来
        # **R228/89**：**本局牌字段彻底移除外来值**。
        #
        # C 228 第 4 条明说：「应由**编译索引与读取计划**识别已绑定牌字段，
        # 从输入映射中**移除**对应外来值，只提供 `state.cardValues` 中**实际存在**的值；
        # 缺桶或缺字段按已有读取失败诊断退出」。
        #
        # 我 525 的做法是「遍历 `state.cardValues` 里还存在的桶去覆盖」——
        # 那样**缺桶场景保护不了**：本局没有这个桶时，调用方塞进来的同名值会留下。
        #
        # 现在改为按**编译产物的实例清单**（权威）逐个处理：
        # ① 只要它**是**一个已绑定的卡牌实例，就先把外来值**整体删掉**；
        # ② 本局真有这个桶才填回去；缺桶就**留空**，让下游按"缺读取值"给诊断。
        card_index = getattr(self.compiled, "cardIndex", None)
        bound_ids: set[str] = set()
        if isinstance(card_index, Mapping):
            instances = card_index.get("instances")
            if isinstance(instances, Mapping):
                bound_ids = {str(key) for key in instances}
        live_cards = getattr(self.state, "cardValues", None)
        live_map: Mapping[str, Any] = live_cards \
            if isinstance(live_cards, Mapping) else {}
        # ① 先删：这些 id 是卡牌实例，值只能来自本局
        for card_id in bound_ids:
            base.pop(card_id, None)
        # ② 再按本局实际值填回（缺桶/缺字段都不补）
        for card_id, fields in live_map.items():
            if not isinstance(fields, Mapping):
                continue
            base[str(card_id)] = {str(name): value
                                  for name, value in fields.items()}
        # **R293 / C 252 §2**：上面 ① 把卡牌桶**整体删掉**、② **只从
        # `state.cardValues` 填回** —— 而**派生字段不落库**，于是删了就再也不回来，
        # 裁决时直接报 `exit go: field not readable: left.high`（本轮实测到了这条）。
        # 这里按产物里的 `cardIndex` 把派生字段补回来；求值走 618/622 已验的
        # `card_field`（同一已提交快照、每次求值独立缓存）。
        if isinstance(card_index, Mapping):
            try:
                from rules_v1.runtime.init import card_field
                from rules_v1.runtime.event_condition import (
                    _derived_field_names)
            except Exception:
                card_field = None
            if card_field is not None:
                definitions = card_index.get("definitions")
                if isinstance(definitions, Mapping):
                    for card_id in bound_ids:
                        bucket = base.get(card_id)
                        if not isinstance(bucket, dict) or card_id not in live_map:
                            continue
                        for fname in _derived_field_names(card_id, definitions):
                            if fname in bucket:
                                continue
                            try:
                                bucket[fname] = card_field(
                                    self.state, card_id, fname, definitions,
                                    card_index=card_index)
                            except Exception:
                                continue
        if getattr(scoped, "basis", None) != "locked_input":
            return base
        if self.compiled.schemaVersion in ("0.2.11", "0.2.12"):
            # 只允许真实封口结果提供玩家字段，不能退回同名的外部快照。
            for player in self.state.players:
                base.pop(player, None)
        binding = self.input_binding or {}
        if not self.input_sealed or not binding:
            return base
        if (binding.get("flowId") != flow_id
                or binding.get("stateId") != self.flow_states.get(flow_id)
                or binding.get("instanceId") != self.flow_instance_ids.get(flow_id)):
            return base                    # 过期绑定：不采用
        for ref in (binding.get("participantRefs") or ()):
            name = str(ref)
            # 用冻结值**整体替换**该参与者桶，而不是与原值合并
            base[name] = dict(self.sealed_values.get(name) or {})
        return self.materialize_selected_cards(base)

    def input_pending(self, flow_id: str) -> bool:
        """当前是否停在未齐的声明态（供等待门与调用方判断）。"""
        state_id = self.flow_states.get(flow_id)
        if (not state_id or not self.can_accept_flow_input(flow_id)
                or self._input_declaration(flow_id, state_id) is None):
            return False
        if self._start is not None:
            binding = self.input_binding or {}
            if binding.get("instanceId") != self.flow_instance(flow_id):
                return True
        return self.input_round is None or not self.input_round.is_complete()

    def flow_instance(self, flow_id: str) -> str | None:
        """当前实状态实例身份；状态定义见 `flow_states`，二者不混用。"""
        return self.flow_instance_ids.get(flow_id)

    def enter_state(self, flow_id: str, state: str) -> str:
        """跳转：结束源实状态并建立目标的**新实例**（02 §5）。

        即使目标与源使用同一状态定义，也获得新实例身份。
        """
        if flow_id not in self.flow_states:
            raise BusinessFailure("BUSINESS-001", f"unknown flow: {flow_id}")
        if self._start is None:
            self.flow_states[flow_id] = state
            return self._mint_instance(flow_id)
        definition = (self.compiled.flowIndex or {}).get(flow_id) or {}
        if state not in (definition.get("states") or ()):
            raise BusinessFailure("BUSINESS-001", f"unknown real state: {flow_id}/{state}")
        staged = flow_control.stage_flow_runtime(self)
        staged.flow_states[flow_id] = state
        instance = staged._mint_instance(flow_id)
        self._start.apply_leaf_entry(staged, flow_id, state)
        flow_control.publish_flow_runtime(self, staged, committed_revision=self.revision)
        return instance

    def restore_flow_state(self, flow_id: str, state: str, instance_id: str,
                           sequence: int | None = None) -> None:
        """恢复：继续**原挂起实例**，同时接回**已用分配序列**（R26-03）。

        `sequence` 是保存状态里记录的已用计数。它与 `instance_id` 必须来自**同一份
        保存状态**：只给 ID 不给序列会在随后进入时复用 ID，因此这里**不接受**
        "从 ID 猜序号"或"默认为 0"——缺失就明确要求调用方提供。
        """
        if flow_id not in self.flow_states:
            raise BusinessFailure("BUSINESS-001", f"unknown flow: {flow_id}")
        if sequence is None:
            raise BusinessFailure(
                "BUSINESS-001",
                f"restore {flow_id} needs the saved instance sequence; "
                f"ID alone cannot keep allocation unique")
        if sequence < 1:
            raise BusinessFailure(
                "BUSINESS-001", f"restore {flow_id}: sequence must be positive, got {sequence}")
        self.flow_states[flow_id] = state
        self.flow_instance_ids[flow_id] = instance_id
        # 取当前已用值与载荷已用值的较大者，随后进入再递增
        self.flow_instance_seq[flow_id] = max(
            self.flow_instance_seq.get(flow_id, 0), int(sequence))

    # ---- EC-04 第 3 条：配置驱动的出口推进 -------------------------------

    def _config_expressions(self) -> list[Mapping[str, Any]]:
        return [item for item in (self.compiled.expressions or ())
                if isinstance(item, Mapping)]

    def config_expression_for(self, flow_id: str,
                              state: str | None = None) -> ExpressionGraph | None:
        """取**当前 flow + state** 适用的已编译判定图。

        选图与出口过滤必须用同一个作用域（R27-02a）：只按流程选图会在切换状态后
        继续拿旧图，过滤后得到空出口、永远停住。

        `state` 显式传入；缺省时取该流程的当前状态。当前状态无任何出口的图匹配时
        返回 `None`，由调用方按「正常停留」处理。
        """
        target_state = state if state is not None else self.flow_states.get(flow_id)
        for item in self._config_expressions():
            payload = item.get("graph")
            if not isinstance(payload, Mapping):
                continue
            graph = expression_model.from_dict(dict(payload))
            if any(exit_.flow == flow_id and exit_.state == target_state
                   for exit_ in graph.exits):
                return graph
        return None

    def _exits_for_current_state(self, graph: ExpressionGraph,
                                flow_id: str) -> ExpressionGraph:
        """只保留**本流程当前实状态**的正常出口。

        一次正常出口判定针对同一个实状态实例与同一个判定事项（02 §3）；
        其他流程或其他状态的出口不参与本次判定，否则会造成虚假冲突或误跳转。
        """
        current = self.flow_states.get(flow_id)
        keep = tuple(exit_ for exit_ in graph.exits
                     if exit_.flow == flow_id and exit_.state == current)
        # 保留节点集合，仅替换出口；节点仍可被这些出口引用
        return ExpressionGraph(basis=graph.basis, nodes=graph.nodes, exits=keep)

    def advance_by_config(self, values: Mapping[str, Mapping[str, object]],
                          flow_id: str | None = None,
                          others: tuple[Any, ...] = ()) -> "ExitBatch":
        """用**已编译的判定配置**推进出口，并按获选结果跳转。

        与静态 L0 绑定并存：没有配置的流程仍走原有绑定，此入口不改变它们。
        只判定**本流程当前实状态**的出口；多真或求值出错时**不跳转**，
        返回 `paused` 并带诊断。

        **原子提交**：跳转与 `_method_transfer` 走同一契约——状态、实例身份／序列同段发布，
        段内失败整体回滚，否则配置路径会成为「跳了但没记账」的旁路。

        **本方法不承担请求幂等**（R30-01）：这是内部控制助手，**不接受** `request` 参数，
        也不读写 `executed_requests`。请求的接纳与重放只在既有提交协调入口处理。
        上一版曾加过 `request` 参数，结果同一 `requestId` 连调两次会推进两次
        （main#1→#2→#3）——登记了却不检查，比不登记更危险。
        """
        flow_id = flow_id or self._entry_flow_id()
        if flow_id is None:
            raise BusinessFailure("BUSINESS-001", "no flow available for config exits")
        # 建轮与等待门都在求值之前；bind 幂等，换绑定才清封印。
        self.bind_input_round(flow_id)
        # TASK-14 S3 等待门：**求值之前**按当前已提交源态建轮；
        # 未齐则直接 held，**不取 graph、不求值出口**。
        # 放在 advance_by_config 内部（不是 run_until_held）是 REVIEW round56 的结论：
        # 此处建轮绑定的是**源态**，本就不该随随后跳转的回滚一起消失。
        if self.input_pending(flow_id):
            return ExitBatch(kind="held", outcome=ExitOutcome(kind="hold"))
        # R59-01：过了等待门说明本轮**已齐**——此处对当前声明**幂等 seal**。
        # 不 seal 就会「收齐直推 error」：出口读 p1.answer 时 values 里没有该键，
        # Snapshot.read 抛 KeyError，表现为 error 而非前进。
        # seal 自身幂等（已封印直接返回旧快照），重复进入不会重算。
        if self.input_round is not None:
            self.seal_input_round()
        graph = self.config_expression_for(flow_id)
        if graph is None:
            # 当前状态没有出口：正常停留，不是配置错误（02 §3）
            return ExitBatch(kind="held", outcome=ExitOutcome(kind="hold"))
        if graph.basis in ("history", "plan_state"):
            return ExitBatch(kind="paused", outcome=ExitOutcome(
                kind="error", diagnostics=("请先在判定试算中指定记录或段内位置",)))
        scoped = self._exits_for_current_state(graph, flow_id)
        source = self.public_exit_values(self._values_for_evaluation(scoped, values, flow_id))
        batch = run_exit_flow(scoped, Snapshot(values=source, locked_values=self.locked_snapshot(flow_id)),
                              self.revision, others,
                              source_instance=self.flow_instance(flow_id) or "")
        # R26-02：只有本出口**在完整获选集合中**时才执行跳转。
        # 只看首项会漏掉相容的已获选出口；落选时不得改变状态。
        if batch.kind == "awarded" and batch.exit_selected:
            target = next((exit_.target for exit_ in scoped.exits
                           if exit_.id == batch.exit_id), None)
            if target:
                # 与提交路径同一契约：同段发布，失败整体回滚
                backup = (self.revision, dict(self.flow_states),
                          dict(self.flow_instance_ids),
                          dict(self.flow_instance_seq))
                try:
                    self.enter_state(flow_id, target)
                    self.revision += 1
                except Exception:
                    (self.revision, flow_states,
                     flow_instance_ids, flow_instance_seq) = backup
                    self.flow_states = flow_states
                    self.flow_instance_ids = flow_instance_ids
                    self.flow_instance_seq = flow_instance_seq
                    raise
        return batch

    def run_until_held(self, values: Mapping[str, Mapping[str, object]],
                       flow_id: str | None = None,
                       others: tuple[Any, ...] = (),
                       max_steps: int = 32) -> "RunOutcome":
        """连续推进配置出口，返回**结构化结果**（步骤 + 停止原因 + 真实实例）。

        与旧版的区别（R33-01）：
        - 预算耗尽**不再抛异常**。抛异常只能带一句话，步骤、实例与 revision
          全丢，调用方无从展示或续跑；
        - 停止原因用固定枚举（`settled`/`conflict`/`error`/`budget`），
          调用方按值分支，不必比对字符串前缀。

        停止条件：流程没有真的前进（实例身份未变），或遇到暂停/预算。
        `s1 → s1` 是重入、会换实例，因此必须继续走。
        """
        if max_steps <= 0:
            raise BusinessFailure("BUSINESS-001", "max_steps must be positive")
        flow_id = flow_id or self._entry_flow_id()
        if flow_id is None:
            raise BusinessFailure("BUSINESS-001", "no flow available for config exits")
        if flow_id not in self.flow_states:
            raise BusinessFailure("BUSINESS-001", f"unknown flow {flow_id}")

        steps: list["ExitBatch"] = []
        for _ in range(max_steps):
            before_instance = self.flow_instance(flow_id)
            batch = self.advance_by_config(values, flow_id, others)
            steps.append(batch)
            if batch.kind != "awarded" or not batch.exit_selected:
                break
            if self.flow_instance(flow_id) == before_instance:
                # 连实例都没换：这一批确实没前进
                break
        else:
            # for 正常跑完 → 达到上限
            last = steps[-1] if steps else None
            reason, conflicted, diagnostics = (
                _classify(last) if last is not None else ("budget", (), ()))
            return RunOutcome(steps=tuple(steps), stop_reason="budget",
                              flow_id=flow_id, instance=self.flow_instance(flow_id),
                              revision=self.revision,
                              conflicted=conflicted, diagnostics=diagnostics)

        last = steps[-1]
        reason, conflicted, diagnostics = _classify(last)
        return RunOutcome(steps=tuple(steps), stop_reason=reason,
                          flow_id=flow_id, instance=self.flow_instance(flow_id),
                          revision=self.revision,
                          conflicted=conflicted, diagnostics=diagnostics)

    def run_turns(self, turn_values: Sequence[Mapping[str, Mapping[str, object]]],
                  flow_id: str | None = None,
                  others: tuple[Any, ...] = (),
                  max_steps_per_turn: int = 16) -> tuple[dict[str, Any], ...]:
        """**逐回合**试玩：每回合用自己的输入推进，**遇到暂停立即结束整批**。

        关键约束（R33-01）：
        - 某回合出现冲突或求值错误时，**不再执行后续输入**。
          继续执行会把错误状态当成正常继续，读者会以为后面的回合合法执行过；
        - 每回合记录真实的实例身份与 revision，预算耗尽时进度不丢；
        - `turn_values` 为空列表表示**零回合**，不退回别的模式。

        `turn_values` 用完即停——不在本方法里造输入，那是规则包与 A 的事。
        """
        flow_id = flow_id or self._entry_flow_id()
        if flow_id is None:
            raise BusinessFailure("BUSINESS-001", "no flow available for turns")
        if flow_id not in self.flow_states:
            raise BusinessFailure("BUSINESS-001", f"unknown flow {flow_id}")

        players = tuple(self.state.players or ())
        if not players:
            raise BusinessFailure("BUSINESS-001", "no players in this match")
        order = TurnOrder.start(players)

        records: list[dict[str, Any]] = []
        for index, values in enumerate(turn_values):
            actor = order.current
            before = self.flow_states.get(flow_id)
            before_instance = self.flow_instance(flow_id)
            outcome = self.run_until_held(values, flow_id, others, max_steps_per_turn)
            after = self.flow_states.get(flow_id)
            after_instance = self.flow_instance(flow_id)
            records.append({
                "turn": index + 1,
                "player": actor,
                "before": before,
                "after": after,
                # s1→s1 是重入、会换实例；只比状态名会把真实前进记成"没变"
                "changed": before_instance != after_instance,
                "beforeInstance": before_instance,
                "afterInstance": after_instance,
                "stopReason": outcome.stop_reason,
                "exhausted": outcome.exhausted,
                "paused": outcome.is_pause,
                "instance": outcome.instance,
                "revision": outcome.revision,
                "conflicted": list(outcome.conflicted),
                "diagnostics": list(outcome.diagnostics),
                "steps": [_step_summary(item) for item in outcome.steps],
            })
            # 暂停必须立刻结束整批：后续输入不应再被执行
            if outcome.is_pause:
                break
            order = order.advance()
        return tuple(records)

    def _segment_committed(self, event_id: str, segment: str) -> bool:
        """某事件的某段**是否已提交**（订阅触发只看这个）。

        来源是 `runtime.region_records` —— 真实提交记录。
        **与 `_settle_after_compare` 同一判据**：那个函数还额外看会话自己记的
        `committed_segments`（会话路径不写 `region_records`）。
        """
        for record in getattr(self, "region_records", ()) or ():
            payload = record if isinstance(record, Mapping) else None
            if payload is None:
                continue
            if str(payload.get("eventId") or "") != event_id:
                continue
            if str(payload.get("segment") or "") != segment:
                continue
            if payload.get("committed") is False:
                continue
            return True
        return False

    def run_event_batch(self, values: Mapping[str, Mapping[str, object]],
                        others: tuple[Any, ...] = ()) -> dict[str, Any]:
        """执行一批事件：**一次竞争形成同批候选、读取获选集合**，逐事件提交自己的控制段。

        依据能力 02 §3—4 与 REVIEW round35/round36 的修正：

        1. **按各流程自己的源状态筛选**：扫所有有活实例的流程，不先锁定入口流程——
           否则另一流程里已配置的事件永远跑不到（round36 第 3 条）；
        2. **一次竞争**：各事件候选与 `others` 合成同一批交给 `freeze_and_select`；
        3. **只执行获选集合内的事件**：`kind == awarded` 只说明本批有裁决；
        4. **候选带入事件自己的优先级与身份**：
           - `priority` 用 **`event.priority`**，不是出口的固定优先级——
             否则两个事件都在用默认 5，谁赢取决于定义顺序（round36 第 1 条）；
           - `id` 用 **`event:<事件id>`**，不是图内出口名——否则两个事件都用 `e1`
             时后者覆盖前者（round36 第 2 条）；
        5. **逐事件提交**：每个获选事件各自的跳转与 revision 在**自己的段**里提交，
           失败只回滚该段，不把整批当一个事件。
        """
        # **89**：事件条件可能读 `selectedCardOf`（与出口推进同一个来源），
        # 所以快照要用**物化后**的 values，否则事件批会报"field not readable"。
        snapshot = Snapshot(values=self.materialize_selected_cards(values))
        declared = [item for item in (self.compiled.eventIndex or {}).values()
                    if isinstance(item, Mapping)]

        applicable: list[dict[str, Any]] = []
        diagnostics: list[str] = []
        for event in declared:
            event_id = event.get("id")
            if not event_id:
                diagnostics.append("event without id")
                continue
            flow_id = event.get("flowId")
            if not flow_id or flow_id not in self.flow_states:
                continue                      # 该流程不存在或未激活
            instance = self.flow_instance(str(flow_id))
            state_name = self.flow_states.get(str(flow_id))
            binding = event.get("binding")
            entry_state = binding.get("state") if isinstance(binding, Mapping) else None
            if not instance or entry_state != state_name:
                continue                      # 源状态/实例不符：本批不适用
            # **QA-SETTLE-ELIG01**：**订阅事件**（`trigger.kind ==
            # "region_segment_committed"`）只有在**它等的那一段真的提交了**
            # 之后才合格。原来这里完全不看 `trigger` —— 订阅事件被当成普通事件
            # 执行，于是「等 settle-loss 支付提交」的事件在**从未提交**时也跑了。
            trigger = event.get("trigger")
            if isinstance(trigger, Mapping):
                kind = str(trigger.get("kind") or "")
                source_id = str(trigger.get("eventId") or "")
                segment = str(trigger.get("segment") or "")
                if kind != "region_segment_committed":
                    diagnostics.append(
                        f"event {event_id} trigger.kind={kind!r} is not supported")
                    continue
                if not self._segment_committed(source_id, segment):
                    # 不是错误：它在等，本批跳过
                    continue
            condition = event.get("condition")
            if condition is None:
                diagnostics.append(f"event {event_id} has no condition")
                continue
            payload = condition.get("graph") if isinstance(condition, Mapping) else None
            if not isinstance(payload, Mapping):
                diagnostics.append(f"event {event_id} condition is not a graph")
                continue
            try:
                graph = expression_model.from_dict(dict(payload))
            except Exception as error:                  # noqa: BLE001
                diagnostics.append(f"event {event_id} condition is malformed: {error}")
                continue
            if graph.basis in ("history", "plan_state"):
                diagnostics.append(f"事件 {event_id} 需要明确的历史记录或段内位置")
                continue
            scoped = tuple(exit_ for exit_ in graph.exits
                           if exit_.flow == flow_id and exit_.state == state_name)
            if not scoped:
                diagnostics.append(
                    f"event {event_id} has no exit for {flow_id}/{state_name}")
                continue
            applicable.append({
                "eventId": str(event_id),
                "flowId": str(flow_id),
                "instance": instance,
                "graph": dataclasses.replace(graph, exits=scoped),
                "event": event,
            })

        if diagnostics:
            return {"selected": [], "executed": [], "failures": [],
                    "diagnostics": diagnostics, "applied": False,
                    "revision": self.revision}

        candidates: list[Any] = list(others)
        owner: dict[str, str] = {}
        for item in applicable:
            try:
                outcome = evaluate_exits(item["graph"], dataclasses.replace(
                    snapshot, locked_values=self.locked_snapshot(item["flowId"])))
            except BusinessFailure as failure:
                diagnostics.append(
                    f"event {item['eventId']} evaluation failed: {failure}")
                continue
            if outcome.kind == "error":
                detail = "; ".join(str(one) for one in
                                   (getattr(outcome, "diagnostics", ()) or ()))
                diagnostics.append(
                    f"event {item['eventId']} condition could not be evaluated"
                    + (f": {detail}" if detail else ""))
                continue
            if outcome.kind != "candidate":
                continue                      # hold / conflict 不形成候选
            # R36-04：**事件自己的**身份与优先级，不用图内出口名与出口优先级
            raw_priority = item["event"].get("priority")
            priority = (raw_priority if isinstance(raw_priority, (int, float))
                        and not isinstance(raw_priority, bool) else 5)
            scope = frozenset({item["instance"]})
            candidate_id = f"event:{item['eventId']}"
            candidates.append(Candidate(
                id=candidate_id,
                depends=scope,
                exits=scope,
                priority=float(priority),
            ))
            owner[candidate_id] = item["eventId"]
            # **89**：记下这个事件判定出的**出口**。样例里事件没有 `control`，
            # 跳转目标写在出口的 `target` 上（`exits:[{id:win,target:win}]`）；
            # 丢掉它就只能记"no transition target"、永远不跳。
            item["outcome"] = outcome

        if diagnostics:
            return {"selected": [], "executed": [], "failures": [],
                    "diagnostics": diagnostics, "applied": False,
                    "revision": self.revision}
        if not candidates:
            return {"selected": [], "executed": [], "failures": [],
                    "diagnostics": [], "applied": False,
                    "revision": self.revision}

        competition = freeze_and_select(tuple(candidates), self.revision)
        selected_keys = [str(one.get("selected", "")) for one in competition.decisions
                         if one.get("selected")]
        order = {item["eventId"]: index for index, item in enumerate(applicable)}
        selected_events = sorted(
            dict.fromkeys(owner[key] for key in selected_keys if key in owner),
            key=lambda name: order.get(name, 0))

        targets = {item["eventId"]: item for item in applicable}
        executed: list[str] = []
        failures: list[list[str]] = []
        for event_id in selected_events:
            item = targets[event_id]
            control = item["event"].get("control")
            transition = (control.get("transition")
                          if isinstance(control, Mapping) else None)
            if not transition:
                # **89**：回退到**本次判定出的出口**的 target。
                # 只在"事件自己没写 control"时用，旧写法一字不变。
                outcome = item.get("outcome")
                candidate = getattr(outcome, "candidate", None)
                target = getattr(candidate, "target", None)
                if isinstance(target, str) and target:
                    transition = target
            if not transition:
                failures.append([event_id, "no transition target"])
                continue
            # 逐事件提交：只回滚这一段
            backup = (self.state, self.revision, self.executed_requests,
                      dict(self.flow_states), dict(self.flow_instance_ids),
                      dict(self.flow_instance_seq))
            try:
                self.enter_state(item["flowId"], str(transition))
                self.revision += 1
            except Exception:
                (self.state, self.revision, self.executed_requests,
                 flow_states, flow_instance_ids, flow_instance_seq) = backup
                self.flow_states = flow_states
                self.flow_instance_ids = flow_instance_ids
                self.flow_instance_seq = flow_instance_seq
                failures.append([event_id, "control commit failed"])
                continue
            executed.append(event_id)

        return {"selected": list(dict.fromkeys(selected_events)),
                "executed": executed, "failures": failures, "diagnostics": [],
                "applied": bool(executed), "revision": self.revision}

    def settle(self, legs: Sequence["SettlementLeg"]) -> MatchState:
        """按净额原子结算区域间资源；失败保持前态（`settlement.py` 已有语义）。

        **这是内部直接辅助入口，不承担请求幂等**（R29-02）：请求的接纳与重放由
        `submit_invocation` 的协调边界负责。若这里也登记 `executed_requests`，
        同一 requestId 连调两次就会生效两次——登记了却没检查，比不登记更危险。

        原子性仍保留：段外备份、段内失败整体回滚，避免「余额已变、revision 未变」。
        """
        backup = (self.state, self.revision)
        try:
            settled = settlement.settle_regions(self.state, tuple(legs))
            self.state = settled
            self.revision += 1
        except Exception:
            state, revision = backup
            self.state = state
            self.revision = revision
            raise
        return self.state

    # ---- 17A 计分与资产排名 ----------------------------------------------

    def award(self, deltas: Mapping[str, int]) -> "ScoreBoard":
        """按增量给玩家记分；任一增量非法则整体拒绝、账本与 revision 不变。

        **与 `settle` 同理：内部辅助入口不承担请求幂等**（R29-02）。
        数值来自规则包（A 决定），本方法只保证记账守恒与原子性。
        """
        backup = (self.scores, self.revision)
        try:
            board = self.scores.add_many(dict(deltas))
            self.scores = board
            self.revision += 1
        except Exception:
            scores, revision = backup
            self.scores = scores
            self.revision = revision
            raise
        return self.scores

    def standings(self, descending: bool = True) -> tuple[tuple[int, str, int], ...]:
        """资产排名（竞赛排名 1,2,2,4）；并列按玩家 id 升序，结果确定。"""
        return self.scores.rank(descending=descending)

    # ---- 17A/17B 掷骰与逐格移动 -----------------------------------------

    def roll(self, count: int = 1, faces: int = 6,
             strategy: str = "sum") -> "dice.DiceRoll":
        """掷骰（17A 掷骰、17B 多骰掷点）。骰面数与取值策略由调用方给定。"""
        return dice.roll_many(self.rng, count=count, faces=faces, strategy=strategy)

    def move_along_path(self, map_state: "MapState", start: str, steps: int,
                        direction: str = "next") -> tuple[str, ...]:
        """按步数逐格推进，返回途经格序列（17A 逐格移动）。"""
        return path_rules.advance_exact(map_state, start, steps, direction)

    def lands_exactly_on(self, map_state: "MapState", start: str, steps: int,
                         finish: str, direction: str = "next") -> bool:
        """精确到达判定（17A/17B：超步是否允许由规则包决定，本方法只判等）。"""
        return path_rules.exact_landing(map_state, start, steps, finish, direction)

    # ---- 17D/17F 匹配、角色分配与原子抽牌 -------------------------------

    def matches(self, attributes: Mapping[str, object], spec: "matching.MatchSpec") -> bool:
        """17D 匹配判定：按规则包给出的匹配规格判断属性是否命中。"""
        return matching.matches(attributes, spec)

    def assign_roles(self, players: Sequence[str],
                     roles: Sequence[str]) -> "secret_roles.SecretRoles":
        """17F 角色分配：结果**私有**，不应进入公开投影。"""
        return secret_roles.assign_roles(self.rng, players, roles)

    def draw_top(self, source_id: str, target_id: str,
                 count: int = 1) -> tuple["MatchState", tuple[str, ...]]:
        """原子抽牌：要么整批抽出，要么一张不动（`draw_atomic` 已定语义）。

        与其它提交同一约束：状态、revision 与请求登记同段发布。
        """
        backup = (self.state, self.revision)
        try:
            new_state, drawn = draw_atomic.draw_top(
                self.state, source_id, target_id, count)
            self.state = new_state
            self.revision += 1
        except Exception:
            state, revision = backup
            self.state = state
            self.revision = revision
            raise
        return self.state, drawn

    def draw_penalty(self, pile_id: str, player_region: str,
                     count: int = 1) -> tuple["MatchState", tuple[str, ...]]:
        """带罚则的抽牌；同样整批原子。"""
        backup = (self.state, self.revision)
        try:
            new_state, drawn = draw_atomic.draw_penalty(
                self.state, pile_id, player_region, count)
            self.state = new_state
            self.revision += 1
        except Exception:
            state, revision = backup
            self.state = state
            self.revision = revision
            raise
        return self.state, drawn

    def project(self, observer: ObjectRef) -> PlayerView:
        """I6：按观察者投影。L0 全公开；配置可见性策略后按策略过滤成员与可调用项。"""
        if observer.matchId != self.state.match_id:
            raise BusinessFailure("BUSINESS-001", "foreign match observer")
        observer_id = observer.instanceId if observer.kind == "player" else ""
        visible_regions = [
            (member, region_id)
            for region_id in self.state.regions
            if (details := region_domain.inspect_visible(self.state, region_id, observer_id))
            for member in details.get("members", ())
            if self.visibility is None or self.visibility(observer_id, member)
        ]
        context = self._context()
        ended = getattr(self.state, "lifecycle", "") == "ended"
        available = () if ended or observer.kind != "player" else tuple(
            {
                "invocationSpecId": inv.get("id"),
                "context": {
                    **context,
                    **({"batchId": inv["batchId"]} if inv.get("batchId") else {}),
                },
            }
            for inv in self._invocations()
            if inv.get("id") and self._invocation_callable(inv, observer_id)
            and (self.invocation_visibility is None
                 or self.invocation_visibility(observer_id, inv))
        )
        return PlayerView(
            matchId=self.state.match_id,
            observerRef=observer,
            revision=self.revision,
            viewGeneration=self.revision,
            phase=self.state_instance,
            visibleRegions=visible_regions,
            availableInvocations=available,
        )


__all__ = ["MatchRuntime", "InvocationRequest", "InputReceipt"]
