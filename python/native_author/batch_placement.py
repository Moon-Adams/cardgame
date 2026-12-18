"""Stage several existing opening materials through one placement dialog."""

from collections.abc import Mapping

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import (
    QCheckBox, QDialogButtonBox, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QPushButton,
)

from . import rules_placement as placement
from .host_fields_dialog import _choices
from .material_document import Diagnostic, EditResult
from .pattern_dialog import _FormDialog
from .rules_material_instances import read_instances


def place_opening_materials(project, members, region, facing):
    """Use the single-member author transaction on an isolated candidate."""
    members = tuple(members)
    if not members:
        return EditResult(None, [Diagnostic("initialSetup.placements", "请至少勾选一件物料。")])
    candidate = project
    for identifier in members:
        result = placement.set_placement(candidate, identifier, region, facing)
        if not result.ok:
            return EditResult(None, result.diagnostics)
        candidate = result.package
    return EditResult(candidate, detail={"members": members, "region": region})


class BatchPlacementDialog(_FormDialog):
    def __init__(self, project, parent=None):
        super().__init__("批量摆放", "按物料模板勾选开局物料，为选中的物料统一设置区域与朝向。",
                         parent, width=555, height=585, accept="暂存本批摆放")
        self.project = project
        self.instances = [row for row in read_instances(project) if row["category"] not in ("", "card")]
        self.checked = set()
        self.templates = _choices({})
        if any(row["category"] == "pawn" for row in self.instances):
            self.templates.addItem("全部棋子", ("category", "pawn"))
        self.templates.addItem("全部非卡物料", None)
        for identifier in dict.fromkeys(row["definitionId"] for row in self.instances):
            self.templates.addItem(identifier, ("definitionId", identifier))
        self.templates.setAccessibleName("按物料模板筛选")
        self.form.addRow("物料模板", self.templates)

        self.unplaced = QCheckBox("只看未摆放")
        self.unplaced.setChecked(True)
        self.form.addRow(self.unplaced)
        self.members = QListWidget()
        self.members.setAccessibleName("可勾选物料")
        self.members.setMinimumHeight(110)
        self.members.setMaximumHeight(145)
        self.form.addRow(self.members)
        controls = QHBoxLayout()
        self.select_all = QPushButton("勾选当前列表")
        self.clear_selection = QPushButton("清除勾选")
        self.count = QLabel()
        for button in (self.select_all, self.clear_selection):
            button.setAutoDefault(False)
            controls.addWidget(button)
        controls.addWidget(self.count)
        controls.addStretch()
        self.form.addRow(controls)

        self.region = _choices({})
        self.region.addItem("选择区域", None)
        for region in sorted(placement.region_ids(project)):
            self.region.addItem(region, region)
        self.region.setAccessibleName("目标区域")
        self.region.setEnabled(self.region.count() > 1)
        self.form.addRow("目标区域", self.region)
        self.facing = _choices({None: "保持原朝向", "face_up": "正面朝上", "face_down": "背面朝上"})
        self.facing.setToolTip("保持原朝向时，只有首次摆放的物料默认正面朝上。")
        self.facing.setAccessibleName("朝向")
        self.form.addRow("朝向", self.facing)

        self.submit = self.buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.templates.currentIndexChanged.connect(self._load_members)
        self.unplaced.toggled.connect(self._load_members)
        self.members.itemChanged.connect(self._store_check)
        self.region.currentIndexChanged.connect(self._availability)
        self.select_all.clicked.connect(lambda: self._check_visible(True))
        self.clear_selection.clicked.connect(lambda: self._check_visible(False))
        self._load_members()

    def _visible_items(self):
        return [self.members.item(index) for index in range(self.members.count())]

    def _chosen_members(self):
        return tuple(item.data(Qt.ItemDataRole.UserRole) for item in self._visible_items()
                     if item.checkState() == Qt.CheckState.Checked)

    def _load_members(self):
        scope = self.templates.currentData()
        hide_placed = self.unplaced.isChecked()
        with QSignalBlocker(self.members):
            self.members.clear()
            for row in self.instances:
                current = row["placements"]
                if (scope and row[scope[0]] != scope[1]) or (hide_placed and current):
                    continue
                identifier = row["instanceId"]
                name = f"{identifier} · 已在 {current[0]['region']}" if current else identifier
                item = QListWidgetItem(name, self.members)
                item.setData(Qt.ItemDataRole.UserRole, identifier)
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(Qt.CheckState.Checked if identifier in self.checked else Qt.CheckState.Unchecked)
        self._availability()

    def _store_check(self, item):
        identifier = item.data(Qt.ItemDataRole.UserRole)
        if item.checkState() == Qt.CheckState.Checked:
            self.checked.add(identifier)
        else:
            self.checked.discard(identifier)
        self._availability()

    def _check_visible(self, enable):
        state = Qt.CheckState.Checked if enable else Qt.CheckState.Unchecked
        identifiers = {item.data(Qt.ItemDataRole.UserRole) for item in self._visible_items()}
        if enable:
            self.checked.update(identifiers)
        else:
            self.checked.difference_update(identifiers)
        with QSignalBlocker(self.members):
            for item in self._visible_items():
                item.setCheckState(state)
        self._availability()

    def _availability(self):
        visible = self.members.count()
        selected = len(self._chosen_members())
        self.count.setText(f"已勾选 {selected} / {visible}")
        self.select_all.setEnabled(selected < visible)
        self.clear_selection.setEnabled(selected > 0)
        self.submit.setEnabled(bool(selected and self.region.currentData()))
        if not self.instances:
            self.notice.setText("先在「棋子与其他物料」登记开局物料，再回来摆放。")
        elif self.region.count() == 1:
            self.notice.setText("先在「玩家与区域」添加目标区域，再回来摆放。")
        elif not visible:
            self.notice.setText("当前列表为空。可换模板，或取消「只看未摆放」。")
        else:
            self.notice.clear()

    def accept(self):
        if not self.submit.isEnabled():
            return
        result = place_opening_materials(self.project, self._chosen_members(),
                                         self.region.currentData(), self.facing.currentData())
        if not result.ok:
            problem = result.diagnostics[0]
            self.notice.setText(problem["message"] if isinstance(problem, Mapping) else problem.message)
            return
        self.value = result
        super().accept()
