"""调试端口（P4，TASK-12 后续：与 MatchRuntime/服务端接线）。

此前 `DebugSession` 只提供“事件队列 + 断点 + 每事件执行上下文”，事件由调用方执行；真实对局需要
把它接到 `MatchRuntime` 的提交入口。本模块补这层接线，且**不修改** runtime 或 debug 模块本身。

语义（B 决定，记入 docs/15）：
- 一个调试事件 id 就是 `invocationSpecId`；`DebugPort.attach` 用视图里 `availableInvocations`
  的真实上下文构造事件序列（也可显式给出事件）。
- `step()` 执行下一个事件：按该事件对应的上下文构造 `InvocationRequest`（若 runtime 绑定了
  输入轮，则带上 `roundId`/`roundGeneration`），调用 `runtime.submit_invocation`，把回执状态
  记为本次事件的事实。
- 提交被拒（不可调用、参数错误、业务失败）**不抛给调用方**：跟踪里 `phase="failed"` 并保留原因，
  运行状态不变；调试可继续处理后续事件。
- `run()` 沿用 `DebugSession.run` 的断点语义（命中断点时不消费该事件）。

范围边界：不做 DOM/面板、来源定位 UI 与浏览器验证；调试端口只在进程内使用。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Sequence

from rules_v1.domain.errors import BusinessFailure
from rules_v1.model.identity import ObjectRef
from rules_v1.runtime.debug_session import DebugSession, TraceEntry
from rules_v1.runtime.match_runtime import InvocationRequest, MatchRuntime

_PORT_SEQ = 0


@dataclass
class DebugPort:
    """把调试会话接到真实对局提交入口的最小适配。"""
    runtime: MatchRuntime
    observer: ObjectRef
    session: DebugSession
    _seq: int = 0
    _token: str = ""

    @classmethod
    def attach(cls, runtime: MatchRuntime, observer: ObjectRef,
               events: Sequence[str] | None = None) -> "DebugPort":
        """绑定一个真实对局；默认事件来自该观察者当前的可调用项。"""
        if events is None:
            events = [entry["invocationSpecId"]
                      for entry in runtime.project(observer).availableInvocations]
        session = DebugSession(runtime.state.match_id, runtime.state, list(events),
                               dispatch=lambda event: ())
        # R12-03：每次 attach 用独立的请求前缀，避免新会话复用 debug-1 与旧请求冲突
        global _PORT_SEQ
        _PORT_SEQ += 1
        port = cls(runtime=runtime, observer=observer, session=session,
                   _token=f"s{_PORT_SEQ}")
        session.dispatch = port._dispatch
        return port

    def _dispatch(self, event: str) -> tuple[str, ...]:
        view = self.runtime.project(self.observer)
        entry = next((item for item in view.availableInvocations
                      if item["invocationSpecId"] == event), None)
        context = entry["context"] if entry else {}
        self._seq += 1
        request = InvocationRequest(
            requestId=f"debug-{self._token}-{self._seq}",
            matchId=self.runtime.state.match_id,
            stateInstance=context.get("stateInstance", self.runtime.state_instance),
            invocationSpecId=event,
            inputVersion=context.get("inputVersion", self.runtime.revision),
            viewGeneration=context.get("viewGeneration", self.runtime.revision),
            roundId=getattr(self.runtime.input_round, "round_id", None),
            roundGeneration=(getattr(self.runtime.input_round, "view_generation", None)
                             if self.runtime.input_round is not None else None),
        )
        receipt = self.runtime.submit_invocation(request)
        self.session.executor.facts.append({"kind": f"receipt:{receipt.status}"})
        if receipt.status != "accepted":
            raise BusinessFailure("BUSINESS-001",
                                  receipt.publicReason or f"receipt {receipt.status}")
        return ()

    # ---- 重新开局（R166-64）------------------------------------------

    def restart_with(self, build_runtime, events=None, breakpoints=()):
        """**重新开局并绑定同一个新对局**（QA-EC63-RESTART01 的修法）。

        `build_runtime` 是 `Callable[[], tuple[MatchRuntime, ObjectRef]]`，
        必须返回**新建的 runtime** 以及**属于其 `state.match_id` 的 observer** ——
        调用方用原初始配置自行重建，本函数**不复用**旧 runtime 或旧 matchId。

        **原子性**：先把候选 port 的所有准备做完；任何一步失败都抛 `BusinessFailure`
        并**保持旧 port 的身份、队列与运行态不变**（可继续原会话）。
        全部成功后一次性安装 `runtime/observer/session/_token/_seq`，
        并把 `session.dispatch` **重新绑定到当前的 `self._dispatch`**
        （不是临时候选 port 的 dispatch）。

        返回新的 `match_id`。
        """
        from rules_v1.domain.errors import BusinessFailure as _Failure

        previous_match_id = self.runtime.state.match_id
        # ① 局部调用工厂
        built = build_runtime()
        try:
            new_runtime, new_observer = built
        except (TypeError, ValueError) as error:
            # 工厂没返回二元组：明确失败，旧 port 不动
            raise _Failure("BUSINESS-001", f"build_runtime did not return a pair: {error}")
        if new_runtime is None or new_observer is None:
            raise _Failure("BUSINESS-001", "build_runtime returned no runtime or observer")

        # ② 三项前置核对：不复用旧 runtime、matchId 必须变、observer 属于新局
        if new_runtime is self.runtime:
            raise _Failure("BUSINESS-001", "build_runtime reused the previous runtime")
        new_match_id = new_runtime.state.match_id
        if new_match_id == previous_match_id:
            raise _Failure("BUSINESS-001",
                           f"build_runtime kept the previous match id {previous_match_id}")
        observer_match_id = getattr(new_observer, "matchId", None)
        if observer_match_id is None:
            observer_match_id = getattr(new_observer, "match_id", None)
        if observer_match_id != new_match_id:
            raise _Failure("BUSINESS-001",
                           "observer does not belong to the new match id")

        # ③ 构造候选 port（attach 会给新 _token；候选的 dispatch 先指向它自己）
        candidate = DebugPort.attach(new_runtime, new_observer, events)
        if breakpoints:
            candidate.session.pause_at(*breakpoints)

        # ④ 全部准备成功：一次安装，并把 dispatch 重新绑到**当前** self
        self.runtime = new_runtime
        self.observer = new_observer
        self.session = candidate.session
        self._token = candidate._token
        self._seq = 0
        self.session.dispatch = self._dispatch
        return new_match_id

    # ---- 驱动 -------------------------------------------------------

    def step(self) -> TraceEntry:
        return self.session.step()

    def run(self) -> list[TraceEntry]:
        return self.session.run()

    def pause_at(self, *event_ids: str) -> None:
        self.session.pause_at(*event_ids)

    @property
    def pending_events(self) -> tuple[str, ...]:
        return self.session.pending_events

    @property
    def done(self) -> bool:
        return self.session.status == "completed"

    def view(self):
        return self.runtime.project(self.observer)


__all__ = ["DebugPort"]
