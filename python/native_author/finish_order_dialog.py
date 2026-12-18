"""Qt editing of ranking groups and exact finish locations."""

from copy import deepcopy

from PySide6.QtWidgets import QCheckBox, QHBoxLayout, QLineEdit, QPushButton

from .host_fields_dialog import _choices, _options
from .host_lifecycle_dialog import _read_id
from .landing_dialog import _checked, _checklist, _fill_checks
from .movement_rules import (
    FINISH_ORDER_VERSION, MoveRuleEdit, finish_order_routes, landing_locations, landing_rules,
    stage_movement_edit, suggest_landing_groups,
)
from .pattern_dialog import _FormDialog, _Rows, _read_dialog


class FinishGroupDialog(_FormDialog):
    def __init__(self, rows, route, row, parent):
        super().__init__("排名分组", "选择同组棋子和它们必须精确抵达的终点。不同组可以共用终点。",
                         parent, width=450, height=385, accept="暂存分组")
        data = row or {}
        self.names = {group["id"] for group in rows if group is not row}
        assigned = {piece for group in rows if group is not row for piece in group["pieces"]}
        self.name = QLineEdit(data.get("id", ""))
        self.finish = _choices({})
        locations = [("选择终点", None), *((name, name) for name in landing_locations(route))]
        _options(self.finish, locations, data.get("locationId"))
        self.pieces = _checklist("本组参赛棋子")
        choices = [(piece, piece) for piece in route["pieces"] if piece not in assigned]
        _fill_checks(self.pieces, choices, data.get("pieces", ()))
        self.form.addRow("组名", self.name)
        self.form.addRow("终点", self.finish)
        self.form.addRow("参赛棋子", self.pieces)

    def accept(self):
        try:
            name = _read_id(self.name.text(), "组名")
            if name in self.names:
                raise ValueError("组名已使用，请另取名称。")
        except ValueError as error:
            self.notice.setText(str(error))
            self.name.setFocus()
            return
        finish, pieces = self.finish.currentData(), _checked(self.pieces)
        if not finish:
            self.notice.setText("请选择本组必须精确抵达的终点。")
            self.finish.setFocus()
            return
        if not pieces:
            self.notice.setText("请至少勾选一枚棋子。表中仅显示尚未分给其他组的棋子。")
            self.pieces.setFocus()
            return
        self.value = {"id": name, "pieces": pieces, "locationId": finish}
        super().accept()


class FinishOrderDialog(_FormDialog):
    def __init__(self, project, row=None, parent=None, *, preferred_map=None):
        super().__init__(
            "终点与排名", "同组所有棋子都曾精确停在本组终点时登记一名，其余组可继续。"
            "每枚只记一次，经过终点或开局摆在终点不计。",
            parent, width=550, height=490, accept="暂存排名",
        )
        self.project, self.original = project, row
        self.map_id = None
        self.drafts = {}
        data = row or {}
        saved_map = data.get("mapId")
        self.routes = finish_order_routes(project, editing=saved_map)
        if row:
            self.drafts[saved_map] = (row["groups"], row["rankLast"])
        self.collision_groups = {rule["mapId"]: rule["groups"] for rule in landing_rules(project)}
        self.map = _choices({})
        choices = [("选择已有移动路线的地图", None), *((key, key) for key in self.routes)]
        if saved_map and saved_map not in self.routes:
            choices.append((f"缺少地图路线 · {saved_map}", saved_map))
        initial = saved_map or (preferred_map if preferred_map in self.routes else None)
        if initial is None and len(self.routes) == 1:
            initial = next(iter(self.routes))
        _options(self.map, choices, initial)
        self.map.setEnabled(not row and len(self.routes) > 1)
        self.copy_groups = QPushButton("复制碰撞分组")
        self.copy_groups.setToolTip("复制落点碰撞的组名和棋子，之后为各组分别选择终点。")
        self.start_groups = QPushButton("按初始摆放分组")
        self.start_groups.setToolTip("按开局摆放区域给尚未分组的棋子创建排名组。")
        shortcuts = QHBoxLayout()
        for button in (self.copy_groups, self.start_groups):
            button.setAutoDefault(False)
            shortcuts.addWidget(button)
        self.groups = _Rows("排名分组", (), self._summary, self._open_group)
        self.rank_last = QCheckBox("只剩一组时自动列为最后一名")
        self.rank_last.setToolTip("其他组都已登记时，剩下一组无需完成自己的路线也可以登记。")
        self.form.addRow("地图", self.map)
        self.form.addRow(shortcuts)
        self.form.addRow("排名分组", self.groups)
        self.form.addRow(self.rank_last)
        self.confirm = self.buttons.button(self.buttons.StandardButton.Ok)
        self.map.currentIndexChanged.connect(self._load_map)
        self.copy_groups.clicked.connect(lambda: self._add_groups(self.collision_groups.get(self.map_id, ())))
        self.start_groups.clicked.connect(self._group_from_start)
        self._load_map()

    @staticmethod
    def _summary(group):
        return f"{group['id']} · {len(group['pieces'])} 枚 · {group['locationId'] or '待选终点'}"

    def _load_map(self):
        if self.map_id:
            self.drafts[self.map_id] = (deepcopy(self.groups.rows), self.rank_last.isChecked())
        self.map_id = self.map.currentData()
        route = self.routes.get(self.map_id)
        groups, rank_last = self.drafts.get(self.map_id, ((), False))
        self.groups.rows = deepcopy(list(groups))
        self.groups.refresh()
        self.rank_last.setChecked(rank_last)
        for widget in (self.groups, self.rank_last, self.start_groups, self.confirm):
            widget.setEnabled(route is not None)
        self.copy_groups.setEnabled(route is not None and bool(self.collision_groups.get(self.map_id)))
        self.notice.setText("" if route else "请选择已有移动路线的地图。")

    def _open_group(self, row):
        return _read_dialog(FinishGroupDialog(self.groups.rows, self.routes[self.map_id], row, self))

    def _group_from_start(self):
        suggestions = suggest_landing_groups(self.project, self.routes[self.map_id], (), self.groups.rows)
        self._add_groups(suggestions)

    def _add_groups(self, candidates):
        names = {group["id"] for group in self.groups.rows}
        used = {piece for group in self.groups.rows for piece in group["pieces"]}
        eligible = set(self.routes[self.map_id]["pieces"])
        count = 0
        first = len(self.groups.rows)
        for candidate in candidates:
            pieces = [piece for piece in candidate["pieces"] if piece in eligible and piece not in used]
            if not pieces:
                continue
            name, index = candidate["id"], 2
            while name in names:
                name = f"{candidate['id']}-{index}"
                index += 1
            self.groups.rows.append({"id": name, "pieces": pieces, "locationId": None})
            names.add(name)
            used.update(pieces)
            count += 1
        if count:
            self.groups.refresh(first)
            self.notice.setText(f"已新增 {count} 组草稿。请编辑各组，选好终点再暂存排名。")
        else:
            self.notice.setText("没有可加入的未分组棋子。可用「新增」手动分组。")

    def accept(self):
        if self.map_id not in self.routes:
            return
        contents = {"version": FINISH_ORDER_VERSION, "mapId": self.map_id,
                    "rankLast": self.rank_last.isChecked(), "groups": deepcopy(self.groups.rows)}
        edit = MoveRuleEdit("finish", self.map_id, contents, create=self.original is None)
        try:
            stage_movement_edit(deepcopy(self.project), edit)
        except ValueError as error:
            self.notice.setText(str(error))
            return
        self.edit = edit
        super().accept()
