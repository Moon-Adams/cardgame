"""Qt configuration and live inspection for response windows."""
from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass
import json

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog, QHBoxLayout, QLineEdit, QListWidget, QListWidgetItem, QPlainTextEdit,
    QSizePolicy, QVBoxLayout, QWidget,
)

from rules_v1.compiler.response_windows import deadline_ids

from .card_ui import style_dialog
from .host_fields_dialog import _buttons, _choices, _notice, _number, _options, _scroll_form
from .host_rules import supported
from .input_dialog import _button, _live_session
from .response_rules import (
    EXITS, OUTCOMES, ResponseEdit, apply_response_rule, child_flows, player_ids,
    response_events, response_rules, root_events,
)


_ITEM_ID = Qt.ItemDataRole.UserRole
_TIMINGS = {"before": "原事件开始前", "after": "原事件完成后"}
_MODES = {"all": "收齐全员", "first": "首份提交即收齐", "fixed-count": "收到指定份数"}


def _pick(combo, rows, selected=None, *, blank="请选择", keep_unavailable=False):
    values = [(blank, None), *rows]
    if keep_unavailable and selected is not None and all(selected != value for _, value in values):
        values.append((f"已失效 · {selected}", selected))
    _options(combo, values, selected)


def _ids(values):
    return [(value, value) for value in values]


def _event_choices(events):
    return [(f"{event['id']} · {event['binding']['state']}", event["id"]) for event in events]


class ResponseOptionRow(QWidget):
    def __init__(self, form, value):
        super().__init__()
        self.form = form
        self.event_choice = _choices({})
        self.event_choice.setAccessibleName("响应事件")
        self.sync_events(value.get("eventId"))
        self.priority = QLineEdit(str(value.get("priority", 0)))
        self.priority.setAccessibleName("优先级")
        self.priority.setMaximumWidth(92)
        self.outcome = _choices({})
        self.outcome.setAccessibleName("成功后的原事项")
        self._before_outcome = value.get("outcome", "resume")
        self.sync_timing()
        self.outcome.currentIndexChanged.connect(self._remember_outcome)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.event_choice, 2)
        layout.addWidget(self.priority)
        layout.addWidget(self.outcome, 1)
        _button(layout, "移除", lambda: form.remove_option(self))

    def sync_events(self, selected=None):
        events = response_events(self.form.project, self.form.child.currentData())
        _pick(self.event_choice, _event_choices(events), selected, keep_unavailable=True,
              blank="选择响应事件")

    def _remember_outcome(self):
        self._before_outcome = self.outcome.currentData()

    def sync_timing(self):
        before = self.form.timing.currentData() == "before"
        choices = [(label, key) for key, label in OUTCOMES.items()] if before else [("继续流程", "resume")]
        _options(self.outcome, choices, self._before_outcome if before else "resume")
        self.outcome.setEnabled(before)

    def value(self):
        return {"eventId": self.event_choice.currentData(), "priority": _number(self.priority.text(), "响应优先级"),
                "outcome": self.outcome.currentData()}


class ResponseRuleForm(QDialog):
    def __init__(self, project, row=None, parent=None):
        super().__init__(parent)
        self.project = project
        self.original = row
        row = row or {}
        title = "编辑响应窗口" if self.original else "新增响应窗口"
        self.setWindowTitle(title)
        self.resize(660, 580)
        layout = QVBoxLayout(self)
        style_dialog(self, title, "选择挂起时机和收集方式。走时沿用「计时与寄存」的挂起设置。")
        form = _scroll_form(layout)
        self.identifier = QLineEdit(row.get("id", ""))
        self.identifier.setReadOnly(self.original is not None)
        form.addRow("窗口编号", self.identifier)
        used = {other.get("eventId") for other in response_rules(project) if other is not self.original}
        self.source = _choices({})
        _pick(self.source, _event_choices(event for event in root_events(project) if event["id"] not in used),
              row.get("eventId"), keep_unavailable=True)
        form.addRow("原事件", self.source)
        self.child = _choices({})
        _pick(self.child, _ids(child_flows(project)), row.get("childFlowId"), keep_unavailable=True)
        form.addRow("响应子流程", self.child)

        self.timing = _choices({})
        _options(self.timing, [(label, value) for value, label in _TIMINGS.items()], row.get("timing", "before"))
        self.timing.setToolTip("完成后挂起要求原事件末尾没有跳转或结束。已完成的原事件只能继续流程。")
        form.addRow("挂起时机", self.timing)
        self.mode = _choices({})
        _options(self.mode, [(label, value) for value, label in _MODES.items()], row.get("mode", "all"))
        self.mode.setToolTip("提交响应和主动放弃均计入提交份数。")
        form.addRow("收集方式", self.mode)
        self.required = QLineEdit(str(row.get("required", 1)))
        self.required.setAccessibleName("收集份数")
        form.addRow("收集份数", self.required)
        self.mode.currentIndexChanged.connect(self._sync_mode)
        self._sync_mode()

        self.deadline = _choices({})
        self.deadline.setToolTip("选择子流程首状态自动开始的计时器。到时将未提交者按放弃处理并裁决。")
        self._sync_deadline(row.get("deadlineTimerId"))
        form.addRow("截止计时器", self.deadline)

        self.players = QListWidget()
        self.players.setAccessibleName("响应玩家与同分顺序")
        self.players.setMaximumHeight(115)
        selected = [player for player in row.get("players", ()) if isinstance(player, str)]
        known_players = player_ids(project)
        for player in dict.fromkeys([*selected, *known_players]):
            item = QListWidgetItem(player if player in known_players else f"已失效 · {player}", self.players)
            item.setData(_ITEM_ID, player)
            item.setCheckState(Qt.CheckState.Checked if player in selected else Qt.CheckState.Unchecked)
        form.addRow("响应玩家（同分从上往下）", self.players)
        ranking = QWidget()
        order = QHBoxLayout(ranking)
        order.setContentsMargins(0, 0, 0, 0)
        self.up = _button(order, "上移", lambda: self.move_player(-1))
        self.down = _button(order, "下移", lambda: self.move_player(1))
        order.addStretch()
        form.addRow("", ranking)
        self.players.currentRowChanged.connect(self._sync_player_order)
        self._sync_player_order()

        options = QWidget()
        self.option_layout = QVBoxLayout(options)
        self.option_layout.setContentsMargins(0, 0, 0, 0)
        self.option_rows = []
        self.add_option = _button(self.option_layout, "添加响应选项", lambda: self.append_option({}))
        form.addRow("响应选项（数字越大越优先）", options)
        for value in row.get("options", ()):
            if isinstance(value, Mapping):
                self.append_option(value)
        self.timing.currentIndexChanged.connect(self._sync_timing)
        self.child.currentIndexChanged.connect(self._sync_child)
        self._sync_child()

        self.on_exit = _choices(EXITS)
        _options(self.on_exit, [(label, value) for value, label in EXITS.items()], row.get("onExit", "discard"))
        form.addRow("父流程退出时的待投递", self.on_exit)
        self.status = _notice()
        layout.addWidget(self.status)
        self.confirm = _buttons(layout, self, "暂存窗口")

    def _sync_player_order(self):
        index = self.players.currentRow()
        self.up.setEnabled(index > 0)
        self.down.setEnabled(0 <= index < self.players.count() - 1)

    def move_player(self, offset):
        index = self.players.currentRow()
        self.players.insertItem(index + offset, self.players.takeItem(index))
        self.players.setCurrentRow(index + offset)

    def _sync_mode(self):
        self.required.setEnabled(self.mode.currentData() == "fixed-count")

    def _sync_timing(self):
        for option in self.option_rows:
            option.sync_timing()

    def _sync_deadline(self, selected):
        child = self.child.currentData()
        ids = deadline_ids(self.project["document"], child) if child in child_flows(self.project) else ()
        blank = "不设截止" if ids else "不设截止 · 暂无可用计时器"
        _pick(self.deadline, _ids(ids), selected, blank=blank, keep_unavailable=True)

    def _sync_child(self):
        self._sync_deadline(self.deadline.currentData())
        for option in self.option_rows:
            option.sync_events(option.event_choice.currentData())
        events = response_events(self.project, self.child.currentData())
        self.add_option.setEnabled(len(self.option_rows) < len(events))

    def append_option(self, value):
        option = ResponseOptionRow(self, value)
        self.option_rows.append(option)
        self.option_layout.insertWidget(len(self.option_rows) - 1, option)
        self.add_option.setEnabled(len(self.option_rows) < len(response_events(self.project, self.child.currentData())))

    def remove_option(self, option):
        self.option_rows.remove(option)
        self.option_layout.removeWidget(option)
        option.hide()
        option.deleteLater()
        self._sync_child()

    def accept(self):
        identifier = self.identifier.text().strip() if self.original is None else self.original["id"]
        players = [self.players.item(i).data(_ITEM_ID) for i in range(self.players.count())
                   if self.players.item(i).checkState() == Qt.CheckState.Checked]
        mode = self.mode.currentData()
        try:
            options = [option.value() for option in self.option_rows]
            required = _number(self.required.text(), "收集份数") if mode == "fixed-count" else None
        except ValueError as error:
            self.status.setText(str(error))
            return
        if required is not None and not 1 <= required <= len(players):
            self.status.setText("收集份数至少为 1，且不能超过所选响应玩家人数。")
            self.required.setFocus()
            return
        row = {"id": identifier, "eventId": self.source.currentData(), "childFlowId": self.child.currentData(),
               "players": players, "options": options, "onExit": self.on_exit.currentData()}
        if self.timing.currentData() == "after":
            row["timing"] = "after"
            original = self.original or {}
            if original.get("nextState"):
                row["nextState"] = original["nextState"]
            links = {opt["eventId"]: opt["nextState"] for opt in original.get("options", ()) if opt.get("nextState")}
            for opt in options:
                if opt["eventId"] in links:
                    opt["nextState"] = links[opt["eventId"]]
        if mode != "all":
            row["mode"] = mode
        if required is not None:
            row["required"] = required
        deadline = self.deadline.currentData()
        if deadline is not None:
            row["deadlineTimerId"] = deadline
        self.edit = ResponseEdit(identifier, row, create=self.original is None)
        result = apply_response_rule(self.project, self.edit)
        if not result.ok:
            self.status.setText(str(result.diagnostics[0]))
            return
        self.project = result.package
        super().accept()


class ResponseEditorDialog(QDialog):
    def __init__(self, project, parent=None):
        super().__init__(parent)
        self.original = self.project = project
        self.setWindowTitle("响应窗口配置")
        self.resize(575, 400)
        layout = QVBoxLayout(self)
        style_dialog(self, "响应窗口配置", "配置原事件、可响应的玩家与父流程退出后的投递。")
        self.rows = QListWidget()
        self.rows.setAccessibleName("已配置的响应窗口")
        layout.addWidget(self.rows, 1)
        actions = QHBoxLayout()
        layout.addLayout(actions)
        self.add = _button(actions, "新增窗口…", lambda: self.open_form(False))
        self.edit_button = _button(actions, "编辑…", lambda: self.open_form(True))
        self.remove = _button(actions, "移除", self.remove_rule)
        actions.addStretch()
        self.status = _notice()
        layout.addWidget(self.status)
        self.confirm = _buttons(layout, self, "应用到工程")
        self.rows.currentItemChanged.connect(self._sync)
        self.rows.itemDoubleClicked.connect(lambda: self.open_form(True))
        self.refresh()

    @property
    def changed(self):
        return self.project != self.original

    def _selection(self):
        item = self.rows.currentItem()
        return item.data(_ITEM_ID) if item else None

    def _sync(self):
        self.edit_button.setEnabled(self._selection() is not None)
        self.remove.setEnabled(self._selection() is not None)
        self.confirm.setEnabled(self.changed)

    def refresh(self, preferred=None):
        rules = response_rules(self.project)
        self.rows.clear()
        for row in rules:
            text = f"{row['id']} · {row.get('eventId')} → {row.get('childFlowId')}"
            item = QListWidgetItem(text, self.rows)
            item.setToolTip(text)
            item.setData(_ITEM_ID, row["id"])
            if row["id"] == preferred:
                self.rows.setCurrentItem(item)
        if self.rows.count() and self.rows.currentItem() is None:
            self.rows.setCurrentRow(0)
        used = {row.get("eventId") for row in rules}
        has_source = any(event["id"] not in used for event in root_events(self.project))
        has_response = any(response_events(self.project, child) for child in child_flows(self.project))
        self.add.setEnabled(has_source and has_response and bool(player_ids(self.project)))
        if not player_ids(self.project) or not root_events(self.project) or not has_response:
            self.status.setText("请先配置流程开局、根流程事件、子流程入口普通事件和玩家。")
        elif not has_source:
            self.status.setText("根流程中的每个事件都已有响应窗口。")
        else:
            self.status.setText("" if rules else "此工程还没有响应窗口。")
        self._sync()

    def open_form(self, existing):
        row = None
        if existing:
            row = next((row for row in response_rules(self.project) if row["id"] == self._selection()), None)
            if row is None:
                return
        form = ResponseRuleForm(self.project, row, self)
        try:
            if form.exec() == QDialog.DialogCode.Accepted:
                self.project = form.project
                self.refresh(form.edit.rule_id)
        finally:
            form.deleteLater()

    def remove_rule(self):
        identifier = self._selection()
        if identifier is None:
            return
        result = apply_response_rule(self.project, ResponseEdit(identifier, None))
        if not result.ok:
            self.status.setText(str(result.diagnostics[0]))
            return
        self.project = result.package
        self.refresh()


@dataclass(frozen=True)
class _PendingCommand:
    session_id: str
    command_id: str
    operation: str
    args: dict


class ResponseInspectorDialog(QDialog):
    def __init__(self, window, control):
        super().__init__(window)
        self.window = window
        self.control = control
        self.session_id = control.session_id
        pending = getattr(control, "_pending_response_command", None)
        self.pending = pending if pending and pending.session_id == self.session_id else None
        self.current = None
        self.records = []
        self.setWindowTitle("响应窗口检查器")
        self.resize(570, 485)
        layout = QVBoxLayout(self)
        style_dialog(self, "响应窗口检查器", "以调试席位提交响应，查看裁决及原事项的处理结果。")
        self.summary = _notice()
        layout.addWidget(self.summary)
        form = _scroll_form(layout, maximum_height=128)
        self.player = _choices({})
        self.event_choice = _choices({})
        form.addRow("调试席位", self.player)
        form.addRow("响应选项", self.event_choice)
        actions = QHBoxLayout()
        layout.addLayout(actions)
        self.submit_button = _button(actions, "提交响应", lambda: self.submit(self.event_choice.currentData()))
        self.pass_button = _button(actions, "放弃响应", lambda: self.submit(""))
        self.resolve_button = _button(actions, "裁决", lambda: self.send("resolve"))
        self.recover_button = _button(actions, "恢复原事项", lambda: self.send("recover"))
        actions.addStretch()

        self.answers = _notice()
        layout.addWidget(self.answers)
        self.history = QPlainTextEdit()
        self.history.setAccessibleName("响应历史")
        self.history.setReadOnly(True)
        layout.addWidget(self.history, 1)
        self.status = _notice()
        layout.addWidget(self.status)
        bottom = QHBoxLayout()
        layout.addLayout(bottom)
        self.refresh_button = _button(bottom, "刷新", self.refresh)
        self.retry_button = _button(bottom, "用原命令重试", self.retry)
        bottom.addStretch()
        _button(bottom, "关闭", self.accept)
        for label in (self.summary, self.answers, self.status):
            label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.player.currentIndexChanged.connect(self._sync)
        self.event_choice.currentIndexChanged.connect(self._sync)
        if self.pending is not None:
            self._show_pending()
        else:
            self.refresh()

    def _live(self):
        return self.control.session_id == self.session_id and _live_session(self.window, self.control) is not None

    def _command(self, command_id, op, args):
        reply = self.control.manager.response_command(self.session_id, command_id, op, deepcopy(args))
        if not isinstance(reply, Mapping) or type(reply.get("ok")) is not bool:
            raise RuntimeError("缺少响应命令回执")
        if reply["ok"] and (not isinstance(reply.get("view"), Mapping) or "current" not in reply["view"]):
            raise RuntimeError("缺少响应窗口视图")
        return reply

    def _sync(self):
        live = self._live()
        current = self.current or {}
        active = live and self.pending is None and bool(current)
        collecting = active and current["phase"] == "collect"
        ready = collecting and current["ready"]
        accepting = collecting and not ready
        players = current.get("players", ())
        answers = current.get("answers", {})
        unsubmitted = accepting and self.player.currentData() in players and self.player.currentData() not in answers
        self.player.setEnabled(accepting and any(player not in answers for player in players))
        self.event_choice.setEnabled(unsubmitted)
        self.submit_button.setEnabled(unsubmitted and self.event_choice.currentData() is not None)
        self.pass_button.setEnabled(unsubmitted)
        self.resolve_button.setEnabled(ready)
        self.recover_button.setEnabled(active and current["phase"] == "failed")
        self.refresh_button.setEnabled(live and self.pending is None)
        self.retry_button.setVisible(live and self.pending is not None)

    def _render(self, view):
        current = view["current"]
        same = bool(current and self.current and self.current["windowId"] == current["windowId"])
        self.current = current
        self.records = view.get("history", [])
        players, options, answers = [], [], {}
        waiting = "待提交"
        after = False
        if current is None:
            finished_at_deadline = self.records and "timeout" in self.records[-1]
            self.summary.setText("最近一轮响应已到时。未提交者按放弃处理。" if finished_at_deadline
                                 else "当前没有挂起的原事项。")
            self.summary.setToolTip("")
        else:
            after = current.get("timing") == "after"
            timing = _TIMINGS["after" if after else "before"]
            if current["phase"] == "failed":
                phase = "响应执行失败"
            elif current["ready"]:
                phase = "已收齐，可裁决"
            else:
                phase = "收集中"
            mode = current.get("mode", "all")
            collection = f"收集 {current.get('required', 1)} 份" if mode == "fixed-count" else _MODES[mode]
            if current.get("deadlineTimerId"):
                collection += f" · 截止 {current['deadlineTimerId']}"
            self.summary.setText(f"{phase} · {current['ruleId']}\n{current['eventId']} · {timing} · {collection}")
            self.summary.setToolTip(f"窗口 {current['windowId']}\n原状态实例 {current['sourceInstance']}")
            waiting = "未提交" if current["ready"] else "待提交"
            players, options, answers = current["players"], current["options"], current["answers"]
        self.recover_button.setText("继续流程" if after else "恢复原事项")
        _pick(self.player, _ids(players), self.player.currentData() if same else None,
              blank="选择调试席位")
        _pick(self.event_choice, [
            (f"{option['eventId']} · 优先级 {option['priority']} · "
             f"{'继续流程' if after else OUTCOMES[option['outcome']]}", option["eventId"])
            for option in options
        ], self.event_choice.currentData() if same else None, blank="选择一个响应")
        self.answers.setText("　".join(
            f"{player} · {(answers[player] or '已放弃') if player in answers else waiting}"
            for player in players
        ))
        self.history.setPlainText(json.dumps(self.records, ensure_ascii=False, indent=2)
                                  if self.records else "本次调试尚无响应记录。")
        self._sync()

    def _clear(self, message):
        self._render({"current": None})
        self.summary.setText(message)
        self.history.clear()

    def _show_pending(self):
        self.summary.setText("上一条响应操作的结果未明。")
        self.status.setText("回执未收到。请用原命令重试，避免重复提交。")
        self._sync()

    def refresh(self):
        if not self._live():
            self._clear("试玩会话已切换或失效，请重新打开检查器。")
            return False
        if self.pending is not None:
            return False
        self.status.setText("正在读取响应窗口…")
        try:
            reply = self._command(self.control.next_command_id(), "view", {})
        except (OSError, RuntimeError):
            self._clear("读取响应窗口失败，请刷新。")
            self.status.clear()
            return False
        if not reply["ok"]:
            self._clear("当前无法查看响应窗口。")
            self.status.setText(self._error(reply))
            return False
        self._render(reply["view"])
        self.status.setText(self._failure_message())
        return True

    @staticmethod
    def _error(reply):
        error = reply.get("error")
        return str((error.get("message") if isinstance(error, Mapping) else error) or "响应操作未通过。")

    def submit(self, event_id):
        if event_id is not None:
            self.send("submit", player=self.player.currentData(), eventId=event_id)

    def send(self, operation, **extra):
        if self.current and self.pending is None and self._live():
            self._perform(_PendingCommand(self.session_id, self.control.next_command_id(), operation,
                                          {"windowId": self.current["windowId"], **extra}))

    def retry(self):
        if self.pending is not None:
            self._perform(self.pending)

    def _perform(self, command):
        if not self._live():
            self.refresh()
            return
        try:
            reply = self._command(command.command_id, command.operation, command.args)
        except (OSError, RuntimeError):
            self.pending = self.control._pending_response_command = command
            self._show_pending()
            return
        was_pending = self.pending is not None
        self.pending = self.control._pending_response_command = None
        if reply["ok"]:
            self._render(reply["view"])
            refreshed = not was_pending or self.refresh()
            if refreshed:
                self._show_result(command)
        else:
            self.refresh()
            self.status.setText(self._error(reply))
        self.window._after_debug_command()

    def _failure_message(self):
        if not self.current or self.current["phase"] != "failed":
            return ""
        recovery = "原事件已完成，可继续流程。" if self.current.get("timing") == "after" else "可恢复原事项。"
        message = f"响应执行失败。{recovery}已提交的支付会保留。"
        detail = self.current.get("error")
        return f"{message}\n{detail}" if detail else message

    def _show_result(self, command):
        closed = next((row for row in reversed(self.records) if row["windowId"] == command.args["windowId"]), {})
        if closed.get("outcome") == "expired":
            delivery = EXITS.get(closed.get("exitDelivery"))
            self.status.setText(f"原流程已退出，待投递已处理。去向为{delivery}。" if delivery
                                else "原流程已退出，请查看响应记录。")
            return
        messages = {"submit": "响应已记录。", "resolve": "裁决已完成，请查看响应记录。",
                    "recover": "恢复已处理，请查看响应记录。"}
        self.status.setText(self._failure_message() or messages[command.operation])


def show_response_editor(window) -> bool:
    original = window.applied
    if not original or not supported(original):
        window._set_status("请在「工程与版本」新建或打开双 0.2.12 工程。", error=True)
        return False
    dialog = ResponseEditorDialog(original, window)
    try:
        if dialog.exec() != QDialog.DialogCode.Accepted or not dialog.changed:
            return False
        if window.applied is not original:
            window._set_status("工程已经变化，请重新打开响应窗口配置。", error=True)
            return False
        window._adopt_agent(dialog.project)
        window._set_status("响应规则已写入草稿。保存后可重新编译开局。")
        return True
    finally:
        dialog.deleteLater()


def show_response_inspector(window) -> bool:
    control = window._debug_session
    if _live_session(window, control) is None or not callable(getattr(control.manager, "response_command", None)):
        window._set_status("请用当前工程编译并开局，再打开响应窗口检查器。", error=True)
        return False
    dialog = ResponseInspectorDialog(window, control)
    try:
        dialog.exec()
        return True
    finally:
        dialog.deleteLater()
