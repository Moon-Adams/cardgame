"""原生本局参数和区域规则编辑窗口。"""
from __future__ import annotations

from copy import deepcopy
from typing import Any, Mapping

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
    QFormLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QPushButton, QScrollArea, QTabWidget, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)
from rules_v1.domain.match_options import (
    AUDIENCES, MEMBER_KINDS, TYPES, VERSION, VISIBILITY_FIELDS, definition_choices,
)

from .card_ui import label, style_dialog, tone
from .first_use_seats import edit_seats, player_count
from .match_options import apply_match_options, match_option_definitions

_KIND_LABELS = {
    "card": "卡牌", "map": "地图", "pawn": "棋子", "site_piece": "地点物料",
    "die": "骰子", "marker": "标记", "resource": "资源",
}
_FACET_LABELS = dict(zip(VISIBILITY_FIELDS, ("区域存在", "成员身份", "正面", "背面", "数量", "顺序")))
_AUDIENCE_LABELS = dict(zip(AUDIENCES, ("公开", "区域所有者", "区域控制者", "隐藏")))
_TYPE_LABELS = dict(zip(TYPES, ("整数", "布尔", "文本")))
_CHECKED = Qt.CheckState.Checked
_UNCHECKED = Qt.CheckState.Unchecked


def _combo(items, selected=None) -> QComboBox:
    widget = QComboBox()
    for value, title in items:
        widget.addItem(title, value)
    widget.setCurrentIndex(max(0, widget.findData(selected)))
    return widget


def _number(text: str, title: str, minimum: int = 0) -> int | None:
    text = text.strip()
    if not text:
        return None
    try:
        value = int(text, 10)
    except ValueError:
        value = None
    if value is None or value < minimum or "_" in text:
        raise ValueError(f"{title}必须是大于等于 {minimum} 的整数")
    return value


def _entry(value: Any = None) -> QLineEdit:
    return QLineEdit("" if value is None else str(value))


def _text(parent: QVBoxLayout, message: str) -> None:
    help_text = label(message, "muted")
    help_text.setWordWrap(True)
    parent.addWidget(help_text)


class MatchOptionsDialog(QDialog):
    def __init__(self, project: Mapping[str, Any], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.candidate = None
        self.project = project
        document = project["document"]
        definitions = match_option_definitions(project)
        saved = (document.get("initialSetup") or {}).get("matchOptions") or {}
        self.region_options = deepcopy(saved.get("regions", {}))
        region_ids, resources, materials = definition_choices(definitions)
        self._quantity_choices = {"balance": sorted(resources), "stock": sorted(materials)}
        self._saved_limits = {
            d["id"]: ((d.get("body") or {}).get("capacities") or {}).get("members")
            for d in definitions if d["id"] in region_ids
        }
        self._limits = dict(self._saved_limits)
        self._active_region: str | None = None
        self.setWindowTitle("本局参数与区域")
        self.resize(700, 590)
        layout = QVBoxLayout(self)
        style_dialog(self, "本局参数与区域", "配置本次开局输入，以及各区域可承载与公开的内容。")
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs, 1)
        self._build_parameters(saved)
        self._build_regions(sorted(region_ids))

        self.status = QLabel()
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        tone(self.status, "error")
        self.status.hide()
        layout.addWidget(self.status)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.submit_button = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.submit_button.setText("应用")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _error(self, message: str) -> None:
        self.status.setText(message)
        self.status.show()

    def _build_parameters(self, options: Mapping) -> None:
        page = QWidget()
        layout = QVBoxLayout(page)
        self.players_hint = label("", "muted")
        self.players_hint.setWordWrap(True)
        layout.addWidget(self.players_hint)
        self._refresh_players()
        self.add_seats_button = QPushButton("批量创建玩家席位…")
        self.add_seats_button.setAutoDefault(False)
        self.add_seats_button.clicked.connect(self._add_seats)
        layout.addWidget(self.add_seats_button, alignment=Qt.AlignmentFlag.AlignLeft)
        form = QFormLayout()
        count = options.get("playerCount", {})
        self.minimum = _entry(count.get("min"))
        self.maximum = _entry(count.get("max"))
        form.addRow("最少人数", self.minimum)
        form.addRow("最多人数", self.maximum)
        layout.addLayout(form)
        _text(layout, "作者填写项使用默认值。主持人填写项可设默认值，布尔值填写 true 或 false。")
        self.parameters = QTableWidget(0, 5)
        self.parameters.setHorizontalHeaderLabels(("参数标识", "类型", "填写者", "启用默认", "默认值"))
        self.parameters.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.parameters.horizontalHeader().setStretchLastSection(True)
        self.parameters.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        layout.addWidget(self.parameters, 1)
        for name, row in options.get("parameters", {}).items():
            self._add_parameter(name, row)
        controls = QHBoxLayout()
        add = QPushButton("添加参数")
        remove = QPushButton("删除所选参数")
        add.clicked.connect(self._new_parameter)
        remove.clicked.connect(self._remove_parameters)
        controls.addWidget(add)
        controls.addWidget(remove)
        controls.addStretch()
        layout.addLayout(controls)
        self.tabs.addTab(page, "本局参数")

    def _refresh_players(self):
        self.players_hint.setText(
            f"已有 {player_count(self.project)} 位玩家。这里设置允许的人数范围，两栏均留空则不限。")

    def _add_seats(self):
        count = player_count(self.project)
        minimum = self.minimum.text().strip()
        suggested = None
        if minimum.isdecimal() and len(minimum) < 7:
            value = int(minimum)
            if count < value <= count + 999:
                suggested = value
        candidate = edit_seats(self.project, self, suggested=suggested)
        if candidate is not None:
            self.project = candidate
            self._refresh_players()
            self.status.hide()

    def _add_parameter(self, name: str, values: Mapping) -> int:
        row = self.parameters.rowCount()
        self.parameters.insertRow(row)
        self.parameters.setItem(row, 0, QTableWidgetItem(name))
        kind = _combo(_TYPE_LABELS.items(), values.get("type"))
        self.parameters.setCellWidget(row, 1, kind)
        who = _combo((("author", "作者"), ("host", "主持人")), values.get("filledBy"))
        self.parameters.setCellWidget(row, 2, who)
        has_default = QCheckBox()
        has_default.setAccessibleName("启用默认值")
        has_default.setChecked("default" in values)
        raw = values.get("default")
        if type(raw) is bool:
            raw = "true" if raw else "false"
        default = _entry(raw)
        has_default.toggled.connect(default.setEnabled)
        default.setEnabled(has_default.isChecked())
        self.parameters.setCellWidget(row, 3, has_default)
        self.parameters.setCellWidget(row, 4, default)
        return row

    def _new_parameter(self) -> None:
        row = self._add_parameter("", {"type": "integer", "filledBy": "author", "default": 0})
        self.parameters.setCurrentCell(row, 0)
        self.parameters.editItem(self.parameters.item(row, 0))

    def _remove_parameters(self) -> None:
        for row in sorted({index.row() for index in self.parameters.selectedIndexes()}, reverse=True):
            self.parameters.removeRow(row)

    def _build_regions(self, regions: list[str]) -> None:
        page = QWidget()
        layout = QVBoxLayout(page)
        selector = QFormLayout()
        self.regions = _combo((identifier, identifier) for identifier in regions)
        selector.addRow("区域", self.regions)
        layout.addLayout(selector)
        self.region_scroll = QScrollArea()
        self.region_scroll.setWidgetResizable(True)
        layout.addWidget(self.region_scroll, 1)
        if regions:
            self._show_region(regions[0])
            self.regions.currentIndexChanged.connect(self._switch_region)
        else:
            self.regions.setEnabled(False)
            self.region_scroll.hide()
            _text(layout, "请先在规则编辑器中添加区域。")
            layout.addStretch()
        self.tabs.addTab(page, "区域规则")

    def _show_region(self, identifier: str) -> None:
        self._active_region = identifier
        policy = self.region_options.get(identifier, {})
        content = QWidget()
        layout = QVBoxLayout(content)
        form = QFormLayout()
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        self.ordered = _combo(((None, "沿用默认"), (True, "有序"), (False, "无序")),
                              policy.get("ordered"))
        self.member_limit = _entry(self._limits[identifier])
        self.member_limit.setPlaceholderText("不限")
        form.addRow("成员顺序", self.ordered)
        form.addRow("成员容量（个）", self.member_limit)
        self.member_filter = QCheckBox("只接纳所选成员类型")
        self.member_filter.setChecked("memberKinds" in policy)
        self.member_types = QListWidget()
        self.member_types.setMaximumHeight(100)
        for kind in MEMBER_KINDS:
            item = QListWidgetItem(_KIND_LABELS[kind], self.member_types)
            item.setData(Qt.ItemDataRole.UserRole, kind)
            item.setCheckState(_CHECKED if kind in policy.get("memberKinds", ()) else _UNCHECKED)
        self.member_types.setEnabled(self.member_filter.isChecked())
        self.member_filter.toggled.connect(self.member_types.setEnabled)
        form.addRow(self.member_filter)
        form.addRow(self.member_types)
        combined = policy.get("combinedCapacity", {})
        self.combined_limit = _entry(combined.get("limit"))
        self.combined_limit.setPlaceholderText("留空表示不开启共同计容")
        self.member_weight = _entry(combined.get("members"))
        form.addRow("共同容量", self.combined_limit)
        form.addRow("每个直接成员的权重", self.member_weight)
        layout.addLayout(form)

        self.quantity_tables = {}
        self.quantity_filters = {}
        for category, plural, title in (("balance", "balances", "资源余额"),
                                        ("stock", "stocks", "按类库存")):
            self._build_quantities(layout, policy, combined, category, plural, title)
        _text(layout, "公开范围已保存到规则配置。玩家端投影将于可见性联调完成后启用。")
        visibility = policy.get("visibility", {})
        self.visibility = {}
        visibility_form = QFormLayout()
        for key, title in _FACET_LABELS.items():
            entry = _combo(((None, "沿用默认（公开）"), *_AUDIENCE_LABELS.items()),
                           visibility.get(key))
            self.visibility[key] = entry
            visibility_form.addRow(title, entry)
        layout.addLayout(visibility_form)
        self.region_scroll.setWidget(content)

    def _build_quantities(self, layout, policy, combined, category, plural, title) -> None:
        filter_checkbox = QCheckBox(f"{title}只接纳所选定义")
        filter_checkbox.setChecked(f"{category}Kinds" in policy)
        self.quantity_filters[category] = filter_checkbox
        layout.addWidget(filter_checkbox)
        identifiers = self._quantity_choices[category]
        if not identifiers:
            _text(layout, f"当前没有可设置的{title}定义。")
            return
        table = QTableWidget(len(identifiers), 4)
        table.setHorizontalHeaderLabels(("定义", "接纳", "独立上限", "共同计容权重"))
        table.horizontalHeader().setStretchLastSection(True)
        table.setMinimumHeight(min(210, 54 + 29 * len(identifiers)))
        table.setMaximumHeight(240)
        for idx, identifier in enumerate(identifiers):
            name = QTableWidgetItem(identifier)
            name.setFlags(name.flags() & ~Qt.ItemFlag.ItemIsEditable)
            table.setItem(idx, 0, name)
            checkbox = QCheckBox()
            checkbox.setAccessibleName(f"接纳 {identifier}")
            checkbox.setChecked(identifier in policy.get(f"{category}Kinds", ()))
            checkbox.setEnabled(filter_checkbox.isChecked())
            filter_checkbox.toggled.connect(checkbox.setEnabled)
            table.setCellWidget(idx, 1, checkbox)
            table.setCellWidget(idx, 2, _entry(policy.get(f"{category}Caps", {}).get(identifier)))
            table.setCellWidget(idx, 3, _entry(combined.get(plural, {}).get(identifier)))
        layout.addWidget(table)
        self.quantity_tables[category] = table

    def _save_region(self) -> None:
        identifier = self._active_region
        if identifier is None:
            return
        title = f"区域 {identifier}"
        member_limit = _number(self.member_limit.text(), f"{title}的成员容量")
        policy = {}
        if self.ordered.currentData() is not None:
            policy["ordered"] = self.ordered.currentData()
        if self.member_filter.isChecked():
            policy["memberKinds"] = [
                self.member_types.item(row).data(Qt.ItemDataRole.UserRole)
                for row in range(self.member_types.count())
                if self.member_types.item(row).checkState() == _CHECKED]
        weights = {}
        member_weight = _number(self.member_weight.text(), f"{title}的成员权重", 1)
        if member_weight is not None:
            weights["members"] = member_weight
        for category, plural in (("balance", "balances"), ("stock", "stocks")):
            implicit, caps, weighted = self._quantity_values(category)
            if self.quantity_filters[category].isChecked():
                policy[f"{category}Kinds"] = implicit
            if caps:
                policy[f"{category}Caps"] = caps
            if weighted:
                weights[plural] = weighted
        combined = _number(self.combined_limit.text(), f"{title}的共同容量")
        if combined is not None:
            if not weights:
                raise ValueError(f"{title}至少需要一种共同计容权重")
            policy["combinedCapacity"] = {"limit": combined, **weights}
        elif weights:
            raise ValueError(f"{title}已设置共同计容权重，请设置共同容量")
        visibility = {name: combo.currentData() for name, combo in self.visibility.items()
                      if combo.currentData() is not None}
        if visibility:
            policy["visibility"] = visibility
        if policy:
            self.region_options[identifier] = policy
        else:
            self.region_options.pop(identifier, None)
        self._limits[identifier] = member_limit

    def _quantity_values(self, category: str) -> tuple[list[str], dict, dict]:
        table = self.quantity_tables.get(category)
        allowed, caps, weights = [], {}, {}
        if table is None:
            return allowed, caps, weights
        for row in range(table.rowCount()):
            name = table.item(row, 0).text()
            if table.cellWidget(row, 1).isChecked():
                allowed.append(name)
            capacity = _number(table.cellWidget(row, 2).text(), f"{name} 的独立上限")
            if capacity is not None:
                caps[name] = capacity
            weight = _number(table.cellWidget(row, 3).text(), f"{name} 的共同计容权重", 1)
            if weight is not None:
                weights[name] = weight
        return allowed, caps, weights

    def _switch_region(self) -> None:
        try:
            self._save_region()
        except ValueError as error:
            self.regions.blockSignals(True)
            self.regions.setCurrentIndex(self.regions.findData(self._active_region))
            self.regions.blockSignals(False)
            self._error(str(error))
            return
        self.status.hide()
        self._show_region(self.regions.currentData())

    def _parameter_values(self) -> dict:
        result = {}
        for row in range(self.parameters.rowCount()):
            name = self.parameters.item(row, 0).text().strip()
            if not name or name in result:
                raise ValueError(f"第 {row + 1} 行的参数标识须填写且不能重复")
            kind = self.parameters.cellWidget(row, 1).currentData()
            source = self.parameters.cellWidget(row, 2).currentData()
            entry = {"type": kind, "filledBy": source}
            if self.parameters.cellWidget(row, 3).isChecked():
                text = self.parameters.cellWidget(row, 4).text()
                if kind == "integer":
                    try:
                        if "_" in text:
                            raise ValueError
                        text = int(text, 10)
                    except ValueError as error:
                        raise ValueError(f"参数 {name} 的默认值必须是整数") from error
                elif kind == "boolean":
                    normalized = text.strip().lower()
                    if normalized not in ("true", "false"):
                        raise ValueError(f"参数 {name} 的默认值请填写 true 或 false")
                    text = normalized == "true"
                entry["default"] = text
            result[name] = entry
        return result

    def accept(self) -> None:
        try:
            self._save_region()
        except ValueError as error:
            self.tabs.setCurrentIndex(1)
            self._error(str(error))
            return
        options: dict[str, Any] = {"version": VERSION}
        try:
            low = _number(self.minimum.text(), "最少人数")
            high = _number(self.maximum.text(), "最多人数")
            if (low is None) != (high is None):
                raise ValueError("请同时填写最少人数和最多人数")
            if low is not None:
                options["playerCount"] = {"min": low, "max": high}
            parameters = self._parameter_values()
        except ValueError as error:
            self.tabs.setCurrentIndex(0)
            self._error(str(error))
            return
        if parameters:
            options["parameters"] = parameters
        if self.region_options:
            options["regions"] = self.region_options
        changes = {name: limit for name, limit in self._limits.items()
                   if self._saved_limits[name] != limit}
        result = apply_match_options(self.project, options, changes)
        if result.package is None:
            issue = result.diagnostics[0]
            if issue.path == "$.document.initialSetup.matchOptions.playerCount":
                self.tabs.setCurrentIndex(0)
                if low > player_count(self.project):
                    self._error(f"{issue.message}。点「批量创建玩家席位」补齐，或修改人数范围。")
                    self.add_seats_button.setFocus()
                else:
                    self._error(f"{issue.message}。请增加最多人数。")
                    self.maximum.setFocus()
            else:
                self._error(issue.message)
            self.status.setToolTip(str(issue))
            return
        self.candidate = result.package
        super().accept()
