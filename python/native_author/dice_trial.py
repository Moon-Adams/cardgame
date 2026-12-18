"""Author-only dice trials over the configured faces of material templates."""

from __future__ import annotations

from dataclasses import dataclass
from random import Random, SystemRandom
from typing import Any, Mapping

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox, QGridLayout, QHBoxLayout, QLineEdit, QListWidget, QPlainTextEdit,
    QPushButton, QSpinBox, QVBoxLayout, QWidget,
)

from rules_v1.domain.errors import BusinessFailure
from rules_v1.runtime.dice import roll_many

from . import material_document as md
from .card_ui import apply_theme, label, tone
from .material_maps import material_kind_of
from .material_profile import PROFILE_KEY


@dataclass(frozen=True)
class _Round:
    indices: tuple[int, ...]
    rng: Random
    opening_record: int


def _configured_faces(body: Mapping[str, Any]) -> tuple[tuple[int, ...], str]:
    profile = body.get(PROFILE_KEY)
    values = profile.get("faceValues") if isinstance(profile, Mapping) else None
    if values is None or values == []:
        return (), "尚未配置骰面。请在该模板的「骰面点数」中填写至少两个点数。"
    if not isinstance(values, list) or any(
        type(value) is not int or abs(value) > md.SAFE_INTEGER for value in values
    ):
        return (), "骰面点数无效。请在模板中为每个骰面填写有效的整数。"
    if len(values) < 2:
        return (), "当前只有一个骰面。试投需要至少两个骰面。"
    return tuple(values), ""


class DiceTrial(QWidget):
    """Use a read-only template snapshot for local trials and emit each successful total."""

    # Legal material points can exceed Qt's 32-bit int. Python slots receive an int.
    rolled = Signal("qlonglong")

    def __init__(
        self, package: Mapping[str, Any], selected_id: str | None = None, parent=None
    ):
        super().__init__(parent)
        self._faces_by_id: dict[str, tuple[tuple[int, ...], str]] = {}
        self._rounds: dict[str, _Round] = {}
        self._record = 0

        self.die_picker = QComboBox()
        self.die_picker.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.die_picker.setMinimumContentsLength(10)
        self.face_info = label("", "muted")
        self.face_info.setWordWrap(True)
        self.seed_edit = QLineEdit()
        self.seed_edit.setPlaceholderText("留空随机投掷，填写相同编号可以重复上次结果")
        self.seed_edit.setToolTip("复制记录中的编号，使用相同的骰面、枚数和重掷顺序，即可得到相同结果。")
        self.count_box = QSpinBox()
        self.count_box.setRange(1, 20)
        self.roll_button = QPushButton("投掷")
        self.roll_button.setProperty("accent", True)
        self.error = label("", "muted")
        self.error.setWordWrap(True)
        self.error.setTextFormat(Qt.TextFormat.PlainText)
        tone(self.error, "error")
        self.error.hide()

        self.total = label("", "section")
        self.current = QListWidget()
        self.current.setAccessibleName("当前结果。选择一枚骰子可重掷。")
        self.current.setMinimumHeight(58)
        self.current.setMaximumHeight(94)
        self.reroll_button = QPushButton("重掷选中骰子")
        self.history = QPlainTextEdit()
        self.history.setMinimumHeight(78)
        self.history.setAccessibleName("试投历史")
        self.history.setReadOnly(True)
        self.history.setTabChangesFocus(True)
        self.history.setPlaceholderText("投掷记录会显示在这里。")

        controls = QGridLayout()
        controls.setColumnStretch(1, 1)
        template_caption = label("骰子模板", "muted")
        template_caption.setBuddy(self.die_picker)
        seed_caption = label("复现编号", "muted")
        seed_caption.setBuddy(self.seed_edit)
        count_caption = label("投掷枚数", "muted")
        count_caption.setBuddy(self.count_box)
        controls.addWidget(template_caption, 0, 0)
        controls.addWidget(self.die_picker, 0, 1, 1, 2)
        controls.addWidget(self.face_info, 1, 0, 1, 3)
        controls.addWidget(seed_caption, 3, 0)
        controls.addWidget(self.seed_edit, 3, 1, 1, 2)
        controls.addWidget(count_caption, 2, 0)
        controls.addWidget(self.count_box, 2, 1)
        controls.addWidget(self.roll_button, 2, 2)

        result_header = QHBoxLayout()
        result_header.addWidget(self.total, stretch=1)
        result_header.addWidget(self.reroll_button)
        layout = QVBoxLayout(self)
        layout.setSpacing(5)
        layout.addLayout(controls)
        layout.addWidget(self.error)
        layout.addLayout(result_header)
        layout.addWidget(self.current, stretch=1)
        layout.addWidget(label("试投历史", "section"))
        layout.addWidget(self.history, stretch=2)
        apply_theme(self)

        is_supported = (
            package.get("format") == md.MATERIAL_PACKAGE_FORMAT
            and package.get("formatVersion") in (md.MATERIAL_PACKAGE_VERSION, md.NEW_FORMAT_VERSION)
        )
        if is_supported:
            for material in package.get("materials") or []:
                body = material.get("body")
                if material.get("kind") == "material" and material_kind_of(body) == "die":
                    material_id = material["id"]
                    self._faces_by_id[material_id] = _configured_faces(body)
                    self.die_picker.addItem(material_id, material_id)
        self.die_picker.setEnabled(self.die_picker.count() > 0)
        if selected_id is not None:
            index = self.die_picker.findData(selected_id)
            if index >= 0:
                self.die_picker.setCurrentIndex(index)

        self.die_picker.currentIndexChanged.connect(self._show_template)
        self.current.currentRowChanged.connect(self._update_reroll_button)
        self.roll_button.clicked.connect(self._roll)
        self.reroll_button.clicked.connect(self._reroll)
        self._show_template()

    def _show_template(self) -> int:
        template_id = self.die_picker.currentData()
        faces, message = self._faces_by_id.get(
            template_id, ((), "请先在物料窗创建骰子模板并填写骰面点数。")
        )
        if faces:
            preview = "、".join(str(value) for value in faces[:8])
            if len(faces) > 8:
                preview += "…"
            message = f"{len(faces)} 个等概率骰面：{preview}"
        self.face_info.setText(message)
        self.seed_edit.setEnabled(bool(faces))
        self.count_box.setEnabled(bool(faces))
        self.roll_button.setEnabled(bool(faces))
        self.error.hide()
        current = self._rounds.get(template_id)
        self.current.clear()
        if current is not None:
            for index, face in enumerate(current.indices, start=1):
                self.current.addItem(f"骰子 {index} · {self._describe_face(faces, face)}")
        self._update_reroll_button()
        return self._show_total(current, faces)

    @staticmethod
    def _describe_face(faces: tuple[int, ...], face: int) -> str:
        return f"第 {face} 面 · {faces[face - 1]} 点"

    def _show_total(self, current: _Round | None, faces: tuple[int, ...]) -> int:
        total = sum(faces[face - 1] for face in current.indices) if current is not None else 0
        self.total.setText("尚未投掷" if current is None else f"当前合计 {total} 点")
        return total

    def _update_reroll_button(self) -> None:
        self.reroll_button.setEnabled(self.current.currentRow() >= 0)

    def _roll(self) -> None:
        template_id = self.die_picker.currentData()
        faces, _ = self._faces_by_id.get(template_id, ((), ""))
        if not faces:
            return
        seed = self.seed_edit.text().strip() or str(SystemRandom().getrandbits(64))
        rng = Random(seed)
        try:
            result = roll_many(rng, count=self.count_box.value(), faces=len(faces), strategy="each")
        except BusinessFailure as error:
            self._show_error("投掷", error)
            return
        self._record += 1
        current = _Round(result.dice, rng, self._record)
        self._rounds[template_id] = current
        total = self._show_template()
        details = "；".join(self._describe_face(faces, face) for face in result.dice)
        self.history.appendPlainText(
            f"{self._record}. {template_id} · 投掷 {result.count} 枚 · 合计 {total} 点\n"
            f"编号 {seed} · {details}"
        )
        self.rolled.emit(total)

    def _reroll(self) -> None:
        template_id = self.die_picker.currentData()
        before = self._rounds.get(template_id)
        row = self.current.currentRow()
        if before is None or not 0 <= row < len(before.indices):
            return
        faces, _ = self._faces_by_id[template_id]
        rng = Random(0)
        rng.setstate(before.rng.getstate())
        try:
            result = roll_many(rng, count=1, faces=len(faces), strategy="each")
        except BusinessFailure as error:
            self._show_error("重掷", error)
            return
        face = result.dice[0]
        previous = self._describe_face(faces, before.indices[row])
        shown = self._describe_face(faces, face)
        after = _Round(before.indices[:row] + (face,) + before.indices[row + 1:],
                       rng, before.opening_record)
        self._rounds[template_id] = after
        self.current.item(row).setText(f"骰子 {row + 1} · {shown}")
        total = self._show_total(after, faces)
        self._record += 1
        self.history.appendPlainText(
            f"{self._record}. {template_id} · 重掷骰子 {row + 1}（初投记录 {before.opening_record}）"
            f" · {previous} → {shown} · 合计 {total} 点"
        )
        self.error.hide()
        self.rolled.emit(total)

    def _show_error(self, operation: str, error: BusinessFailure) -> None:
        self.error.setText(f"{operation}失败：{error.message}")
        self.error.show()
