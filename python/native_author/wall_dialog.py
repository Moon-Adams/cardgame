"""Qt form for an ordered draw, an explicit discard and its response branches."""
from copy import deepcopy

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QHBoxLayout, QLineEdit, QListWidget, QListWidgetItem,
    QVBoxLayout, QWidget,
)

from .card_ui import style_dialog
from .host_fields_dialog import _buttons, _choices, _notice, _number, _scroll_form
from .host_rules import supported
from .input_dialog import _button
from .response_dialog import _event_choices, _ids, _pick
from .response_rules import EXITS, child_flows, player_ids, root_events
from .wall_rules import (
    ENDS, DrawResponseEdit, DrawResponseRule, WallDraw, apply_draw_response_rule, cards,
    ordered_regions, read_draw_response_rule, regions, root_states, wall_rule_ids,
)


_ROLE = Qt.ItemDataRole.UserRole
_CHECKED = Qt.CheckState.Checked
_END_CHOICES = [(label, end) for end, label in ENDS.items()]


def _combo(rows, selected=None, blank="请选择"):
    control = _choices({})
    _pick(control, rows, selected, blank=blank, keep_unavailable=True)
    return control


class WallOptionRow(QWidget):
    def __init__(self, owner, value):
        super().__init__()
        self.event_choice = _combo((), value.get("eventId"), "响应事件")
        self.event_choice.setAccessibleName("响应事件")
        self.priority = QLineEdit(str(value.get("priority", 0)))
        self.priority.setAccessibleName("响应优先级")
        self.priority.setMaximumWidth(82)
        self.next_state = _combo(_ids(root_states(owner.project)), value.get("nextState"),
                                 "沿用默认续点")
        self.next_state.setAccessibleName("获选后的续点")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.event_choice, 2)
        layout.addWidget(self.priority)
        layout.addWidget(self.next_state, 2)
        _button(layout, "移除", lambda: owner.remove_option(self))
        self.event_choice.currentIndexChanged.connect(owner.sync_replacement_events)

    def value(self):
        row = {"eventId": self.event_choice.currentData(), "outcome": "resume",
               "priority": _number(self.priority.text(), "响应优先级")}
        if self.next_state.currentData() is not None:
            row["nextState"] = self.next_state.currentData()
        return row


class WallRuleForm(QDialog):
    def __init__(self, project, rule=None, parent=None):
        super().__init__(parent)
        self.project = project
        self.original = rule
        self.response = rule.response if rule else {}
        self.edit = None
        self.setWindowTitle("配置牌墙与弃置响应")
        self.resize(660, 660)
        layout = QVBoxLayout(self)
        style_dialog(self, "牌墙与弃置响应",
                     "先在开局设置有序区域，在事件表建立抽牌、弃置和响应事件。每次抽一张，空区时事件失败。")
        form = _scroll_form(layout)
        self.identifier = QLineEdit(self.response.get("id", ""))
        self.identifier.setMaxLength(100)
        self.identifier.setReadOnly(rule is not None)
        self.draw_event = _combo(_event_choices(root_events(project)), rule.draw.event_id if rule else None)
        self.draw_source = _combo(_ids(ordered_regions(project)), rule.draw.source if rule else None,
                                  "请选择有序区域")
        self.draw_end = _combo(_END_CHOICES, rule.draw.end if rule else "front")
        self.hand = _combo(_ids(regions(project)), rule.hand if rule else None)
        self.discard_event = _combo(_event_choices(root_events(project)), rule.discard_event if rule else None)
        self.discard_region = _combo(_ids(regions(project)), rule.discard_region if rule else None)
        self.discard_member = _combo(_ids(cards(project)), rule.discard_member if rule else None)
        self.discard_member.setToolTip("绑定一张实例。它须位于手牌区，公开范围由区域约束和卡牌朝向决定。")
        self.child = _combo(_ids(child_flows(project)), self.response.get("childFlowId"))
        for label, control in (
            ("窗口编号", self.identifier), ("抽牌事件", self.draw_event),
            ("有序牌源", self.draw_source), ("抽牌端", self.draw_end), ("手牌区", self.hand),
            ("弃置事件", self.discard_event), ("弃置区", self.discard_region),
            ("弃置牌实例", self.discard_member), ("响应子流程", self.child),
        ):
            form.addRow(label, control)

        self.players = QListWidget()
        self.players.setMaximumHeight(110)
        selected = list(self.response.get("players", ()))
        known = player_ids(project)
        for player in dict.fromkeys([*selected, *known]):
            item = QListWidgetItem(player if player in known else f"已失效 · {player}", self.players)
            item.setData(_ROLE, player)
            item.setCheckState(_CHECKED if player in selected else Qt.CheckState.Unchecked)
        form.addRow("响应玩家（同分从上往下）", self.players)
        controls = QWidget()
        order = QHBoxLayout(controls)
        order.setContentsMargins(0, 0, 0, 0)
        self.up = _button(order, "上移", lambda: self.move_player(-1))
        self.down = _button(order, "下移", lambda: self.move_player(1))
        order.addStretch()
        form.addRow("", controls)
        self.players.currentRowChanged.connect(self.sync_player_order)
        self.sync_player_order()

        self.options = []
        options_panel = QWidget()
        self.option_layout = QVBoxLayout(options_panel)
        self.option_layout.setContentsMargins(0, 0, 0, 0)
        self.add_option = _button(self.option_layout, "添加响应动作", lambda: self.append_option({}))
        form.addRow("响应动作、优先级和续点（数值大的优先）", options_panel)
        self.default_state = _combo(_ids(root_states(project)), self.response.get("nextState"),
                                    "返回原状态")
        self.default_state.setToolTip("全员放弃或恢复响应失败时采用。未设独立续点的获选动作也沿用此项。")
        form.addRow("默认续点", self.default_state)
        self.on_exit = _combo([(label, key) for key, label in EXITS.items()],
                              self.response.get("onExit", "discard"))
        form.addRow("父流程退出时的待投递", self.on_exit)

        replacement = rule.replacement if rule else None
        self.use_replacement = QCheckBox("向手牌区额外抽一张")
        self.use_replacement.setChecked(replacement is not None)
        self.replacement_event = _combo((), replacement.event_id if replacement else None)
        self.replacement_source = _combo(_ids(ordered_regions(project)),
                                         replacement.source if replacement else None, "请选择有序区域")
        self.replacement_end = _combo(_END_CHOICES, replacement.end if replacement else "back")
        form.addRow("补牌", self.use_replacement)
        form.addRow("执行补牌的事件", self.replacement_event)
        form.addRow("有序补牌来源", self.replacement_source)
        form.addRow("补牌端", self.replacement_end)
        self.replacement_event.setToolTip("可选普通根流程事件，或只在某个响应动作获选时补牌。")

        for value in self.response.get("options", ()):
            self.append_option(value)
        self.child.currentIndexChanged.connect(self.sync_options)
        self.use_replacement.toggled.connect(self.sync_replacement_events)
        self.sync_options()

        self.status = _notice()
        layout.addWidget(self.status)
        self.confirm = _buttons(layout, self, "暂存配置")
        if not ordered_regions(project) or len(root_events(project)) < 2 or not child_flows(project):
            self.status.setText("请先设置有序牌源、至少两个根流程事件和一个有入口状态的响应子流程。")
            self.confirm.setEnabled(False)

    def child_events(self):
        doc = self.project["document"]
        child = self.child.currentData()
        state = next((flow["states"][0] for flow in doc.get("flows", ())
                      if flow["id"] == child and flow.get("states")), None)
        if state is None:
            return []
        return [event for event in doc.get("events", ())
                if event["flowId"] == child and (event.get("binding") or {}).get("state") == state
                and not any(event.get(key) for key in ("control", "trigger", "condition", "conditionGraph"))]

    def sync_player_order(self):
        index = self.players.currentRow()
        self.up.setEnabled(index > 0)
        self.down.setEnabled(0 <= index < self.players.count() - 1)

    def move_player(self, offset):
        index = self.players.currentRow()
        self.players.insertItem(index + offset, self.players.takeItem(index))
        self.players.setCurrentRow(index + offset)

    def append_option(self, value):
        option = WallOptionRow(self, value)
        self.options.append(option)
        self.option_layout.insertWidget(len(self.options) - 1, option)
        self.sync_options()

    def remove_option(self, option):
        self.options.remove(option)
        self.option_layout.removeWidget(option)
        option.hide()
        option.deleteLater()
        self.sync_options()

    def sync_options(self):
        events = self.child_events()
        for option in self.options:
            _pick(option.event_choice, _event_choices(events), option.event_choice.currentData(),
                  blank="响应事件", keep_unavailable=True)
        self.add_option.setEnabled(len(self.options) < len(events))
        self.sync_replacement_events()

    def sync_replacement_events(self):
        enabled = self.use_replacement.isChecked()
        for control in (self.replacement_event, self.replacement_source, self.replacement_end):
            control.setEnabled(enabled)
        selected = {option.event_choice.currentData() for option in self.options}
        choices = [*_event_choices(root_events(self.project)),
                   *_event_choices(event for event in self.child_events() if event["id"] in selected)]
        _pick(self.replacement_event, choices, self.replacement_event.currentData(), keep_unavailable=True)

    def accept(self):
        try:
            options = [option.value() for option in self.options]
        except ValueError as error:
            self.status.setText(str(error))
            return
        response = deepcopy(dict(self.response))
        key = self.identifier.text().strip()
        response.update(id=key, eventId=self.discard_event.currentData(), timing="after",
                        childFlowId=self.child.currentData(), options=options, onExit=self.on_exit.currentData(),
                        players=[self.players.item(i).data(_ROLE) for i in range(self.players.count())
                                 if self.players.item(i).checkState() == _CHECKED])
        if self.default_state.currentData() is None:
            response.pop("nextState", None)
        else:
            response["nextState"] = self.default_state.currentData()
        replacement = None
        if self.use_replacement.isChecked():
            replacement = WallDraw(self.replacement_event.currentData(),
                                   self.replacement_source.currentData(), self.replacement_end.currentData())
        value = DrawResponseRule(
            WallDraw(self.draw_event.currentData(), self.draw_source.currentData(), self.draw_end.currentData()),
            self.hand.currentData(), self.discard_event.currentData(), self.discard_region.currentData(),
            self.discard_member.currentData(), response, replacement)
        self.edit = DrawResponseEdit(key, value, create=self.original is None)
        result = apply_draw_response_rule(self.project, self.edit)
        if not result.ok:
            self.status.setText(str(result.diagnostics[0]))
            return
        self.project = result.package
        super().accept()


class WallEditorDialog(QDialog):
    def __init__(self, project, parent=None):
        super().__init__(parent)
        self.original = self.project = project
        self.setWindowTitle("牌墙、弃牌与响应")
        self.resize(560, 400)
        layout = QVBoxLayout(self)
        style_dialog(self, "牌墙、弃牌与响应", "选择从哪端摸牌、弃到哪里，以及谁可以在弃牌后行动。")
        self.rules = QListWidget()
        self.rules.setAccessibleName("牌墙规则")
        layout.addWidget(self.rules, 1)
        actions = QHBoxLayout()
        _button(actions, "新增配置", lambda: self.open_form(new=True))
        self.modify = _button(actions, "编辑配置", self.open_form)
        self.remove_button = _button(actions, "移除配置", self.remove)
        actions.addStretch()
        layout.addLayout(actions)
        self.status = _notice()
        layout.addWidget(self.status)
        self.confirm = _buttons(layout, self, "应用到工程草稿")
        self.rules.currentItemChanged.connect(self.sync_selection)
        self.rules.itemDoubleClicked.connect(lambda: self.open_form())
        self.refresh()

    def selected(self):
        item = self.rules.currentItem()
        return item.data(_ROLE) if item else None

    def refresh(self, selected=None):
        self.rules.clear()
        for key in wall_rule_ids(self.project):
            rule = read_draw_response_rule(self.project, key)
            label = key
            if rule:
                side = "首张" if rule.draw.end == "front" else "末张"
                label += (f"　·　{len(rule.response.get('options', ()))} 种响应\n"
                          f"{rule.draw.source}（{side}） → {rule.hand} → {rule.discard_region}")
            item = QListWidgetItem(label, self.rules)
            item.setData(_ROLE, key)
            if selected == key:
                self.rules.setCurrentItem(item)
        if not self.rules.currentItem() and self.rules.count():
            self.rules.setCurrentRow(0)
        self.confirm.setEnabled(self.project != self.original)
        self.sync_selection()

    def sync_selection(self):
        self.modify.setEnabled(self.selected() is not None)
        self.remove_button.setEnabled(self.selected() is not None)
        self.status.setText("" if self.rules.count() else "工程尚未配置牌墙规则。")

    def open_form(self, new=False):
        key = None if new else self.selected()
        rule = read_draw_response_rule(self.project, key) if key else None
        if not new and rule is None:
            self.status.setText("配置对应的调用或区域已经变化，请核对事件和开局设置。")
            return
        form = WallRuleForm(self.project, rule, self)
        try:
            if form.exec() == QDialog.DialogCode.Accepted:
                self.project = form.project
                self.refresh(form.edit.rule_id)
        finally:
            form.deleteLater()

    def remove(self):
        key = self.selected()
        if key is None:
            return
        result = apply_draw_response_rule(self.project, DrawResponseEdit(key, None))
        if not result.ok:
            self.status.setText(str(result.diagnostics[0]))
            return
        self.project = result.package
        self.refresh()
        self.status.setText("已暂存移除。应用到工程草稿后生效。")


def show_wall_editor(window) -> bool:
    original = window.applied
    if not original or not supported(original):
        window._set_status("请在「工程与版本」新建或打开双 0.2.12 工程。", error=True)
        return False
    dialog = WallEditorDialog(original, window)
    try:
        if dialog.exec() != QDialog.DialogCode.Accepted or dialog.project == original:
            return False
        if window.applied is not original:
            window._set_status("工程已经变化，请重新打开牌墙配置。", error=True)
            return False
        window._adopt_agent(dialog.project)
        window._set_status("牌墙规则已写入草稿。保存后可重新编译开局。")
        return True
    finally:
        dialog.deleteLater()
