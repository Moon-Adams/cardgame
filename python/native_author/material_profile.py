"""Qt forms for author-only defaults on non-card material definitions."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from typing import Any, Callable, Mapping

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QLabel,
    QLineEdit, QListWidget, QPlainTextEdit, QScrollArea, QVBoxLayout, QWidget,
)

from . import material_document as md
from .card_ui import apply_theme, tone
from .material_maps import locations_of, material_kind_of

PROFILE_KEY = "x-author-profile"

TITLES = {
    "map": "地图",
    "pawn": "棋子",
    "site_piece": "旗帜与设施",
    "resource": "资源",
    "die": "骰子",
    "marker": "状态标记",
}
ROUTES = {"line": "直线", "loop": "环形"}
SITE_PURPOSES = {"flag": "旗帜", "facility": "设施", "disease_cube": "疾病方块"}
RESOURCE_MODES = {"balance": "数量或余额", "inventory": "按类或面额计数", "token": "独立筹码"}
ATTACHMENT_KINDS = {
    "player": "玩家", "card": "卡牌", "pawn": "棋子", "die": "骰子", "location": "地点",
    "match": "本局", "region": "区域", "flow": "流程", "real_state": "流程状态",
    "marker": "另一枚标记", "map": "地图", "site_piece": "地块物件", "resource": "资源",
}
LABELS = {
    "routeType": "路线类型",
    "pieceType": "棋种",
    "moveSteps": "默认移动步数",
    "sitePurpose": "摆放用途",
    "defaultLevel": "默认等级",
    "defaultDurability": "默认耐久",
    "resourceMode": "表示方式",
    "unit": "计量单位",
    "denomination": "默认面额",
    "faceValues": "骰面点数",
    "attachmentKinds": "允许附着的对象",
    "defaultUses": "默认使用次数",
    "description": "模板说明",
}
PROFILE_FIELDS = {
    "map": ("routeType",),
    "pawn": ("pieceType", "moveSteps"),
    "site_piece": ("sitePurpose", "defaultLevel", "defaultDurability"),
    "resource": ("resourceMode", "unit", "denomination"),
    "die": ("faceValues",),
    "marker": ("attachmentKinds", "defaultUses"),
}
CHOICES = {"routeType": ROUTES, "sitePurpose": SITE_PURPOSES, "resourceMode": RESOURCE_MODES}


def profile_summary(package: Mapping[str, Any], material_id: str) -> str:
    """Return the configured fields for the material's own template form."""
    body = (md.find_material(package, material_id) or {}).get("body", {})
    kind = material_kind_of(body)
    if kind not in PROFILE_FIELDS:
        return ""
    profile = body.get(PROFILE_KEY)
    if not isinstance(profile, Mapping):
        return ""
    lines = []
    for key in (*PROFILE_FIELDS[kind], "description"):
        value = profile.get(key)
        if key in ("defaultLevel", "defaultDurability") and profile.get("sitePurpose") != "facility":
            continue
        if key in CHOICES:
            shown = CHOICES[key].get(value, "") if isinstance(value, str) else ""
        elif key == "attachmentKinds" and isinstance(value, list):
            shown = "、".join(ATTACHMENT_KINDS[item] for item in value
                            if isinstance(item, str) and item in ATTACHMENT_KINDS)
        elif key == "faceValues" and isinstance(value, list):
            shown = "、".join(str(item) for item in value[:8] if type(item) is int)
            if shown and len(value) > 8:
                shown += f"…（共 {len(value)} 面）"
        elif type(value) is int or isinstance(value, str):
            shown = str(value).strip()
        else:
            shown = ""
        if shown:
            lines.append(f"{LABELS[key]}：{shown}")
    return "\n".join(lines)


def _identity(value):
    return value


def _optional_text(value: str) -> str | None:
    return value.strip() or None


def _integer(value: str) -> int:
    integer, diagnostics = md.parse_integer_text(value, "")
    if diagnostics:
        raise ValueError(diagnostics[0].message)
    return integer


def _nonnegative(value: str) -> int | None:
    if not value.strip():
        return None
    integer = _integer(value)
    if integer < 0:
        raise ValueError("请输入非负整数。")
    return integer


def _face_values(text: str) -> list[int] | None:
    values = []
    for row, value in enumerate(text.splitlines(), start=1):
        if value.strip():
            try:
                values.append(_integer(value))
            except ValueError as error:
                raise ValueError(f"第 {row} 行，{error}") from error
    return values or None


@dataclass
class _Field:
    widget: QWidget
    read: Callable[[], Any]
    initial: Any
    parse: Callable[[Any], Any]


class MaterialProfileDialog(QDialog):
    """Edit one template and return a validated copy after accepting."""

    def __init__(self, package: Mapping[str, Any], material_id: str, parent=None):
        super().__init__(parent)
        self.result_package: dict[str, Any] | None = None
        self._package = package
        self._material_id = material_id
        self._fields: dict[str, _Field] = {}
        body = (md.find_material(package, material_id) or {}).get("body", {})
        kind = material_kind_of(body)

        self.setWindowTitle(f"{TITLES.get(kind, '物料')}模板配置")
        self.resize(480, 500)
        outer = QVBoxLayout(self)
        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        content = QWidget()
        panel = QVBoxLayout(content)
        note = self._label("以下参数保存在作者模板中，尚未接入局内规则。")
        panel.addWidget(note)
        self._form = QFormLayout()
        self._form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        self._form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        panel.addLayout(self._form)
        panel.addStretch(1)
        self._scroll.setWidget(content)
        outer.addWidget(self._scroll, 1)

        self._error = self._label("")
        self._error.setObjectName("profileError")
        self._error.hide()
        outer.addWidget(self._error)
        apply_theme(self)
        tone(self._error, "error")

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        self._ok = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self._ok.setText("确定")
        back = buttons.button(QDialogButtonBox.StandardButton.Cancel)
        back.setText("返回")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        outer.addWidget(buttons)

        self._blocked = True
        if kind not in TITLES:
            self._show_error("请选择存在的非卡物料模板。")
            self._ok.setEnabled(False)
            return
        profile = body.get(PROFILE_KEY, {})
        if not isinstance(profile, Mapping):
            self._show_error("现有模板配置格式不受当前编辑器支持，原值已保留。")
            self._ok.setEnabled(False)
            return
        self._blocked = False
        self._profile = profile

        if kind == "map":
            places = QListWidget()
            places.setObjectName("profileLocations")
            places.setAccessibleName("已有地点，按定义顺序")
            places.addItems(locations_of(body))
            places.setFixedHeight(92)
            self._form.addRow("已有地点", places)
            self._form.addRow(self._label("在物料窗的地图地点入口维护地点。"))
            self._choice("routeType", ROUTES)
        elif kind == "pawn":
            self._text("pieceType", "例如 先锋")
            self._number("moveSteps", "例如 2")
        elif kind == "site_piece":
            purpose = self._choice("sitePurpose", SITE_PURPOSES)
            level = self._number("defaultLevel", "例如 1")
            durability = self._number("defaultDurability", "例如 3")

            def show_facility_defaults():
                for widget in (level, durability):
                    self._form.setRowVisible(widget, purpose.currentData() == "facility")

            purpose.currentIndexChanged.connect(show_facility_defaults)
            show_facility_defaults()
        elif kind == "resource":
            self._choice("resourceMode", RESOURCE_MODES)
            self._text("unit", "例如 枚")
            self._number("denomination", "例如 5")
        elif kind == "die":
            self._form.addRow(self._label("每行录入一个整数点数。顺序会保留，可以有重复点数。"))
            self._dice()
        elif kind == "marker":
            self._attachment_targets()
            self._number("defaultUses", "留空表示未配置次数")

        description = profile.get("description")
        self._multiline("description", "说明此模板的用途，可留空",
                        value=description if isinstance(description, str) else "",
                        supported=description is None or isinstance(description, str))

    @staticmethod
    def _label(text: str) -> QLabel:
        label = QLabel(text)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setWordWrap(True)
        return label

    def _add(self, key, widget, read, parse=_identity, *, supported=True):
        widget.setObjectName(key)
        widget.setAccessibleName(LABELS[key])
        label = LABELS[key] if supported else f"{LABELS[key]}（保留原值）"
        self._form.addRow(label, widget)
        if supported:
            self._fields[key] = _Field(widget, read, read(), parse)
        else:
            message = "现有值格式不受支持，将原样保留。"
            widget.setEnabled(False)
            widget.setToolTip(message)
            widget.setAccessibleDescription(message)
        return widget

    def _choice(self, key: str, options: Mapping[str, str]) -> QComboBox:
        field = QComboBox()
        field.addItem("未配置", None)
        for value, title in options.items():
            field.addItem(title, value)
        saved = self._profile.get(key)
        supported = saved is None or (isinstance(saved, str) and saved in options)
        if supported:
            field.setCurrentIndex(field.findData(saved))
        else:
            field.setItemText(0, "已配置（当前不可编辑）")
        return self._add(key, field, field.currentData, supported=supported)

    def _text(self, key: str, placeholder: str) -> QLineEdit:
        field = QLineEdit()
        field.setPlaceholderText(placeholder)
        value = self._profile.get(key)
        if isinstance(value, str):
            field.setText(value)
        return self._add(key, field, field.text, _optional_text,
                         supported=value is None or isinstance(value, str))

    def _number(self, key: str, placeholder: str) -> QLineEdit:
        field = QLineEdit()
        field.setPlaceholderText(placeholder)
        value = self._profile.get(key)
        supported = value is None or (type(value) is int and 0 <= value <= md.SAFE_INTEGER)
        if supported and value is not None:
            field.setText(str(value))
        return self._add(key, field, field.text, _nonnegative, supported=supported)

    def _multiline(self, key: str, placeholder: str, *, value: str = "",
                   parse=_optional_text, supported: bool = True) -> None:
        field = QPlainTextEdit()
        field.setPlaceholderText(placeholder)
        field.setTabChangesFocus(True)
        field.setFixedHeight(82)
        field.setPlainText(value)
        self._add(key, field, field.toPlainText, parse, supported=supported)

    def _dice(self) -> None:
        key = "faceValues"
        value = self._profile.get(key)
        supported = value is None or (
            isinstance(value, list) and all(type(item) is int and abs(item) <= md.SAFE_INTEGER
                                            for item in value)
        )
        text = "\n".join(str(item) for item in value) if supported and value else ""
        self._multiline(key, "例如每行输入 1、2、3 中的一个点数", value=text,
                        parse=_face_values, supported=supported)

    def _attachment_targets(self) -> None:
        key = "attachmentKinds"
        saved = self._profile.get(key)
        supported = saved is None or (
            isinstance(saved, list)
            and all(isinstance(item, str) and item in ATTACHMENT_KINDS for item in saved)
            and len(saved) == len(set(saved))
        )
        group = QWidget()
        stack = QVBoxLayout(group)
        stack.setContentsMargins(0, 0, 0, 0)
        boxes = {}
        for value, name in ATTACHMENT_KINDS.items():
            box = QCheckBox(name)
            box.setObjectName(f"attach_{value}")
            box.setChecked(supported and value in (saved or []))
            stack.addWidget(box)
            boxes[value] = box
        group.setFocusProxy(boxes["player"])

        def selected():
            return [value for value, box in boxes.items() if box.isChecked()] or None

        self._add(key, group, selected, supported=supported)

    def _show_error(self, message: str, widget: QWidget | None = None) -> None:
        self._error.setText(message)
        self._error.show()
        if widget is not None:
            widget.setFocus()
            self._scroll.ensureWidgetVisible(widget)

    def accept(self) -> None:
        if self._blocked:
            return
        changes = {}
        for key, field in self._fields.items():
            if field.widget.isHidden():
                continue
            raw = field.read()
            if raw == field.initial:
                continue
            try:
                changes[key] = field.parse(raw)
            except ValueError as error:
                self._show_error(f"{LABELS[key]}，{error}", field.widget)
                return

        candidate = deepcopy(dict(self._package))
        if changes:
            body = md.find_material(candidate, self._material_id)["body"]
            profile = body.setdefault(PROFILE_KEY, {})
            for key, value in changes.items():
                if value is None:
                    profile.pop(key, None)
                else:
                    profile[key] = value
            if not profile:
                body.pop(PROFILE_KEY)

        diagnostics = md.validate_material_package(candidate)
        if diagnostics:
            self._show_error(str(diagnostics[0]))
            return
        self.result_package = candidate
        super().accept()

