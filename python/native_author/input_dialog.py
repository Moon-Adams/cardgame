"""Qt configuration and live inspection for multiplayer input rounds."""
from copy import deepcopy
import json

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QDialog, QHBoxLayout, QLineEdit, QListWidget,
    QListWidgetItem, QPlainTextEdit, QPushButton, QTabWidget, QVBoxLayout, QWidget,
)

from .card_ui import style_dialog
from .host_fields_dialog import _buttons, _choices, _notice, _number, _options, _scroll_form
from .host_rules import supported
from .input_rules import KIND, InputRuleEdit, apply_input_rule, deadline_timers, input_rules
from .pattern_rules import author_dictionaries


_MODES = {"all": "全部参与者提交", "first": "收到第一份", "fixed-count": "收到指定份数"}
_KINDS = {"integer": "整数", "piece": "选择棋子", "permutation": "排列全部候选",
          "allocation": "向候选分配数量", "pattern": "选牌并指定牌型解释"}
_EXITS = {"onMissing": "参与者缺失时", "onEmpty": "没有合法候选时", "onTimeout": "截止时"}
_ITEM_ID = Qt.ItemDataRole.UserRole
_PROMPT_LIMIT = 80


def _row_items(items):
    return [items.item(i) for i in range(items.count())]


def _picker(rows, selected=None, *, blank="请选择"):
    combo = _choices({})
    _options(combo, [(blank, None), *rows], selected)
    return combo


def _objects(doc, kind):
    return [(item["id"], item["id"]) for item in doc.get("definitions", ()) if item["kind"] == kind]


def _button(layout, label, callback):
    button = QPushButton(label)
    button.clicked.connect(callback)
    layout.addWidget(button)
    return button


class InputRuleForm(QDialog):
    def __init__(self, project, flow_id=None, row=None, parent=None):
        super().__init__(parent)
        self.project = project
        doc = project["document"]
        self.flows = {flow["id"]: flow for flow in doc.get("flows", ())}
        self.original = row
        row = row or {}
        spec = row.get("collection", {})
        title = "编辑输入轮" if self.original else "新增输入轮"
        self.setWindowTitle(title)
        self.resize(510, 610)
        layout = QVBoxLayout(self)
        style_dialog(self, title, "每个实状态可以配置一轮输入。")
        self.form = _scroll_form(layout)
        self.flow = _picker([(key, key) for key in self.flows], flow_id)
        self.flow.setEnabled(self.original is None)
        self.state = _choices({})
        self.identifier = QLineEdit(row.get("id", ""))
        self.identifier.setReadOnly(self.original is not None)
        self.identifier.setMaxLength(128)
        self.players = QListWidget()
        self.players.setMaximumHeight(108)
        for label, value in _objects(doc, "player"):
            item = QListWidgetItem(label, self.players)
            item.setData(_ITEM_ID, value)
            item.setCheckState(Qt.CheckState.Checked if value in row.get("participantRefs", ())
                               else Qt.CheckState.Unchecked)
        self.mode = _choices(_MODES)
        self.mode.setCurrentIndex(self.mode.findData(row.get("mode", "all")))
        self.required = QLineEdit(str(spec.get("required", 1)))
        self.kind = _choices(_KINDS)
        self.kind.setCurrentIndex(self.kind.findData(spec.get("kind", "integer")))
        self.field = QLineEdit(spec.get("field", ""))
        prompts = spec.get("prompt")
        prompts = {key: text for key, text in prompts.items() if isinstance(text, str)} if isinstance(prompts, dict) else {}
        self.prompt_action = QLineEdit(prompts.get("action", ""))
        self.prompt_action.setPlaceholderText("选填，例如 选择出价")
        self.prompt_action.setToolTip("自定玩家看到的动作名称，最多 80 个字符。")
        self.prompt_field = QLineEdit(prompts.get("field", ""))
        self.prompt_field.setPlaceholderText("选填，例如 灯油数量")
        self.prompt_field.setToolTip("向玩家说明本轮要选或填什么，最多 80 个字符。")
        self.region = _picker(_objects(doc, "region"), spec.get("regionId"))
        self.total = QLineEdit(str(spec.get("total", 0)))
        dictionaries = [(f"{p['id']} · 版本 {p['version']}", {"id": p["id"], "version": p["version"]})
                        for p in author_dictionaries(project)]
        self.dictionary = _picker(dictionaries, spec.get("dictionary"))
        self.table_region = _picker(_objects(doc, "region"), spec.get("tableRegionId"), blank="不比较桌面")
        self.default_type = _choices({"unset": "省略", "empty": "明确空值", "integer": "指定整数"})
        self.default_type.setCurrentIndex(self.default_type.findData(
            "unset" if "default" not in spec else "empty" if spec["default"] is None else "integer"))
        self.default_value = QLineEdit(str(spec["default"]) if type(spec.get("default")) is int else "")
        self.replace = QCheckBox("允许已提交的玩家修改")
        self.replace.setChecked(spec.get("allowReplace", False))
        self.withdraw = QCheckBox("允许已提交的玩家撤回")
        self.withdraw.setChecked(spec.get("allowWithdraw", False))
        self.exits = {key: _choices({}) for key in _EXITS}
        self.deadline = _notice()
        for name, widget in (
            ("流程", self.flow), ("实状态", self.state), ("输入轮编号", self.identifier), ("参与玩家", self.players),
            ("收集完成条件", self.mode), ("所需份数", self.required), ("提交类型", self.kind),
            ("玩家看到的动作", self.prompt_action), ("选项说明", self.prompt_field),
            ("锁定后使用的字段", self.field), ("候选区域", self.region), ("分配总量", self.total),
            ("牌型字典", self.dictionary), ("比较用桌面区域", self.table_region),
            ("未提交者的默认内容", self.default_type),
            ("默认整数", self.default_value), ("提交后", self.replace), ("", self.withdraw),
            *((label, self.exits[key]) for key, label in _EXITS.items()), ("截止计时", self.deadline),
        ):
            self.form.addRow(name, widget)
        self.status = _notice()
        layout.addWidget(self.status)
        self.confirm = _buttons(layout, self, "暂存输入轮")
        self.flow.currentIndexChanged.connect(self._flow_changed)
        self.kind.currentIndexChanged.connect(self._sync)
        self.mode.currentIndexChanged.connect(self._sync)
        self.default_type.currentIndexChanged.connect(self._sync)
        self.identifier.textChanged.connect(self._sync)
        self._flow_changed()
        self.state.setCurrentIndex(max(0, self.state.findData(row.get("stateId"))))
        for key, combo in self.exits.items():
            combo.setCurrentIndex(max(0, combo.findData(spec.get(key))))

    def _flow_changed(self):
        flow = self.flows.get(self.flow.currentData(), {})
        original_id = self.original["id"] if self.original else None
        occupied = {row["stateId"] for row in (flow.get("inputRounds") or ())
                    if isinstance(row, dict) and row.get("id") != original_id and "stateId" in row}
        all_states = [(state, state) for state in flow.get("states", ())]
        _options(self.state, [("请选择", None), *((label, state) for label, state in all_states
                                                  if state not in occupied)])
        for combo in self.exits.values():
            _options(combo, [("保持当前状态", None), *all_states])
        self._sync()

    def _sync(self):
        kind = self.kind.currentData()
        for widget, visible in (
            (self.region, kind != "integer"), (self.total, kind == "allocation"),
            (self.dictionary, kind == "pattern"), (self.table_region, kind == "pattern"),
            (self.required, self.mode.currentData() == "fixed-count"),
            (self.default_value, kind == "integer" and self.default_type.currentData() == "integer"),
        ):
            self.form.setRowVisible(widget, visible)
        index = self.default_type.findData("integer")
        self.default_type.model().item(index).setEnabled(kind == "integer")
        if kind != "integer" and self.default_type.currentData() == "integer":
            self.default_type.setCurrentIndex(0)
        timers = list(deadline_timers(self.project["document"], self.identifier.text().strip()))
        self.deadline.setText("、".join(timers) if timers else "未绑定。可在「计时与寄存」中让计时器服务此输入轮。")

    def _player_prompt(self):
        prompt = {}
        for key, widget, label in (("action", self.prompt_action, "玩家看到的动作"),
                                   ("field", self.prompt_field, "选项说明")):
            value = widget.text().strip()
            if len(value) > _PROMPT_LIMIT:
                widget.setFocus()
                raise ValueError(f"「{label}」最多 {_PROMPT_LIMIT} 个字符。")
            if value:
                prompt[key] = value
        return prompt

    def accept(self):
        kind = self.kind.currentData()
        mode = self.mode.currentData()
        identifier = self.identifier.text().strip()
        original = self.original or {}
        spec = dict(original.get("collection", {}))
        if kind != spec.get("kind"):
            for key in ("regionId", "total", "dictionary", "tableRegionId"):
                spec.pop(key, None)
        if mode != original.get("mode"):
            spec.pop("required", None)
        spec.update(version=KIND, kind=kind, field=self.field.text().strip(),
                    allowReplace=self.replace.isChecked(), allowWithdraw=self.withdraw.isChecked())
        try:
            prompt = self._player_prompt()
            if prompt:
                spec["prompt"] = prompt
            else:
                spec.pop("prompt", None)
            if kind != "integer":
                spec["regionId"] = self.region.currentData()
            if kind == "allocation":
                spec["total"] = _number(self.total.text(), "分配总量")
            if kind == "pattern":
                spec["dictionary"] = self.dictionary.currentData()
                table = self.table_region.currentData()
                if table:
                    if table == spec["regionId"]:
                        raise ValueError("比较用桌面区域须与候选区域不同。")
                    spec["tableRegionId"] = table
                else:
                    spec.pop("tableRegionId", None)
            if mode == "fixed-count":
                spec["required"] = _number(self.required.text(), "所需份数")
            if self.default_type.currentData() == "integer":
                spec["default"] = _number(self.default_value.text(), "默认值")
            elif self.default_type.currentData() == "empty":
                spec["default"] = None
            else:
                spec.pop("default", None)
        except ValueError as error:
            self.status.setText(str(error))
            return
        for key, combo in self.exits.items():
            value = combo.currentData()
            if value is None:
                spec.pop(key, None)
            else:
                spec[key] = value
        rows = _row_items(self.players)
        chosen = [item.data(_ITEM_ID) for item in rows if item.checkState() == Qt.CheckState.Checked]
        if self.original:
            former = self.original["participantRefs"]
            chosen = [ref for ref in former if ref in chosen] + [ref for ref in chosen if ref not in former]
        row = {**(self.original or {}), "id": identifier, "stateId": self.state.currentData(),
               "participantRefs": chosen, "mode": mode, "collection": spec}
        self.edit = InputRuleEdit(self.flow.currentData(), identifier, row, create=self.original is None)
        result = apply_input_rule(self.project, self.edit)
        if not result.ok:
            self.status.setText(str(result.diagnostics[0]))
            return
        self.project = result.package
        super().accept()


class InputEditorDialog(QDialog):
    def __init__(self, project, parent=None):
        super().__init__(parent)
        self.original = self.project = project
        self.setWindowTitle("多人输入配置")
        self.resize(590, 402)
        layout = QVBoxLayout(self)
        style_dialog(self, "多人输入配置", "选择实状态，配置参与者、提交内容和锁定条件。")
        self.rows = QListWidget()
        layout.addWidget(self.rows, 1)
        actions = QHBoxLayout()
        layout.addLayout(actions)
        self.add = _button(actions, "新增输入轮…", lambda: self.open_form(False))
        self.edit_button = _button(actions, "编辑…", lambda: self.open_form(True))
        self.remove = _button(actions, "移除", self.remove_row)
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
        return tuple(item.data(_ITEM_ID)) if item else None

    def _sync(self):
        self.edit_button.setEnabled(self._selection() is not None)
        self.remove.setEnabled(self._selection() is not None)
        self.confirm.setEnabled(self.changed)

    def refresh(self, preferred=None):
        self.rows.clear()
        for flow_id, row in input_rules(self.project["document"]):
            spec = row["collection"] or {}
            if spec.get("version") != KIND:
                continue
            text = f"{flow_id} / {row['stateId']} · {_KINDS.get(spec.get('kind'), '未配置')} · {row['id']}"
            item = QListWidgetItem(text, self.rows)
            item.setToolTip(text)
            item.setData(_ITEM_ID, (flow_id, row["id"]))
            if preferred == (flow_id, row["id"]):
                self.rows.setCurrentItem(item)
        if self.rows.count() and self.rows.currentItem() is None:
            self.rows.setCurrentRow(0)
        self.add.setEnabled(bool(self.project["document"].get("flows")))
        self.status.setText("" if self.rows.count() else "此工程还没有多人输入轮。")
        if not self.add.isEnabled():
            self.status.setText("请先在流程编辑器中新建流程和实状态。")
        self._sync()

    def open_form(self, existing):
        key = self._selection()
        row = None
        if existing:
            row = next((row for flow, row in input_rules(self.project["document"])
                        if (flow, row["id"]) == key), None)
            if row is None:
                return
        form = InputRuleForm(self.project, key[0] if key else None, row, self)
        try:
            if form.exec() == QDialog.DialogCode.Accepted:
                self.project = form.project
                self.refresh((form.edit.flow_id, form.edit.round_id))
                self.status.setText("局部改动已暂存。")
        finally:
            form.deleteLater()

    def remove_row(self):
        key = self._selection()
        if key is None:
            return
        result = apply_input_rule(self.project, InputRuleEdit(*key, None))
        if not result.ok:
            self.status.setText(str(result.diagnostics[0]))
            return
        self.project = result.package
        self.refresh()
        self.status.setText("已暂存移除此轮。")


def _live_session(window, control):
    if control is None or control is not window._debug_session or control.closed:
        return None
    if not getattr(window, "_debug_use_external", False) and window._debug_generation() != control.generation:
        return None
    live = control.manager.sessions.get(control.session_id)
    return live if live is not None and not live.closed else None


class InputInspectorDialog(QDialog):
    def __init__(self, window, control):
        super().__init__(window)
        self.window = window
        self.control = control
        self.snapshot = {}
        self.source_key = None
        self.generation = None
        self.pending = getattr(control, "_pending_input_command", None)
        self.amounts = {}
        self.setWindowTitle("多人输入试跑")
        self.resize(620, 510)
        layout = QVBoxLayout(self)
        style_dialog(self, "多人输入试跑")
        tabs = QTabWidget()
        layout.addWidget(tabs, 1)
        current = QWidget()
        tabs.addTab(current, "当前轮")
        current_layout = QVBoxLayout(current)
        self.step_hint = _notice()
        current_layout.addWidget(self.step_hint)
        self.form = _scroll_form(current_layout)

        live = _live_session(window, control)
        flows = live.runtime.compiled.flowIndex if live else {}
        flow_choices = [(key, key) for key, flow in flows.items()
                        if any("collection" in row for row in flow.get("inputRounds", ()))]
        self.flow = _picker(flow_choices)
        if len(flow_choices) == 1:
            self.flow.setCurrentIndex(1)
        self.open_button = QPushButton("开放当前输入轮")
        self.open_button.clicked.connect(self.open_round)
        self.flow.currentIndexChanged.connect(self._sync)
        self.player = _choices({})
        self.player.currentIndexChanged.connect(self._change_seat)
        self.next_player_button = QPushButton("下一位未提交")
        self.next_player_button.setAutoDefault(False)
        self.next_player_button.clicked.connect(self.select_next_player)
        self.current_step = _notice()
        self.public_feedback = _notice()
        self.round_status = _notice()
        self.order = _notice()
        self.value_hint = _notice()
        self.role_choice = _choices({})
        self.role_choice.setPlaceholderText("请选择目标或弃权")
        self.role_choice.currentIndexChanged.connect(self._sync)
        self.integer = QLineEdit()
        self.integer.setPlaceholderText("输入整数")
        self.candidates = QListWidget()
        self.candidates.setMinimumHeight(100)
        self.candidates.setMaximumHeight(140)
        self.candidates.itemSelectionChanged.connect(self._selection_changed)
        self.reorder = QWidget()
        reorder_layout = QHBoxLayout(self.reorder)
        reorder_layout.setContentsMargins(0, 0, 0, 0)
        _button(reorder_layout, "上移", lambda: self.move_choice(-1))
        _button(reorder_layout, "下移", lambda: self.move_choice(1))
        reorder_layout.addStretch()
        self.explain_button = QPushButton("查找合法解释")
        self.explain_button.clicked.connect(self.explain)
        self.explanation = _choices({})
        self.explanation.currentIndexChanged.connect(self._sync)
        for label, widget in (
            ("当前步骤", self.current_step), ("公开结果", self.public_feedback),
            ("流程", self.flow), ("", self.open_button), ("调试席位", self.player), ("", self.next_player_button),
            ("输入轮", self.round_status), ("提交顺序", self.order), ("提交内容", self.value_hint),
            ("整数", self.integer), ("选择目标", self.role_choice), ("授权候选", self.candidates), ("调整排列", self.reorder),
            ("", self.explain_button), ("选择解释", self.explanation),
        ):
            self.form.addRow(label, widget)
        commands = QHBoxLayout()
        current_layout.addLayout(commands)
        self.submit_button = _button(commands, "提交", self.submit)
        self.withdraw_button = _button(commands, "撤回", lambda: self._mutate("withdraw"))
        self.lock_button = _button(commands, "锁定本轮", lambda: self._mutate("lock"))
        self.continue_button = _button(commands, "继续结算", self.continue_round)
        self.continue_button.setToolTip("执行待办事件，遇到事件断点时暂停。")
        commands.addStretch()
        self.history = QPlainTextEdit()
        self.history.setReadOnly(True)
        tabs.addTab(self.history, "锁定记录")
        self.status = _notice()
        layout.addWidget(self.status)
        bottom = QHBoxLayout()
        layout.addLayout(bottom)
        self.refresh_button = _button(bottom, "刷新", self.refresh)
        self.retry_button = _button(bottom, "用原命令重试", self.retry)
        bottom.addStretch()
        _button(bottom, "关闭", self.accept)
        self.history.setPlainText("本次调试尚无锁定记录。")
        self.refresh(show_error=self.pending is not None)

    def _command(self, op, args, command_id):
        if _live_session(self.window, self.control) is None:
            return {"ok": False, "error": "当前试玩会话已关闭、更换或失效，请重新开局。"}
        return self.control.manager.input_command(self.control.session_id, command_id, op, args)

    @staticmethod
    def _error(reply):
        error = reply.get("error")
        return (error.get("message") if isinstance(error, dict) else error) or "操作未通过。"

    def _receive_history(self, snapshot):
        records = snapshot.get("history")
        if isinstance(records, list):
            self.history.setPlainText(json.dumps(records, ensure_ascii=False, indent=2)
                                      if records else "本次调试尚无锁定记录。")

    def _render(self, snapshot, player):
        self.snapshot = snapshot
        source = (snapshot.get("roundId"), player, snapshot.get("kind"), tuple(snapshot.get("choices", ())))
        selected_target = self.role_choice.currentData() if source == self.source_key else None
        if source != self.source_key:
            self.source_key = source
            self._draw_values(source[2], source[3])
        elif snapshot.get("generation") != self.generation:
            self._clear_explanations()
        _options(self.role_choice, snapshot.get("roleChoices", ()) if player else (), selected_target)
        self.role_choice.setCurrentIndex(self.role_choice.findData(selected_target)
                                         if selected_target is not None else -1)
        self.generation = snapshot.get("generation")
        self._receive_history(snapshot)
        if snapshot:
            state = "已锁定" if snapshot["locked"] else "可锁定" if snapshot["complete"] else "收集中"
            self.round_status.setText(f"{snapshot['flowId']} / {snapshot['stateId']} · {state}")
            self.round_status.setToolTip(f"{snapshot['roundId']} · 代次 {snapshot['generation']}")
            self.order.setText(" → ".join(snapshot["order"]) or "尚无人提交")
            total = snapshot.get("total")
            hint = "按席位选择或弃权" if "roleChoices" in snapshot else _KINDS[snapshot["kind"]]
            if total is not None:
                hint = f"分配合计须为 {total}。未填写的候选计作 0。"
            if not snapshot.get("players"):
                hint = "这一步没有可行动的玩家。"
            elif snapshot["locked"]:
                hint = "可在「锁定记录」查看本轮选择。"
            elif player is None:
                hint = "请选择调试席位。"
            elif snapshot["kind"] != "integer" and not snapshot["choices"]:
                hint = "当前席位没有可选对象。"
            self.value_hint.setText(hint)
        else:
            self.round_status.setToolTip("")
            self.round_status.setText("当前没有已开放的输入轮。")
            self.order.clear()
            self.value_hint.clear()
        self._sync()

    def _draw_values(self, kind, choices):
        blocked = self.candidates.blockSignals(True)
        try:
            self.integer.clear()
            self.candidates.clear()
            self.amounts.clear()
            mode = (QAbstractItemView.SelectionMode.MultiSelection if kind == "pattern"
                    else QAbstractItemView.SelectionMode.SingleSelection)
            self.candidates.setSelectionMode(mode)
            for value in choices:
                item = QListWidgetItem(self.candidates)
                item.setData(_ITEM_ID, value)
                if kind == "allocation":
                    row = QWidget()
                    layout = QHBoxLayout(row)
                    layout.setContentsMargins(4, 2, 4, 2)
                    label = _notice()
                    label.setText(value)
                    layout.addWidget(label, 1)
                    number = QLineEdit()
                    number.setAccessibleName(f"{value} 的分配数量")
                    number.setPlaceholderText("0")
                    number.setMaximumWidth(110)
                    layout.addWidget(number)
                    self.amounts[value] = number
                    self.candidates.setItemWidget(item, row)
                    item.setSizeHint(row.sizeHint())
                else:
                    item.setText(value)
        finally:
            self.candidates.blockSignals(blocked)
        self._clear_explanations()

    def _clear_explanations(self):
        _options(self.explanation, [("请先查询，再选择解释", None)])

    def _selection_changed(self):
        self._clear_explanations()
        self._sync()

    def _sync(self):
        snapshot = self.snapshot
        kind = snapshot.get("kind")
        player = self.player.currentData()
        pending = self.pending is not None
        live = _live_session(self.window, self.control)
        runtime = live.runtime if live else None
        ended = bool(runtime and (runtime.state.ending or runtime.host.lifecycle.lifecycle == "ended"))
        locked = bool(snapshot.get("locked"))
        unlocked = bool(snapshot and not locked and not pending and live and not ended)
        actor = unlocked and player in snapshot.get("players", ())
        submitted = player in snapshot.get("order", ())
        choices = bool(snapshot.get("choices"))
        explainable = bool(actor and self.candidates.selectedItems())
        for widget, visible in (
            (self.integer, kind == "integer" and "roleChoices" not in snapshot),
            (self.role_choice, bool(snapshot.get("players")) and "roleChoices" in snapshot and not locked), (self.candidates, kind is not None and kind != "integer"),
            (self.reorder, kind == "permutation"), (self.explain_button, kind == "pattern"),
            (self.explanation, kind == "pattern"),
        ):
            self.form.setRowVisible(widget, visible)
        self.player.setEnabled(unlocked and bool(snapshot.get("players")))
        self.next_player_button.setEnabled(unlocked and self._next_unsubmitted_seat() is not None)
        self.role_choice.setEnabled(actor)
        self.integer.setEnabled(actor)
        self.candidates.setEnabled(actor)
        self.reorder.setEnabled(actor and choices)
        self.explanation.setEnabled(actor and self.explanation.count() > 1)
        self.explain_button.setEnabled(explainable)
        flow_id = self.flow.currentData()
        openable = bool(runtime and flow_id and runtime.can_accept_flow_input(flow_id)
                        and flow_id in self._openable_flows(runtime))
        has_events = bool(live and live.port.pending_events)
        self.flow.setEnabled(bool(runtime and not ended and not pending and not snapshot))
        # 叫分等流程可以在上一步结算时自动开放下一轮。再次点击只读取现有轮。
        self.open_button.setText("刷新本轮" if snapshot else "开放当前输入轮")
        self.open_button.setEnabled(unlocked or (openable and not ended and not pending and not snapshot))
        self.continue_button.setEnabled((locked or not snapshot) and has_events and not pending and not ended
                                        and live.status != "error" and not runtime.awaits_input_lock())
        ready = {
            "integer": "roleChoices" not in snapshot or self.role_choice.currentData() is not None,
            "piece": bool(self.candidates.selectedItems()),
            "allocation": choices, "permutation": choices, "pattern": self.explanation.currentData() is not None,
        }.get(kind, False)
        self.submit_button.setText("修改提交" if submitted else "提交")
        self.submit_button.setEnabled(actor and ready and (
            snapshot.get("allowReplace", True) if submitted else not snapshot.get("complete", False)))
        self.withdraw_button.setEnabled(actor and submitted and snapshot.get("allowWithdraw", True))
        self.lock_button.setEnabled(unlocked)
        self.retry_button.setVisible(pending)
        if live is None:
            hint = "当前试玩会话已失效。请重新开局。"
        elif pending:
            hint = "上次操作结果未明。请先刷新核对，或用原命令重试。"
        elif ended:
            hint = "本局已结束。可以查看锁定记录。"
        elif live.status == "error":
            hint = "调试会话执行出错。请到「事件调试」查看状态。"
        elif locked:
            hint = ("本轮已锁定。点击「继续结算」执行待办事件。" if self.continue_button.isEnabled()
                    else "本轮已锁定。当前没有可继续结算的事件。")
        elif snapshot.get("complete"):
            hint = ("提交已收齐。点击「锁定本轮」。" if snapshot.get("players")
                    else "本轮无人需要提交。点「锁定本轮」，再点「继续结算」。")
        elif snapshot:
            missing = [seat for seat in snapshot["players"] if seat not in snapshot["order"]]
            if missing:
                waiting = (f"{len(missing)} 个席位" if "roleChoices" in snapshot else "、".join(missing))
                hint = f"尚未提交的席位：{waiting}。选择席位、填写或选择内容，再点「提交」。"
            else:
                hint = "当前没有可提交的席位。可尝试锁定本轮，由规则检查退出条件。"
        elif self.continue_button.isEnabled():
            hint = "还有事件等待执行。点「继续结算」，再查看下一步。"
        elif openable:
            hint = "点击「开放当前输入轮」，再按席位提交。"
        elif runtime and self._openable_flows(runtime):
            hint = "请选择可开放输入轮的流程。"
        elif has_events:
            hint = "当前状态没有可开放的输入轮。请到「事件调试」推进待办事件。"
        else:
            hint = "当前状态没有可开放的输入轮。"
        self.step_hint.setText(hint)

    @staticmethod
    def _openable_flows(runtime):
        return [flow_id for flow_id, flow in runtime.compiled.flowIndex.items()
                if runtime.can_accept_flow_input(flow_id)
                and any(row.get("stateId") == runtime.flow_states.get(flow_id) and "collection" in row
                        for row in flow.get("inputRounds", ()))]

    def _refresh_public_roles(self, runtime):
        from rules_v1.runtime.role_rules import KIND, visible_roles

        plans = [row for row in (runtime.compiled.readPlans or ())
                 if isinstance(row, dict) and row.get("kind") == KIND] if runtime else []
        flow = next((row["flowId"] for row in plans if row["phase"] == "assign"), None)
        state = runtime.flow_states.get(flow) if flow else None
        self.current_step.setText(f"{flow} / {state}" if state else "")
        self.form.setRowVisible(self.current_step, bool(state))

        vote = {}
        eliminated = []
        winner = None
        for record in visible_roles(runtime, None) if flow else ():
            fields = {field["fieldId"]: field["value"] for field in record["fields"]}
            if type(fields.get("tie")) is bool:
                vote = fields
            if isinstance(fields.get("eliminated"), str):
                eliminated.append(fields["eliminated"])
            if isinstance(fields.get("winner"), str):
                winner = fields["winner"]

        lines = []
        if vote:
            counts = {key.removeprefix("votes:"): value for key, value in vote.items()
                      if key.startswith("votes:") and type(value) is int and value > 0}
            tally = "、".join(f"{seat} {count} 票" for seat, count in counts.items())
            tied = [seat for seat, count in counts.items() if count == max(counts.values())]
            lines.append(f"最近投票：{tally or '没有有效票'}" + ("（同票）" if vote["tie"] else ""))
            active_vote = runtime.is_active_flow(flow) and any(
                row["phase"] == "vote" and row["stateId"] == state for row in plans)
            if not winner and active_vote and vote.get("ballot") == 1 and vote["tie"] and len(tied) > 1:
                lines.append("本轮仅可投给并列最高票的席位：" + "、".join(tied))
        if eliminated:
            lines.append("已出局：" + "、".join(eliminated))
        if winner:
            lines.append("本局平局。" if winner == "draw" else f"获胜：{winner}")
        self.public_feedback.setText("\n".join(lines))
        self.form.setRowVisible(self.public_feedback, bool(lines))

    def refresh(self, *, show_error=True):
        player = self.player.currentData()
        try:
            reply = self._command("view", {"player": player}, self.control.next_command_id())
        except (OSError, RuntimeError):
            reply = {"ok": False, "error": "无法取得当前输入轮，请刷新。"}
        view = reply.get("view") if reply.get("ok") else None
        live = _live_session(self.window, self.control)
        self._refresh_public_roles(live.runtime if live else None)
        if live:
            runtime = live.runtime
            available = self._openable_flows(runtime)
            if len(available) == 1 and self.flow.currentData() != available[0]:
                self.flow.setCurrentIndex(self.flow.findData(available[0]))
            if view:
                self._receive_history(view)
                binding = runtime.input_binding or {}
                if binding.get("instanceId") != runtime.flow_instance(view["flowId"]):
                    view = None
        # A view without an explicit actor may fall back to the first seat.
        options = view.get("players", ()) if view else ()
        preferred = player if player in options else None
        submitted = set(view.get("order", ())) if view else set()
        seats = [(f"{p} · 已提交" if p in submitted else p, p) for p in options]
        prompt = "请选择调试席位" if seats else ("本轮无人需要提交" if view else "尚未开放")
        _options(self.player, [(prompt, None), *seats], preferred)
        if view:
            if not preferred or view["locked"]:
                view = {**view, "choices": []}
                if "roleChoices" in view:
                    view["roleChoices"] = []
            self._render(view, preferred)
            if show_error:
                self.status.setText("已刷新。")
        else:
            self._render({}, None)
            if show_error and (live is None or self._error(reply) not in (
                    "操作未通过。", "BUSINESS-001: 请先开放当前状态的输入轮")):
                self.status.setText(self._error(reply))
            else:
                self.status.clear()
        if self.pending is not None and show_error:
            self.status.setText("上次操作结果未明。请核对状态和记录，或用原命令重试。")

    def _change_seat(self):
        # Suppress previous seat's private widgets before requesting the next seat's projection.
        self._render({}, None)
        self.refresh()

    def _next_unsubmitted_seat(self):
        if self.snapshot.get("complete"):
            return None
        seats = list(self.snapshot.get("players", ()))
        current = self.player.currentData()
        if current in seats:
            index = seats.index(current)
            seats = seats[index + 1:] + seats[:index]
        submitted = set(self.snapshot.get("order", ()))
        return next((seat for seat in seats if seat not in submitted), None)

    def select_next_player(self):
        if self.next_player_button.isEnabled():
            seat = self._next_unsubmitted_seat()
            if seat is not None:
                self.player.setCurrentIndex(self.player.findData(seat))

    def move_choice(self, offset):
        index = self.candidates.currentRow()
        if index < 0 or not 0 <= index + offset < self.candidates.count():
            return
        self.candidates.insertItem(index + offset, self.candidates.takeItem(index))
        self.candidates.setCurrentRow(index + offset)

    def explain(self):
        args = {"player": self.player.currentData(), "members": self._members()}
        key = self.source_key, self.snapshot.get("generation")
        self._clear_explanations()
        try:
            reply = self._command("explain", args, self.control.next_command_id())
        except (OSError, RuntimeError):
            self.status.setText("无法取得牌型解释，请重试。")
            return
        if not reply.get("ok"):
            self.status.setText(self._error(reply))
            return
        result = reply["view"]
        expected = (result["roundId"], args["player"], result["kind"], tuple(result["choices"]))
        if (expected, result["generation"]) != key:
            self.refresh(show_error=False)
            self.status.setText("轮次或候选已变化，请重新查询解释。")
            return
        allowed = [(row["label"], row["id"]) for row in result.get("explanations", ())]
        _options(self.explanation, [("请选择本次提交采用的解释", None), *allowed])
        self._sync()
        self.status.setText("请选择要提交的解释。" if allowed else "当前牌组没有可提交的解释。")

    def _members(self):
        return [item.data(_ITEM_ID) for item in self.candidates.selectedItems()]

    def submit(self):
        try:
            kind = self.snapshot["kind"]
            if kind == "integer":
                value = self.role_choice.currentData() if "roleChoices" in self.snapshot else _number(self.integer.text(), "提交值")
            elif kind == "permutation":
                value = [item.data(_ITEM_ID) for item in _row_items(self.candidates)]
            elif kind == "allocation":
                value = {ref: _number(cell.text() or "0", ref) for ref, cell in self.amounts.items()}
                if any(number < 0 for number in value.values()):
                    raise ValueError("分配数量不可为负数。")
                total = self.snapshot.get("total")
                if total is not None and sum(value.values()) != total:
                    raise ValueError(f"分配合计须为 {total}。")
            elif kind == "piece":
                value = self._members()[0]
            else:
                value = {"members": self._members(), "explanationId": self.explanation.currentData()}
        except ValueError as error:
            self.status.setText(str(error))
            return
        self._mutate("submit", value=value)

    def open_round(self):
        if self.snapshot and self.open_button.isEnabled():
            self.refresh()
        elif self.open_button.isEnabled():
            self._perform("open", {"flowId": self.flow.currentData()}, self.control.next_command_id())

    def continue_round(self):
        from sqlite3 import Error as DatabaseError

        self._sync()
        if not self.continue_button.isEnabled():
            return
        try:
            live = _live_session(self.window, self.control)
            if not self.snapshot and live and live.plan_source == "author":
                # 等待发身份等事件时，开局步骤可能禁止玩家提交。沿用事件调试的作者调度。
                from .debug_session import CommandResult
                ticket = self.control.next_command_id()
                prior = len(live.port.trace)
                reply = self.control.manager.schedule_command(self.control.session_id, ticket, "run")
                result = CommandResult("run", ticket, reply.get("ok", False),
                                       {**reply, "trace": reply.get("traceAll", [])[prior:]})
                self.control.last = result
            else:
                result = self.control.run()
        except (OSError, RuntimeError, DatabaseError):
            message = "结算结果未明。已刷新当前状态，请到「事件调试」核对执行记录。"
        else:
            if not result.ok:
                message = "继续结算未完成。请到「事件调试」查看原因和已提交的记录。"
            elif (result.value("requestId") != result.command_id
                  or result.value("sessionId") != self.control.session_id):
                message = "结算回执与当前会话不符。请到「事件调试」核对执行记录。"
            elif any(row.get("phase") == "failed" for row in result.executed()):
                message = "有事件执行失败。请到「事件调试」查看原因和已提交的记录。"
            elif (result.status() == "paused-at-breakpoint"
                  or result.value("schedule", {}).get("phase") == "breakpoint"):
                message = "已停在事件断点。请到「事件调试」单步执行或调整断点。"
            elif result.executed():
                message = "已执行待办事件。请按当前步骤继续。"
            else:
                message = "本次没有执行事件。请核对当前步骤，或到「事件调试」查看待办。"
        self.refresh(show_error=False)
        self.status.setText(message)
        self.window._after_debug_command()

    def _mutate(self, op, **extra):
        if not self.snapshot or self.pending:
            return
        self._perform(op, {"player": self.player.currentData(), "roundId": self.snapshot["roundId"],
                           "generation": self.snapshot["generation"], **extra}, self.control.next_command_id())

    def retry(self):
        if self.pending is not None:
            self._perform(*self.pending)

    def _perform(self, op, args, command_id):
        try:
            reply = self._command(op, args, command_id)
        except (OSError, RuntimeError):
            self.pending = (op, deepcopy(args), command_id)
            self.control._pending_input_command = self.pending
            self.refresh()
        else:
            self.pending = self.control._pending_input_command = None
            if reply.get("ok"):
                self._receive_history(reply["view"])
            self.refresh(show_error=False)
            success = {"open": "输入轮已开放。", "submit": "提交已接纳。",
                       "withdraw": "提交已撤回。", "lock": "已锁定，记录见「锁定记录」。"}
            self.status.setText(success[op] if reply.get("ok") else self._error(reply))
        self.window._after_debug_command()


def show_input_editor(window) -> bool:
    original = window.applied
    if not original or not supported(original):
        window._set_status("请在「工程与版本」新建或打开双 0.2.12 工程。", error=True)
        return False
    dialog = InputEditorDialog(original, window)
    try:
        if dialog.exec() != QDialog.DialogCode.Accepted or not dialog.changed:
            return False
        if window.applied is not original:
            window._set_status("工程已经变化，请重新打开多人输入配置。", error=True)
            return False
        window._adopt_agent(dialog.project)
        window._set_status("多人输入已写入草稿。保存后可重新编译开局。")
        return True
    finally:
        dialog.deleteLater()


def show_input_inspector(window) -> bool:
    control = window._debug_session
    if _live_session(window, control) is None or not callable(getattr(control.manager, "input_command", None)):
        window._set_status("请用当前工程编译并开局，再试跑多人输入。", error=True)
        return False
    dialog = InputInspectorDialog(window, control)
    try:
        dialog.exec()
        return True
    finally:
        dialog.deleteLater()

