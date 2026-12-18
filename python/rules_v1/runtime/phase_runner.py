"""多阶段角色行动编排（P6，TASK-15 第四批）。

狼人杀的夜晚（狼人 → 预言家 → 女巫 → 守卫）与麻将的阶段（摸牌 → 打牌 → 响应）是同一种结构：
**按声明顺序逐个阶段收集输入，阶段收齐才能进入下一阶段**，可选对同阶段的多方响应做优先级裁决。

语义（B 决定，记入 docs/15）：
- 阶段按声明顺序执行；`advance()` 在当前阶段未收齐时拒绝（与事件队列“当前未结清不得启动下一项”一致）。
- 每个阶段是一次 `InputRound`（复用 TASK-14）：参与者列表决定谁能在该阶段提交，非本阶段参与者提交被拒绝。
- 无参与者的阶段**自动跳过**并在跟踪里记 `skipped`，不阻塞流程（如某角色已出局）。
- 阶段可配置 `priority`（响应 id → 优先级）：收齐后调用 `response_priority.adjudicate` 记录胜者与并列。
- 结果按阶段顺序保存在 `PhaseResult`，`trace` 按发生顺序记录 `opened`/`completed`/`skipped`，因此相同输入产生相同结果。
- 只做编排与收集，不定义阶段内容、角色能力与优先级数值（规则包 / A）。

范围边界：不做跨阶段派生事件、不做恢复持久化（可后续并入 `HostState`）、不做前端遮屏（E）。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Mapping, Sequence

from rules_v1.domain.errors import BusinessFailure
from rules_v1.runtime.input_round import (
    InputRound, Participant, validate_round_config,
)
from rules_v1.runtime.response_priority import adjudicate, tally


def _pairs_to_mapping(raw: object) -> dict:
    """把有序对或映射还原成 dict（保持顺序）。"""
    if not raw:
        return {}
    if isinstance(raw, Mapping):
        return dict(raw)
    return {str(pair[0]): pair[1] for pair in raw}


@dataclass(frozen=True)
class Phase:
    """一个阶段的声明：谁能参与、如何收齐、是否裁决或计票。

    `priority`（响应 id → 优先级）用于“不同响应类型竞争”的裁决（如麻将吃碰杠和）；
    `tally=True` 用于“同一选项可被多人选择”的投票计票（如放逐投票）。二者互斥。
    """
    phase_id: str
    participants: tuple[str, ...]
    mode: str = "all"
    required: int | None = None
    priority: Mapping[str, int] | None = None
    tally: bool = False


@dataclass(frozen=True)
class PhaseResult:
    """一个阶段的结果：回应集合、胜者（若配置裁决）、是否被跳过。"""
    phase_id: str
    responses: Mapping[str, object]
    winner: str | None = None
    skipped: bool = False
    tied: tuple[str, ...] = ()


class PhaseRunner:
    """按声明顺序推进多阶段收集；每阶段完成才能继续。"""

    def __init__(self, phases: Sequence[Phase], handles: Mapping[str, str]) -> None:
        if not phases:
            raise BusinessFailure("BUSINESS-001", "at least one phase required")
        seen: set[str] = set()
        for phase in phases:
            if not phase.phase_id:
                raise BusinessFailure("BUSINESS-001", "phase id required")
            if phase.phase_id in seen:
                raise BusinessFailure("BUSINESS-001", f"duplicate phase {phase.phase_id}")
            seen.add(phase.phase_id)
            for player in phase.participants:
                if player not in handles:
                    raise BusinessFailure("BUSINESS-001", f"missing handle for {player}")
        # R11-02a：全部阶段声明在开始收集前校验（复用 InputRound 的配置规则）
        for phase in phases:
            validate_round_config(phase.mode, phase.required)
            if phase.priority is not None and phase.tally:
                raise BusinessFailure("BUSINESS-001",
                                      f"phase {phase.phase_id} cannot both tally and adjudicate")
        self.phases = tuple(phases)
        self.handles = dict(handles)
        self.index = 0
        self.current: InputRound | None = None
        self.results: list[PhaseResult] = []
        self.trace: list[dict[str, object]] = []
        self._open_next()

    # ---- 内部 -------------------------------------------------------

    def _open_next(self) -> None:
        while self.index < len(self.phases):
            phase = self.phases[self.index]
            if not phase.participants:
                self.results.append(PhaseResult(phase.phase_id, {}, skipped=True))
                self.trace.append({"phase": phase.phase_id, "event": "skipped"})
                self.index += 1
                continue
            participants = tuple(Participant(player, self.handles[player])
                                 for player in phase.participants)
            self.current = InputRound(f"phase-{phase.phase_id}", participants,
                                      mode=phase.mode, required=phase.required)
            self.trace.append({"phase": phase.phase_id, "event": "opened"})
            return
        self.current = None

    def _prepare_next(self, start: int) -> dict:
        """计算下一阶段（含空阶段跳过）但不修改自身；失败则不产生任何推进。"""
        prepared_results: list[PhaseResult] = []
        prepared_trace: list[dict[str, object]] = []
        index = start
        while index < len(self.phases):
            phase = self.phases[index]
            if not phase.participants:
                prepared_results.append(PhaseResult(phase.phase_id, {}, skipped=True))
                prepared_trace.append({"phase": phase.phase_id, "event": "skipped"})
                index += 1
                continue
            participants = tuple(Participant(player, self.handles[player])
                                 for player in phase.participants)
            # 声明已在构造时校验；此处构造若失败也不会留下半推进
            current = InputRound(f"phase-{phase.phase_id}", participants,
                                 mode=phase.mode, required=phase.required)
            prepared_trace.append({"phase": phase.phase_id, "event": "opened"})
            return {"results": prepared_results, "trace": prepared_trace,
                    "index": index, "current": current}
        return {"results": prepared_results, "trace": prepared_trace,
                "index": index, "current": None}

    # ---- 查询 -------------------------------------------------------

    @property
    def done(self) -> bool:
        return self.current is None and self.index >= len(self.phases)

    @property
    def current_phase(self) -> Phase | None:
        return self.phases[self.index] if self.index < len(self.phases) else None

    # ---- 收集 -------------------------------------------------------

    def submit(self, player: str, payload: Mapping[str, object]) -> None:
        if self.current is None:
            raise BusinessFailure("BUSINESS-001", "no open phase")
        self.current.submit(player, payload)

    def withdraw(self, player: str) -> None:
        if self.current is None:
            raise BusinessFailure("BUSINESS-001", "no open phase")
        self.current.withdraw(player)

    def advance(self) -> PhaseResult:
        """结束当前阶段并进入下一阶段；未收齐时拒绝。"""
        if self.current is None:
            raise BusinessFailure("BUSINESS-001", "no open phase")
        if not self.current.is_complete():
            raise BusinessFailure("BUSINESS-001", "phase not complete")
        phase = self.phases[self.index]
        responses = self.current.result()["responses"]
        winner: str | None = None
        tied: tuple[str, ...] = ()
        if phase.priority is not None and phase.tally:
            raise BusinessFailure("BUSINESS-001", "phase cannot both tally and adjudicate")
        # 先算裁决再锁定：裁决失败时阶段必须保持未锁定、可更正
        if phase.priority is not None:
            order = [payload["response"] for payload in responses.values()
                     if isinstance(payload, Mapping) and "response" in payload]
            adjudication = adjudicate(order, phase.priority)
            winner = adjudication.winner
            tied = adjudication.tied
        elif phase.tally:
            votes = [payload["response"] for payload in responses.values()
                     if isinstance(payload, Mapping) and "response" in payload]
            counted = tally(votes)
            winner = counted.winner
            tied = counted.tied
        self.current.lock()
        result = PhaseResult(phase.phase_id, responses, winner, False, tied)
        completed_trace = {"phase": phase.phase_id, "event": "completed", "winner": winner}
        # R11-02b：先把下一阶段准备好（可能失败），成功后才发布本次结果与新位置，
        # 避免出现 index 已前进、results 已写入而 current=None 的半推进状态。
        prepared = self._prepare_next(self.index + 1)
        self.results.append(result)
        self.trace.append(completed_trace)
        self.results.extend(prepared["results"])
        self.trace.extend(prepared["trace"])
        self.index = prepared["index"]
        self.current = prepared["current"]
        return result

    def public_view(self, observer: str) -> dict[str, object]:
        """当前阶段的公共视图；只含匿名句柄，不含其他玩家标识。"""
        if self.current is None:
            return {"phase": None, "done": self.done}
        phase = self.current.public_view(observer)
        phase["phase"] = self.current_phase.phase_id if self.current_phase else None
        phase["done"] = self.done
        return phase

    # ---- 持久化（跨重启续跑） ---------------------------------------

    def to_payload(self) -> dict[str, object]:
        """序列化编排状态；阶段声明与句柄属配置，不写入状态载荷。"""
        return {
            "index": self.index,
            "results": [
                {"phaseId": r.phase_id, "winner": r.winner, "skipped": r.skipped,
                 "tied": list(r.tied),
                 # 有序对：保留收集/提交顺序，tie-break 才能跨重启一致
                 "responses": [[k, v] for k, v in r.responses.items()]}
                for r in self.results
            ],
            "trace": [dict(item) for item in self.trace],
            "current": None if self.current is None else self.current.to_payload(),
        }

    @classmethod
    def from_payload(cls, payload: Mapping[str, object], phases: Sequence[Phase],
                     handles: Mapping[str, str]) -> "PhaseRunner":
        """按载荷与阶段声明还原编排；形状不符抛 ValueError。

        阶段声明与句柄是配置（由调用方提供），状态载荷只包含进度与已收内容。
        """
        if not isinstance(payload, Mapping):
            raise ValueError("phase payload must be an object")
        runner = cls(phases, handles)
        runner.index = int(payload.get("index", 0))
        runner.results = [
            PhaseResult(
                phase_id=str(item["phaseId"]),
                responses=_pairs_to_mapping(item.get("responses")),
                winner=item.get("winner"),
                skipped=bool(item.get("skipped", False)),
                tied=tuple(item.get("tied") or ()),
            )
            for item in payload.get("results") or ()
        ]
        runner.trace = [dict(item) for item in payload.get("trace") or ()]
        current = payload.get("current")
        runner.current = None if current is None else InputRound.from_payload(current)
        return runner


__all__ = ["Phase", "PhaseResult", "PhaseRunner"]
