"""Author final-stop handling without using per-location arrival events."""

from copy import deepcopy

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLineEdit, QListWidget, QListWidgetItem, QPushButton

from .host_fields_dialog import _choices, _options
from .host_lifecycle_dialog import _read_id
from .movement_rules import (
    LANDING_VERSION, MoveRuleEdit, landing_locations, landing_routes, stage_movement_edit,
    suggest_landing_groups,
)
from .pattern_dialog import _FormDialog, _Rows, _read_dialog
from .rules_spatial import region_ids


_ROLE = Qt.ItemDataRole.UserRole


def _checklist(name):
    widget = QListWidget()
    widget.setAccessibleName(name)
    widget.setMinimumHeight(100)
    widget.setMaximumHeight(165)
    return widget


def _fill_checks(widget, options, checked):
    widget.clear()
    for key, name in options:
        item = QListWidgetItem(name, widget)
        item.setData(_ROLE, key)
        item.setToolTip(name)
        item.setCheckState(Qt.CheckState.Checked if key in checked else Qt.CheckState.Unchecked)


def _checked(widget):
    return [widget.item(index).data(_ROLE) for index in range(widget.count())
            if widget.item(index).checkState() == Qt.CheckState.Checked]


class LandingGroupDialog(_FormDialog):
    def __init__(self, rows, pieces, regions, row, parent):
        super().__init__("棋子分组", "同组棋子停在一起时保留。送回时，每枚棋子回自己组的区域。",
                         parent, width=460, height=390, accept="暂存分组")
        data = row or {}
        self.names = {group["id"] for group in rows if group is not row}
        assigned = {piece for group in rows if group is not row for piece in group["pieces"]}
        self.name = QLineEdit(data.get("id", ""))
        self.home = _choices({})
        choices = [("选择送回的区域", None), *((name, name) for name in regions)]
        _options(self.home, choices, data.get("homeRegion"))
        self.pieces = _checklist("组内棋子")
        _fill_checks(self.pieces, [(piece, piece) for piece in pieces if piece not in assigned], data.get("pieces", ()))
        self.form.addRow("组名", self.name)
        self.form.addRow("送回的区域", self.home)
        self.form.addRow("组内棋子", self.pieces)

    def accept(self):
        try:
            name = _read_id(self.name.text(), "组名")
            if name in self.names:
                raise ValueError("组名已使用，请另取名称。")
        except ValueError as error:
            self.notice.setText(str(error))
            self.name.setFocus()
            return
        home, pieces = self.home.currentData(), _checked(self.pieces)
        if not home:
            self.notice.setText("请选择送回的区域。勾为普通格的区域不能用作送回位置。")
            self.home.setFocus()
            return
        if not pieces:
            self.notice.setText("请至少勾选一枚棋子。其他组已使用的棋子不会出现在这里。")
            self.pieces.setFocus()
            return
        self.value = {"id": name, "homeRegion": home, "pieces": pieces}
        super().accept()


class LandingRuleDialog(_FormDialog):
    def __init__(self, project, row=None, parent=None, *, preferred_map=None):
        super().__init__("落点处理", "棋子停下时，才会在勾选的普通格把不同组的其他棋子送回各自区域。"
                         "未勾选的地点是安全格，未分组的棋子不参与。",
                         parent, width=570, height=520, accept="暂存落点处理")
        self.project, self.original = project, row
        self.map_id = None
        self.drafts = {}
        saved_map = (row or {}).get("mapId")
        self.routes = landing_routes(project, editing=saved_map)
        if row:
            self.drafts[saved_map] = (row["locations"], row["groups"])
        self.map = _choices({})
        options = [("选择已配置移动路线的地图", None), *((key, key) for key in self.routes)]
        if saved_map and saved_map not in self.routes:
            options.append((f"缺少地图路线 · {saved_map}", saved_map))
        initial = saved_map or (preferred_map if preferred_map in self.routes else None)
        if initial is None and len(self.routes) == 1:
            initial = next(iter(self.routes))
        _options(self.map, options, initial)
        self.map.setEnabled(not row and len(self.routes) > 1)
        self.locations = _checklist("发生送回的普通格")
        self.groups = _Rows("棋子分组", (), self._group_summary, self._edit_group)
        self.suggest = QPushButton("按初始摆放分组")
        self.suggest.setAutoDefault(False)
        self.suggest.setToolTip("把尚未分组且摆在同一区域的棋子放进同一个新组。可在下方编辑或移除。")
        self.form.addRow("地图", self.map)
        self.form.addRow("普通格", self.locations)
        self.form.addRow(self.suggest)
        self.form.addRow("棋子分组", self.groups)
        self.confirm = self.buttons.button(self.buttons.StandardButton.Ok)
        self.map.currentIndexChanged.connect(self._load_map)
        self.suggest.clicked.connect(self._suggest_groups)
        self._load_map()

    @staticmethod
    def _group_summary(group):
        return f"{group['id']} · {len(group['pieces'])} 枚 · 送回 {group['homeRegion']}"

    def _load_map(self):
        if self.map_id:
            self.drafts[self.map_id] = (_checked(self.locations), deepcopy(self.groups.rows))
        self.map_id = self.map.currentData()
        route = self.routes.get(self.map_id)
        checked, groups = self.drafts.get(self.map_id, ((), ()))
        locations = landing_locations(route) if route else {}
        choices = [(key, key) for key in locations]
        choices.extend((key, f"失效地点 · {key}") for key in checked if key not in locations)
        _fill_checks(self.locations, choices, checked)
        self.groups.rows = deepcopy(list(groups))
        self.groups.refresh()
        for widget in (self.locations, self.groups, self.suggest, self.confirm):
            widget.setEnabled(route is not None)
        self.notice.setText("" if route else "请选择已有移动路线的地图。")

    def _edit_group(self, row):
        route = self.routes[self.map_id]
        stops = landing_locations(route)
        excluded = {stops[key] for key in _checked(self.locations) if key in stops}
        regions = [region for region in region_ids(self.project) if region not in excluded]
        return _read_dialog(LandingGroupDialog(self.groups.rows, route["pieces"], regions, row, self))

    def _suggest_groups(self):
        route = self.routes[self.map_id]
        suggestions = suggest_landing_groups(self.project, route, _checked(self.locations), self.groups.rows)
        if not suggestions:
            self.notice.setText("没有可补分组的初始摆放。可用「新增」手动分组。")
            return
        first = len(self.groups.rows)
        self.groups.rows.extend(suggestions)
        self.groups.refresh(first)
        self.notice.setText(f"已新增 {len(suggestions)} 组草稿。请核对棋子和送回区域，再暂存落点处理。")

    def accept(self):
        if self.map_id not in self.routes:
            return
        value = {"version": LANDING_VERSION, "mapId": self.map_id,
                 "locations": _checked(self.locations), "groups": deepcopy(self.groups.rows)}
        edit = MoveRuleEdit("landing", self.map_id, value, create=self.original is None)
        try:
            stage_movement_edit(deepcopy(self.project), edit)
        except ValueError as error:
            self.notice.setText(str(error))
            return
        self.edit = edit
        super().accept()
