"""No-code Qt authoring of branch routes for existing movement actions."""

import re

from PySide6.QtWidgets import QDialogButtonBox, QInputDialog, QLineEdit, QSpinBox

from .branch_rules import (
    MAX_STEPS, OVERSHOOTS, ROUTE_OPTIONS_VERSION, BranchEdit, apply_branch_rules, branch_rules, finish_fields,
    move_options, with_arrival,
)
from .host_fields_dialog import _choices, _options
from .host_lifecycle_dialog import _read_id
from .host_rules import supported
from .pattern_dialog import _FormDialog, _Rows, _label, _read_dialog


_TITLE = "路线与终点"
_PATH_HELP = ("为移动动作配置路线。不同起点或终点可分别绑定移动动作。"
              "在主工作区的「落点碰撞」处理送回，在「终点与排名」登记名次。")
_SECTIONS = {
    None: (_TITLE, _PATH_HELP),
    "path": ("固定路线与分支", _PATH_HELP),
    "arrival": ("到达设置", "精确到达终点时可增减棋子归属玩家的整数属性。"
                 "按抵达先后登记名次请用「终点与排名」。"),
}
_SEGMENTS = {"paymentInvocationIds": "支付", "resultInvocationIds": "结果"}


def _select(combo, choices, current=None, prompt="请选择"):
    options = [(prompt, None), *choices]
    if current and not any(value == current for _, value in options):
        options.append((f"已失效 · {current}", current))
    _options(combo, options, current)


def _action_label(call, route, events):
    event = events.get(call.get("eventId"), {})
    event_label = event.get("name") or event.get("id") or "事件"
    segment = next((label for key, label in _SEGMENTS.items()
                    if call["id"] in (event.get("segments") or {}).get(key, ())), "")
    return f"{event_label} · {segment} · {call['id']}（{route['mapId']}）"


class BranchPathDialog(_FormDialog):
    def __init__(self, locations, start, finish, existing_paths, row=None, parent=None):
        super().__init__("途经路线", "按实际经过顺序添加起点与终点之间的地点。",
                         parent, width=470, height=360)
        self.locations = [name for name in locations if name not in (start, finish)]
        self.existing_ids = {path["id"] for path in existing_paths if path is not row}
        self.identifier = QLineEdit((row or {}).get("id", ""))
        self.identifier.setAccessibleName("路线名称")
        self.identifier.setReadOnly(row is not None)
        self.form.addRow("路线名称", self.identifier)
        endpoints = _label(f"{start} → … → {finish}")
        self.form.addRow("起点和终点", endpoints)
        self.locations_list = _Rows("途经地点", (row or {}).get("locations", ()),
                                    str, self._choose_location, ordered=True)
        self.locations_list.add.setEnabled(bool(self.locations))
        self.form.addRow("途经地点（可为空）", self.locations_list)

    def _choose_location(self, current):
        # Include the current location for editing and retain any stale item in the list.
        used = set(self.locations_list.rows) - {current}
        choices = [name for name in self.locations if name not in used]
        if not choices:
            self.notice.setText("这张地图其余地点已在这条路线中使用。")
            return None
        selected, accepted = QInputDialog.getItem(
            self, "途经地点", "选择地图地点", choices, choices.index(current) if current in choices else 0, False)
        return selected if accepted else None

    def accept(self):
        try:
            identifier = _read_id(self.identifier.text(), "路线名称")
            if identifier in self.existing_ids:
                raise ValueError("路线名称已经使用。")
            locations = self.locations_list.rows
            if not set(locations) <= set(self.locations):
                raise ValueError("请移除失效地点。起点和终点无需加入途经地点。")
            if len(set(locations)) != len(locations):
                raise ValueError("每条路线中的地点只能经过一次。")
        except ValueError as error:
            self.notice.setText(str(error))
            return
        self.value = {"id": identifier, "locations": list(locations)}
        super().accept()


class BranchRuleDialog(_FormDialog):
    def __init__(self, project, row=None, parent=None, *, section=None):
        title, hint = _SECTIONS[section]
        super().__init__(title, hint, parent, width=580, height=360 if section == "arrival" else 550,
                         accept="应用到工程")
        self.project, self.row, self.section = project, row, section
        self.routes = {call["id"]: route for call, route in move_options(project, (row or {}).get("id"))}
        data = row or {}
        events = {event["id"]: event for event in project["document"].get("events", ())}
        self.identifier = QLineEdit(data.get("id", ""))
        self.identifier.setReadOnly(row is not None)
        self.action = _choices({})
        _select(self.action, [
            (_action_label(call, self.routes[call["id"]], events), call["id"])
            for call in project["document"].get("invocations", ()) if call["id"] in self.routes
        ], data.get("invocationId"), "选择已配置的移动动作")
        self.map_label = _label()
        paths = [path for path in data.get("paths", ()) if isinstance(path, dict)
                 and isinstance(path.get("id"), str) and isinstance(path.get("locations"), list)]
        self.start, self.finish, self.selected = (_choices({}) for _ in range(3))
        self.path_hint = _label()
        self.paths = _Rows(
            "候选路线", [{"id": path["id"], "locations": path["locations"][1:-1]} for path in paths],
            self._path_summary, self._edit_path,
        )
        self.overshoot = _choices(OVERSHOOTS)
        overshoot = self.overshoot.findData(data.get("overshoot", "stay"))
        if overshoot >= 0:
            self.overshoot.setCurrentIndex(overshoot)
        self.limit = QSpinBox()
        self.limit.setRange(1, MAX_STEPS)
        self.limit.setValue(data.get("limit", MAX_STEPS))
        self.field = _choices({})
        self.field_names = finish_fields(project)
        _select(self.field, [(name, name) for name in self.field_names], data.get("finishField"),
                "保留属性原值")
        self.delta = QLineEdit(str(data.get("finishDelta", 1)))
        self.delta.setMaxLength(17)
        self.delta.setToolTip("正数增加，负数减少。")
        self.field.currentIndexChanged.connect(self._update_delta)
        self._update_delta()
        controls = [("规则编号", self.identifier)]
        if section == "arrival":
            controls.extend([
                ("采用路线", _label(data.get("pathId", ""))),
                ("精确到达的终点", _label(data.get("finish", ""))),
            ])
        else:
            controls.extend([
                ("移动动作", self.action), ("所属地图", self.map_label),
                ("路线起点", self.start), ("精确到达的终点", self.finish), ("路线", self.paths),
                ("本动作采用的分支", self.selected), ("步数超过终点", self.overshoot),
                ("单次步数上限", self.limit),
            ])
        if section != "path":
            controls.extend([("精确到达时修改的属性", self.field), ("整数增减值", self.delta)])
        for name, control in controls:
            control.setAccessibleName(name)
            self.form.addRow(name, control)
            if control is self.paths:
                self.form.addRow(self.path_hint)
        if row is not None and section != "arrival":
            remove = self.buttons.addButton("移除本规则", QDialogButtonBox.ButtonRole.ActionRole)
            remove.setAutoDefault(False)
            remove.clicked.connect(self._remove_rule)
        self.confirm = self.buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.action.currentIndexChanged.connect(self._load_map)
        self.start.currentIndexChanged.connect(self._endpoints_changed)
        self.finish.currentIndexChanged.connect(self._endpoints_changed)
        self.paths.list.currentRowChanged.connect(self._choose_path)
        first = paths[0]["locations"] if paths else ()
        self._load_map(start=first[0] if first else None, finish=data.get("finish"))
        self._choose_path(preferred=data.get("pathId"))

    def _update_delta(self, _index=None):
        self.delta.setEnabled(self.field.currentData() is not None)

    def _map_locations(self):
        route = self.routes.get(self.action.currentData())
        return [stop["locationId"] for stop in route["stops"]] if route else []

    def _path_summary(self, path):
        return f"{path['id']} · " + (" → ".join(path["locations"]) or "直达终点")

    def _choose_path(self, _index=None, *, preferred=None):
        choices = [(self._path_summary(path), path["id"]) for path in self.paths.rows]
        current = self.selected.currentData() if preferred is None else preferred
        if len(choices) == 1:
            _, identifier = choices[0]
            _options(self.selected, choices, identifier)
            self.path_hint.setText(f"固定路线 · 自动采用「{identifier}」。")
        elif choices:
            if not any(value == current for _, value in choices):
                current = None
            _select(self.selected, choices, current, "选择本动作采用的分支")
            self.path_hint.setText("这些分支共用上面的起点与终点。请选择本动作采用的一条。")
        else:
            _select(self.selected, [], prompt="请先添加路线")
            self.path_hint.setText("新增一条即可作为固定路线。需要分支时，可继续新增。")
        if self.section != "arrival":
            self.form.setRowVisible(self.selected, len(choices) > 1)

    def _load_map(self, _index=None, *, start=None, finish=None):
        route = self.routes.get(self.action.currentData())
        self.map_label.setText(route["mapId"] if route else "请选择移动动作。")
        choices = [(name, name) for name in self._map_locations()]
        _select(self.start, choices, start or self.start.currentData(), "选择路线起点")
        _select(self.finish, choices, finish or self.finish.currentData(), "选择精确到达的终点")
        self.confirm.setEnabled(bool(route))
        if not self.routes:
            self.notice.setText("请先在「地图与走棋」配置地图路线和未绑定路线的移动动作。")
        elif self.section == "arrival" and not self.field_names:
            self.notice.setText("如需修改属性，请先在「属性与变更」声明允许增加的玩家整数字段。")
        else:
            self.notice.clear()
        self._endpoints_changed()

    def _endpoints_changed(self):
        start, finish = self.start.currentData(), self.finish.currentData()
        can_edit = start != finish and {start, finish} <= set(self._map_locations())
        self.paths.setEnabled(can_edit)
        self.paths.setToolTip("" if can_edit else "请先选择两个不同的地图地点作为起点和终点。")

    def _edit_path(self, path):
        return _read_dialog(BranchPathDialog(self._map_locations(), self.start.currentData(),
                                             self.finish.currentData(), self.paths.rows, path, self))

    def _adopt(self, edit):
        result = apply_branch_rules(self.project, edit)
        if not result.ok:
            self.notice.setText(str(result.diagnostics[0]))
            return
        self.value = result
        super().accept()

    def _remove_rule(self):
        self._adopt(BranchEdit(self.row["id"], None))

    def accept(self):
        if not self.confirm.isEnabled():
            return
        try:
            identifier = _read_id(self.identifier.text(), "规则编号")
        except ValueError as error:
            self.identifier.setFocus()
            self.notice.setText(str(error))
            return
        if self.section == "arrival":
            self._adopt_config(identifier, self.row)
            return
        start, finish = self.start.currentData(), self.finish.currentData()
        if not self.paths.isEnabled():
            self.notice.setText("请选择两个不同的地图地点作为起点和终点。")
            self.start.setFocus()
            return
        if not self.paths.rows:
            self.notice.setText("请先添加一条固定路线。如果需要分支，请至少添加两条不同的路线。")
            self.paths.add.setFocus()
            return
        if self.selected.currentData() not in {path["id"] for path in self.paths.rows}:
            self.notice.setText("请选择本动作采用的分支。")
            self.selected.setFocus()
            return
        value = {
            "id": identifier, "invocationId": self.action.currentData(), "pathId": self.selected.currentData(),
            "paths": [{"id": path["id"], "locations": [start, *path["locations"], finish]}
                      for path in self.paths.rows],
            "finish": finish, "overshoot": self.overshoot.currentData(), "limit": self.limit.value(),
        }
        if len(self.paths.rows) == 1:
            value["mode"] = "fixed"
        elif (self.row or {}).get("routeOptionsVersion") is not None:
            value["routeOptionsVersion"] = ROUTE_OPTIONS_VERSION
        self._adopt_config(identifier, value)

    def _adopt_config(self, identifier, route):
        original = self.row or {}
        field = original.get("finishField") if self.section == "path" else self.field.currentData()
        delta = original.get("finishDelta", 1)
        if field is not None and self.section != "path":
            if field not in self.field_names:
                self.notice.setText("请选择允许增加的玩家整数字段。")
                self.field.setFocus()
                return
            text = self.delta.text().strip()
            if not re.fullmatch(r"[+-]?[0-9]+", text):
                self.notice.setText("请输入整数增减值。")
                self.delta.setFocus()
                return
            delta = int(text)
        value = with_arrival(route, field, delta)
        self._adopt(BranchEdit(identifier, value, create=self.row is None))


def show_branch_editor(window, section=None) -> bool:
    """Adopt the confirmed no-code model edit through the author history."""
    project = window.applied
    if not project or not supported(project):
        window._set_status("请新建或打开双 0.2.12 工程。", error=True)
        return False
    rows = branch_rules(project)
    row = None
    if section == "arrival" and not rows:
        window._set_status("请先为移动动作创建固定路线或分支。", error=True)
        return False
    if rows:
        options = [(f"编辑 {item['id']} · {item.get('invocationId', '未绑定动作')}", item) for item in rows]
        if section != "arrival":
            options.insert(0, ("新增路线规则", None))
        labels = [label for label, _ in options]
        choice, accepted = QInputDialog.getItem(
            window, _SECTIONS[section][0], "选择路线规则", labels, 0 if section == "arrival" else 1, False)
        if not accepted:
            return False
        row = options[labels.index(choice)][1]
    result = _read_dialog(BranchRuleDialog(project, row, window, section=section))
    if result is None or not result.detail["changed"]:
        return False
    if window.applied is not project:
        window._set_status("工程已经变化，请重新打开路线与终点配置。", error=True)
        return False
    window._adopt_agent(result.package)
    window._set_status("路线规则已应用到工程草稿。请保存并重新编译开局，可在移动记录中查看路径。")
    return True
