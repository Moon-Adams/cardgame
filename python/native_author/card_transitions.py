"""Edit a card template's initial form and T.FORM transitions."""

from __future__ import annotations

import json
from collections.abc import Mapping

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QGroupBox,
    QHBoxLayout, QLabel, QLineEdit, QPushButton, QScrollArea, QVBoxLayout, QWidget,
)

from rules_v1.compiler.card_values import ValueRules

from . import material_document as md
from .card_ui import NUMBER_NAMES, label, style_dialog, tone
from .material_form_write import form_write_grants, is_card_template


_MISSING = object()
_VALUE_RULES = ValueRules()


def _form_layout():
    form = QFormLayout()
    form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
    return form


def _combo(rows, current=_MISSING, placeholder="请选择"):
    box = QComboBox()
    box.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    box.addItem(placeholder)
    for caption, value in rows:
        box.addItem(caption, value)
        if type(value) is type(current) and value == current:
            box.setCurrentIndex(box.count() - 1)
    if current is not _MISSING and box.currentIndex() == 0:
        box.addItem(f"无效的原值 · {current!r}", current)
        box.setCurrentIndex(box.count() - 1)
    return box


def _value_problem(declaration, value):
    problem = _VALUE_RULES.field_problem(declaration, value)
    if problem or declaration.get("type") != "bounded_set":
        return problem
    minimum, maximum = declaration.get("minCount"), declaration.get("maxCount")
    if type(minimum) is int and len(value) < minimum:
        return f"集合成员数少于 {minimum}"
    if type(maximum) is int and len(value) > maximum:
        return f"集合成员数超过 {maximum}"
    for index, item in enumerate(value, 1):
        problem = _VALUE_RULES.member_problem(
            declaration, item, null_allowed=declaration.get("nullable") is True)
        if problem:
            return f"集合第 {index} 项{problem}"
    if _VALUE_RULES.has_duplicate(value):
        return "集合成员不能重复"
    return None


def _field_caption(name, declaration):
    title = declaration.get("label") or declaration.get("name") or NUMBER_NAMES.get(name)
    return f"{title} · {name}" if isinstance(title, str) and title != name else name


def _value_editor(declaration, value):
    field_type = declaration.get("type")
    ref_kind = declaration.get("refKind")
    if field_type == "bool":
        return _combo((("是", True), ("否", False)), value)
    if field_type == "enum":
        choices = declaration.get("enumValues")
        choices = choices if isinstance(choices, list) else []
        return _combo(((one, one) for one in choices if isinstance(one, str)), value)
    if field_type == "ref" and ref_kind == "match":
        return _combo((("本局", "self"),), value)

    editor = QLineEdit()
    if field_type == "integer":
        editor.setPlaceholderText("请输入整数")
    elif field_type == "bounded_set":
        editor.setPlaceholderText("输入 JSON 数组，例如 [1, 2]")
    elif ref_kind == "location":
        editor.setPlaceholderText("输入含 mapId、locationId 的 JSON 对象")
    elif field_type == "ref":
        editor.setPlaceholderText("输入对象实例标识")
    if value is not _MISSING:
        # Keep malformed imported values visible until the author corrects them.
        text = value if field_type == "ref" and isinstance(value, str) else json.dumps(
            value, ensure_ascii=False)
        editor.setText(text)
    return editor


def _read_value(editor, declaration, original):
    if isinstance(editor, QComboBox):
        if editor.currentIndex() <= 0:
            raise ValueError("请选择目标值")
        return editor.currentData()

    text = editor.text().strip()
    field_type = declaration.get("type")
    if field_type == "integer":
        value, problems = md.parse_integer_text(text)
        if problems:
            raise ValueError(problems[0].message)
        return value
    if field_type == "ref" and declaration.get("refKind") != "location":
        if not text:
            raise ValueError("请输入对象实例标识")
        if original is not _MISSING and not isinstance(original, str):
            if editor.text() == json.dumps(original, ensure_ascii=False):
                return original
        return editor.text()
    try:
        return json.loads(text)
    except (ValueError, RecursionError) as error:
        raise ValueError("请输入有效的 JSON 值") from error


class _TransitionEditor(QGroupBox):
    def __init__(self, existing, forms, attributes, writable):
        super().__init__("转换")
        self.existing = existing
        self.attributes = attributes
        self.writable = writable
        self.values = {}
        layout = QVBoxLayout(self)

        form = _form_layout()
        self.source = _combo(forms, existing.get("from", _MISSING), "请选择来源形态")
        self.target = _combo(forms, existing.get("to", _MISSING), "请选择目标形态")
        form.addRow("来源形态", self.source)
        form.addRow("目标形态", self.target)
        layout.addLayout(form)

        self.fields = _form_layout()
        layout.addLayout(self.fields)
        for name, value in existing.get("set", {}).items():
            self._add_value(name, value)

        actions = QHBoxLayout()
        self.field_picker = _combo((), placeholder="请选择要设置的属性")
        self.field_picker.setAccessibleName("要设置的属性")
        self.field_picker.currentIndexChanged.connect(self._update_add_button)
        self.add_field = QPushButton("设置属性")
        self.add_field.setAutoDefault(False)
        self.add_field.clicked.connect(self._add_selected_field)
        actions.addWidget(self.field_picker, 1)
        actions.addWidget(self.add_field)
        layout.addLayout(actions)

        self.remove = QPushButton("删除此转换")
        self.remove.setAutoDefault(False)
        layout.addWidget(self.remove, alignment=Qt.AlignmentFlag.AlignRight)
        self._refresh_fields()

    def _add_value(self, name, value):
        declaration = self.attributes.get(name) or {}
        editor = _value_editor(declaration, value)
        caption = _field_caption(name, declaration)
        editor.setAccessibleName(f"{caption}的目标值")
        remove = QPushButton("移除")
        remove.setAccessibleName(f"移除属性 {caption}")
        remove.setAutoDefault(False)
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(editor, 1)
        layout.addWidget(remove)
        title = QLabel(caption)
        title.setTextFormat(Qt.TextFormat.PlainText)
        title.setWordWrap(True)
        self.fields.addRow(title, row)
        self.values[name] = editor
        remove.clicked.connect(lambda: self._remove_value(name, row))
        return editor

    def _remove_value(self, name, row):
        self.fields.removeRow(row)
        del self.values[name]
        self._refresh_fields()
        self.field_picker.setFocus()

    def _refresh_fields(self):
        self.field_picker.clear()
        available = sorted(self.writable.difference(self.values))
        if not self.writable:
            hint = "在「形态写权限」中授权属性"
        elif not available:
            hint = "已添加所有可写属性"
        else:
            hint = "请选择要设置的属性"
        self.field_picker.addItem(hint)
        for name in available:
            self.field_picker.addItem(_field_caption(name, self.attributes[name]), name)
        self.field_picker.setEnabled(bool(available))
        self._update_add_button()

    def _update_add_button(self):
        self.add_field.setEnabled(self.field_picker.currentIndex() > 0)

    def _add_selected_field(self):
        name = self.field_picker.currentData()
        declaration = self.attributes[name]
        value = declaration.get("default", _MISSING)
        if value is not _MISSING and _value_problem(declaration, value):
            value = _MISSING
        editor = self._add_value(name, value)
        self._refresh_fields()
        editor.setFocus()


class CardTransitionsDialog(QDialog):
    """Return a validated material package only when the author confirms."""

    def __init__(self, package: dict, material_id: str, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle("形态规则")
        self.setModal(True)
        self.resize(560, 510)
        self.setMinimumSize(360, 330)
        self.result_package = None
        self.package = package
        self.material_id = material_id
        material = md.find_material(package, material_id) or {}
        body = material.get("body") or {}
        is_card = is_card_template(body)
        self.attributes = {
            key: value for key, value in (body.get("cardAttributes") or {}).items()
            if isinstance(value, Mapping)
        } if is_card else {}

        appearance = body.get("appearance") if isinstance(body, Mapping) else None
        forms = appearance.get("forms") if isinstance(appearance, Mapping) else None
        self.form_ids = [
            one["formId"] for one in (forms if isinstance(forms, list) else [])
            if isinstance(one, Mapping) and isinstance(one.get("formId"), str) and one["formId"]
        ]
        self.forms = [(one, one) for one in self.form_ids]
        raw = body.get("cardForms") if is_card else None
        self.existing = raw if isinstance(raw, Mapping) else {}
        transitions = self.existing.get("transitions", [])
        self.malformed = ("cardForms" in body and not (
            isinstance(raw, Mapping) and isinstance(transitions, list) and all(
                isinstance(one, Mapping) and isinstance(one.get("set", {}), Mapping)
                for one in transitions
            )
        )) if is_card else False
        grants = form_write_grants(package, material_id)["fields"] if is_card and not self.malformed else {}
        self.granted = {key for key, state in grants.items() if state["enabled"]}
        self.writable = {
            key for key in self.granted if key in self.attributes
            and (self.attributes[key].get("source") or "instance") == "instance"
        }
        self.transitions = []

        layout = QVBoxLayout(self)
        style_dialog(self, "形态规则", "从牌面外观选择形态。转换时设置下面列出的规则属性，其余属性保留当前值。")
        self.active = QCheckBox("启用形态规则")
        self.active.setChecked(is_card and "cardForms" in body)
        self.active.setEnabled(is_card and (bool(self.forms) or self.active.isChecked()))
        layout.addWidget(self.active)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        layout.addWidget(self.scroll, 1)
        content = QWidget()
        self.scroll.setWidget(content)
        editor = QVBoxLayout(content)
        editor.setContentsMargins(0, 0, 4, 0)
        form = _form_layout()
        self.initial = _combo(self.forms, self.existing.get("initial", _MISSING), "请选择初始形态")
        form.addRow("初始形态", self.initial)
        editor.addLayout(form)

        self.rows = QVBoxLayout()
        editor.addLayout(self.rows)
        self.add = QPushButton("添加转换")
        self.add.setAutoDefault(False)
        self.add.clicked.connect(self._add_transition)
        editor.addWidget(self.add, alignment=Qt.AlignmentFlag.AlignLeft)
        editor.addStretch(1)
        if not self.malformed:
            for transition in transitions:
                self._append_transition(transition)

        self.note = label("", "muted")
        self.note.setWordWrap(True)
        layout.addWidget(self.note)
        self.error = QLabel()
        self.error.setTextFormat(Qt.TextFormat.PlainText)
        self.error.setWordWrap(True)
        tone(self.error, "error")
        self.error.hide()
        layout.addWidget(self.error)
        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.confirm = self.buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.confirm.setText("确定")
        self.confirm.setDefault(True)
        self.buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self.is_card = is_card
        self.active.toggled.connect(self._sync_state)
        self._sync_state()

    def _sync_state(self):
        enabled = self.active.isChecked()
        self.error.hide()
        self.scroll.setVisible(enabled and bool(self.forms) and not self.malformed)
        self.confirm.setEnabled(self.is_card and (not enabled or (bool(self.forms) and not self.malformed)))
        if not self.is_card:
            note = "所选物料没有卡牌属性声明。"
        elif enabled and self.malformed:
            note = "原有形态规则格式有误。取消启用并确定可清除整组规则，也可以取消并保留原数据。"
        elif not enabled and (self.existing or self.malformed):
            note = "确定后将清除初始形态和全部转换。"
        elif not self.forms:
            note = "请先在「牌面外观」中创建形态，再设置形态规则。"
        elif not enabled:
            note = "启用后可选择初始形态并添加转换。"
        else:
            note = ""
        self.note.setText(note)
        self.note.setVisible(bool(note))

    def _append_transition(self, draft):
        row = _TransitionEditor(draft, self.forms, self.attributes, self.writable)
        row.remove.clicked.connect(lambda: self._remove_transition(row))
        self.rows.addWidget(row)
        self.transitions.append(row)
        row.setTitle(f"转换 {len(self.transitions)}")
        return row

    def _add_transition(self):
        row = self._append_transition({"from": self.initial.currentData() or self.form_ids[0]})
        row.target.setFocus()
        self.scroll.ensureWidgetVisible(row.target)

    def _remove_transition(self, row):
        self.transitions.remove(row)
        self.rows.removeWidget(row)
        row.hide()
        row.deleteLater()
        for index, remaining in enumerate(self.transitions, 1):
            remaining.setTitle(f"转换 {index}")
        self.add.setFocus()

    def _problem(self, text, field=None):
        self.error.setText(text)
        self.error.show()
        if field is not None:
            field.setFocus()
            self.scroll.ensureWidgetVisible(field)

    def _read_rules(self):
        initial = self.initial.currentData()
        if initial not in self.form_ids:
            self._problem("请选择牌面外观中已定义的初始形态。", self.initial)
            return None

        seen = set()
        transitions = []
        for index, row in enumerate(self.transitions, 1):
            source, target = row.source.currentData(), row.target.currentData()
            for caption, value, field in (("来源", source, row.source), ("目标", target, row.target)):
                if value not in self.form_ids:
                    self._problem(f"转换 {index} · 请选择已定义的{caption}形态。", field)
                    return None
            if (source, target) in seen:
                self._problem(f"转换 {index} · {source} → {target} 已添加。", row.target)
                return None
            seen.add((source, target))
            transition = {**row.existing, "from": source, "to": target}
            values = {}
            for name, field in row.values.items():
                declaration = self.attributes.get(name)
                prefix = f"转换 {index} · 属性 {name}："
                if declaration is None:
                    self._problem(prefix + "该属性未声明，请移除这一项。", field)
                    return None
                if name not in self.writable:
                    reason = "只有实例属性可以设置。" if name in self.granted else "请先授予形态写权限。"
                    self._problem(prefix + reason + "也可以移除这一项。", field)
                    return None
                try:
                    value = _read_value(field, declaration, row.existing.get("set", {}).get(name, _MISSING))
                except ValueError as error:
                    self._problem(prefix + str(error), field)
                    return None
                problem = _value_problem(declaration, value)
                if problem:
                    self._problem(prefix + problem, field)
                    return None
                values[name] = value
            if values or row.existing.get("set") == {}:
                transition["set"] = values
            else:
                transition.pop("set", None)
            transitions.append(transition)
        return {**self.existing, "initial": initial, "transitions": transitions}

    def accept(self):
        if not self.confirm.isEnabled():
            return
        rules = self._read_rules() if self.active.isChecked() else None
        if self.active.isChecked() and rules is None:
            return

        candidate = md._deep_copy(self.package)
        body = md.find_material(candidate, self.material_id)["body"]
        if rules is None:
            body.pop("cardForms", None)
        else:
            body["cardForms"] = rules
        problems = md.validate_material_package(candidate)
        if problems:
            self._problem(f"形态规则未采用。{problems[0]}")
            return
        self.result_package = candidate
        super().accept()

