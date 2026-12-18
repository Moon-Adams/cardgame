"""Native form for one authorized integer write in a hidden role skill."""
from PySide6.QtWidgets import QLineEdit

from rules_v1.compiler.host_fields import LIMIT
from rules_v1.compiler.role_rules import ACTION_OPERATIONS, ACTION_TARGETS

from .host_fields_dialog import _choices
from .pattern_dialog import _FormDialog
from .vote_result_dialog import _select


def summarize_effect(row):
    return (f"{ACTION_TARGETS[row['target']]} · {row['field']} · "
            f"{ACTION_OPERATIONS[row['operation']]} {row['value']}")


class RoleEffectDialog(_FormDialog):
    def __init__(self, options, row=None, parent=None):
        super().__init__("配置技能动作", "动作只写入所有席位共同声明且仅规则可见的整数属性。",
                         parent, width=480, height=350)
        self.options = options
        saved = row or {}
        self.target = _choices(ACTION_TARGETS)
        if saved:
            self.target.setCurrentIndex(self.target.findData(saved["target"]))
        self.field, self.operation = _choices({}), _choices({})
        self.amount = QLineEdit(str(saved.get("value", 1)))
        self.amount.setPlaceholderText("正整数")
        _select(self.field, [(name, name) for name in options], saved.get("field"), "选择整数属性")
        for label, widget in (("动作目标", self.target), ("整数属性", self.field),
                              ("变化操作", self.operation), ("变化量", self.amount)):
            widget.setAccessibleName(label)
            self.form.addRow(label, widget)
        self.field.currentIndexChanged.connect(self._operations)
        self._operations(selected=saved.get("operation"))

    def _operations(self, _index=None, *, selected=None):
        available = self.options.get(self.field.currentData(), ())
        _select(self.operation, [(ACTION_OPERATIONS[key], key) for key in available],
                selected or self.operation.currentData(), "选择增减操作")

    def accept(self):
        field = self.field.currentData()
        operation = self.operation.currentData()
        if not field or operation not in self.options.get(field, ()):
            self.notice.setText("请选择已声明的整数属性与开放的操作。")
            return
        try:
            raw = self.amount.text().strip()
            value = int(raw) if raw.isascii() and raw.isdecimal() else 0
        except ValueError:
            value = 0
        if not 1 <= value <= LIMIT:
            self.notice.setText(f"请输入 1 至 {LIMIT} 的整数。")
            return
        self.value = dict(target=self.target.currentData(), field=field, operation=operation, value=value)
        super().accept()
