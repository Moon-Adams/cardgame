"""M030 布局属性区（独立控件，M030-FIELDS-C428）。

C428：「独立开发已有工程的属性区，输入是当前打开的工程，**不调用另存接口**。
`layout_fields.py` 提供 `LayoutFields(QWidget)`，`set_element(project, element_id)`
按**稳定 ID** 回显 X、Y、宽、高和整数图层，中文标签与应用按钮。使用**文本框**
保留小数原值，旧版只接受整数并提示需要另存升级，1.2.0 按已发布精度和正宽高处理。
点击应用读取输入交 `layout_model.edit_element(project, element_id, "update",
geometry=..., z=...)`；成功以 `edited(str, dict)` 发元素 ID 和候选工程，
**不改调用方原件**，失败就地显示原因。」

要点：

- **只做控件**，不装配到工作台（工作台待升级与控件签收）；
- 回显用 `str(value)` 而不是格式化，`10.5` 就显示 `10.5`，**不截断、不取整**；
- 判据全交给 `layout_model.edit_element`——本控件**不复制校验**
  （这正是我之前反复犯的错）；
- 失败时**不发信号**，因为没有任何候选被采用。
"""
from __future__ import annotations

from typing import Any, Mapping

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QFormLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QPushButton,
    QVBoxLayout, QWidget,
)

from . import layout_model as lm

__all__ = ["LayoutFields"]

_GEOMETRY_KEYS = (("x", "X"), ("y", "Y"), ("width", "宽"), ("height", "高"))


class LayoutFields(QWidget):
    """元素属性区：X/Y/宽/高 + 整数图层，应用后发候选工程。"""

    edited = Signal(str, dict)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._project: dict = {}
        self._element_id: str | None = None
        self._build_ui()

    # ── 公共接口 ────────────────────────────────────────────────────────
    def set_element(self, project: Mapping[str, Any],
                    element_id: str) -> bool:
        """按**稳定 ID** 回显；找不到元素时清空并返回假。"""
        self._project = dict(project or {})
        element = self._find(element_id)
        if element is None:
            self._element_id = None
            self._clear()
            self._say(f"工程里没有元素 {element_id}", error=True)
            return False
        self._element_id = str(element_id)
        for key, _ in _GEOMETRY_KEYS:
            # **原值直写**：不四舍五入、不转成整数
            self._boxes[key].setText(self._text_of(element.get(key)))
        self._zbox.setText(self._text_of(element.get("zIndex", 0)))
        self._say(self._version_hint())
        return True

    def element_id(self) -> str | None:
        return self._element_id

    def values(self) -> dict:
        """当前输入框里的**原文**（供测试与窗口读取）。"""
        out = {key: self._boxes[key].text() for key, _ in _GEOMETRY_KEYS}
        out["z"] = self._zbox.text()
        return out

    def set_values(self, **values: Any) -> None:
        """填输入框（测试与程序化回填用）。键名同 `values()`。"""
        for key, _ in _GEOMETRY_KEYS:
            if key in values:
                self._boxes[key].setText(str(values[key]))
        if "z" in values:
            self._zbox.setText(str(values["z"]))

    def hint_text(self) -> str:
        return self._hint.text()

    # ── 应用 ────────────────────────────────────────────────────────────
    def apply(self) -> bool:
        """读取输入 → `edit_element`；成功发 `edited`，失败就地显示原因。"""
        if self._element_id is None:
            self._say("先选一个元素", error=True)
            return False
        try:
            geometry = {key: self._number(self._boxes[key].text(), label)
                        for key, label in _GEOMETRY_KEYS}
        except ValueError as error:
            self._say(str(error), error=True)
            return False
        try:
            z_index = self._integer(self._zbox.text())
        except ValueError as error:
            self._say(str(error), error=True)
            return False
        result = lm.edit_element(self._project, self._element_id, "update",
                                 geometry=geometry, z=z_index)
        if not result.ok:
            detail = result.diagnostics[0] if result.diagnostics else {}
            self._say("被拒：" + str(detail.get("message") or detail),
                      error=True)
            return False
        # **不改调用方原件**：`edit_element` 返回新包，这里只把它发出去
        self._project = result.package
        self.edited.emit(self._element_id, result.package)
        self._say(f"已应用 {self._element_id} 的几何与图层（草稿）")
        return True

    # ── 内部 ────────────────────────────────────────────────────────────
    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        group = QGroupBox("元素属性", self)
        form = QFormLayout(group)
        self._boxes: dict[str, QLineEdit] = {}
        for key, label in _GEOMETRY_KEYS:
            box = QLineEdit(group)
            box.setToolTip("保留小数原值；不取整")
            self._boxes[key] = box
            form.addRow(f"{label}（{key}）", box)
        self._zbox = QLineEdit(group)
        self._zbox.setToolTip("图层 zIndex 必须是整数")
        form.addRow("图层（zIndex，整数）", self._zbox)
        row = QHBoxLayout()
        self.apply_button = QPushButton("应用", group)
        row.addWidget(self.apply_button)
        row.addStretch(1)
        form.addRow("", row)
        self._hint = QLabel("", group)
        self._hint.setWordWrap(True)
        form.addRow("", self._hint)
        layout.addWidget(group)
        layout.addStretch(1)
        self.apply_button.clicked.connect(self.apply)

    def _find(self, element_id: str) -> dict | None:
        for one in lm.read_elements(self._project):
            if one.get("id") == element_id:
                return one
        return None

    @staticmethod
    def _text_of(value: Any) -> str:
        """**原值直写**：`10.5` → `"10.5"`，整数 → `"10"`，绝不取整。"""
        if value is None:
            return ""
        if isinstance(value, bool):
            return str(value)
        return str(value)

    @staticmethod
    def _number(text: str, label: str) -> int | float:
        raw = text.strip()
        if not raw:
            raise ValueError(f"{label} 不能为空")
        # C429 `QA-M030-PRECISION01`：先按**十进制原文**判，再转 float。
        # v1 直接 `float(raw)`，于是 `10.50000000000000000001` 被静默折成 10.5
        # 直接应用——作者写了超出双精度的精度却被悄悄改值。
        # 现在 `Decimal(raw)` → `geometry_number` 做范围与**最短十进制往返**校验，
        # 不通过就沿 `ValueError` 提示并**保留输入**。
        from decimal import Decimal, InvalidOperation
        from . import decimal_numbers
        try:
            value = Decimal(raw)
        except InvalidOperation:
            raise ValueError(f"{label} 不是数：{raw}") from None
        if not value.is_finite():
            raise ValueError(f"{label} 必须是有限数，收到 {raw}")
        decimal_numbers.geometry_number(value, label)
        number = float(value)
        # **整数就还整数**，小数原样——交给模型判版本是否接受
        return int(number) if number.is_integer() else number

    @staticmethod
    def _integer(text: str) -> int:
        raw = text.strip()
        if not raw:
            raise ValueError("图层不能为空")
        try:
            return int(raw)
        except ValueError:
            raise ValueError(f"图层必须是整数，收到 {raw}") from None

    def _clear(self) -> None:
        for key, _ in _GEOMETRY_KEYS:
            self._boxes[key].clear()
        self._zbox.clear()

    def _version_hint(self) -> str:
        version = self._project.get("formatVersion")
        if version == lm.GEOMETRY_FORMAT_VERSION:
            return f"工程版本 {version}：四项几何可填小数，宽高须为正。"
        return (f"工程版本 {version}：几何只接受整数；"
                f"要填小数请先另存升级到 {lm.GEOMETRY_FORMAT_VERSION}。")

    def _say(self, message: str, error: bool = False) -> None:
        self._hint.setText(message)
        self._hint.setStyleSheet(
            "color:#b00020;" if error else "color:#1a6b1a;")
