"""M034：规则窗里的作者调试控制面板。

只做**展示与转发**：真正的命令都由 `debug_session.DebugSession` 发给
`RegionEventSessionManager`。面板不自己碰 manager，也不自己解析回包里的
业务字段（那样又会把"我以为的形状"写进界面）。

六个作者动作：单步、继续、断点、重开、关闭、只读查看。

断点输入用一行「事件 id」，逗号或空格分隔；**空行表示清空断点**
（端口契约里 `breakpoints: []` 才是清空，缺这个键会被拒）。
"""

from __future__ import annotations

from typing import Any, Callable, Mapping, Sequence

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (QComboBox, QHBoxLayout, QLabel, QLineEdit,
                               QPlainTextEdit, QPushButton, QVBoxLayout,
                               QWidget)

__all__ = ["DebugControlPanel"]


def _split_ids(text: str) -> list[str]:
    """把「事件 id」一行拆成列表；支持逗号、中文逗号、空格。"""
    cleaned = text.replace("，", ",").replace("、", ",")
    parts: list[str] = []
    for chunk in cleaned.replace("\t", " ").split(","):
        for token in chunk.split():
            token = token.strip()
            if token:
                parts.append(token)
    return parts


def _event_ids_in(value: Any,
                  keys: tuple[str, ...] = ("pending", "items", "queued",
                                           "records", "executed")
                  ) -> list[str]:
    """从队列 / 执行记录里捞出 `eventId`（主记录用）。

    C488：`queue.pending` / `queued` 放的是**事项 ID**、`queue.items` 还含历史，
    所以调用方可以用 `keys` 收窄要下钻的字段；`keys=("eventId",)` 表示
    **只认每项自己的 `eventId`**，不再往下递归找别的列表。
    """
    found: list[str] = []
    if value is None:
        return found
    if isinstance(value, str):
        return [value] if value else found
    if isinstance(value, Mapping):
        direct = value.get("eventId")
        if isinstance(direct, str) and direct:
            found.append(direct)
        for key in keys:
            if key == "eventId":
                continue
            inner = value.get(key)
            if inner is not None and inner is not value:
                found.extend(_event_ids_in(inner, keys))
        return list(dict.fromkeys(found))
    if isinstance(value, (list, tuple)):
        for one in value:
            found.extend(_event_ids_in(one, keys))
    return list(dict.fromkeys(found))


class DebugControlPanel(QWidget):
    """调试控制面板。

    `notify` 供宿主窗口显示一行状态；不传则只更新自己的标签。
    """

    #: 面板自己需要重绘时发（宿主据此刷新它的调试区）
    changed = Signal()

    def __init__(self, parent=None, notify: Callable[[str, bool], None] | None
                 = None) -> None:
        super().__init__(parent)
        self._session = None
        self._notify = notify

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        # ---- 第一行：执行类按钮 ----
        execute_row = QHBoxLayout()
        self.step_button = QPushButton("单步")
        self.step_button.setToolTip("执行队列里的下一条事项。")
        self.step_button.clicked.connect(lambda: self.step())
        execute_row.addWidget(self.step_button)

        self.run_button = QPushButton("继续")
        self.run_button.setToolTip("执行到下一个断点，或队列走完。")
        self.run_button.clicked.connect(lambda: self.run())
        execute_row.addWidget(self.run_button)

        self.status_button = QPushButton("只读查看")
        self.status_button.setToolTip("只读刷新：不执行任何事项，保留当前状态。")
        self.status_button.clicked.connect(lambda: self.refresh())
        execute_row.addWidget(self.status_button)

        execute_row.addStretch(1)
        outer.addLayout(execute_row)

        # ---- 第二行：断点 ----
        breakpoint_row = QHBoxLayout()
        breakpoint_row.addWidget(QLabel("断点事件"))
        self.breakpoint_edit = QLineEdit()
        self.breakpoint_edit.setMinimumWidth(150)
        self.breakpoint_edit.setPlaceholderText("事件 id，留空表示清空")
        self.breakpoint_edit.setToolTip(
            "逗号或空格分隔的事件 id；留空后点「设断点」即清空全部断点。")
        breakpoint_row.addWidget(self.breakpoint_edit)
        self.breakpoint_button = QPushButton("设断点")
        self.breakpoint_button.setToolTip("把这一行事件 id 设为断点（留空即清空）。")
        self.breakpoint_button.clicked.connect(lambda: self.apply_breakpoints())
        breakpoint_row.addWidget(self.breakpoint_button)
        breakpoint_row.addStretch(1)
        outer.addLayout(breakpoint_row)

        # ---- 第三行：会话类按钮 ----
        lifecycle_row = QHBoxLayout()
        self.restart_button = QPushButton("重开")
        self.restart_button.setToolTip("用同一份作者输入重新开局；失败保留原会话。")
        self.restart_button.clicked.connect(lambda: self.restart())
        lifecycle_row.addWidget(self.restart_button)

        self.close_button = QPushButton("关闭会话")
        self.close_button.setToolTip("关闭这条调试会话；之后需重新开局。")
        self.close_button.clicked.connect(lambda: self.close_session())
        lifecycle_row.addWidget(self.close_button)

        lifecycle_row.addStretch(1)
        outer.addLayout(lifecycle_row)

        # ---- 回包展示 ----
        self.trace_view = QPlainTextEdit()
        self.trace_view.setReadOnly(True)
        self.trace_view.setMaximumHeight(150)
        self.trace_view.setPlaceholderText(
            "单步/继续后在这里显示：本次执行了哪些事项、当前状态、仍待执行、"
            "区域与牌的**实际值**。")
        outer.addWidget(self.trace_view)

        self.label = QLabel("尚未开局")
        self.label.setWordWrap(True)
        outer.addWidget(self.label)

        # ---- M034-PREVIEW：三项**只读**预览 ----
        # 预览走 `manager.preview_*`，**不经** `command`：不占单步的幂等缓存，
        # 不消耗待办，不动断点/记录/revision。所以这一行与上面三行分开，
        # 免得读者以为它也会推进会话。
        preview_row = QHBoxLayout()
        preview_row.addWidget(QLabel("预览事件"))
        self.preview_event_box = QComboBox()
        self.preview_event_box.setEditable(True)
        self.preview_event_box.setMinimumWidth(140)
        self.preview_event_box.setToolTip(
            "资格预览用的事件 id：可从下拉里选本局已知事件，也可直接输入。")
        preview_row.addWidget(self.preview_event_box)

        self.preview_condition_button = QPushButton("资格预览")
        self.preview_condition_button.setToolTip(
            "只读查看该事件在当前对局状态下是否具备资格；不执行、不推进。")
        self.preview_condition_button.clicked.connect(
            lambda: self.preview_condition())
        preview_row.addWidget(self.preview_condition_button)

        self.preview_records_button = QPushButton("记录匹配")
        self.preview_records_button.setToolTip(
            "只读按本局已有记录匹配一次发生订阅；不执行、不推进。")
        self.preview_records_button.clicked.connect(
            lambda: self.preview_records())
        preview_row.addWidget(self.preview_records_button)

        self.preview_batch_button = QPushButton("条件批次")
        self.preview_batch_button.setToolTip(
            "只读算同一检查点上的批次条件结果；不执行、不推进。")
        self.preview_batch_button.clicked.connect(lambda: self.preview_batch())
        preview_row.addWidget(self.preview_batch_button)

        preview_row.addStretch(1)
        outer.addLayout(preview_row)

        self.preview_view = QPlainTextEdit()
        self.preview_view.setReadOnly(True)
        self.preview_view.setMaximumHeight(150)
        self.preview_view.setPlaceholderText(
            "资格/匹配/批次预览结果在这里显示。三项都只读："
            "不消耗待办、不改变断点与记录。")
        outer.addWidget(self.preview_view)

        # ---- C486：装入已签的检查点与调度组件 ----
        # 两个子面板**共用本面板这一条会话**的 manager / sessionId /
        # next_command_id（`bind` 里一起下发）。它们各自管自己的按钮与显示，
        # 这里只负责"跟着会话一起变得可用/不可用"。
        from .debug_checkpoint import CheckpointPanel
        from .debug_schedule import SchedulePanel

        self.checkpoint_title = QLabel("资格冻结检查点")
        self.checkpoint_title.setStyleSheet("color:#444;")
        outer.addWidget(self.checkpoint_title)
        self.checkpoint_panel = CheckpointPanel(notify=self._announce)
        self.checkpoint_panel.changed.connect(
            lambda: self._on_child_changed("checkpoint"))
        outer.addWidget(self.checkpoint_panel)

        self.schedule_title = QLabel("自动链调度")
        self.schedule_title.setStyleSheet("color:#444;")
        outer.addWidget(self.schedule_title)
        self.schedule_panel = SchedulePanel(notify=self._announce)
        self.schedule_panel.changed.connect(
            lambda: self._on_child_changed("schedule"))
        outer.addWidget(self.schedule_panel)

        self.bind(None)

    # ---- 绑定 ----

    def bind(self, session) -> None:
        """接一条 `DebugSession`（或 `None` 表示没有可用会话）。

        重新绑定时**清掉上一次的预览结果**：旧会话的资格/匹配/批次结论
        对新会话没有意义，留着会被读成"这一局的结果"。

        C486：检查点与调度两个子面板也在这里**一起重绑** —— 三个面板必须指向
        **同一条**会话（同一个 manager、同一个 sessionId、同一个命令号生成器），
        否则冻结/裁决/调度会打到另一局上去。
        """
        self._session = session
        self._sync_enabled()
        self.preview_view.setPlainText("")
        self._bind_children(session)
        if session is None:
            self.label.setText("尚未开局")
            self.trace_view.setPlainText("")
            self.preview_event_box.clear()
        else:
            self.label.setText(getattr(session, "describe", lambda: "")())
            self.breakpoint_edit.setText(", ".join(session.breakpoints))
            self._refresh_preview_events()

    def _bind_children(self, session) -> None:
        """把检查点与调度面板指到**同一条**会话（无会话时解绑）。"""
        if session is None or getattr(session, "closed", False):
            self.checkpoint_panel.bind(None, "", None)
            self.schedule_panel.bind(None, "", None)
            return
        manager = getattr(session, "manager", None)
        session_id = getattr(session, "session_id", "")
        next_id = getattr(session, "next_command_id", None)
        self.checkpoint_panel.bind(manager, session_id, next_id)
        self.schedule_panel.bind(manager, session_id, next_id)

    @property
    def session(self):
        return self._session

    def _sync_enabled(self) -> None:
        alive = self._session is not None and not getattr(
            self._session, "closed", True)
        for button in (self.step_button, self.run_button, self.status_button,
                       self.breakpoint_button, self.restart_button):
            button.setEnabled(self._session is not None)
        # 预览是只读的，但**会话关掉就没有可读的状态**，一并禁用
        for button in (self.preview_condition_button,
                       self.preview_records_button,
                       self.preview_batch_button):
            button.setEnabled(alive)
        self.preview_event_box.setEnabled(alive)
        self.close_button.setEnabled(alive)

    def _refresh_preview_events(self) -> None:
        """把**本局已知的事件 id** 填进下拉框，保留作者已输入的值。

        数据来源只用绑定里的会话：最近一次回包的**待执行**与**已执行**事项，
        加上当前断点列表。本片不读工程文档（`rules_window` 的接线另派），
        所以下拉是"已知候选 + 可手填"，**不是**完整事件表 —— 这一点写清楚，
        免得作者以为下拉里没有就等于工程里没有。
        """
        session = self._session
        if session is None:
            return
        current = self.preview_event_box.currentText()
        known: list[str] = list(getattr(session, "breakpoints", ()) or ())
        last = getattr(session, "last", None)
        if last is not None:
            if hasattr(last, "pending"):
                known.extend(last.pending())
            if hasattr(last, "executed"):
                known.extend(one.get("eventId") for one in last.executed()
                             if isinstance(one, Mapping))
        ordered: list[str] = []
        for one in known:
            if one and one not in ordered:
                ordered.append(str(one))
        self.preview_event_box.blockSignals(True)
        try:
            self.preview_event_box.clear()
            self.preview_event_box.addItems(ordered)
            self.preview_event_box.setCurrentText(current or "")
        finally:
            self.preview_event_box.blockSignals(False)

    def _preview_event_id(self) -> str:
        return (self.preview_event_box.currentText() or "").strip()

    def _show_preview(self, response, what: str) -> bool:
        """把一条预览回包渲染出来。

        **`ok` 只表示"这次请求完成了"**，不表示"条件成立/匹配成立/全批通过"。
        所以这里把请求成败与业务结论**分开写**，不含糊成一句"成功"。
        """
        if not isinstance(response, Mapping):
            self.preview_view.setPlainText(f"{what}没有回执")
            self._announce(f"{what}没有回执", True)
            return False
        done = bool(response.get("ok"))
        lines = [f"预览：{what}"]
        if not done:
            failure = response.get("error") or {}
            stage = (failure.get("stage") if isinstance(failure, Mapping)
                     else None)
            message = (failure.get("message") if isinstance(failure, Mapping)
                       else failure)
            lines.append(f"请求被拒（阶段 {stage or '—'}）：{message or '—'}")
            self.preview_view.setPlainText("\n".join(lines))
            self._announce(f"{what}被拒：{message or '—'}", True)
            return False
        lines.append(f"请求完成（不是'条件成立'）：来源 {response.get('source')}")
        for key in ("sessionId", "eventId", "revision", "recordCount",
                    "hasErrors"):
            if key in response:
                lines.append(f"  {key}：{response[key]}")
        for key in ("outcome", "report", "batch"):
            if key in response:
                lines.append(f"  {key}：{self._compact(response[key], 600)}")
        problems = response.get("diagnostics") or []
        if problems:
            lines.append(f"  诊断（{len(problems)} 条）：")
            for one in problems:
                lines.append("    · " + self._compact(one, 300))
        self.preview_view.setPlainText("\n".join(lines))
        self._announce(f"{what}完成（只读，未推进会话）")
        self.changed.emit()
        return True

    def preview_condition(self) -> bool:
        """资格预览：`manager.preview_session_condition(session_id, eventId)`。"""
        session = self._require()
        if session is None:
            return False
        event_id = self._preview_event_id()
        if not event_id:
            self.preview_view.setPlainText(
                "资格预览需要事件 id：请在下拉里选一个，或直接输入。")
            self._announce("资格预览需要事件 id", True)
            return False
        response = session.manager.preview_session_condition(
            session.session_id, event_id)
        return self._show_preview(response, f"资格（{event_id}）")

    def preview_records(self) -> bool:
        """记录匹配：`manager.preview_record_matches(session_id)`。"""
        session = self._require()
        if session is None:
            return False
        response = session.manager.preview_record_matches(session.session_id)
        return self._show_preview(response, "记录匹配")

    def preview_batch(self) -> bool:
        """条件批次：`manager.preview_condition_batch(session_id)`。"""
        session = self._require()
        if session is None:
            return False
        response = session.manager.preview_condition_batch(session.session_id)
        return self._show_preview(response, "条件批次")


    def _announce(self, text: str, error: bool = False) -> None:
        if self._notify is not None:
            self._notify(text, error)

    # ---- 作者动作 ----

    def _require(self):
        if self._session is None:
            self._announce("先编译并开局，再用单步/继续。", True)
            return None
        return self._session

    def step(self) -> bool:
        session = self._require()
        if session is None:
            return False
        return self._report(session.step(), "单步")

    def run(self) -> bool:
        session = self._require()
        if session is None:
            return False
        return self._report(session.run(), "继续")

    def refresh(self) -> bool:
        session = self._require()
        if session is None:
            return False
        return self._report(session.status(), "只读查看")

    def apply_breakpoints(self) -> bool:
        session = self._require()
        if session is None:
            return False
        wanted = _split_ids(self.breakpoint_edit.text())
        result = session.set_breakpoints(wanted)
        shown = ("、".join(wanted) + " ") if wanted else "（已清空）"
        return self._report(result, f"断点 {shown}")

    def restart(self) -> bool:
        """重开：成功后**清掉旧预览**并刷新事件候选；失败且旧局可用时保留。

        C482：旧实现成功后只更新断点输入框，`trace_view` 里仍是上一局的回包，
        作者会以为预览结果属于新局。
        """
        session = self._require()
        if session is None:
            return False
        ok = self._report(session.restart(), "重开")
        if ok:
            self.breakpoint_edit.setText(", ".join(session.breakpoints))
            # 与 `bind` 一致：旧预览必须清掉，否则会拿上一局的编号/结果冒充新局。
            self.trace_view.clear()
            self.preview_view.clear()
            self._refresh_preview_events()
            # C486：重开换了会话编号，检查点/调度必须**重绑到新局**，
            # 否则会拿着旧编号去冻结/裁决（旧编号在新局本就查不到）。
            self._bind_children(session)
            self.label.setText(getattr(session, "describe", lambda: "")())
        # 失败时 `_report` 已经把「会话保持原状态」写进 `trace_view`；
        # 旧局仍可用就**保留**它，不清预览、不动候选、**不重绑**子面板。
        return ok

    def close_session(self) -> bool:
        session = self._require()
        if session is None:
            return False
        ok = self._report(session.close(), "关闭会话")
        if ok:
            # C486：会话关掉后检查点/调度一并禁用（它们读的是同一条会话）。
            self._bind_children(None)
            self._sync_enabled()
        return ok

    # ---- 回包展示 ----

    def _report(self, result, what: str) -> bool:
        """把一条 `CommandResult` 变成人可读的一屏。"""
        if result is None:
            self._announce(f"{what}没有回执", True)
            return False
        if not result.ok:
            self.trace_view.setPlainText(
                f"{what}失败：{result.error or '被拒'}\n"
                + ("会话保持原状态，可继续查看或重开。"
                   if result.session_alive else "会话已不可用，请重新开局。"))
            self._announce(f"{what}失败：{result.error or '被拒'}", True)
            self._sync_enabled()
            self.changed.emit()
            return False
        self.trace_view.setPlainText(self.describe(result))
        self.label.setText(
            getattr(self._session, "describe", lambda: "")()
            if self._session is not None else "")
        self._sync_enabled()
        self._announce(f"{what}完成：{self._summary(result)}")
        self.changed.emit()
        return True

    def _on_child_changed(self, source: str) -> None:
        """C487：子面板写完东西后，**主执行记录也要更新**。

        旧实现把子面板的 `changed` 直接转发出去，主记录只在 `_report` 里写，
        于是「裁决把 ev2 入了队」「调度恢复推进了版本」在主记录上看不到。
        这里按来源读子面板的 `last_result` 更新主记录，然后再发一次原通知。
        """
        reply = None
        if source == "checkpoint":
            reply = getattr(self.checkpoint_panel, "last_result", None)
        elif source == "schedule":
            reply = getattr(self.schedule_panel, "last_result", None)
        lines = self._child_record_lines(source, reply)
        if lines:
            self.trace_view.setPlainText("\n".join(lines))
            if self._session is not None:
                self.label.setText(
                    getattr(self._session, "describe", lambda: "")())
        self.changed.emit()

    def _child_record_lines(self, source: str,
                            reply: Any) -> list[str] | None:
        """按子面板回包的**形状**判断该写什么；只读查看一律不动主记录。"""
        if not isinstance(reply, Mapping) or not reply.get("ok"):
            return None
        if source == "checkpoint":
            arbitration = reply.get("arbitration")
            if not isinstance(arbitration, Mapping):
                # 冻结/列出/查看没有裁决视图 —— 不动主记录
                return None
            return self._checkpoint_record(arbitration, reply)
        # C488：真实 `view_region_schedule` 只有 ok/protocolVersion/schedule，
        # **没有**写回执才有的顶层 `revision` 与 `traceAll`。查看直接不动主记录，
        # 子面板自己照常显示。
        if reply.get("traceAll") is None and reply.get("revision") is None:
            return None
        schedule = reply.get("schedule")
        if not isinstance(schedule, Mapping):
            return None
        return self._schedule_record(schedule, reply)

    def _host_session_key(self) -> str:
        """当前绑定会话的标识；换局时用它把累计位置清零。"""
        session = self._session
        return str(getattr(session, "session_id", "") or "")

    def _pending_event_ids(self) -> list[str]:
        """C488/C490：从**真实 pending** 读待执行的事件名。

        裁决回包里的 `queue.pending` / `queued` 是**事项 ID**（`ev-1-cand-1` 之类），
        `queue.items` 还含历史，都不能当事件名用。这里用一个**独立只读请求号**
        问一次 `status`，不占共享写序号、不改 `session.last`。

        C490：请求号**每次都要新的** —— 管理器按「同局 + 同请求号」重放首个断点状态，
        固定用 `host-pending-readonly` 会一直拿到第一次的结果（首次恢复后待办仍显示 ev1）。
        """
        import uuid

        manager = getattr(self.checkpoint_panel, "_manager", None)
        session_id = getattr(self.checkpoint_panel, "_session_id", None)
        if manager is None or not session_id:
            manager = getattr(self.schedule_panel, "_manager", None)
            session_id = getattr(self.schedule_panel, "_session_id", None)
        if manager is None or not session_id:
            return []
        held = self._host_session_key()
        if held and held != str(session_id):
            return []
        reply = manager.command(str(session_id),
                                f"host-pending-{uuid.uuid4().hex}",
                                "status", {})
        if not isinstance(reply, Mapping) or not reply.get("ok"):
            return []
        return _event_ids_in(reply.get("pending"), keys=("eventId",))

    def _checkpoint_record(self, arbitration: Mapping[str, Any],
                           reply: Mapping[str, Any]) -> list[str]:
        """裁决后的主记录：**获选入队**与**待执行**分开写。"""
        picked: list[str] = []
        items = arbitration.get("items")
        if isinstance(items, list):
            for one in items:
                if not isinstance(one, Mapping):
                    continue
                if one.get("status") != "picked":
                    continue
                key = one.get("key") if isinstance(one.get("key"), Mapping) else {}
                event_id = key.get("eventId")
                if event_id:
                    picked.append(str(event_id))
        pending = self._pending_event_ids()
        lines = ["动作：裁决（检查点）"]
        if picked:
            lines.append("  获选入队：" + "、".join(dict.fromkeys(picked)))
        if pending:
            lines.append("  待执行：" + "、".join(dict.fromkeys(pending)))
        else:
            lines.append("  待执行：（空）")
        executed = _event_ids_in(reply.get("executed"), keys=("eventId",))
        if executed:
            lines.append("  已执行：" + "、".join(dict.fromkeys(executed)))
        status = self._session_status()
        if status:
            lines.append(f"  状态：{status}")
        return lines

    def _schedule_record(self, schedule: Mapping[str, Any],
                         reply: Mapping[str, Any]) -> list[str]:
        """调度写入后的主记录：只渲染**本次命令新增**的尝试。

        `traceAll` 按序累计、`regionCommitRecords` 也含历史，所以三组不能拼接，
        也不能仅凭事件名或版本相等推断。这里按会话记下已处理到的 `traceAll` 长度，
        只取之后新增的部分；换局由 `_host_session_key()` 变化触发清零。
        """
        revision = reply.get("revision")
        if not isinstance(revision, int):
            revision = schedule.get("revision")
        phase = schedule.get("phase") or reply.get("phase")

        session_key = self._host_session_key()
        if getattr(self, "_host_trace_session", None) != session_key:
            self._host_trace_seen = 0
            self._host_trace_session = session_key
        seen = getattr(self, "_host_trace_seen", 0)

        executed = _event_ids_in(reply.get("trace"), keys=("eventId",))
        cumulative = reply.get("traceAll")
        if not executed and isinstance(cumulative, list):
            executed = _event_ids_in(cumulative[seen:], keys=("eventId",))
        if isinstance(cumulative, list):
            self._host_trace_seen = len(cumulative)
        executed = list(dict.fromkeys(executed))

        lines = ["动作：调度" + (f"（{phase}）" if phase else "")]
        if isinstance(revision, int):
            lines.append(f"  revision：{revision}")
        if executed:
            lines.append("  本次执行：" + "、".join(executed))
        elif phase in ("budget_pause", "breakpoint"):
            lines.append("  本次执行：（暂停，未推进）")
        else:
            lines.append("  本次执行：（无）")
        breakpoints = schedule.get("breakpoints")
        if isinstance(breakpoints, list) and breakpoints:
            lines.append("  断点：" + "、".join(str(one) for one in breakpoints))
        # C490：**优先用写回包顶层的 `pending`** —— 它就是这次写操作之后的队列，
        # 空列表**直接表示空**，不要再发一次 status 去猜（那还会替换 last_command）。
        receipt_pending = reply.get("pending")
        if isinstance(receipt_pending, list):
            pending = _event_ids_in(receipt_pending, keys=("eventId",))
        else:
            pending = self._pending_event_ids()
        if pending:
            lines.append("  待执行：" + "、".join(dict.fromkeys(pending)))
        else:
            lines.append("  待执行：（空）")
        status = self._session_status()
        if status:
            lines.append(f"  状态：{status}")
        return lines

    def _session_status(self) -> str:
        session = self._session
        if session is None:
            return ""
        last = getattr(session, "last", None)
        if last is not None and hasattr(last, "status"):
            try:
                return str(last.status() or "")
            except (TypeError, AttributeError):
                return ""
        return ""

    def _summary(self, result) -> str:
        # `close` 的回执是短回执（只有 `closed`），没有 `status`/`pending`
        if result.operation == "close":
            return "会话已关闭，需重新开局"
        if result.operation == "restart":
            return f"已重开，状态 {result.status() or '—'}"
        executed = [one.get("eventId") for one in result.executed()
                    if one.get("eventId")]
        pieces = [f"状态 {result.status() or '—'}"]
        if executed:
            pieces.append("执行 " + "、".join(str(one) for one in executed))
        else:
            pieces.append("未执行事项")
        pending = result.pending()
        pieces.append("待执行 " + ("、".join(pending) if pending else "空"))
        return "；".join(pieces)

    def describe(self, result) -> str:
        """一屏回包：动作、状态、本次执行、仍待执行、区域、牌。"""
        lines: list[str] = []
        lines.append(f"动作：{result.operation}（{result.command_id}）")
        if result.ok:
            lines.append(f"状态：{result.status() or '—'}")
            factors = {
                "sessionId": result.value("sessionId"),
                "matchId": result.value("matchId"),
                "flowStates": result.value("flowStates"),
                "revision": result.value("revision"),
                "active": result.value("active"),
            }
            for key, value in factors.items():
                if value is not None:
                    lines.append(f"{key}：{value}")
        else:
            lines.append(f"被拒：{result.error or '—'}")
        executed = result.executed()
        if executed:
            lines.append("本次执行：")
            for one in executed:
                lines.append("  · " + self._describe_item(one))
        else:
            lines.append("本次执行：无（只读查看或停在断点前）")
        pending = result.pending()
        lines.append("仍待执行：" + ("、".join(pending) if pending else "空"))
        regions = result.regions()
        if regions:
            lines.append("区域：")
            for name, value in regions.items():
                lines.append(f"  · {name}：{self._compact(value)}")
        cards = result.cards()
        if cards:
            lines.append("牌：")
            for name, value in cards.items():
                lines.append(f"  · {name}：{self._compact(value)}")
        return "\n".join(lines)

    @staticmethod
    def _describe_item(item: Mapping[str, Any]) -> str:
        event = item.get("eventId") or item.get("id") or "?"
        extra = [f"{key}={item[key]}" for key in ("exit", "sourceEventId",
                                                  "committed")
                 if key in item]
        return str(event) + (f"（{', '.join(extra)}）" if extra else "")

    @staticmethod
    def _compact(value: Any, limit: int = 160) -> str:
        text = str(value)
        return text if len(text) <= limit else text[:limit] + "…"
