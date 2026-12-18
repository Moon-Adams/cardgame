"""A short, optional path from a name to a normal editable card."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QFormLayout, QLabel, QLineEdit, QVBoxLayout,
)

from . import material_document as md
from .card_ui import style_dialog


class FirstCardDialog(QDialog):
    """Build a candidate locally so cancel and invalid input never change the document."""

    def __init__(self, parent, package):
        super().__init__(parent)
        self.source = package
        self.package = None
        self.setWindowTitle("新建卡牌")
        self.setMinimumWidth(450)
        layout = QVBoxLayout(self)
        style_dialog(self, "新建卡牌")
        form = QFormLayout()
        self.name = QLineEdit()
        self.name.setPlaceholderText("例如红桃三")
        self.rank = QLineEdit()
        self.rank.setPlaceholderText("例如 3")
        form.addRow("牌名", self.name)
        form.addRow("点数（选填）", self.rank)
        layout.addLayout(form)
        layout.addWidget(QLabel("牌名显示在正面，点数用于游戏规则。"))
        self.error = QLabel()
        self.error.setTextFormat(Qt.TextFormat.PlainText)
        self.error.setWordWrap(True)
        self.error.setStyleSheet("color:#a32332")
        self.error.hide()
        layout.addWidget(self.error)
        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        box.button(QDialogButtonBox.StandardButton.Ok).setText("创建")
        box.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        layout.addWidget(box)

    def _issue(self, edit, reason):
        self.error.setText(reason)
        self.error.show()
        edit.setFocus()
        edit.selectAll()

    def accept(self):
        name, rank = self.name.text().strip(), self.rank.text().strip()
        if not name:
            return self._issue(self.name, "请输入牌名。")
        package = self.source if self.source is not None else md.empty_material_package(name + "牌组")
        if md.find_material(package, name) is not None:
            return self._issue(self.name, "这个牌名已用过，请换个名称。")
        result = md.add_card_material(package, name)
        if result.ok and rank:
            result = md.add_integer_field(result.package, name, "rank", rank)
            if not result.ok:
                return self._issue(self.rank, "点数请输入整数，例如 3。")
        if result.ok:
            result = md.add_form(result.package, name, "standard")
        if result.ok:
            result = md.add_face(result.package, name, "standard", "front")
        if result.ok:
            result = md.set_face_style(result.package, name, "standard", "front", {
                "text": name, "color": "#FFFFFF", "backgroundColor": "#12645F", "fontSize": 28,
            })
        if not result.ok:
            return self._issue(self.name, "创建失败，" + "、".join(d.message for d in result.diagnostics))
        self.package = result.package
        self.card_name = name
        super().accept()
