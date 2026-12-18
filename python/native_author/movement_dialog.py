"""Qt route editor, event action forms and movement debug inspector."""

from copy import deepcopy
import json

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QPlainTextEdit, QPushButton, QTabWidget, QVBoxLayout, QWidget,
)

from rules_v1.domain.errors import BusinessFailure
from rules_v1.runtime.board_movement import map_query

from .card_ui import style_dialog
from .first_use_board import (
    BoardSetupDialog, RouteRegionDialog, board_region_name, extendable_boards, prepare_regions,
)
from .finish_order_dialog import FinishOrderDialog
from .host_fields_dialog import _buttons, _choices, _notice, _number, _options, _scroll_form
from .host_lifecycle_dialog import _live_session, _read_id, _read_json
from .host_rules import supported, write_placements
from .landing_dialog import LandingRuleDialog
from .movement_rules import (
    FACINGS, METHODS, QUERIES, MovementCall, MoveRuleEdit, apply_movement_rules, calls,
    finish_order_routes, finish_orders, guard_rolls, landing_routes, landing_rules, location_ids, move_guard,
    movement_turn, piece_ids, routes, stage_movement_edit, walk_all_calls,
)
from .movement_turn_dialog import MovementTurnDialog
from .rules_locations import map_instance_ids
from .rules_spatial import region_ids


_SEGMENTS = {"payment": "支付段", "result": "结果段"}
_DIRECTIONS = {"next": "向后续地点", "prev": "向前一地点"}
_TABS = {"routes": "地图路线", "calls": "事件动作", "landing": "落点处理", "finish": "终点与排名", "turn": "轮流掷骰选棋"}
_TASK_HELP = "落地送回异组棋子用「落点碰撞」，按抵达先后登记名次用「终点与排名」。"
_ROLE = Qt.ItemDataRole.UserRole


def _select(combo, identifiers, current=None, *, empty="请选择"):
    choices = [(empty, None)] if empty is not None else []
    choices.extend((value, value) for value in identifiers)
    if current and current not in identifiers:
        choices.append((f"已失效 · {current}", current))
    _options(combo, choices, current)


def _events(combo, doc, current=None, *, arrivals=False):
    options = [("不触发事件" if arrivals else "选择事件", None)]
    for event in doc.get("events", ()):
        identifier = event["id"]
        label = event.get("name") or identifier
        options.append((label if label == identifier else f"{label}（{identifier}）", identifier))
    if current and not any(identifier == current for _, identifier in options):
        options.append((f"已失效 · {current}", current))
    _options(combo, options, current)


class MovementRouteForm(QDialog):
    def __init__(self, project, original=None, parent=None, *, preferred_board=None):
        super().__init__(parent)
        self.project = project
        self.original = original
        self._stops_by_map = {}
        self.stops = {}
        self.generated_regions = {}
        title = "编辑地图路线" if original else "新增地图路线"
        self.setWindowTitle(title)
        self.resize(510, 520)
        layout = QVBoxLayout(self)
        style_dialog(self, title, "为每个地点指定区域，可设置每次到达时触发的事件。"
                                  "若只想在最终落点送回棋子，请用上一级的「落点处理」。")
        self.form = _scroll_form(layout)
        data = original or {}
        map_id = data.get("mapId")
        self.map = _choices({})
        existing = {row["mapId"] for row in routes(project)}
        boards = [value for value in map_instance_ids(project) if value not in existing or value == map_id]
        preferred = preferred_board if preferred_board in boards else None
        _select(self.map, boards, map_id or preferred, empty=None)
        self.map.setEnabled(original is None)
        self.shape = _choices({False: "直线", True: "环形"})
        self.shape.setCurrentIndex(self.shape.findData(data.get("ring", False)))
        self.form.addRow("棋盘（开局地图）", self.map)
        self.form.addRow("路线形状", self.shape)
        self.fill_regions_button = QPushButton("补齐地点区域…")
        self.fill_regions_button.setAutoDefault(False)
        self.fill_regions_button.clicked.connect(self._prepare_regions)
        self.form.addRow(self.fill_regions_button)
        self.pieces = QListWidget()
        self.pieces.setMaximumHeight(115)
        for piece in dict.fromkeys([*piece_ids(project), *data.get("pieces", ())]):
            item = QListWidgetItem(piece, self.pieces)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked if piece in data.get("pieces", ()) else Qt.CheckState.Unchecked)
        if not self.pieces.count():
            self.pieces.setEnabled(False)
        self.form.addRow("可用棋子（至少选一枚）", self.pieces)
        self.fixed_rows = self.form.rowCount()
        if map_id:
            self._stops_by_map[map_id] = {
                row["locationId"]: (row["regionId"], row.get("eventId")) for row in data.get("stops", ())
            }
        self.status = _notice()
        layout.addWidget(self.status)
        self.confirm = _buttons(layout, self, "暂存路线")
        self.map.currentIndexChanged.connect(self._load_stops)
        self.shown_map = None
        self._load_stops()

    def _load_stops(self):
        if self.shown_map:
            self._stops_by_map[self.shown_map] = {
                name: (region.currentData(), event.currentData()) for name, (region, event) in self.stops.items()
            }
        while self.form.rowCount() > self.fixed_rows:
            self.form.removeRow(self.fixed_rows)
        self.stops.clear()
        self.shown_map = self.map.currentData()
        try:
            identifiers = location_ids(self.project, self.shown_map) if self.shown_map else []
        except ValueError as error:
            self.status.setText(str(error))
            self.confirm.setEnabled(False)
            self.fill_regions_button.setEnabled(False)
            return
        regions = region_ids(self.project)
        stored = self._stops_by_map.get(self.shown_map, {})
        reserved = {stop["regionId"] for route in routes(self.project) if route["mapId"] != self.shown_map
                    for stop in route["stops"]}
        suggestions = {}
        if self.original is None:
            unused = set(regions) - reserved - {region for region, _ in stored.values()}
            missing = [identifier for identifier in identifiers if identifier not in stored]
            qualified = [(identifier, board_region_name(self.shown_map, identifier)) for identifier in missing]
            exact = [(identifier, identifier) for identifier in missing]
            for identifier, name in qualified + exact:
                if identifier not in suggestions and name in unused:
                    suggestions[identifier] = name
                    unused.remove(name)
        for identifier in identifiers:
            old_region, old_event = stored.get(identifier, (suggestions.get(identifier), None))
            region, event = _choices({}), _choices({})
            _select(region, regions, old_region, empty="选择用途区域")
            _events(event, self.project["document"], old_event, arrivals=True)
            region.setAccessibleName(f"{identifier} 的用途区域")
            event.setAccessibleName(f"{identifier} 的到达事件")
            self.form.addRow(identifier, region)
            self.form.addRow("到达事件", event)
            self.stops[identifier] = (region, event)
            region.currentIndexChanged.connect(self._update_fill_regions)
        self._update_fill_regions()
        available = len(identifiers) >= 2 and len(regions) >= len(identifiers) and bool(self.pieces.count())
        self.confirm.setEnabled(available)
        if available:
            self.status.clear()
        elif not self.shown_map:
            self.status.setText("请先在开局添加带地点的地图实例，或编辑已有路线。")
        elif len(identifiers) < 2:
            self.status.setText("请先在地图上定义至少两个地点。")
        elif len(regions) < len(identifiers):
            self.status.setText("请为每个地点选一个不同的区域，也可以点「补齐地点区域」。")
        else:
            self.status.setText("请先在规则编辑的「棋子与其他物料」登记棋子实例，再回这里配置路线。")

    def _missing_regions(self):
        return [location for location, (region, _) in self.stops.items() if region.currentData() is None]

    def _update_fill_regions(self):
        self.fill_regions_button.setEnabled(bool(self._missing_regions()))

    def _prepare_regions(self):
        missing = self._missing_regions()
        if not missing:
            return
        dialog = RouteRegionDialog(self.project, self.shown_map, missing, self)
        try:
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return
            additions = dict.fromkeys(dialog.mapping.values(), dialog.value)
            outcome = prepare_regions(self.project, additions)
            if not outcome.ok:
                self.status.setText(outcome.diagnostics[0].message)
                return
            self.project = outcome.package
            self.generated_regions.update(additions)
            self._load_stops()
            for location, name in dialog.mapping.items():
                region = self.stops[location][0]
                region.setCurrentIndex(region.findData(name))
        finally:
            dialog.deleteLater()

    def accept(self):
        if not self.confirm.isEnabled():
            return
        stops = []
        used = set()
        for identifier, (region, event) in self.stops.items():
            target = region.currentData()
            if target is None or target in used:
                self.status.setText(f"请为 {identifier} 选择尚未用于其他地点的区域。")
                region.setFocus()
                return
            used.add(target)
            row = {"locationId": identifier, "regionId": target}
            if event.currentData():
                row["eventId"] = event.currentData()
            stops.append(row)
        map_id = self.map.currentData()
        pieces = [self.pieces.item(index).text() for index in range(self.pieces.count())
                  if self.pieces.item(index).checkState() == Qt.CheckState.Checked]
        if not pieces:
            self.status.setText("请至少选择一枚可用棋子。")
            self.pieces.setFocus()
            return
        route = {"mapId": map_id, "ring": self.shape.currentData(), "stops": stops, "pieces": pieces}
        edit = MoveRuleEdit("routes", map_id, route, create=self.original is None)
        try:
            stage_movement_edit(deepcopy(self.project), edit)
        except ValueError as error:
            self.status.setText(str(error))
            return
        self.edit = edit
        self.selected_generated_regions = {stop["regionId"]: self.generated_regions[stop["regionId"]]
                                           for stop in stops if stop["regionId"] in self.generated_regions}
        super().accept()


class MovementCallForm(QDialog):
    def __init__(self, project, original=None, parent=None):
        super().__init__(parent)
        self.project = project
        self.original = original
        doc, data = project["document"], original or {}
        params = data.get("parameters") or {}
        space = params.get("spaceRef") or {}
        title = "编辑事件动作" if original else "新增事件动作"
        self.setWindowTitle(title)
        self.resize(510, 500)
        layout = QVBoxLayout(self)
        style_dialog(self, title, "将移动或地图操作绑定到事件段。")
        self.form = _scroll_form(layout)
        self.identifier = QLineEdit(data.get("id", ""))
        self.identifier.setMaxLength(128)
        self.identifier.setReadOnly(original is not None)
        self.event = _choices({})
        placements = list(write_placements(doc, data.get("id"))) if original else []
        event_id, segment = (placements[0][0]["id"], placements[0][1]) if len(placements) == 1 else (
            data.get("eventId"), "result")
        _events(self.event, doc, event_id)
        self.segment = _choices(_SEGMENTS)
        self.segment.setCurrentIndex(self.segment.findData(segment))
        self.method = _choices(METHODS)
        if original:
            self.method.setCurrentIndex(self.method.findData(data["methodBinding"]["methodId"]))
        self.receiver = _choices({})
        self.flow = QLabel()
        self.flow.setTextFormat(Qt.TextFormat.PlainText)
        self.piece = _choices({})
        _select(self.piece, piece_ids(project), params.get("stepKey"))
        self.steps = QLineEdit(str(params.get("steps", 1)))
        self.walk_all = QCheckBox("一次走完")
        self.walk_all.setChecked(data.get("id") in walk_all_calls(project))
        self.walk_hint = QLabel()
        self.walk_hint.setWordWrap(True)
        self.task_help = _notice()
        self.task_help.setText(_TASK_HELP)
        self.input_source = _choices({})
        self.input_kinds = {}
        self.input_source.addItem("使用指定棋子和步数", {})
        self.roll_source = _choices({})
        sources = (doc.get("initialSetup") or {}).get("movementRules", {}).get("bindings", ())
        saved = next((s for s in sources if s["invocationId"] == data.get("id")), {})
        for flow in doc.get("flows", ()):
            for item in flow.get("inputRounds") or ():
                kind = (item.get("collection") or {}).get("kind") if isinstance(item, dict) else None
                if kind not in ("integer", "piece"):
                    continue
                label = "步数" if kind == "integer" else "棋子"
                for player in item["participantRefs"]:
                    self.input_kinds[item["id"]] = kind
                    source = dict(inputId=item["id"], player=player)
                    self.input_source.addItem(f"{label}取自 {item['id']} · {player}", source)
                    if saved.get("inputId") == item["id"] and saved.get("player") == player:
                        self.input_source.setCurrentIndex(self.input_source.count() - 1)
        regions = region_ids(project)
        self.region = _choices({})
        _select(self.region, regions, (params.get("target") or {}).get("region"))
        guard = move_guard(project, data.get("id")) or {}
        self.guard_enabled = QCheckBox("满足条件才移送")
        self.guard_enabled.setChecked(bool(guard))
        self.guard_roll = _choices({})
        self.guard_roll.setAccessibleName("本事件的前序投掷")
        self.guard_total = QLineEdit(str(guard.get("total", "")))
        self.guard_total.setAccessibleName("骰子合计等于")
        self.guard_total.setPlaceholderText("例如 6")
        self.guard_region = _choices({})
        self.guard_region.setAccessibleName("棋子当前所在区域")
        _select(self.guard_region, regions, guard.get("fromRegion"), empty="选择棋子所在区域")
        self.guard_hint = QLabel()
        self.guard_hint.setTextFormat(Qt.TextFormat.PlainText)
        self.guard_hint.setWordWrap(True)
        self.facing = _choices(FACINGS)
        if params.get("facing") in FACINGS:
            self.facing.setCurrentIndex(self.facing.findData(params["facing"]))
        self.space_map = _choices({})
        _select(self.space_map, map_instance_ids(project), space.get("mapId"), empty="解除空间映射")
        self.location = _choices({})
        self.field = QLineEdit(params.get("fieldPath", ""))
        self.value = QLineEdit(json.dumps(params["value"], ensure_ascii=False) if "value" in params else "")
        self.value.setPlaceholderText('例如 3、true、null 或 "公开"')
        for label, widget in (
            ("动作编号", self.identifier), ("所属事件", self.event), ("事件段", self.segment),
            ("方法", self.method), ("接收对象", self.receiver), ("接收流程", self.flow),
            ("续步棋子", self.piece), ("已锁定的提交", self.input_source), ("步数来源", self.roll_source), ("移动步数", self.steps), ("目标区域", self.region),
            ("放置朝向", self.facing), ("空间地图", self.space_map),
            ("地图地点", self.location), ("字段路径", self.field),
            ("值（JSON）", self.value),
        ):
            self.form.addRow(label, widget)
        step_row, _ = self.form.getWidgetPosition(self.steps)
        self.form.insertRow(step_row + 1, self.walk_all)
        self.form.insertRow(step_row + 2, self.walk_hint)
        self.form.insertRow(step_row + 3, self.task_help)
        target_row, _ = self.form.getWidgetPosition(self.region)
        self.form.insertRow(target_row + 1, self.guard_enabled)
        self.form.insertRow(target_row + 2, "本事件的前序投掷", self.guard_roll)
        self.form.insertRow(target_row + 3, "骰子合计等于", self.guard_total)
        self.form.insertRow(target_row + 4, "棋子当前所在区域", self.guard_region)
        self.form.insertRow(target_row + 5, self.guard_hint)
        self.status = _notice()
        layout.addWidget(self.status)
        self.confirm = _buttons(layout, self, "暂存动作")
        self.walk_all.toggled.connect(self._update_fields)
        self.input_source.currentIndexChanged.connect(self._update_fields)
        self.roll_source.currentIndexChanged.connect(self._update_fields)
        self.method.currentIndexChanged.connect(self._load_receiver)
        self.event.currentIndexChanged.connect(self._load_flow)
        self.event.currentIndexChanged.connect(self._load_guard_rolls)
        self.segment.currentIndexChanged.connect(self._update_fields)
        self.guard_enabled.toggled.connect(self._update_fields)
        self.guard_roll.currentIndexChanged.connect(self._update_fields)
        self.guard_total.textChanged.connect(self._update_fields)
        self.guard_region.currentIndexChanged.connect(self._update_fields)
        self.region.currentIndexChanged.connect(self._update_fields)
        self.receiver.currentIndexChanged.connect(self._load_locations)
        self.receiver.currentIndexChanged.connect(self._update_fields)
        self.space_map.currentIndexChanged.connect(self._load_locations)
        self._guard_options = []
        self._load_flow(saved_roll=saved.get("rollId"))
        self._load_guard_rolls(preferred=guard.get("rollId"))
        self._load_receiver((data.get("receiverBinding") or {}).get("instanceId"),
                            params.get("locationId") or space.get("locationId"))

    def _load_flow(self, _index=None, *, saved_roll=None):
        document = self.project["document"]
        event = next((row for row in document.get("events", ()) if row["id"] == self.event.currentData()), {})
        flow = event.get("flowId")
        self.flow.setText(flow or "请先选择事件")
        sources = [("用填写或提交的步数", "")]
        for roll in document.get("invocations", ()):
            if flow and roll.get("flowId") == flow and roll["methodBinding"]["methodId"] == "T.ROLL":
                sources.append((f"取投掷总点数 · {roll['id']}", roll["id"]))
        if saved_roll and not any(key == saved_roll for _, key in sources):
            sources.append((f"原投掷来源不可用 · {saved_roll}", saved_roll))
        previous = saved_roll or self.roll_source.currentData() or ""
        _options(self.roll_source, sources, previous)
        self.roll_source.setToolTip(
            "若要按骰点走棋，先在「设施与骰子」为此流程添加投掷，再选择它的总点数。")
        self._update_fields()

    def _load_guard_rolls(self, _index=None, *, preferred=None):
        self._guard_options = guard_rolls(self.project, self.event.currentData(), self.identifier.text().strip())
        current = preferred or self.guard_roll.currentData()
        _select(self.guard_roll, self._guard_options, current, empty="选择前序投掷")
        self._update_fields()

    def _guard_explanation(self, in_result):
        if not in_result:
            return "需要条件移送时，请把动作放到结果段。"
        if not self._guard_options:
            return "请到「设施与骰子 → 事件动作」为本事件的结果段添加投掷，并把移送排在它后面。"
        roll, total = self.guard_roll.currentData(), self.guard_total.text().strip()
        source, target = self.guard_region.currentData(), self.region.currentData()
        if roll in self._guard_options and total and source and target and self.receiver.currentData():
            return (f"只有「{roll}」掷出的总点数等于 {total}，且「{self.receiver.currentData()}」"
                    f"还在「{source}」，才会移到「{target}」。")
        return "先选前序投掷，再填点数并选择棋子原来所在的区域。两项条件都满足才移送。"

    def _load_receiver(self, current=None, location=None):
        if isinstance(current, int):
            current = self.receiver.currentData()
        method = self.method.currentData()
        if method == "T.MAP_FIELD":
            options = map_instance_ids(self.project)
        elif method == "Z.SPATIAL":
            options = region_ids(self.project)
        else:
            options = piece_ids(self.project)
        _select(self.receiver, options, current if current in options or self.original else None)
        self._load_locations(location)
        self._update_fields()

    def _load_locations(self, current=None):
        if isinstance(current, int):
            current = self.location.currentData()
        identifiers = []
        self.status.clear()
        method = self.method.currentData()
        map_id = self.receiver.currentData() if method == "T.MAP_FIELD" else self.space_map.currentData()
        if method in ("T.MAP_FIELD", "Z.SPATIAL") and map_id:
            try:
                identifiers = location_ids(self.project, map_id)
            except ValueError as error:
                self.status.setText(str(error))
        _select(self.location, identifiers, current)
        self.location.setEnabled(bool(identifiers))

    def _input_kind(self):
        return self.input_kinds.get((self.input_source.currentData() or {}).get("inputId"))

    def _update_fields(self):
        method = self.method.currentData()
        receiver_name = "接收对象"
        if method == "T.MOVE":
            receiver_name = "路线参考棋子" if self._input_kind() == "piece" else "哪枚棋子移动"
        elif method == "T.RELOCATE":
            receiver_name = "移送哪枚棋子"
        self.form.labelForField(self.receiver).setText(receiver_name)
        relocating = method == "T.RELOCATE"
        in_result = self.segment.currentData() == "result"
        guarded = relocating and self.guard_enabled.isChecked()
        self.guard_enabled.setEnabled(in_result or guarded)
        self.guard_hint.setText(self._guard_explanation(in_result) if relocating else "")
        moving = method == "T.MOVE"
        self.walk_hint.setText(
            "仅用于没有到达事件的路线。每一步都会检查，全部通过才提交。"
            if self.walk_all.isChecked() else
            "默认先走一步。还有余步时，须在同一个流程状态续步，再切换状态。")
        for widget, visible in (
            (self.walk_all, moving), (self.walk_hint, moving), (self.task_help, moving),
            (self.guard_enabled, relocating), (self.guard_hint, guarded or relocating and not in_result),
            (self.guard_roll, guarded and in_result), (self.guard_total, guarded and in_result),
            (self.guard_region, guarded and in_result),
            (self.receiver, method != "F.STEP"), (self.flow, method == "F.STEP"),
            (self.piece, method == "F.STEP"), (self.input_source, method == "T.MOVE"),
            (self.roll_source, method == "T.MOVE" and self._input_kind() != "integer"),
            (self.steps, method == "T.MOVE" and not self.roll_source.currentData()
             and self._input_kind() != "integer"),
            (self.region, method in ("T.RELOCATE", "T.PLACE")), (self.facing, method == "T.PLACE"),
            (self.space_map, method == "Z.SPATIAL"), (self.location, method in ("T.MAP_FIELD", "Z.SPATIAL")),
            (self.field, method == "T.MAP_FIELD"), (self.value, method == "T.MAP_FIELD"),
        ):
            self.form.setRowVisible(widget, visible)

    def _read(self):
        identifier = _read_id(self.identifier.text(), "动作编号")
        event, method = self.event.currentData(), self.method.currentData()
        if not event:
            self.event.setFocus()
            raise ValueError("请选择所属事件。")
        receiver = self.flow.text() if method == "F.STEP" else self.receiver.currentData()
        if not receiver:
            self.receiver.setFocus()
            raise ValueError("请选择接收对象。")
        if method == "T.MOVE":
            dynamic = self.roll_source.currentData() or self._input_kind() == "integer"
            steps = 1 if dynamic else _number(self.steps.text(), "移动步数")
            if not 1 <= steps <= 10000:
                self.steps.setFocus()
                raise ValueError("移动步数需在 1–10000 之间。")
            params = {"steps": steps}
        elif method in ("T.RELOCATE", "T.PLACE"):
            if not self.region.currentData():
                self.region.setFocus()
                raise ValueError("请选择目标区域。")
            params = {"target": {"region": self.region.currentData()}}
            if method == "T.PLACE":
                params["facing"] = self.facing.currentData()
        elif method == "F.STEP":
            if not self.piece.currentData():
                self.piece.setFocus()
                raise ValueError("请选择续步棋子。")
            params = {"stepKey": self.piece.currentData()}
        elif method == "Z.SPATIAL":
            map_id, location = self.space_map.currentData(), self.location.currentData()
            if map_id and not location:
                self.location.setFocus()
                raise ValueError("请选择空间映射的地图地点。")
            params = {"spaceRef": {"mapId": map_id, "locationId": location} if map_id else None}
        else:
            location = self.location.currentData()
            if not location:
                self.location.setFocus()
                raise ValueError("请选择地图地点。")
            params = {"locationId": location, "fieldPath": _read_id(self.field.text(), "字段路径"),
                      "value": _read_json(self.value.text())}
        binding = dict(self.input_source.currentData() or {})
        if self.roll_source.currentData() and self._input_kind() != "integer":
            binding["rollId"] = self.roll_source.currentData()
        walk_all = method == "T.MOVE" and self.walk_all.isChecked()
        guard = self._read_guard() if method == "T.RELOCATE" and self.guard_enabled.isChecked() else None
        call = MovementCall(event, self.segment.currentData(), method, receiver, params, binding, walk_all, guard)
        return MoveRuleEdit("calls", identifier, call, create=self.original is None)

    def _read_guard(self):
        if self.segment.currentData() != "result":
            self.segment.setFocus()
            raise ValueError("条件移送须放在结果段。")
        roll = self.guard_roll.currentData()
        if roll not in self._guard_options:
            self.guard_roll.setFocus()
            raise ValueError("请选择本事件结果段中、先于移送执行的投掷。")
        try:
            total = _number(self.guard_total.text(), "骰子合计点数")
        except ValueError:
            self.guard_total.setFocus()
            raise
        source = self.guard_region.currentData()
        if not source:
            self.guard_region.setFocus()
            raise ValueError("请选择棋子当前所在的区域。")
        return {"rollId": roll, "total": total, "fromRegion": source}

    def accept(self):
        try:
            edit = self._read()
            stage_movement_edit(deepcopy(self.project), edit)
        except ValueError as error:
            self.status.setText(str(error))
            return
        self.edit = edit
        super().accept()


class MovementDialog(QDialog):
    def __init__(self, project, parent=None, *, section=None):
        super().__init__(parent)
        self.project = self.prepared = project
        self.draft = deepcopy(project)
        self.preferred_board = None
        self.edits = []
        self.changed = False
        self.setWindowTitle("地图与棋子移动")
        self.resize(600, 480)
        layout = QVBoxLayout(self)
        style_dialog(self, "地图与棋子移动", "配置路线、事件动作、落点碰撞及抵达排名。")
        tabs = self.tabs = QTabWidget()
        layout.addWidget(tabs, 1)
        self.lists, self.actions, self.empty = {}, {}, {}
        for collection, title in _TABS.items():
            page = QWidget()
            page_layout = QVBoxLayout(page)
            entries = self.lists[collection] = QListWidget()
            entries.setAccessibleName(title)
            notice = self.empty[collection] = _notice()
            page_layout.addWidget(notice)
            if collection == "routes":
                board_actions = QHBoxLayout()
                self.new_board_button = QPushButton("创建棋盘和地点…")
                self.append_board_button = QPushButton("追加棋盘地点…")
                for button in (self.new_board_button, self.append_board_button):
                    button.setAutoDefault(False)
                    board_actions.addWidget(button)
                page_layout.addLayout(board_actions)
                self.new_board_button.clicked.connect(lambda: self._prepare_board(append=False))
                self.append_board_button.clicked.connect(lambda: self._prepare_board(append=True))
                self.append_board_button.setToolTip("可追加本工程中尚未配置路线的独用棋盘。导入地图请在物料编辑器中修改。")
            page_layout.addWidget(entries, 1)
            actions = QHBoxLayout()
            page_layout.addLayout(actions)
            add, edit, remove = self.actions[collection] = [QPushButton(label) for label in ("新增…", "编辑…", "移除")]
            for button in (add, edit, remove):
                button.setAutoDefault(False)
                actions.addWidget(button)
            actions.addStretch()
            add.clicked.connect(lambda checked=False, key=collection: self.open_form(key))
            edit.clicked.connect(lambda checked=False, key=collection: self.open_form(key, existing=True))
            remove.clicked.connect(lambda checked=False, key=collection: self.remove(key))
            entries.currentItemChanged.connect(lambda *_args, key=collection: self._update_actions(key))
            entries.itemDoubleClicked.connect(lambda _item, key=collection: self.open_form(key, existing=True))
            tabs.addTab(page, title)
        if section in _TABS:
            tabs.setCurrentIndex(tuple(_TABS).index(section))
        self.status = _notice()
        layout.addWidget(self.status)
        self.confirm = _buttons(layout, self, "应用到工程")
        self.refresh()
        if not supported(project):
            self.status.setText("地图与棋子移动需要 0.2.12 工程。请先另存升级。")

    def _selected(self, collection):
        item = self.lists[collection].currentItem()
        return item.data(_ROLE) if item else None

    def _rows(self, collection):
        if collection == "routes":
            return routes(self.draft)
        if collection == "landing":
            return landing_rules(self.draft)
        if collection == "finish":
            return finish_orders(self.draft)
        if collection == "turn":
            rule = movement_turn(self.draft)
            return [rule] if rule else []
        return calls(self.draft)

    def _title(self, collection, row):
        if collection == "turn":
            return f"{row['mapId']} · {row['stateId']} · {len(row['players'])} 席依次行动"
        if collection == "finish":
            last = " · 自动登记末名" if row["rankLast"] else ""
            return f"{row['mapId']} · {len(row['groups'])} 个排名组{last}"
        if collection == "landing":
            return f"{row['mapId']} · {len(row['locations'])} 个普通格 · {len(row['groups'])} 组棋子"
        if collection == "routes":
            shape = "环形" if row["ring"] else "直线"
            pieces = "、".join(row.get("pieces", ())) or "不限棋子"
            return f"{row['mapId']} · {shape} · {len(row['stops'])} 个地点 · {pieces}"
        placements = list(write_placements(self.draft["document"], row["id"]))
        segment = _SEGMENTS[placements[0][1]] if len(placements) == 1 else "待检查事件段"
        method = METHODS[row["methodBinding"]["methodId"]]
        mode = " · 一次走完" if row["id"] in walk_all_calls(self.draft) else ""
        if guard := move_guard(self.draft, row["id"]):
            mode = f" · {guard['rollId']} = {guard['total']} 且在 {guard['fromRegion']}"
        return f"{row.get('eventId', '未绑定')} · {segment} · {method}（{row['id']}）{mode}"

    def _update_actions(self, collection):
        add, edit, remove = self.actions[collection]
        ready = supported(self.draft)
        doc = self.draft["document"]
        if collection == "routes":
            has_target = bool(set(map_instance_ids(self.draft)) - {row["mapId"] for row in routes(self.draft)})
            self.new_board_button.setEnabled(ready)
            self.append_board_button.setEnabled(ready and bool(extendable_boards(self.draft)))
        elif collection == "turn":
            has_target = bool(routes(self.draft)) and movement_turn(self.draft) is None
            add.setToolTip("" if has_target else "请先配置地图路线，或编辑已有轮流掷骰规则。")
        elif collection in ("landing", "finish"):
            available = landing_routes if collection == "landing" else finish_order_routes
            has_target = bool(available(self.draft))
            add.setToolTip("" if has_target else "请先为地图配置路线，或编辑这张地图已有的规则。")
        else:
            has_target = any(isinstance(event.get("segments"), dict) for event in doc.get("events", ()))
        add.setEnabled(ready and has_target)
        edit.setEnabled(ready and self._selected(collection) is not None)
        remove.setEnabled(edit.isEnabled())

    def refresh(self, selected_edit=None):
        for collection, items in self.lists.items():
            key = "mapId" if collection != "calls" else "id"
            selected = selected_edit.identifier if selected_edit and selected_edit.collection == collection else self._selected(collection)
            items.clear()
            for row in self._rows(collection):
                title = self._title(collection, row)
                item = QListWidgetItem(title, items)
                item.setToolTip(title)
                item.setData(_ROLE, row[key])
                if row[key] == selected:
                    items.setCurrentItem(item)
            if items.currentRow() < 0 and items.count():
                items.setCurrentRow(0)
            self._update_actions(collection)
            add_enabled = self.actions[collection][0].isEnabled()
            notice = self.empty[collection]
            notice.setVisible(not items.count())
            if collection == "routes":
                notice.setText("已有开局棋盘，可点「新增」配置怎么走。若缺棋子，可先应用并登记棋子。"
                               if add_enabled else
                               "棋盘是开局时在桌上使用的地图。可在这里创建，也可在「棋子与其他物料」登记已有地图。")
            elif collection == "turn":
                notice.setVisible(True)
                notice.setText("先在同一开放步骤配置掷骰与各棋子的入场、沿路径移动动作。匹配时按棋子归属分到各席。"
                               if add_enabled or items.count() else
                               "请先在「地图路线」配置地图上的地点与棋子。")
            elif collection in ("landing", "finish"):
                notice.setVisible(True)
                if add_enabled or items.count():
                    hint = ("只检查最后停下的普通格。安全格上不会送回棋子。"
                            if collection == "landing" else "各组全员精确抵达本组终点后，可依次登记名次。")
                else:
                    hint = "请先到「地图路线」配置地点和棋子。"
                notice.setText(hint)
            else:
                reason = "请先到「事件与流程 → 事件」新建事件，再回这里添加移动动作。"
                notice.setVisible(True)
                notice.setText(_TASK_HELP if items.count() else ("还没有移动事件动作。" if add_enabled else reason))
                self.actions[collection][0].setToolTip("" if add_enabled else reason)
        self.confirm.setEnabled(bool(self.edits) or self.prepared != self.project)

    def _prepare_board(self, *, append):
        options = extendable_boards(self.draft) if append else None
        if append and not options:
            return
        form = BoardSetupDialog(self.prepared, self, append_to=options)
        try:
            if form.exec() != QDialog.DialogCode.Accepted:
                return
            prepared = form.value.package
            try:
                candidate = self._draft_with(prepared)
            except ValueError as error:
                self.status.setText(str(error))
                return
            self.prepared = prepared
            self.draft = candidate
            self.preferred_board = form.value.detail["mapId"]
            self.refresh()
            self.status.setText(f"棋盘「{self.preferred_board}」已暂存。可新增路线，也可先应用后登记棋子。")
        finally:
            form.deleteLater()

    def open_form(self, collection, *, existing=False):
        if not self.actions[collection][int(existing)].isEnabled():
            return
        identifier = self._selected(collection) if existing else None
        key = "mapId" if collection != "calls" else "id"
        row = next((item for item in self._rows(collection) if item[key] == identifier), None)
        if collection == "routes":
            form = MovementRouteForm(self.draft, row, self, preferred_board=self.preferred_board)
        elif collection in ("landing", "finish", "turn"):
            dialog_type = {"landing": LandingRuleDialog, "finish": FinishOrderDialog,
                           "turn": MovementTurnDialog}[collection]
            form = dialog_type(self.draft, row, self, preferred_map=self._selected("routes"))
        else:
            form = MovementCallForm(self.draft, row, self)
        try:
            if form.exec() == QDialog.DialogCode.Accepted:
                additions = form.selected_generated_regions if collection == "routes" else {}
                self.stage(form.edit, new_regions=additions)
        finally:
            form.deleteLater()

    def _draft_with(self, prepared):
        candidate = deepcopy(prepared)
        for edit in self.edits:
            stage_movement_edit(candidate, edit)
        return candidate

    def stage(self, edit, *, new_regions=None):
        prepared = self.prepared
        if new_regions:
            outcome = prepare_regions(prepared, new_regions)
            if not outcome.ok:
                self.status.setText(outcome.diagnostics[0].message)
                return False
            prepared = outcome.package
        try:
            candidate = self._draft_with(prepared) if new_regions else deepcopy(self.draft)
            stage_movement_edit(candidate, edit)
        except ValueError as error:
            self.status.setText(str(error))
            return False
        self.prepared = prepared
        self.draft = candidate
        self.edits.append(edit)
        self.refresh(edit)
        self.status.setText("改动已暂存。")
        return True

    def remove(self, collection):
        identifier = self._selected(collection)
        if identifier:
            self.stage(MoveRuleEdit(collection, identifier, None))

    def accept(self):
        if not self.edits and self.prepared == self.project:
            return
        result = apply_movement_rules(self.prepared, self.edits)
        if not result.ok:
            self.status.setText(str(result.diagnostics[0]))
            return
        self.changed = result.package != self.project
        self.project = result.package
        super().accept()


def _details(value):
    return json.dumps(value, ensure_ascii=False, indent=2, default=str)


class MovementQueryDialog(QDialog):
    def __init__(self, runtime, parent=None):
        super().__init__(parent)
        self.runtime = runtime
        self.routes = {
            route["mapId"]: [stop["locationId"] for stop in route["stops"]]
            for plan in runtime.compiled.readPlans
            if isinstance(plan, dict) and plan.get("kind") == "movement/1"
            for route in plan["routes"]
        }
        self.setWindowTitle("地图查询")
        self.resize(475, 455)
        layout = QVBoxLayout(self)
        style_dialog(self, "地图查询", "读取当前对局的地点关系、区域成员及地点字段。")
        self.form = _scroll_form(layout, maximum_height=210)
        self.map, self.location, self.destination = (_choices({}) for _ in range(3))
        _select(self.map, self.routes, empty=None)
        self.query = _choices(QUERIES)
        self.direction = _choices({None: "默认方向", **_DIRECTIONS})
        for label, control in (
            ("地图", self.map), ("查询内容", self.query), ("起始地点／地点", self.location),
            ("目的地点", self.destination), ("方向", self.direction),
        ):
            self.form.addRow(label, control)
        self.output = QPlainTextEdit()
        self.output.setReadOnly(True)
        self.output.setPlaceholderText("当前暂无查询结果。")
        layout.addWidget(self.output, 1)
        self.status = _notice()
        layout.addWidget(self.status)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.button(QDialogButtonBox.StandardButton.Close).setText("关闭")
        buttons.rejected.connect(self.reject)
        self.run_button = buttons.addButton("执行查询", QDialogButtonBox.ButtonRole.ActionRole)
        self.run_button.setEnabled(bool(self.routes))
        self.run_button.clicked.connect(self.run_query)
        layout.addWidget(buttons)
        self.map.currentIndexChanged.connect(self._locations)
        self.query.currentIndexChanged.connect(self._mode)
        self._locations()
        self._mode()
        if not self.routes:
            self.status.setText("本局没有编译后的地图路线。")

    def _locations(self):
        names = self.routes.get(self.map.currentData(), ())
        for combo in (self.location, self.destination):
            _select(combo, names, combo.currentData(), empty=None)

    def _mode(self):
        query = self.query.currentData()
        self.form.setRowVisible(self.destination, query in ("path", "distance"))
        self.form.setRowVisible(self.direction, query in ("neighbor", "distance"))

    def run_query(self):
        query = self.query.currentData()
        params = {"locationId": self.location.currentData()}
        if query in ("path", "distance"):
            params["to"] = self.destination.currentData()
        if query == "neighbor":
            params["direction"] = self.direction.currentData() or "next"
        if query == "distance" and self.direction.currentData():
            params["direction"] = self.direction.currentData()
        try:
            result = map_query(self.runtime, self.map.currentData(), query, params)
        except BusinessFailure as error:
            self.output.clear()
            self.status.setText(str(error))
        else:
            self.output.setPlainText("该方向没有相邻地点。" if result is None else _details(result))
            self.status.setText("查询完成。")


class MovementInspector(QDialog):
    def __init__(self, window, control):
        super().__init__(window)
        self.window, self.control = window, control
        self.pending = None
        self.setWindowTitle("试玩移动记录")
        self.resize(620, 495)
        layout = QVBoxLayout(self)
        style_dialog(self, "试玩移动记录", "作者调试视图 · 刷新可读取当前会话的移动状态。")
        self.summary = _notice()
        layout.addWidget(self.summary)
        form = _scroll_form(layout, maximum_height=95)
        controls = QWidget()
        row = QHBoxLayout(controls)
        row.setContentsMargins(0, 0, 0, 0)
        self.piece = _choices({})
        self.advance_button = QPushButton("续一步")
        self.advance_button.setAutoDefault(False)
        self.advance_button.clicked.connect(self.advance)
        row.addWidget(self.piece, 1)
        row.addWidget(self.advance_button)
        form.addRow("移动中的棋子", controls)
        self.outputs = {}
        tabs = QTabWidget()
        for key, label in (("active", "当前进度"), ("records", "移动记录"), ("fields", "地点字段")):
            output = self.outputs[key] = QPlainTextEdit()
            output.setReadOnly(True)
            tabs.addTab(output, label)
        layout.addWidget(tabs, 1)
        self.status = _notice()
        layout.addWidget(self.status)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.button(QDialogButtonBox.StandardButton.Close).setText("关闭")
        buttons.rejected.connect(self.reject)
        refresh = buttons.addButton("刷新记录", QDialogButtonBox.ButtonRole.ActionRole)
        refresh.setAutoDefault(False)
        refresh.clicked.connect(self.refresh)
        self.query_button = buttons.addButton("查询地图…", QDialogButtonBox.ButtonRole.ActionRole)
        self.query_button.setAutoDefault(False)
        self.query_button.clicked.connect(self.open_query)
        layout.addWidget(buttons)
        self.piece.currentIndexChanged.connect(self._show_progress)
        self.refresh()

    def _state(self):
        live = _live_session(self.window, self.control)
        return getattr(live.runtime.state, "movement_data", None) if live is not None else None

    def _show_progress(self):
        progress = (self._state() or {}).get("active", {}).get(self.piece.currentData())
        self.advance_button.setEnabled(self._state() is not None and bool(
            self.pending or (progress and progress.get("phase") == "ready")
        ))
        if progress:
            route = " → ".join(progress.get("route", ())) or "暂无路径"
            phases = {"ready": "可续步", "waiting": "等待地点事件", "complete": "已完成",
                      "cancelled": "已取消", "failed": "到达事件失败"}
            phase = phases.get(progress.get("phase"), progress.get("phase", "—"))
            title = f"路径 {route}\n进度 {progress.get('index', '—')} · 阶段 {phase}"
            if progress.get("phase") == "waiting":
                title += "\n请在试玩调试中继续执行待处理事件，再回来续步。"
            self.outputs["active"].setPlainText(f"{title}\n\n{_details(progress)}")
        else:
            self.outputs["active"].setPlainText("暂无移动进度。")

    def refresh(self):
        state = self._state()
        active = (state or {}).get("active", {})
        choice = self.pending[0] if self.pending else self.piece.currentData()
        choices = list(active)
        if self.pending and choice not in active:
            choices.append(choice)
        _select(self.piece, choices, choice, empty=None)
        available = isinstance(state, dict)
        if not available:
            self.summary.setText("当前没有可用的移动状态。请编译并重新开局。")
        elif not active:
            self.summary.setText("当前没有等待续步的棋子。")
        else:
            self.summary.setText(f"{len(active)} 枚棋子有移动进度。")
        self.piece.setEnabled(available and bool(active) and self.pending is None)
        self.query_button.setEnabled(_live_session(self.window, self.control) is not None)
        self.advance_button.setText("重试原请求" if self.pending else "续一步")
        self._show_progress()
        for name in ("records", "fields"):
            result = (state or {}).get(name)
            self.outputs[name].setPlainText(_details(result) if result else "暂无记录。")

    def open_query(self):
        live = _live_session(self.window, self.control)
        if live is not None:
            dialog = MovementQueryDialog(live.runtime, self)
            try:
                dialog.exec()
            finally:
                dialog.deleteLater()

    def advance(self):
        state, piece = self._state(), self.piece.currentData()
        if state is None or not piece or (self.pending is None and state.get("active", {}).get(piece, {}).get("phase") != "ready"):
            self.status.setText("当前移动会话或选中的棋子已经失效。")
            self.refresh()
            return
        control = self.control
        if self.pending is None:
            self.pending = piece, control.next_command_id()
        piece, command = self.pending
        try:
            result = control.manager.advance_movement(control.session_id, command, piece)
        except (OSError, RuntimeError):
            self.status.setText("续步结果未明。可刷新核对记录，再用同一请求重试。")
        else:
            self.pending = None
            if result.get("ok"):
                self.status.setText("续步请求已处理。")
            else:
                error = result.get("error") or {}
                message = error.get("message") if isinstance(error, dict) else str(error)
                self.status.setText(message or "续步未通过。请检查地点和待处理事件。")
        self.refresh()
        self.window._after_debug_command()


def show_movement_editor(window, section=None) -> bool:
    original = window.applied
    if original is None:
        window._set_status("请先新建或打开规则工程。", error=True)
        return False
    dialog = MovementDialog(original, window, section=section)
    try:
        if dialog.exec() != QDialog.DialogCode.Accepted or not dialog.changed or original is not window.applied:
            return False
        window._adopt_agent(dialog.project)
        window._set_status("移动规则已应用到工程草稿。请保存并重新编译开局。")
        return True
    finally:
        dialog.deleteLater()


def show_movement_inspector(window) -> bool:
    control = window._debug_session
    if _live_session(window, control) is None:
        window._set_status("请先编译并开局，再查看移动记录。", error=True)
        return False
    dialog = MovementInspector(window, control)
    try:
        dialog.exec()
        return True
    finally:
        dialog.deleteLater()