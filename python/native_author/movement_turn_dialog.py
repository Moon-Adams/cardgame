"""Qt authoring for a shared turn state and per-piece dice movement."""

from copy import deepcopy
import re

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QCheckBox, QHBoxLayout, QLineEdit, QListWidget, QListWidgetItem, QPushButton

from .host_fields_dialog import _choices, _number, _options
from .movement_rules import (
    TURN_VERSION, MoveRuleEdit, apply_movement_rules, landing_locations, movement_turn_actions,
    movement_turn_members, movement_turn_states, routes,
)
from .pattern_dialog import _FormDialog, _read_dialog
from .rules_spatial import region_ids


_ROLE = Qt.ItemDataRole.UserRole


def _pick(combo, options, current=None, *, prompt="请选择"):
    _options(combo, [(prompt, None), *options], current)


def _choose_existing(current, options):
    if current in options:
        return current
    return options[0] if current is None and len(options) == 1 else None


def _actions(available, method, piece=None, destination=None):
    return {identifier: (call, event) for identifier, (call, event) in available.items()
            if call["methodBinding"]["methodId"] == method
            and (piece is None or call["receiverBinding"]["instanceId"] == piece)
            and (destination is None or call.get("parameters", {}).get("target", {}).get("region") == destination)}


def _action_options(available):
    options = []
    for identifier, (_, event) in available.items():
        name = event.get("name") or event["id"]
        options.append((identifier if identifier == name else f"{name} · {identifier}", identifier))
    return options


def _points(text, label):
    values = [_number(value, label) for value in re.split(r"[,，\s]+", text.strip()) if value]
    if any(value < 1 for value in values) or len(values) != len(set(values)):
        raise ValueError(f"「{label}」请填写不同的正整数，用逗号分开。")
    return values


class TurnSeatDialog(_FormDialog):
    def __init__(self, project, route, seat, owned, available, starts, parent):
        player = seat["playerId"]
        super().__init__(f"配置「{player}」的棋子", "为本席选择开局区域和入场点。每枚棋子各用一条移动动作和入场动作。",
                         parent, width=550, height=460, accept="暂存席位")
        self.seat, self.available, self.starts = seat, available, starts
        self.stops = landing_locations(route)
        self.home, self.entry = _choices({}), _choices({})
        _pick(self.home, [(name, name) for name in region_ids(project)], seat.get("homeRegion"),
              prompt="选择开局所在区域")
        _pick(self.entry, [(name, name) for name in self.stops], seat.get("entryLocation"),
              prompt="选择从开局区域出发后到达的地点")
        self.form.addRow("开局所在区域", self.home)
        self.form.addRow("入场地点", self.entry)
        self.bindings = {}
        saved = {row["id"]: row for row in seat["pieces"]}
        for piece in owned:
            include = QCheckBox(f"纳入「{piece}」")
            include.setChecked(piece in saved)
            move, enter = _choices({}), _choices({})
            move.setAccessibleName(f"{piece}的移动动作")
            enter.setAccessibleName(f"{piece}的入场动作")
            self.form.addRow(include)
            self.form.addRow("沿路径移动", move)
            self.form.addRow("从开局区域入场", enter)
            self.bindings[piece] = (include, move, enter)
            include.toggled.connect(move.setEnabled)
            include.toggled.connect(enter.setEnabled)
            move.setEnabled(include.isChecked())
            enter.setEnabled(include.isChecked())
        self.entry.currentIndexChanged.connect(self._load_actions)
        self._load_actions(saved=saved)

    def _load_actions(self, _index=None, *, saved=None):
        entry = self.entry.currentData()
        destination = self.stops.get(entry)
        for piece, (_, move, enter) in self.bindings.items():
            moves = {key: action for key, action in _actions(self.available, "T.MOVE", piece).items()
                     if entry is None or self.starts.get(key) == entry}
            enters = _actions(self.available, "T.RELOCATE", piece, destination) if destination else {}
            row = saved.get(piece, {}) if saved is not None else {
                "moveId": move.currentData(), "enterId": enter.currentData(),
            }
            _pick(move, _action_options(moves), _choose_existing(row.get("moveId"), list(moves)),
                  prompt="选择从该入场点开始的移动动作")
            _pick(enter, _action_options(enters), _choose_existing(row.get("enterId"), list(enters)),
                  prompt="选择把这枚棋移到入场点的动作")
        self.notice.setText("" if self.bindings else "请先在「玩家席位与归属」为本席指定棋子归属。")

    def accept(self):
        self.value = {
            "playerId": self.seat["playerId"], "homeRegion": self.home.currentData(),
            "entryLocation": self.entry.currentData(),
            "pieces": [{"id": piece, "moveId": move.currentData(), "enterId": enter.currentData()}
                       for piece, (include, move, enter) in self.bindings.items() if include.isChecked()],
        }
        super().accept()


class MovementTurnDialog(_FormDialog):
    def __init__(self, project, row=None, parent=None, *, preferred_map=None):
        super().__init__(
            "轮流掷骰选棋", "每席在同一个开放步骤掷骰，再选择一枚归属自己的合法棋子。"
            "入场、移动和掷骰分别从已有事件中选择。",
            parent, width=580, height=550, accept="暂存回合",
        )
        self.project, self.original = project, row
        self.routes = {route["mapId"]: route for route in routes(project)}
        self.states = movement_turn_states(project)
        self.owners, self.homes = movement_turn_members(project)
        setup = project["document"].get("initialSetup") or {}
        self.starts = {row["invocationId"]: row["paths"][0]["locations"][0] for row in setup.get("branchRules", ())
                       if row.get("mode") == "fixed" and len(row.get("paths", ())) == 1
                       and row["paths"][0].get("locations")}
        self.die_values = {row["instanceId"]: sorted({face["value"] for face in row["faces"]
                                                    if type(face.get("value")) is int})
                           for row in (setup.get("facilityDice") or {}).get("dice", ())}
        self.current_scope = None
        self.drafts = {}
        data = row or {}
        known_state = (data.get("flowId"), data.get("stateId")) if row else None
        if row:
            self.drafts[(row["mapId"], known_state)] = (row["rollId"], row["players"])
        self.map, self.state, self.roll = _choices({}), _choices({}), _choices({})
        map_id = data.get("mapId") or (preferred_map if preferred_map in self.routes else None)
        map_ids = list(self.routes)
        states = list(self.states)
        map_options = [(key, key) for key in map_ids]
        state_options = [(f"{key[0]} / {key[1]}", key) for key in states]
        if map_id and map_id not in self.routes:
            map_options.append((f"已失效 · {map_id}", map_id))
        if known_state and known_state not in self.states:
            state_options.append((f"已失效 · {known_state[0]} / {known_state[1]}", known_state))
        _pick(self.map, map_options, map_id or _choose_existing(None, map_ids), prompt="请选择路线所属地图")
        _pick(self.state, state_options, known_state or _choose_existing(None, states),
              prompt="请选择流程的开放步骤")
        self.entry_values = QLineEdit("，".join(map(str, data.get("entryValues", [6]))))
        self.repeat_values = QLineEdit("，".join(map(str, data.get("repeatValues", [6]))))
        self.streak_limit = QLineEdit(str(data.get("streakLimit", 3)))
        self.streak_limit.setToolTip("连续掷到重掷点数达到上限时直接换席，本次不走棋。")
        self.seats = QListWidget()
        self.seats.setAccessibleName("依次行动的玩家")
        self.seats.setMinimumHeight(100)
        self.seats.setMaximumHeight(145)
        self.auto = QPushButton("按归属匹配棋子和动作")
        self.edit_seat = QPushButton("核对当前席位…")
        self.up_button = QPushButton("提前一席")
        self.down_button = QPushButton("延后一席")
        tools = QHBoxLayout()
        for button in (self.auto, self.edit_seat, self.up_button, self.down_button):
            button.setAutoDefault(False)
            if button is not self.auto:
                tools.addWidget(button)
        self.form.addRow("地图", self.map)
        self.form.addRow("开放步骤", self.state)
        self.form.addRow("掷骰动作", self.roll)
        self.form.addRow("允许入场的点数", self.entry_values)
        self.form.addRow("可重掷的点数", self.repeat_values)
        self.form.addRow("连续重掷点数上限", self.streak_limit)
        self.form.addRow(self.auto)
        self.form.addRow("行动顺序", self.seats)
        self.form.addRow(tools)
        self.confirm = self.buttons.button(self.buttons.StandardButton.Ok)
        self.map.currentIndexChanged.connect(self._load_scope)
        self.state.currentIndexChanged.connect(self._load_scope)
        self.roll.currentIndexChanged.connect(self._show_dice_values)
        self.auto.clicked.connect(self._match)
        self.edit_seat.clicked.connect(self._edit)
        self.up_button.clicked.connect(lambda: self._reorder(-1))
        self.down_button.clicked.connect(lambda: self._reorder(1))
        self.seats.currentRowChanged.connect(self._sync_buttons)
        self.seats.itemDoubleClicked.connect(self._edit)
        self.turn_seats = []
        self._load_scope()

    def _load_scope(self):
        if self.current_scope:
            self.drafts[self.current_scope] = (self.roll.currentData(), deepcopy(self.turn_seats))
        scope = (self.map.currentData(), self.state.currentData())
        self.current_scope = scope
        self.route = self.routes.get(scope[0])
        actors = self.states.get(scope[1], ())
        self.available = movement_turn_actions(self.project, *scope[1]) if actors else {}
        saved_roll, saved_seats = self.drafts.get(scope, (None, ()))
        roll_choices = _actions(self.available, "T.ROLL")
        _pick(self.roll, _action_options(roll_choices), _choose_existing(saved_roll, list(roll_choices)),
              prompt="选择该步骤的单骰投掷动作")
        self._show_dice_values()
        self.turn_seats = [deepcopy(seat) for seat in saved_seats if seat["playerId"] in actors]
        known = {seat["playerId"] for seat in self.turn_seats}
        self.turn_seats.extend({"playerId": player, "homeRegion": None, "entryLocation": None, "pieces": []}
                               for player in actors if player not in known)
        ready = bool(self.route and actors)
        self.auto.setEnabled(ready)
        self.confirm.setEnabled(ready)
        self.notice.setText("" if ready else "请先配置地图路线和开局流程的开放步骤，再回来选择。")
        if ready and not roll_choices:
            self.notice.setText("请在「设施与骰子」为同一开放步骤的独立事件配置单骰投掷。")
        self._refresh_seats()

    def _show_dice_values(self):
        roll = self.available.get(self.roll.currentData())
        die = roll[0]["receiverBinding"]["instanceId"] if roll else None
        values = "、".join(map(str, self.die_values.get(die, ())))
        tip = f"本骰可用点数：{values}。" if values else "请先选择掷骰动作。"
        for field in (self.entry_values, self.repeat_values):
            field.setToolTip(tip + "多个点数用逗号分开，留空则关闭。")

    def _sync_buttons(self):
        index = self.seats.currentRow()
        self.edit_seat.setEnabled(bool(self.route and 0 <= index < len(self.turn_seats)))
        self.up_button.setEnabled(index > 0)
        self.down_button.setEnabled(0 <= index < len(self.turn_seats) - 1)

    def _refresh_seats(self, selected=0):
        self.seats.clear()
        for seat in self.turn_seats:
            pieces = seat["pieces"]
            ready = sum(bool(row["moveId"] and row["enterId"]) for row in pieces)
            info = f"{ready}/{len(pieces)} 枚已匹配" if pieces else "待匹配棋子"
            where = f" · {seat['homeRegion']} → {seat['entryLocation']}" if seat.get("homeRegion") and seat.get("entryLocation") else ""
            item = QListWidgetItem(f"{seat['playerId']} · {info}{where}", self.seats)
            item.setToolTip(item.text())
        self.seats.setCurrentRow(selected)
        self._sync_buttons()

    def _reorder(self, offset):
        index = self.seats.currentRow()
        to = index + offset
        if 0 <= index < len(self.turn_seats) and 0 <= to < len(self.turn_seats):
            self.turn_seats[index], self.turn_seats[to] = self.turn_seats[to], self.turn_seats[index]
            self._refresh_seats(to)

    def _owned(self, player):
        return [piece for piece in self.route["pieces"] if self.owners.get(piece) == player]

    def _fill_seat(self, seat):
        owned = self._owned(seat["playerId"])
        pieces = [row["id"] for row in seat["pieces"] if row["id"] in owned] if seat["pieces"] else owned
        stops = landing_locations(self.route)
        homes = list(dict.fromkeys(self.homes.get(piece) for piece in pieces))
        entry_options = set(stops)
        for piece in pieces:
            candidates = _actions(self.available, "T.RELOCATE", piece)
            destinations = {call.get("parameters", {}).get("target", {}).get("region")
                            for call, _ in candidates.values()}
            starts = {self.starts.get(key) for key in _actions(self.available, "T.MOVE", piece)}
            entry_options &= {key for key, region in stops.items() if region in destinations and key in starts}
        home = seat.get("homeRegion") or _choose_existing(None, homes)
        entry = seat.get("entryLocation") or (_choose_existing(None, list(entry_options)) if pieces else None)
        old_rows = {row["id"]: row for row in seat["pieces"]}
        bindings = []
        for piece in pieces:
            old = old_rows.get(piece, {})
            moves = {key: call for key, call in _actions(self.available, "T.MOVE", piece).items()
                     if entry is None or self.starts.get(key) == entry}
            enters = _actions(self.available, "T.RELOCATE", piece, stops[entry]) if entry in stops else {}
            bindings.append({
                "id": piece,
                "moveId": old.get("moveId") or _choose_existing(None, list(moves)),
                "enterId": old.get("enterId") or _choose_existing(None, list(enters)),
            })
        return {"playerId": seat["playerId"], "homeRegion": home, "entryLocation": entry, "pieces": bindings}

    def _match(self):
        self.turn_seats = [self._fill_seat(seat) for seat in self.turn_seats]
        self._refresh_seats(max(0, self.seats.currentRow()))
        self.notice.setText("只填入能唯一匹配的内容。请逐席核对，补齐尚未匹配的棋子和动作。")

    def _edit(self):
        index = self.seats.currentRow()
        if index < 0 or not self.route:
            return
        seat = self._fill_seat(self.turn_seats[index])
        dialog = TurnSeatDialog(self.project, self.route, seat, self._owned(seat["playerId"]),
                                self.available, self.starts, self)
        edited = _read_dialog(dialog)
        if edited is not None:
            self.turn_seats[index] = edited
            self._refresh_seats(index)

    def accept(self):
        if not self.confirm.isEnabled():
            return
        if not self.roll.currentData():
            self.notice.setText("请选择本步骤的单骰投掷动作。")
            self.roll.setFocus()
            return
        for index, seat in enumerate(self.turn_seats):
            if not seat["homeRegion"] or not seat["entryLocation"] or not seat["pieces"] or any(
                not piece.get("moveId") or not piece.get("enterId") for piece in seat["pieces"]
            ):
                self.seats.setCurrentRow(index)
                self.edit_seat.setFocus()
                self.notice.setText(f"请核对「{seat['playerId']}」的开局区域、入场地点和每枚棋子的两个动作。")
                return
        try:
            entry = _points(self.entry_values.text(), "允许入场的点数")
            repeat = _points(self.repeat_values.text(), "可重掷的点数")
            streak = _number(self.streak_limit.text(), "连续重掷点数上限")
        except ValueError as error:
            self.notice.setText(str(error))
            return
        flow, state = self.state.currentData()
        data = {"version": TURN_VERSION, "mapId": self.map.currentData(), "flowId": flow, "stateId": state,
                "rollId": self.roll.currentData(), "entryValues": entry, "repeatValues": repeat,
                "streakLimit": streak, "players": deepcopy(self.turn_seats)}
        edit = MoveRuleEdit("turn", data["mapId"], data, create=self.original is None)
        result = apply_movement_rules(self.project, edit)
        if not result.ok:
            self.notice.setText(result.diagnostics[0].message)
            return
        self.edit = edit
        super().accept()
