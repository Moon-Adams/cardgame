"""作者将布局元素连接到一个由玩家提交的事件入口。"""
from __future__ import annotations

from collections import Counter
from typing import Any, Mapping

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtWidgets import (
    QComboBox, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget,
)

from . import layout_model as lm


ACTION_BINDING_KEY = "invocationSpecId"


def _rows(value: Any, item_type: type) -> list:
    return [row for row in value if isinstance(row, item_type)] if isinstance(value, list) else []


def _action_choices(project: Mapping[str, Any]) -> dict[str, str]:
    """根据工程声明选出事件入口。实际行动资格由对局投影决定。"""
    document = project.get("document") or {}
    setup = document.get("initialSetup") or {}
    flow_start = setup.get("flowStart")
    flow_start = flow_start if isinstance(flow_start, Mapping) else {}
    leaves = {flow["id"]: flow.get("states") or [] for flow in document.get("flows") or []}
    automatic = set(_rows(flow_start.get("startEvents"), str))
    for state in _rows(flow_start.get("states"), Mapping):
        automatic.update(_rows(state.get("enterEvents"), str))

    for rule in _rows(setup.get("endRules"), Mapping):
        for step in _rows(rule.get("steps"), Mapping):
            automatic.update(value for key in ("eventId", "alternativeEventId")
                             if isinstance(value := step.get(key), str))

    invocations = document.get("invocations") or []
    call_counts = Counter(call.get("id") for call in invocations)
    calls = {call.get("id"): call for call in invocations}
    events = document.get("events") or []
    event_counts = Counter(event["id"] for event in events if isinstance(event.get("id"), str))
    choices = {}
    for event in events:
        event_id = event.get("id")
        flow_id = event.get("flowId")
        binding = event.get("binding")
        if not isinstance(event_id, str) or not isinstance(flow_id, str) or not isinstance(binding, Mapping):
            continue
        if (event_counts[event_id] != 1 or event_id in automatic
                or any(event.get(key) for key in ("trigger", "condition", "conditionGraph", "control"))
                or binding.get("state") not in leaves.get(flow_id, ())):
            continue
        segments = event.get("segments") or {}
        if document.get("schemaVersion") != "0.2.12" and segments.get("paymentInvocationIds"):
            continue
        result = segments.get("resultInvocationIds") or []
        if not result:
            continue
        call_id = result[0]
        call = calls.get(call_id)
        if call_counts[call_id] != 1 or (call.get("eventId"), call.get("flowId")) != (event_id, flow_id):
            continue
        method_id = (call.get("methodBinding") or {}).get("methodId")
        expansion = call.get("expansionBinding")
        if not (isinstance(expansion, Mapping) or isinstance(method_id, str)):
            continue
        if isinstance(method_id, str) and (method_id == "M.END" or method_id.startswith("F.")):
            continue
        choices[call_id] = f"{event.get('displayName') or event_id} · {call_id}"
    return choices


class LayoutActionBinding(QWidget):
    """应用或移除同一个元素上用于玩家界面的动作引用。"""

    edited = Signal(str, dict)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._project: Mapping[str, Any] = {}
        self._element: dict = {}
        self._choices: dict[str, str] = {}

        layout = QVBoxLayout(self)
        instructions = QLabel(
            "为此元素指定玩家动作。可见范围在「显示设置」中配置。"
            "对局仅为当前获得动作权限的玩家显示可点按入口。"
        )
        instructions.setWordWrap(True)
        layout.addWidget(instructions)

        label = QLabel("玩家动作")
        self.action_box = QComboBox(self)
        self.action_box.setObjectName("layoutActionChoice")
        self.action_box.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.action_box.setMinimumContentsLength(12)
        self.action_box.setAccessibleName("玩家动作")
        label.setBuddy(self.action_box)
        layout.addWidget(label)
        layout.addWidget(self.action_box)

        row = QHBoxLayout()
        self.bind_button = QPushButton("应用绑定", self)
        self.clear_button = QPushButton("清除绑定", self)
        for button in (self.bind_button, self.clear_button):
            button.setAutoDefault(False)
            row.addWidget(button)
        layout.addLayout(row)

        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.status)
        layout.addStretch(1)

        self.action_box.currentIndexChanged.connect(self._update_buttons)
        self.bind_button.clicked.connect(self._bind)
        self.clear_button.clicked.connect(self._clear)
        self.set_element({}, None)

    def set_element(self, project: Mapping[str, Any], element_id: str | None) -> None:
        self._project = project
        elements = lm.read_elements(project) if element_id is not None else []
        self._element = next((element for element in elements if element["id"] == element_id), {})
        self._choices = _action_choices(project) if self._element else {}
        binding = self._element.get("binding") or {}
        current = binding.get(ACTION_BINDING_KEY)
        with QSignalBlocker(self.action_box):
            self.action_box.clear()
            self.action_box.addItem("请选择动作")
            for call_id, title in self._choices.items():
                self.action_box.addItem(title, call_id)
            if isinstance(current, str) and current in self._choices:
                self.action_box.setCurrentIndex(self.action_box.findData(current))
        self.action_box.setEnabled(bool(self._choices))
        self._update_buttons()

        if not self._element:
            self.status.setText("请先选择一个布局元素。")
        elif ACTION_BINDING_KEY in binding:
            if isinstance(current, str) and current in self._choices:
                self.status.setText(f"当前绑定：{self._choices[current]}")
            else:
                self.status.setText(f"原绑定 {current!r} 已不可用，可以清除或重新选择。")
        elif not self._choices:
            self.status.setText("还没有可绑定的玩家动作。请先为流程叶配置玩家事件。")
        else:
            self.status.setText("此元素还没有绑定玩家动作。")

    def _update_buttons(self) -> None:
        selected = self.action_box.currentData()
        binding = self._element.get("binding") or {}
        self.bind_button.setEnabled(
            selected in self._choices and selected != binding.get(ACTION_BINDING_KEY)
        )
        self.clear_button.setEnabled(ACTION_BINDING_KEY in binding)

    def _bind(self) -> None:
        selected = self.action_box.currentData()
        if selected in self._choices:
            self._commit(selected)

    def _clear(self) -> None:
        if ACTION_BINDING_KEY in (self._element.get("binding") or {}):
            self._commit(None)

    def _commit(self, call_id: str | None) -> None:
        binding = dict(self._element.get("binding") or {})
        if call_id is None:
            binding.pop(ACTION_BINDING_KEY, None)
        else:
            binding[ACTION_BINDING_KEY] = call_id
        element_id = self._element["id"]
        result = lm.edit_element(self._project, element_id, "update", binding=binding)
        if not result.ok:
            self.status.setText(result.diagnostics[0]["message"])
            return

        self.set_element(result.package, element_id)
        self.edited.emit(element_id, result.package)
        message = "已清除绑定。点「确定」采用布局草稿。" if call_id is None else (
            f"已绑定 {self._choices[call_id]}。点「确定」采用布局草稿。"
        )
        self.status.setText(message)
