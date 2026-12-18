"""M034：规则窗里的自动链调度组件。

三个写动作 + 一个只读查看，全部走 `tools/region_event_session.py` 的已签接口。

契约要点（从 manager 与 `region_scheduler` 源码读出，不是猜的）：

- `view_region_schedule(session_id)` —— **只读**。会话还没推进过时，它自己造一个
  **临时** `RegionSchedulerState` 只为出视图，**不写回会话**（所以"只读查看
  不建链"是接口本身保证的，本模块只要**不**去碰 `_schedule_state` 就行）。
- `schedule_command(session_id, command_id, operation)` —— **写命令**，
  `operation` 只能是 `advance` / `run` / `resume`（`SCHEDULE_WRITES`）：
  - `advance` 只走**一步**；`run` 一直推到 phase 不再是 `ready`；
  - `resume` 只在 `budget_pause` / `breakpoint` 下推进一步，
    `quiescent` 时直接回"没有待处理事项"（不报错），`error` 时回失败；
  - 会话必须是 `planSource == "author"`，否则 `command` 阶段拒绝。
- 回执带 `schedule`（`phase`/`stopReason`/`attempted`/`limit`/`segmentSeq`/
  `nextPosition`）与整份局面快照；`phase == "error"` 时 `ok` 为 **False**、
  `stage` 为 `runtime`、`error` 是停止原因。

本模块把这些如实分开显示：**暂停**（预算/断点）、**静止**、**错误**是三种不同
状态，不能都叫"停了"。
"""

from __future__ import annotations

from typing import Any, Callable, Mapping

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (QHBoxLayout, QLabel, QPlainTextEdit, QPushButton,
                               QVBoxLayout, QWidget)

__all__ = ["SchedulePanel", "SCHEDULE_ACTIONS"]

#: 与 `RegionEventSessionManager.SCHEDULE_WRITES` 对齐的三个写动作。
SCHEDULE_ACTIONS = ("advance", "run", "resume")

#: 相位的中文说法（显示用；不改变接口语义）。
PHASE_LABELS = {
    "ready": "可推进",
    "budget_pause": "预算暂停",
    "breakpoint": "断点暂停",
    "response": "等待玩家，请打开「处理响应」",
    "quiescent": "静止（没有待处理事项）",
    "error": "错误",
}


class SchedulePanel(QWidget):
    """自动链调度面板。

    与其它调试面板解耦：只收 `bind(manager, session_id, next_command_id)`。
    """

    changed = Signal()

    def __init__(self, parent=None, notify: Callable[[str, bool], None] | None
                 = None) -> None:
        super().__init__(parent)
        self._manager = None
        self._session_id = ""
        self._next_command_id: Callable[[], str] | None = None
        self._notify = notify
        #: 最近一次回执（只读查看也会写，供宿主/测试核）
        self.last_result: Mapping[str, Any] | None = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        # ---- 只读查看 ----
        view_row = QHBoxLayout()
        self.view_button = QPushButton("查看调度")
        self.view_button.setToolTip(
            "只读查看当前调度状态；不会建立链路、不推进。")
        self.view_button.clicked.connect(lambda: self.view_schedule())
        view_row.addWidget(self.view_button)
        view_row.addStretch(1)
        outer.addLayout(view_row)

        # ---- 三个写动作 ----
        action_row = QHBoxLayout()
        self.advance_button = QPushButton("走一步")
        self.advance_button.setToolTip("只推进一段（advance）。")
        self.advance_button.clicked.connect(lambda: self.advance())
        action_row.addWidget(self.advance_button)

        self.run_button = QPushButton("运行到暂停")
        self.run_button.setToolTip("一直推进到暂停、静止或出错（run）。")
        self.run_button.clicked.connect(lambda: self.run())
        action_row.addWidget(self.run_button)

        self.resume_button = QPushButton("恢复")
        self.resume_button.setToolTip(
            "从预算/断点暂停处继续（resume）；静止时只提示没有待处理事项。")
        self.resume_button.clicked.connect(lambda: self.resume())
        action_row.addWidget(self.resume_button)
        action_row.addStretch(1)
        outer.addLayout(action_row)

        # ---- 显示 ----
        self.detail_view = QPlainTextEdit()
        self.detail_view.setReadOnly(True)
        self.detail_view.setMaximumHeight(180)
        self.detail_view.setPlaceholderText(
            "查看/走一步/运行/恢复的结果在这里显示："
            "相位是暂停、静止还是错误，以及最新一条调度记录。")
        outer.addWidget(self.detail_view)

        self.label = QLabel("未绑定会话")
        self.label.setWordWrap(True)
        outer.addWidget(self.label)

        self.bind(None, "", None)

    # ---- 绑定 ----

    def bind(self, manager, session_id: str,
             next_command_id: Callable[[], str] | None) -> None:
        """接一个真实会话；空绑定即禁用并清显示（换局不残留旧状态）。"""
        self._manager = manager if session_id else None
        self._session_id = str(session_id or "")
        self._next_command_id = next_command_id
        self._remember_revision()
        self.last_result = None
        self.detail_view.setPlainText("")
        bound = self._manager is not None
        for button in (self.view_button, self.advance_button, self.run_button,
                       self.resume_button):
            button.setEnabled(bound)
        self.label.setText(
            f"会话 {self._session_id[:14]}" if bound else "未绑定会话")

    @property
    def bound(self) -> bool:
        return self._manager is not None and bool(self._session_id)

    def _announce(self, text: str, error: bool = False) -> None:
        if self._notify is not None:
            self._notify(text, error)

    def _require(self) -> bool:
        if not self.bound or self._next_command_id is None:
            self.detail_view.setPlainText("未绑定会话：先编译并开局。")
            self._announce("未绑定会话", True)
            return False
        return True

    # ---- 四个作者动作 ----

    def view_schedule(self) -> bool:
        """**只读**查看调度状态（不建链、不推进）。"""
        if not self._require():
            return False
        # 注意：这里**只**调 view_region_schedule；绝不去碰 manager 的
        # 内部 `_schedule_state`，否则"只读"就不成立了。
        reply = self._manager.view_region_schedule(self._session_id)
        return self._show(reply, "查看调度")

    def advance(self) -> bool:
        return self._write("advance", "走一步")

    def run(self) -> bool:
        return self._write("run", "运行到暂停")

    def resume(self) -> bool:
        return self._write("resume", "恢复")

    def _remember_revision(self):
        session = getattr(self._manager, "sessions", {}).get(self._session_id)
        self._revision = getattr(getattr(session, "runtime", None), "revision", None)

    def _write(self, operation: str, what: str) -> bool:
        if not self._require():
            return False
        command_id = self._next_command_id()
        session = getattr(self._manager, "sessions", {}).get(self._session_id)
        if operation == "advance" and getattr(session, "journal", None):
            reply = self._manager.advance_checkpoint(self._session_id, command_id, self._revision)
        else:
            reply = self._manager.schedule_command(
                self._session_id, command_id, operation)
        return self._show(reply, what, command_id=command_id)

    # ---- 显示 ----

    def _show(self, reply, what: str, *,
              command_id: str | None = None) -> bool:
        if not isinstance(reply, Mapping):
            self.detail_view.setPlainText(f"{what}：没有回执")
            self._announce(f"{what}没有回执", True)
            return False
        self.last_result = reply
        ok = bool(reply.get("ok"))
        lines = [f"动作：{what}" + (f"（{command_id}）" if command_id else "")]
        if not ok:
            error = reply.get("error")
            stage = reply.get("stage") or "—"
            message = (error.get("message") if isinstance(error, Mapping)
                       else error)
            lines.append(f"失败：{message or '—'}")
            lines.append(f"  阶段：{stage}")
            schedule = reply.get("schedule")
            if isinstance(schedule, Mapping):
                lines.extend(self._describe_schedule(schedule))
            self.detail_view.setPlainText("\n".join(lines))
            self._announce(f"{what}失败：{message or '—'}", True)
            return False

        schedule = reply.get("schedule")
        if isinstance(schedule, Mapping):
            lines.extend(self._describe_schedule(schedule))
        else:
            lines.append("（本回执没有调度视图）")
        # 「没有待处理事项」是正常结果，不是失败 —— 照实说
        message = reply.get("message")
        if message:
            lines.append(f"  说明：{message}")
        for one in reply.get("diagnostics") or []:
            lines.append("  · " + self._compact(one, 240))
        self.detail_view.setPlainText("\n".join(lines))
        self._remember_revision()
        self._announce(f"{what}完成")
        self.changed.emit()
        return True

    def _describe_schedule(self, schedule: Mapping[str, Any]) -> list[str]:
        """把相位说清楚：暂停有三种、静止一种、错误一种，不能混。"""
        phase = str(schedule.get("phase") or "—")
        label = PHASE_LABELS.get(phase, phase)
        lines = [f"  相位：{label}（{phase}）"]
        stop_reason = schedule.get("stopReason")
        if stop_reason:
            lines.append(f"  停止原因：{self._compact(stop_reason, 240)}")
        for key in ("chainId", "segmentSeq", "attempted", "limit"):
            if key in schedule:
                lines.append(f"  {key}：{schedule[key]}")
        attempted = schedule.get("attempted")
        limit = schedule.get("limit")
        if isinstance(attempted, int) and isinstance(limit, int) and limit > 0:
            lines.append(f"  进度：{attempted}/{limit}")
        next_position = schedule.get("nextPosition")
        if isinstance(next_position, Mapping):
            lines.append("  下一项：" + self._compact(next_position, 180))
        else:
            lines.append("  下一项：无")
        return lines

    @staticmethod
    def _compact(value: Any, limit: int = 200) -> str:
        text = str(value)
        return text if len(text) <= limit else text[:limit] + "…"
