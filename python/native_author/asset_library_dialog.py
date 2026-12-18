"""素材页对话框（M007）：列出 PNG/JPEG、导入、补交字节、删除。

模型在 `asset_library.py`：本对话框**只做界面与调用**，不改校验规则。
对话框持有一份**工作副本**；作者点「确定」才把副本交给物料窗口当草稿，
「取消」不产生任何改动。
"""
from __future__ import annotations

from typing import Any, Mapping

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from . import asset_library as al
from . import material_document as md
from .card_ui import style_dialog

IMAGE_FILTER = "图片 (*.png *.jpg *.jpeg);;所有文件 (*)"


def _next_asset_id(package: Mapping[str, Any]) -> str:
    """给新素材一个不冲突的稳定 ID（`asset-1`、`asset-2`…）。"""
    taken = {str(one.get("assetId"))
             for one in package.get("assets") or [] if isinstance(one, Mapping)}
    index = 1
    while f"asset-{index}" in taken:
        index += 1
    return f"asset-{index}"


def _next_package_path(package: Mapping[str, Any], suffix: str = "png") -> str:
    taken = {str(one.get("packagePath"))
             for one in package.get("files") or [] if isinstance(one, Mapping)}
    index = 1
    while f"assets/image-{index}.{suffix}" in taken:
        index += 1
    return f"assets/image-{index}.{suffix}"


class AssetLibraryDialog(QDialog):
    """素材页。`package` 是工作副本；取消时调用方不应采用它。"""

    def __init__(self, package: Mapping[str, Any], parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("素材库")
        self.resize(690, 420)
        self.setMinimumSize(420, 300)
        self.package = md._deep_copy(dict(package))
        self.changed = False
        self._build()

    # ── 界面 ──────────────────────────────────────────────────────────
    def _build(self) -> None:
        layout = QVBoxLayout(self)
        style_dialog(self, "素材库", "支持 PNG 和 JPEG 图片。")

        self.table = QTableWidget(0, 5, self)
        self.table.setHorizontalHeaderLabels(
            ["素材名称", "工程内文件", "格式", "大小", "使用位置"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.setAlternatingRowColors(True)
        self.table.setAccessibleName("项目图片")
        self.table.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setStretchLastSection(True)
        self.table.itemSelectionChanged.connect(self._refresh_buttons)
        self.table.cellDoubleClicked.connect(lambda *_: self.fill_selected())
        layout.addWidget(self.table, 1)

        bar = QHBoxLayout()
        self.import_button = QPushButton("导入图片…")
        self.fill_button = QPushButton("替换图片…")
        self.remove_button = QPushButton("删除所选素材…")
        self.import_button.setProperty("accent", True)
        self.fill_button.setToolTip("补充缺失的图片或替换现有图片")
        self.remove_button.setToolTip("删除前请先移除牌面中的图片。")
        for button in (self.import_button, self.fill_button, self.remove_button):
            bar.addWidget(button)
        bar.addStretch(1)
        layout.addLayout(bar)

        self.import_button.clicked.connect(lambda: self.import_new_asset())
        self.fill_button.clicked.connect(lambda: self.fill_selected())
        self.remove_button.clicked.connect(lambda: self.remove_selected())

        self.selection_label = QLabel("")
        self.selection_label.setWordWrap(True)
        self.selection_label.setObjectName("muted")
        self.selection_label.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.selection_label)
        self.status_label = QLabel("")
        self.status_label.setWordWrap(True)
        self.status_label.setTextFormat(Qt.TextFormat.PlainText)
        self.status_label.hide()
        layout.addWidget(self.status_label)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("确定")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setAutoDefault(False)
        layout.addWidget(buttons)

        self._refresh()

    def _set_status(self, text: str, error: bool = False) -> None:
        self.status_label.setText(text)
        self.status_label.setVisible(bool(text))
        self.status_label.setStyleSheet("color:#9e2a39;" if error else "color:#315a67;")

    # ── 刷新 ──────────────────────────────────────────────────────────
    def _refresh(self) -> None:
        infos = al.list_assets(self.package)
        selected = self.selected_asset_id()
        self.table.clearSelection()
        self.table.setRowCount(len(infos))
        for row, info in enumerate(infos):
            usage = "；".join(one.describe() for one in info.usage) or "未使用"
            cells = [
                info.assetId,
                str(info.packagePath or ""),
                str(info.mediaType or "").replace("image/", "").upper(),
                f"{info.bytes:,} B" if info.bytes else "缺少图片",
                usage,
            ]
            for column, text in enumerate(cells):
                item = QTableWidgetItem(text)
                item.setToolTip(text)
                if column == 0:
                    item.setData(Qt.ItemDataRole.UserRole, info.assetId)
                self.table.setItem(row, column, item)
        for index, width in enumerate((100, 164, 62, 94, 130)):
            self.table.setColumnWidth(index, width)
        if selected:
            self.select_asset(selected)
        self._refresh_buttons()

    def _refresh_buttons(self) -> None:
        selected = self.selected_asset_id()
        self.fill_button.setEnabled(bool(selected))
        self.remove_button.setEnabled(bool(selected))
        if selected:
            usage = al.usage_of(self.package, selected)
            location = "；".join(one.describe() for one in usage[:3])
            if len(usage) > 3:
                location += f"（另有 {len(usage) - 3} 处，详见表格）"
            detail = f"使用位置 {location}" if usage else "尚未被使用"
            self.selection_label.setText(f"已选 {selected} · {detail}")
        elif self.table.rowCount():
            self.selection_label.setText("请选择图片")
        else:
            self.selection_label.setText("还没有图片")

    def reject(self) -> None:
        if self.isVisible() and self.changed:
            buttons = QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
            answer = QMessageBox.question(self, "放弃素材改动？", "素材改动还未应用。",
                                          buttons, QMessageBox.StandardButton.No)
            if answer != QMessageBox.StandardButton.Yes:
                return
        super().reject()

    def selected_asset_id(self) -> str | None:
        row = self.table.currentRow()
        if row < 0:
            return None
        item = self.table.item(row, 0)
        if item is None or not item.isSelected():
            return None
        return item.data(Qt.ItemDataRole.UserRole) or item.text() or None

    def select_asset(self, asset_id: str) -> bool:
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            if item is not None and item.data(Qt.ItemDataRole.UserRole) == asset_id:
                self.table.setCurrentCell(row, 0)
                return True
        return False

    # ── 操作 ──────────────────────────────────────────────────────────
    def import_new_asset(self) -> bool:
        """导入一张新图片成为**新素材**（走既有 `import_image`）。"""
        picked, _ = QFileDialog.getOpenFileName(
            self, "导入图片", "", IMAGE_FILTER)
        if not picked:
            self._set_status("已取消导入")
            return False
        asset_id = _next_asset_id(self.package)
        guessed = picked.replace("\\", "/").rsplit("/", 1)[-1]
        suffix = "jpg" if guessed.lower().endswith((".jpg", ".jpeg")) else "png"
        package_path = _next_package_path(self.package, suffix)
        result = md.import_image(self.package, asset_id, picked,
                                 package_path=package_path)
        if not result.ok:
            self._set_status("导入失败：" + "；".join(
                str(one) for one in result.diagnostics[:3]), error=True)
            return False
        self.package = result.package
        self.changed = True
        self._refresh()
        self.select_asset(asset_id)
        self._set_status(f"已导入「{asset_id}」")
        return True

    def fill_selected(self) -> bool:
        asset_id = self.selected_asset_id()
        if not asset_id:
            self._set_status("先在上表选一个素材。", error=True)
            return False
        picked, _ = QFileDialog.getOpenFileName(
            self, f"选择 {asset_id} 的图片文件", "", IMAGE_FILTER)
        if not picked:
            self._set_status("已取消替换图片")
            return False
        result = al.change_asset(self.package, asset_id, "fill", picked)
        if not result.ok:
            self._set_status("图片未更新：" + "；".join(
                str(one) for one in result.diagnostics[:3]), error=True)
            return False
        self.package = result.package
        self.changed = True
        self._refresh()
        self.select_asset(asset_id)
        self._set_status(f"已替换「{asset_id}」")
        return True

    def remove_selected(self) -> bool:
        asset_id = self.selected_asset_id()
        if not asset_id:
            self._set_status("先在上表选一个素材。", error=True)
            return False
        usage = al.usage_of(self.package, asset_id)
        if usage:
            self._set_status("不能删除：" + "；".join(
                one.describe() for one in usage[:5]), error=True)
            return False
        answer = QMessageBox.question(
            self, "删除素材", f"删除素材「{asset_id}」？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        if answer != QMessageBox.StandardButton.Yes:
            self._set_status("已取消删除")
            return False
        result = al.change_asset(self.package, asset_id, "remove")
        if not result.ok:
            self._set_status("删除被拒：" + "；".join(
                str(one) for one in result.diagnostics[:3]), error=True)
            return False
        self.package = result.package
        self.changed = True
        self._refresh()
        self._set_status(f"已删除「{asset_id}」")
        return True
