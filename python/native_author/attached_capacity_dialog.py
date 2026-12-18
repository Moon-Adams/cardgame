"""原生编辑开局标记附着与显式区域计容。"""
from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QFormLayout, QLabel, QListWidget,
    QListWidgetItem, QVBoxLayout, QWidget,
)

from rules_v1.domain.attached_capacity import VERSION, opening_attachment_choices

from . import rules_document as rd
from .card_ui import label, style_dialog, tone
from .match_options import match_option_definitions

_ID = Qt.ItemDataRole.UserRole
_CHECKED = Qt.CheckState.Checked


class AttachedCapacityDialog(QDialog):
    def __init__(self, project: Mapping, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.candidate = None
        self._project = project
        setup = project["document"].get("initialSetup") or {}
        saved = setup.get("attachedCapacity") or {}
        self._hosts = dict(saved.get("hosts", {}))
        self._included = saved.get("includeIn", [])
        markers, hosts, regions = opening_attachment_choices(match_option_definitions(project), setup)
        placed = {row["member"] for row in (setup.get("placements") or ())}
        self._host_ids = sorted(hosts)

        self.setWindowTitle("标记附着与计容")
        self.resize(540, 460)
        layout = QVBoxLayout(self)
        style_dialog(self, "标记附着与计容",
                     "先选择开局标记，再设置宿主。已直接摆放的标记需先移除摆放。")
        self.markers = QListWidget()
        self.markers.setAccessibleName("可附着的开局标记")
        layout.addWidget(self.markers, 1)
        for marker in sorted(markers - placed):
            item = QListWidgetItem(self._marker_text(marker), self.markers)
            item.setData(_ID, marker)
        if not self.markers.count():
            layout.addWidget(label("请先创建尚未摆放的非卡标记实例。", "muted"))
        self.host = QComboBox()
        self.host.setAccessibleName("宿主物料实例")
        form = QFormLayout()
        form.addRow("宿主", self.host)
        layout.addLayout(form)
        self.markers.currentItemChanged.connect(self._select_marker)
        self.host.currentIndexChanged.connect(self._select_host)
        self._select_marker(None)
        if self.markers.count():
            self.markers.setCurrentRow(0)

        region_help = label(
            "勾选区域后，区域的成员上限和共同容量会计入宿主的各层附着标记。", "muted")
        region_help.setWordWrap(True)
        layout.addWidget(region_help)
        self.regions = QListWidget()
        self.regions.setAccessibleName("计入附着件的区域")
        layout.addWidget(self.regions, 1)
        for region in sorted(regions):
            item = QListWidgetItem(region, self.regions)
            item.setCheckState(_CHECKED if region in self._included else Qt.CheckState.Unchecked)
        if not regions:
            layout.addWidget(label("请先添加区域。", "muted"))

        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        tone(self.status, "error")
        self.status.hide()
        layout.addWidget(self.status)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                   | QDialogButtonBox.StandardButton.Cancel)
        self.submit_button = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.submit_button.setText("应用")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _marker_text(self, marker: str) -> str:
        host = self._hosts.get(marker)
        return f"{marker} → {host}" if host else marker

    def _select_marker(self, item: QListWidgetItem | None, previous=None) -> None:
        self.host.blockSignals(True)
        self.host.clear()
        self.host.addItem("不附着", None)
        self.host.setEnabled(item is not None)
        if item is not None:
            marker = item.data(_ID)
            for identifier in self._host_ids:
                if identifier != marker:
                    self.host.addItem(identifier, identifier)
            self.host.setCurrentIndex(max(0, self.host.findData(self._hosts.get(marker))))
        self.host.blockSignals(False)

    def _select_host(self) -> None:
        item = self.markers.currentItem()
        if item is None:
            return
        marker = item.data(_ID)
        host = self.host.currentData()
        if host is None:
            self._hosts.pop(marker, None)
        else:
            self._hosts[marker] = host
        item.setText(self._marker_text(marker))

    def accept(self) -> None:
        regions = [self.regions.item(index).text() for index in range(self.regions.count())
                   if self.regions.item(index).checkState() == _CHECKED]
        if set(regions) == set(self._included):
            regions = list(self._included)
        candidate = deepcopy(dict(self._project))
        document = candidate["document"]
        setup = document.get("initialSetup")
        if self._hosts or regions:
            if setup is None:
                setup = document["initialSetup"] = {}
            setup["attachedCapacity"] = {
                "version": VERSION, "hosts": dict(self._hosts), "includeIn": regions,
            }
        elif setup is not None:
            setup.pop("attachedCapacity", None)
        problems = rd.validate_rules_project(candidate)
        if problems:
            issue = problems[0]
            self.status.setText(f"{issue.path} · {issue.message}")
            self.status.show()
            return
        self.candidate = candidate
        super().accept()
