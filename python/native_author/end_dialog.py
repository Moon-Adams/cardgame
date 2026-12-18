"""Qt authoring and debug recovery for terminal worklists."""
from collections.abc import Mapping
from dataclasses import dataclass

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QFormLayout, QGroupBox, QHBoxLayout, QHeaderView, QLineEdit,
    QListWidget, QListWidgetItem, QSizePolicy, QTableWidget, QTableWidgetItem, QVBoxLayout,
)

from .card_ui import style_dialog
from .end_rules import (
    EndRuleEdit, apply_end_rule, end_invocations, end_result_fields, end_rule_shape_problem, end_rules, end_step_events,
)
from .host_fields_dialog import _buttons, _choices, _notice, _options, _scroll_form
from .host_rules import supported
from .input_dialog import _button, _live_session


_ITEM_ID = Qt.ItemDataRole.UserRole
_STATES = {"pending": "待执行", "failed": "失败", "done": "已完成", "skipped": "已跳过"}
_POLICIES = {"retry": "重试原事件", "replace": "执行替代事件"}


def _picker(rows, preferred=None):
    combo = _choices({})
    choices = [("请选择", None), *rows]
    if preferred is not None and not any(value == preferred for _, value in choices):
        choices.append((f"不可用 · {preferred}", preferred))
    _options(combo, choices, preferred)
    return combo


class EndStepForm(QGroupBox):
    def __init__(self, owner, value):
        super().__init__(owner)
        self.owner = owner
        form = QFormLayout(self)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        self.identifier = QLineEdit(value.get("id", ""))
        self.event = _picker(owner.event_choices, value.get("eventId"))
        self.required = QCheckBox("必需")
        self.required.setChecked(value.get("required", True))
        self.policy = _choices(_POLICIES)
        self.policy.setCurrentIndex(self.policy.findData(value.get("onFailure", "retry")))
        self.alternative = _picker(owner.event_choices, value.get("alternativeEventId"))
        for label, control in (("步骤编号", self.identifier), ("结果事件", self.event),
                               ("完成要求", self.required), ("失败时", self.policy),
                               ("替代事件", self.alternative)):
            form.addRow(label, control)
        actions = QHBoxLayout()
        self.up = _button(actions, "上移", lambda: owner.move_step(self, -1))
        self.down = _button(actions, "下移", lambda: owner.move_step(self, 1))
        _button(actions, "移除步骤", lambda: owner.remove_step(self))
        form.addRow(actions)
        self.policy.currentIndexChanged.connect(self._sync)
        self._sync()

    def _sync(self):
        self.alternative.setEnabled(self.policy.currentData() == "replace")

    def value(self):
        identifier = self.identifier.text().strip()
        event = self.event.currentData()
        if not identifier or event not in self.owner.event_ids:
            raise ValueError(f"{self.title()}需要填写编号并选择可用的结果事件。")
        policy = self.policy.currentData()
        value = {"id": identifier, "eventId": event, "required": self.required.isChecked(), "onFailure": policy}
        if policy == "replace":
            alternative = self.alternative.currentData()
            if alternative not in self.owner.event_ids or alternative == event:
                raise ValueError(f"{self.title()}需要选择不同且可用的替代事件。")
            value["alternativeEventId"] = alternative
        return value


class EndRuleForm(QDialog):
    def __init__(self, project, original=None, parent=None):
        super().__init__(parent)
        self.project = project
        self.editing = original is not None
        self.rule_id = None
        self.setWindowTitle("编辑终局规则")
        self.resize(540, 620)
        layout = QVBoxLayout(self)
        style_dialog(self, "终局规则", "绑定已有结束调用，设置清理和结算顺序，再选择封存字段。")
        form = _scroll_form(layout)
        row = original or {}
        self.identifier = QLineEdit(row.get("id", ""))
        self.identifier.setReadOnly(self.editing)
        self.reason = QLineEdit(row.get("reason", ""))
        self.reason.setPlaceholderText("例如 赛程完成")
        invocations = list(end_invocations(project, row.get("id")))
        self.invocation_ids = {identifier for identifier, _ in invocations}
        self.invocation = _picker([(f"{event} · {call}", call) for call, event in invocations],
                                  row.get("endInvocationId"))
        form.addRow("规则编号", self.identifier)
        form.addRow("结束说明", self.reason)
        form.addRow("触发事件与 M.END 调用", self.invocation)

        self.event_choices = [(f"{flow} · {event}", event) for event, flow in end_step_events(project)]
        self.event_ids = {value for _, value in self.event_choices}
        self.steps = []
        work = QGroupBox("终结步骤")
        self.step_layout = QVBoxLayout(work)
        self.add_step_button = _button(self.step_layout, "添加步骤", self.add_step)
        self.add_step_button.setEnabled(bool(self.event_ids))
        form.addRow(work)
        for step in row.get("steps", ()):
            self.add_step(step)

        self.fields = QListWidget()
        self.fields.setAccessibleName("要封存的玩家整数属性")
        self.fields.setMinimumHeight(88)
        self.fields.setMaximumHeight(156)
        form.addRow("封存字段", self.fields)
        selected = [(entry["playerId"], entry["field"]) for entry in row.get("resultFields", ())]
        self.field_keys = set(end_result_fields(project))
        for player, field in dict.fromkeys([*selected, *end_result_fields(project)]):
            pair = (player, field)
            label = f"{player} · {field}"
            if pair not in self.field_keys:
                label = f"不可用 · {label}"
            item = QListWidgetItem(label, self.fields)
            item.setData(_ITEM_ID, pair)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked if pair in selected else Qt.CheckState.Unchecked)

        self.status = _notice()
        layout.addWidget(self.status)
        self.confirm = _buttons(layout, self, "确认规则")

    def add_step(self, value=None):
        step = EndStepForm(self, value or {})
        self.step_layout.insertWidget(len(self.steps), step)
        self.steps.append(step)
        self._sync_steps()
        if value is None:
            step.identifier.setFocus()

    def remove_step(self, row):
        index = self.steps.index(row)
        self.steps.remove(row)
        self.step_layout.removeWidget(row)
        row.hide()
        row.deleteLater()
        self._sync_steps()
        if self.steps:
            self.steps[min(index, len(self.steps) - 1)].identifier.setFocus()
        else:
            self.add_step_button.setFocus()

    def move_step(self, row, delta):
        index = self.steps.index(row)
        target = index + delta
        if 0 <= target < len(self.steps):
            self.steps.pop(index)
            self.steps.insert(target, row)
            self.step_layout.removeWidget(row)
            self.step_layout.insertWidget(target, row)
            self._sync_steps()

    def _sync_steps(self):
        for index, row in enumerate(self.steps):
            row.setTitle(f"步骤 {index + 1}")
            row.up.setEnabled(index > 0)
            row.down.setEnabled(index + 1 < len(self.steps))

    def accept(self):
        identifier = self.identifier.text().strip()
        reason = self.reason.text().strip()
        invocation = self.invocation.currentData()
        if not identifier or not reason or invocation not in self.invocation_ids:
            self.status.setText("请填写规则编号和结束说明，并选择可用的结束调用。")
            return
        fields = [tuple(item.data(_ITEM_ID)) for item in (self.fields.item(i) for i in range(self.fields.count()))
                  if item.checkState() == Qt.CheckState.Checked]
        if not self.steps or not fields or any(field not in self.field_keys for field in fields):
            self.status.setText("请添加至少一个终结步骤，并勾选至少一个可用的封存字段。")
            return
        try:
            steps = [step.value() for step in self.steps]
        except ValueError as error:
            self.status.setText(str(error))
            return
        value = {"id": identifier, "reason": reason, "endInvocationId": invocation, "steps": steps,
                 "resultFields": [{"playerId": player, "field": field} for player, field in fields]}
        result = apply_end_rule(self.project, EndRuleEdit(identifier, value, create=not self.editing))
        if not result.ok:
            self.status.setText(str(result.diagnostics[0]))
            return
        self.rule_id, self.project = identifier, result.package
        super().accept()


class EndEditorDialog(QDialog):
    def __init__(self, project, parent=None):
        super().__init__(parent)
        self.original = self.project = project
        self.setWindowTitle("终局配置")
        self.resize(550, 390)
        layout = QVBoxLayout(self)
        style_dialog(self, "终局配置", "设置对局结束后的步骤、故障处置和封存字段。")
        self.rows = QListWidget()
        self.rows.setAccessibleName("已配置的终局规则")
        layout.addWidget(self.rows, 1)
        actions = QHBoxLayout()
        layout.addLayout(actions)
        self.add = _button(actions, "新增规则…", lambda: self.open_form(False))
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

    def selection(self):
        item = self.rows.currentItem()
        return item.data(_ITEM_ID) if item is not None else None

    def _sync(self):
        selected = self.selection() is not None
        self.edit_button.setEnabled(selected)
        self.remove.setEnabled(selected)
        self.confirm.setEnabled(self.changed)

    def refresh(self, preferred=None):
        rows = end_rules(self.project)
        self.rows.clear()
        for row in rows:
            label = f"{row['id']} · {row['reason']} · {row['endInvocationId']}"
            item = QListWidgetItem(label, self.rows)
            item.setToolTip(label)
            item.setData(_ITEM_ID, row["id"])
            if row["id"] == preferred:
                self.rows.setCurrentItem(item)
        if self.rows.count() and self.rows.currentItem() is None:
            self.rows.setCurrentRow(0)
        reason = ""
        if not tuple(end_invocations(self.project)):
            reason = "新增规则需要尚未绑定且位于结果段末尾的 M.END 调用。"
        elif not tuple(end_step_events(self.project)):
            reason = "新增规则需要已有的独立结果事件（只写入属性或转移对象）。"
        elif not end_result_fields(self.project):
            reason = "新增规则需要已有的玩家整数属性。"
        self.add.setEnabled(not reason)
        self.status.setText(reason or ("" if rows else "此工程还没有终局规则。"))
        self._sync()

    def open_form(self, existing):
        row = next((row for row in end_rules(self.project) if row["id"] == self.selection()), None) if existing else None
        if existing and row is None:
            return
        form = EndRuleForm(self.project, row, self)
        try:
            if form.exec() == QDialog.DialogCode.Accepted:
                self.project = form.project
                self.refresh(form.rule_id)
        finally:
            form.deleteLater()

    def remove_rule(self):
        identifier = self.selection()
        if identifier is None:
            return
        result = apply_end_rule(self.project, EndRuleEdit(identifier, None))
        if result.ok:
            self.project = result.package
            self.refresh()
        else:
            self.status.setText(str(result.diagnostics[0]))


@dataclass(frozen=True)
class _EndCommand:
    session_id: str
    command_id: str
    operation: str
    step_id: str | None = None


def _table(owner, name, headers):
    table = QTableWidget(0, len(headers), owner)
    table.setAccessibleName(name)
    table.setHorizontalHeaderLabels(headers)
    table.verticalHeader().hide()
    table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
    table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
    header = table.horizontalHeader()
    header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
    header.setStretchLastSection(True)
    return table


def _render_table(table, rows):
    table.clearContents()
    table.setRowCount(len(rows))
    for index, row in enumerate(rows):
        for column, value in enumerate(row):
            text = str(value)
            item = QTableWidgetItem(text)
            item.setToolTip(text)
            table.setItem(index, column, item)


def _valid_view(view):
    if not isinstance(view, Mapping):
        return False
    if not view:
        return True
    steps, results = view.get("steps"), view.get("results")
    current = view.get("currentStepId")
    return (all(isinstance(view.get(key), str) for key in ("id", "reason", "endInvocationId"))
            and type(view.get("sealed")) is bool and "currentStepId" in view
            and isinstance(steps, list) and isinstance(results, list)
            and all(isinstance(row, Mapping)
                    and all(isinstance(row.get(key), str) for key in ("id", "eventId", "error"))
                    and type(row.get("required")) is bool and type(row.get("attempts")) is int
                    and row.get("status") in tuple(_STATES) and row.get("onFailure") in tuple(_POLICIES)
                    for row in steps)
            and (current is None or any(row["id"] == current for row in steps))
            and all(isinstance(row, Mapping) and {"playerId", "field", "value"} <= row.keys() for row in results))


def _reason(message):
    if "source missing member(s):" in message:
        members = message.split("source missing member(s):", 1)[1].strip(" []'").replace("', '", "、")
        return f"来源区已没有 {members}"
    return message


class EndInspectorDialog(QDialog):
    def __init__(self, window, control):
        super().__init__(window)
        self.window = window
        self.control = control
        self.session_id = control.session_id
        pending = getattr(control, "_pending_end_command", None)
        self.pending = pending if pending and pending.session_id == self.session_id else None
        self.view = {}
        self.setWindowTitle("终局检查器")
        self.resize(650, 505)
        layout = QVBoxLayout(self)
        style_dialog(self, "终局检查器", "查看当前调试对局的终结步骤、失败处置和已封存结果。")
        self.summary = _notice()
        layout.addWidget(self.summary)
        self.steps = _table(self, "终结步骤", ["步骤", "执行事件", "要求", "状态", "尝试", "失败详情"])
        layout.addWidget(self.steps, 2)
        self.step_details = _notice()
        layout.addWidget(self.step_details)
        actions = QHBoxLayout()
        layout.addLayout(actions)
        self.advance = _button(actions, "执行当前步骤", lambda: self.send("advance"))
        self.recover = _button(actions, "重试原事件", lambda: self.send("recover"))
        self.seal = _button(actions, "封存结果", lambda: self.send("seal"))
        actions.addStretch()
        self.results = _table(self, "已封存结果", ["玩家", "属性", "最终值"])
        layout.addWidget(self.results, 1)
        self.status = _notice()
        layout.addWidget(self.status)
        bottom = QHBoxLayout()
        layout.addLayout(bottom)
        self.refresh_button = _button(bottom, "刷新", self.refresh)
        self.retry = _button(bottom, "用原命令重试", self.retry_pending)
        bottom.addStretch()
        _button(bottom, "关闭", self.accept)
        for label in (self.summary, self.step_details, self.status):
            label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        if self.pending is not None:
            self._unknown()
        else:
            self.refresh()

    def _live(self):
        return self.control.session_id == self.session_id and _live_session(self.window, self.control) is not None

    def _step(self):
        current = self.view.get("currentStepId")
        return next((row for row in self.view.get("steps", ()) if row["id"] == current), {})

    def _sync(self):
        live = self._live()
        ready = live and self.pending is None and bool(self.view) and not self.view["sealed"]
        step = self._step()
        self.advance.setEnabled(ready and step.get("status") == "pending")
        self.recover.setEnabled(ready and step.get("status") == "failed")
        self.recover.setText(_POLICIES.get(step.get("onFailure"), "重试原事件"))
        self.seal.setEnabled(ready and not step and all(
            not row["required"] or row["status"] == "done" for row in self.view.get("steps", ())
        ))
        self.retry.setVisible(live and self.pending is not None)
        self.refresh_button.setEnabled(live and self.pending is None)

    def _render(self, view):
        self.view = view
        self.step_details.clear()
        if view:
            headline = "已封存" if view["sealed"] else "正在终结 · 尚未封存"
            self.summary.setText(f"{headline} · {view['id']}\n{view['reason']}（{view['endInvocationId']}）")
            current = view["currentStepId"]
            _render_table(self.steps, [
                (row["id"], row.get("executedEventId", row["eventId"]), "必需" if row["required"] else "可选",
                 _STATES[row["status"]], row["attempts"], _reason(row["error"])) for row in view["steps"]
            ])
            for i, row in enumerate(view["steps"]):
                if row["id"] == current:
                    self.steps.selectRow(i)
                    action = _POLICIES[row["onFailure"]]
                    if row["onFailure"] == "replace" and row.get("alternativeEventId"):
                        action += f" · {row['alternativeEventId']}"
                    detail = f"\n{_reason(row['error'])}" if row["error"] else ""
                    self.step_details.setText(f"当前步骤 {current} · 失败处置 {action}{detail}")
                    break
            _render_table(self.results, [(row["playerId"], row["field"], row["value"]) for row in view["results"]]
                          if view["sealed"] else [])
        else:
            self.summary.setText("当前没有终局工作单。")
            _render_table(self.steps, [])
            _render_table(self.results, [])
        self._sync()

    def _unknown(self):
        self.status.setText("命令结果未明。请用原命令重试，确认结果后才能继续。")
        self._sync()

    def _invalidate(self):
        self._render({})
        self.summary.setText("调试对局已失效。请使用当前工程重新开局。")
        self.status.clear()

    def _request(self, command):
        args = {"stepId": command.step_id} if command.step_id is not None else {}
        reply = self.control.manager.end_command(command.session_id, command.command_id, command.operation, args)
        if not isinstance(reply, Mapping) or type(reply.get("ok")) is not bool:
            raise RuntimeError("缺少终局命令回执")
        if reply["ok"] and not _valid_view(reply.get("view")):
            raise RuntimeError("缺少终局视图")
        return reply

    def refresh(self):
        if not self._live():
            self._invalidate()
            return False
        if self.pending is not None:
            return False
        self.status.setText("正在读取终局状态…")
        try:
            reply = self._request(_EndCommand(self.session_id, self.control.next_command_id(), "view"))
        except (OSError, RuntimeError):
            self._render({})
            self.status.setText("读取失败，请刷新重试。")
            return False
        if not self._live():
            self._invalidate()
            return False
        self._render(reply["view"] if reply["ok"] else {})
        self.status.setText("" if reply["ok"] else self._error(reply))
        return reply["ok"]

    @staticmethod
    def _error(reply):
        error = reply.get("error")
        detail = reply.get("message") or reply.get("reason")
        if not detail:
            detail = error.get("message") if isinstance(error, Mapping) else error
        return str(detail or "终局操作未通过。")

    @staticmethod
    def _outcome(command, view):
        if command.operation == "seal":
            return "封存已提交。"
        step = next((row for row in view.get("steps", ()) if row["id"] == command.step_id), {})
        error = _reason(step.get("error") or "") or "未返回失败详情"
        match step.get("status"):
            case "failed":
                return f"未完成 · {error}。可{_POLICIES[step['onFailure']]}。"
            case "skipped":
                return f"已跳过 · {error}"
            case "done":
                return "步骤已完成。"
            case _:
                return "步骤状态已更新。"

    def send(self, operation):
        buttons = {"advance": self.advance, "recover": self.recover, "seal": self.seal}
        if not buttons[operation].isEnabled():
            return
        step_id = self._step().get("id") if operation in ("advance", "recover") else None
        self._perform(_EndCommand(self.session_id, self.control.next_command_id(), operation, step_id))

    def retry_pending(self):
        if self.pending is not None:
            self._perform(self.pending)

    def _perform(self, command):
        if not self._live():
            self._invalidate()
            return
        was_pending = self.pending is not None
        self.pending = self.control._pending_end_command = command
        self._sync()
        self.status.setText("正在处理终局命令…")
        try:
            reply = self._request(command)
        except (OSError, RuntimeError):
            self._unknown()
            return
        self.pending = self.control._pending_end_command = None
        if not self._live():
            self._invalidate()
            return
        if reply["ok"]:
            view = reply["view"]
            self._render(view)
            if not was_pending or self.refresh():
                self.status.setText(self._outcome(command, view))
        else:
            self.refresh()
            self.status.setText(self._error(reply))
        self.window._after_debug_command()


def show_end_editor(window) -> bool:
    original = window.applied
    if not original or not supported(original):
        window._set_status("请新建或打开双 0.2.12 工程。", error=True)
        return False
    problem = end_rule_shape_problem(original)
    if problem:
        window._set_status(str(problem), error=True)
        return False
    dialog = EndEditorDialog(original, window)
    try:
        if dialog.exec() != QDialog.DialogCode.Accepted or not dialog.changed:
            return False
        if window.applied is not original:
            window._set_status("工程已经变化，请重新打开终局配置。", error=True)
            return False
        window._adopt_agent(dialog.project)
        window._set_status("终局规则已写入草稿。保存后可重新编译开局。")
        return True
    finally:
        dialog.deleteLater()


def show_end_inspector(window) -> bool:
    control = window._debug_session
    if _live_session(window, control) is None or not callable(getattr(control.manager, "end_command", None)):
        window._set_status("请用当前工程编译并开局，再打开终局检查器。", error=True)
        return False
    dialog = EndInspectorDialog(window, control)
    try:
        dialog.exec()
        return True
    finally:
        dialog.deleteLater()
