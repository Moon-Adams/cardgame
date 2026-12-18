"""Edit a match's opening steps and input policy in the native rules workspace."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout,
    QLabel, QLineEdit, QListWidget, QListWidgetItem, QPushButton, QScrollArea,
    QTabWidget, QVBoxLayout, QWidget,
)

from .card_ui import label, style_dialog, tone
from .flow_rules import apply_flow_rules
from rules_v1.runtime.flow_start import FLOW_START_VERSION


class OrderedEvents(QWidget):
    def __init__(self, name: str) -> None:
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        toolbar = QHBoxLayout()
        self.options = QComboBox()
        self.options.setAccessibleName(f"{name}可选事件")
        toolbar.addWidget(self.options, 1)
        self.add_button = QPushButton("加入")
        toolbar.addWidget(self.add_button)
        self.add_button.clicked.connect(self._add)
        layout.addLayout(toolbar)

        self.events = QListWidget()
        self.events.setAccessibleName(f"{name}执行顺序")
        self.events.setMaximumHeight(115)
        layout.addWidget(self.events)
        toolbar = QHBoxLayout()
        self.controls = [QPushButton(text) for text in ("上移", "下移", "移除")]
        for button in self.controls:
            toolbar.addWidget(button)
        toolbar.addStretch(1)
        layout.addLayout(toolbar)
        self.controls[0].clicked.connect(lambda: self._move(-1))
        self.controls[1].clicked.connect(lambda: self._move(1))
        self.controls[2].clicked.connect(self._remove)
        self.events.currentRowChanged.connect(self._refresh_buttons)
        self.options.currentIndexChanged.connect(self._refresh_buttons)
        self._refresh_buttons()

    def options_for(self, options: list[str]) -> None:
        self.options.clear()
        self.options.addItems(options)
        self._refresh_buttons()

    def set_values(self, values: list[str]) -> None:
        self.events.clear()
        self.events.addItems(values)
        self._refresh_buttons()

    def values(self) -> list[str]:
        return [self.events.item(row).text() for row in range(self.events.count())]

    def _refresh_buttons(self, *_: object) -> None:
        current = self.events.currentRow()
        self.add_button.setEnabled(
            self.options.currentIndex() >= 0 and self.options.currentText() not in self.values())
        self.controls[0].setEnabled(current > 0)
        self.controls[1].setEnabled(0 <= current < self.events.count() - 1)
        self.controls[2].setEnabled(current >= 0)

    def _add(self) -> None:
        self.events.addItem(self.options.currentText())
        self.events.setCurrentRow(self.events.count() - 1)

    def _remove(self) -> None:
        self.events.takeItem(self.events.currentRow())
        self._refresh_buttons()

    def _move(self, offset: int) -> None:
        current = self.events.currentRow()
        target = current + offset
        if current >= 0 and 0 <= target < self.events.count():
            self.events.insertItem(target, self.events.takeItem(current))
            self.events.setCurrentRow(target)


class FlowRulesDialog(QDialog):
    def __init__(self, project: Mapping, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._project = project
        self.candidate: dict[str, Any] | None = None
        doc = project["document"]
        self._flows = {row["id"]: row["states"] for row in doc.get("flows") or []}
        self._players = [row["id"] for row in doc.get("definitions") or []
                         if row.get("kind") == "player"]
        self._events = [row for row in doc.get("events") or []
                        if "segments" in row and not row.get("control")]
        saved = (doc.get("initialSetup") or {}).get("flowStart")
        self._saved = saved
        self._baseline: dict | None = None
        self._drafts = {saved["flowId"]: saved} if saved else {}
        self._current_flow: str | None = None
        self._leaf_draft: dict[str, dict] = {}
        self._active_leaf: str | None = None
        self._changing_flow = False

        self.setWindowTitle("流程开局与输入")
        self.resize(570, 540)
        layout = QVBoxLayout(self)
        style_dialog(self, "流程开局与输入", "配置开局事件、入口实状态及各叶的操作权限。")
        self.enabled = QCheckBox("在本工程启用流程开局配置")
        self.enabled.setChecked(saved is not None)
        layout.addWidget(self.enabled)

        self.tabs = QTabWidget()
        layout.addWidget(self.tabs, 1)
        self._build_opening()
        self._build_leaves()

        self.status = QLabel()
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        tone(self.status, "error")
        self.status.hide()
        layout.addWidget(self.status)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.submit_button = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.submit_button.setText("应用")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.enabled.toggled.connect(self.tabs.setEnabled)
        self.tabs.setEnabled(self.enabled.isChecked())

        if (doc.get("schemaVersion"), doc.get("semanticVersion")) not in (("0.2.11", "0.2.11"), ("0.2.12", "0.2.12")):
            self._unavailable("此功能需要规则与语义版本均为 0.2.11。当前工程仍可使用原有流程编辑。")
        elif not self._flows:
            self._unavailable("请先在流程编辑器中创建一个流程和至少一个实状态。")
        else:
            self.flow.currentIndexChanged.connect(self._load_flow)
            flow_index = self.flow.findText(saved["flowId"]) if saved else 0
            self.flow.setCurrentIndex(flow_index)
            self._load_flow()
            self._baseline = self._config()

    def _unavailable(self, message: str) -> None:
        self.enabled.setEnabled(False)
        self.tabs.setEnabled(False)
        self.submit_button.setEnabled(False)
        self.status.setText(message)
        self.status.show()

    def _page(self, title: str) -> QVBoxLayout:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        page = QWidget()
        scroll.setWidget(page)
        self.tabs.addTab(scroll, title)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(8, 8, 8, 8)
        return layout

    def _build_opening(self) -> None:
        layout = self._page("开始")
        form = QFormLayout()
        self.flow = QComboBox()
        self.flow.addItems(self._flows)
        self.entry = QComboBox()
        form.addRow("主流程", self.flow)
        form.addRow("入口实状态", self.entry)
        layout.addLayout(form)
        for message in (
                "全局开局事件先于入口创建，按下列顺序执行。请先在事件编辑器保存各事件的段。",
                "各实状态的入场事件在「实状态」页设置。开局失败时，在原生调试会话继续本次开始。"):
            hint = label(message, "muted")
            hint.setWordWrap(True)
            layout.addWidget(hint)
        self.global_events = OrderedEvents("全局开局")
        layout.addWidget(self.global_events)
        layout.addStretch(1)

    def _build_leaves(self) -> None:
        layout = self._page("实状态")
        form = QFormLayout()
        self.leaf = QComboBox()
        self.group = QLineEdit()
        self.group.setPlaceholderText("留空表示未分组")
        self.input = QComboBox()
        self.input.addItem("开放普通输入", "open")
        self.input.addItem("锁定普通输入", "locked")
        form.addRow("实状态", self.leaf)
        form.addRow("虚父组标识", self.group)
        form.addRow("普通输入", self.input)
        layout.addLayout(form)
        hint = label("相同组标识归为一组。行动者留空时，本局所有玩家均有资格输入。", "muted")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.actors = QListWidget()
        self.actors.setMaximumHeight(100)
        self.actors.setAccessibleName("行动者，可多选")
        for player in self._players:
            item = QListWidgetItem(player)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Unchecked)
            self.actors.addItem(item)
        actor_label = QLabel("行动者")
        actor_label.setBuddy(self.actors)
        layout.addWidget(actor_label)
        layout.addWidget(self.actors)
        self.entry_help = label("进入当前实状态时执行的事件（使用结果段，按列表顺序）", "muted")
        self.entry_help.setWordWrap(True)
        layout.addWidget(self.entry_help)
        self.enter_events = OrderedEvents("入场")
        layout.addWidget(self.enter_events)
        layout.addStretch(1)
        self.leaf.currentIndexChanged.connect(self._load_leaf)

    def _save_leaf(self) -> None:
        if self._active_leaf is None:
            return
        actors = [item.text() for row in range(self.actors.count())
                  if (item := self.actors.item(row)).checkState() == Qt.CheckState.Checked]
        self._leaf_draft[self._active_leaf] = {
            "id": self._active_leaf, "group": self.group.text().strip(),
            "actors": actors, "input": self.input.currentData(),
            "enterEvents": self.enter_events.values(),
        }

    def _event_options(self, leaf: str | None = None) -> list[str]:
        return [row["id"] for row in self._events
                if row.get("flowId") == self._current_flow
                and (leaf is None or ((row.get("binding") or {}).get("state") == leaf
                                     and not row["segments"].get("paymentInvocationIds")))]

    def _load_leaf(self, *_: object) -> None:
        if self._changing_flow:
            return
        self._save_leaf()
        self._active_leaf = self.leaf.currentText() or None
        draft = self._leaf_draft.get(self._active_leaf, {})
        self.group.setText(draft.get("group", ""))
        self.input.setCurrentIndex(self.input.findData(draft.get("input", "open")))
        for row in range(self.actors.count()):
            item = self.actors.item(row)
            item.setCheckState(Qt.CheckState.Checked if item.text() in draft.get("actors", ())
                               else Qt.CheckState.Unchecked)
        self.enter_events.options_for(self._event_options(self._active_leaf))
        self.enter_events.set_values(draft.get("enterEvents", []))

    def _config(self) -> dict[str, Any]:
        self._save_leaf()
        groups: dict[str, list[str]] = {}
        states: list[dict] = []
        for leaf, draft in self._leaf_draft.items():
            if draft["group"]:
                groups.setdefault(draft["group"], []).append(leaf)
            if draft["actors"] or draft["input"] != "open" or draft["enterEvents"]:
                states.append({key: value for key, value in draft.items() if key != "group"})
        return {
            "version": FLOW_START_VERSION, "flowId": self._current_flow,
            "entryState": self.entry.currentText(), "startEvents": self.global_events.values(),
            "groups": [{"id": group_id, "states": leaves} for group_id, leaves in groups.items()],
            "states": states,
        }

    def _load_flow(self, *_: object) -> None:
        flow_id = self.flow.currentText()
        if not flow_id or flow_id == self._current_flow:
            return
        if self._current_flow:
            self._drafts[self._current_flow] = self._config()
        self._changing_flow = True
        self._current_flow = flow_id
        saved = self._drafts.get(flow_id, {})
        leaves = self._flows[flow_id]
        grouped = {state: row["id"] for row in saved.get("groups", []) for state in row["states"]}
        states = {rule["id"]: rule for rule in saved.get("states", [])}
        self._leaf_draft = {leaf: {"id": leaf, "actors": [], "input": "open", "enterEvents": [],
                                  **states.get(leaf, {}), "group": grouped.get(leaf, "")}
                            for leaf in leaves}
        self._active_leaf = None
        self.entry.clear()
        self.entry.addItems(leaves)
        self.leaf.clear()
        self.leaf.addItems(leaves)
        selected = self.entry.findText(saved.get("entryState", leaves[0] if leaves else ""))
        self.entry.setCurrentIndex(selected)
        self.leaf.setCurrentIndex(selected)
        self.global_events.options_for(self._event_options())
        self.global_events.set_values(saved.get("startEvents", []))
        self._changing_flow = False
        self._load_leaf()

    def accept(self) -> None:
        edit = self._config() if self.enabled.isChecked() else None
        if self._saved is not None and edit == self._baseline:
            edit = self._saved
        result = apply_flow_rules(self._project, edit)
        if not result.ok:
            self.status.setText("\n".join(str(problem) for problem in result.diagnostics[:3]))
            self.status.show()
            self.status.setFocus()
            return
        self.candidate = result.package
        super().accept()
