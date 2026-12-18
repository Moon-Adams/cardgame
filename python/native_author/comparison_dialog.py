"""Author dialog for generating a comparison query from two opening cards."""
from __future__ import annotations

from typing import Any, Mapping

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QFormLayout, QLabel, QLineEdit,
    QVBoxLayout, QWidget,
)

from . import material_document as md
from . import rules_cards as rc
from . import rules_placement as rp
from .card_ui import style_dialog, tone


class ComparisonDialog(QDialog):
    def __init__(self, project: Mapping[str, Any],
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.project = project
        self.edit_result: md.EditResult | None = None
        self.card_ids = [one["cardId"] for one in rc.read_cards(project)]
        self.flows = rp.compare_flow_states(project)
        self.fields = {card_id: set(rp.compare_fields(project, card_id))
                       for card_id in self.card_ids}

        layout = QVBoxLayout(self)
        style_dialog(self, "生成比点查询", "比较两张开局牌的同一整数属性。")
        form = QFormLayout()
        layout.addLayout(form)

        self.query_id = QLineEdit()
        self.left = QComboBox()
        self.right = QComboBox()
        self.field = QComboBox()
        self.flow = QComboBox()
        self.state = QComboBox()
        self.target = QComboBox()
        self.else_target = QComboBox()
        for label, widget in (
            ("查询 ID", self.query_id), ("左牌", self.left), ("右牌", self.right),
            ("比较字段", self.field), ("流程", self.flow), ("起点状态", self.state),
            ("左点数较大", self.target), ("左点数相等或较小", self.else_target),
        ):
            form.addRow(label, widget)

        self.status = QLabel()
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        tone(self.status, "error")
        layout.addWidget(self.status)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.submit_button = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.submit_button.setText("生成查询")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self.left.addItems(self.card_ids)
        self.flow.addItems(list(self.flows))
        self.left.currentTextChanged.connect(self._update_right_cards)
        self.right.currentTextChanged.connect(self._update_fields)
        self.flow.currentTextChanged.connect(self._update_states)
        self._update_right_cards()
        self._update_states()

    def _update_right_cards(self) -> None:
        previous = self.right.currentText()
        blocked = self.right.blockSignals(True)
        self.right.clear()
        self.right.addItems([card for card in self.card_ids
                             if card != self.left.currentText()])
        if previous in self.card_ids and previous != self.left.currentText():
            self.right.setCurrentText(previous)
        self.right.blockSignals(blocked)
        self._update_fields()

    def _update_fields(self) -> None:
        left, right = self.left.currentText(), self.right.currentText()
        previous = self.field.currentText()
        fields = sorted(self.fields.get(left, set()) & self.fields.get(right, set()))
        self.field.clear()
        self.field.addItems(fields)
        if previous in fields:
            self.field.setCurrentText(previous)
        self.query_id.setPlaceholderText(f"compare-{left}-{right}" if right else "")
        self._show_availability()

    def _update_states(self) -> None:
        states = self.flows.get(self.flow.currentText(), [])
        for box in (self.state, self.target):
            previous = box.currentText()
            box.clear()
            box.addItems(states)
            if previous in states:
                box.setCurrentText(previous)
        previous_else = self.else_target.currentData()
        self.else_target.clear()
        self.else_target.addItem("不设置出口", None)
        for state in states:
            self.else_target.addItem(state, state)
        if previous_else in states:
            self.else_target.setCurrentIndex(self.else_target.findData(previous_else))
        self._show_availability()

    def _show_availability(self) -> None:
        message = ""
        if self.right.count() == 0:
            message = "请先登记至少两张开局牌。"
        elif self.field.count() == 0:
            message = "这两张牌没有共有的可比较属性。"
        elif self.state.count() == 0:
            message = "请选择有状态的流程。"
        self.status.setText(message)
        self.submit_button.setEnabled(not message)

    def accept(self) -> None:
        if not self.submit_button.isEnabled():
            return
        result = rp.apply_compare_sample(
            self.project, self.left.currentText(), self.right.currentText(),
            self.field.currentText(), query_id=self.query_id.text().strip() or None,
            flow_id=self.flow.currentText(), state=self.state.currentText(),
            target=self.target.currentText(), else_target=self.else_target.currentData())
        if not result.ok:
            self.status.setText("\n".join(
                str(one.get("message") or one) for one in result.diagnostics))
            return
        self.edit_result = result
        super().accept()


def edit_compare_sample(project: Mapping[str, Any],
                        parent: QWidget | None = None) -> md.EditResult | None:
    dialog = ComparisonDialog(project, parent)
    return dialog.edit_result if dialog.exec() == QDialog.DialogCode.Accepted else None
