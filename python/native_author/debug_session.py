"""M034：作者调试会话的控制层。

M033 的 `debug_adapter.compile_and_start` 只负责**建**会话；本模块负责**驱动**
同一个会话：单步、继续、断点、重开、关闭与只读查看。

设计上的三条硬约束（都来自 `RegionEventSessionManager` 的真实契约）：

- `command(sessionId, commandId, operation, args)` 的 `operation` 必须是
  `OPERATIONS` 里的一项：`step` / `run` / `breakpoints` / `status` / `close`；
- **同一会话只缓存上一条命令**：同 `commandId` 同内容回缓存，同 `commandId`
  不同内容会被拒。所以这里每次发命令都生成**新的** `commandId`；
- `command` 拒绝时不改断点/状态/缓存 —— 于是「命令失败保留原会话」不是靠
  额外兜底，而是**不要**在失败路径上把 `sessionId` 清掉。

`breakpoints` 收的是**事件 id**（端口里 `self.breakpoints` 存 event id，
执行时按 `item.plan.event_id in breakpoints` 判断）。

重开（restart）用注入的 `opener` 重建会话：它由窗口传入，复用
`compile_and_start(...)` 的真实编译与开局路径，本模块不重复那份逻辑。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Sequence

__all__ = ["CommandResult", "DebugSession", "OPERATIONS"]

#: 与 `region_event_session.OPERATIONS` 对齐的可见操作（选牌三个属 M036）。
OPERATIONS = ("step", "run", "breakpoints", "status", "close", "retryStart")


@dataclass
class CommandResult:
    """一条调试命令的结果。

    `snapshot` 是 manager 回的那份（`ok` 时几乎总有；`close` 回的是
    `{"closed": true}` 这类短回执）。`error` 只在被拒时有值。
    """

    operation: str
    command_id: str
    ok: bool
    snapshot: Mapping[str, Any] | None = None
    error: str | None = None
    #: 命令发出前会话是否还活着（用于区分「发不出」与「发了被拒」）
    session_alive: bool = True
    extra: dict[str, Any] = field(default_factory=dict)

    # ---- 供页面与测试直接读的投影 ----

    def value(self, key: str, default: Any = None) -> Any:
        if isinstance(self.snapshot, Mapping):
            return self.snapshot.get(key, default)
        return default

    def status(self) -> str | None:
        """会话状态（`idle`/`error`/…）；被拒时 `None`。"""
        value = self.value("status")
        return str(value) if isinstance(value, str) else None

    def pending(self) -> list[str]:
        """待执行事项的 `eventId` 列表（按端口顺序）。"""
        raw = self.value("pending")
        if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
            return []
        return [str(one.get("eventId")) for one in raw
                if isinstance(one, Mapping) and one.get("eventId")]

    def executed(self) -> list[dict[str, Any]]:
        """本次真的执行了哪些事项（`status`/`breakpoints` 为空）。"""
        raw = self.value("trace")
        if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
            return []
        return [dict(one) for one in raw if isinstance(one, Mapping)]

    def regions(self) -> Mapping[str, Any]:
        raw = self.value("regions")
        return raw if isinstance(raw, Mapping) else {}

    def cards(self) -> Mapping[str, Any]:
        raw = self.value("cards")
        return raw if isinstance(raw, Mapping) else {}


class DebugSession:
    """驱动**同一个** `RegionEventSessionManager` 会话。

    `manager` 必须与建会话时同一个实例 —— 会话存在 manager 的 `sessions` 表里，
    换一个 manager 就找不到 `sessionId`。
    """

    def __init__(self, manager, session_id: str, *,
                 opener: Callable[[], Any] | None = None,
                 label: str = "", generation: str | None = None,
                 identity: Mapping[str, Any] | None = None) -> None:
        if not isinstance(session_id, str) or session_id == "":
            raise ValueError("DebugSession 需要非空 sessionId")
        self.manager = manager
        self.session_id = session_id
        self.opener = opener
        self.label = label
        self.generation = generation
        self.identity = dict(identity or {})
        self.closed = False
        self._sequence = 0
        #: 最近一条命令（页面显示"上一步做了什么"）
        self.last: CommandResult | None = None
        #: 已设断点（事件 id），按端口真实回执同步
        self.breakpoints: tuple[str, ...] = ()

    # ---- 基础 ----

    def next_command_id(self) -> str:
        """**每次**都新；同 id 同内容虽可命中缓存，但语义上不是同一条命令。"""
        self._sequence += 1
        prefix = self.label or "debug"
        return f"{prefix}-cmd-{self._sequence}"

    def send(self, operation: str, args: Mapping[str, Any] | None = None
             ) -> CommandResult:
        """发一条命令；**不因失败清掉会话**。"""
        command_id = self.next_command_id()
        if operation not in OPERATIONS:
            result = CommandResult(
                operation=operation, command_id=command_id, ok=False,
                error=f"不支持的调试操作 {operation!r}",
                session_alive=not self.closed)
            self.last = result
            return result
        if self.closed or not self.session_id:
            result = CommandResult(
                operation=operation, command_id=command_id, ok=False,
                error="会话已关闭，请重新开局", session_alive=False)
            self.last = result
            return result
        reply = self.manager.command(self.session_id, command_id, operation,
                                     dict(args or {}))
        ok = bool(isinstance(reply, Mapping) and reply.get("ok"))
        error = None
        if not ok:
            raw = reply.get("error") if isinstance(reply, Mapping) else reply
            error = str(raw) if raw is not None else "命令被拒"
        result = CommandResult(
            operation=operation, command_id=command_id, ok=ok,
            snapshot=(reply if isinstance(reply, Mapping) else None),
            error=error, session_alive=True)
        if ok and operation == "breakpoints":
            self.breakpoints = tuple(
                str(one) for one in (args or {}).get("breakpoints") or ())
        self.last = result
        return result

    # ---- 五个作者动作 ----

    def status(self) -> CommandResult:
        """**只读**查看：不执行任何事项，会话状态原样保留。"""
        return self.send("status")

    def step(self) -> CommandResult:
        """单步：执行**一条**事项。"""
        return self.send("step")

    def run(self) -> CommandResult:
        """继续：执行到断点或队列走完。"""
        return self.send("run")

    def set_breakpoints(self, event_ids: Sequence[str]) -> CommandResult:
        """设断点（事件 id）。传 `[]` 是**清空**，不是"不提供"。"""
        wanted = [str(one) for one in event_ids]
        return self.send("breakpoints", {"breakpoints": wanted})

    def close(self) -> CommandResult:
        """关闭会话；成功后 `sessionId` 作废，再发命令在本地就被拒。"""
        result = self.send("close")
        if result.ok:
            self.closed = True
        return result

    def restart(self) -> CommandResult:
        """重开：关掉当前会话并用**同一份作者输入**重新开局。

        需要窗口注入 `opener`（复用 `compile_and_start` 的真实路径）。
        重开失败时**保留原会话**——不把作者从能用的调试状态里踢出去。
        """
        command_id = self.next_command_id()
        if self.opener is None:
            result = CommandResult(
                operation="restart", command_id=command_id, ok=False,
                error="没有可用的开局入口，无法重开", session_alive=not self.closed)
            self.last = result
            return result
        previous = self.session_id
        previous_closed = self.closed
        # 先建并校验新会话；失败时旧会话原样保留（不关闭、不改 sessionId、断点与队列）
        attempt = self.opener()
        opened = getattr(attempt, "session", None)
        ok = bool(getattr(attempt, "ok", False)) and isinstance(opened, Mapping)
        if not ok:
            error = "重开被拒"
            problems = getattr(attempt, "diagnostics", None) or ()
            if problems:
                first = problems[0]
                if isinstance(first, Mapping) and first.get("message"):
                    error = str(first["message"])
            result = CommandResult(
                operation="restart", command_id=command_id, ok=False,
                snapshot=(dict(opened) if isinstance(opened, Mapping) else None),
                error=error, session_alive=not self.closed)
            self.last = result
            return result
        fresh = opened.get("sessionId")
        if not isinstance(fresh, str) or fresh == "":
            result = CommandResult(
                operation="restart", command_id=command_id, ok=False,
                error="重开回包里没有 sessionId", session_alive=not self.closed)
            self.last = result
            return result
        # 新会话已校验通过，才释放旧会话并更新绑定
        if previous and not previous_closed and previous != fresh:
            self.manager.command(previous, self.next_command_id(), "close", {})
        self.session_id = fresh
        self.closed = False
        self.breakpoints = ()
        self.generation = getattr(attempt, "generation", None) or self.generation
        result = CommandResult(
            operation="restart", command_id=command_id, ok=True,
            snapshot=dict(opened), session_alive=True,
            extra={"previousSessionId": previous})
        self.last = result
        return result

    # ---- 展示 ----

    def describe(self) -> str:
        """一行摘要，供窗口标题/状态栏。"""
        if self.closed:
            return "调试会话已关闭"
        return (f"会话 {self.session_id[:12]}｜代次 {self.generation or '—'}"
                f"｜断点 {len(self.breakpoints)} 个")
