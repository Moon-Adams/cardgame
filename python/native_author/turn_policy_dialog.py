"""Native authoring of a shared turn order and its independent rule parameters."""

from copy import deepcopy
import re

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (
    QScrollArea,
    QDialogButtonBox, QHBoxLayout, QLineEdit, QListWidget, QPushButton, QTableWidget,
    QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget,
)

from .estate_defaults import defaults as estate_defaults
from .host_fields_dialog import _choices, _number, _options, _scroll_form
from .host_rules import supported
from .pattern_dialog import _FormDialog, _label, _read_dialog
from .turn_policy_rules import KIND, apply_turn_policy, turn_policy, turn_policy_states, turn_resources


_EDITORS = {}
_PROPERTY_COLUMNS = (
    ("regionId", "地块"), ("deedId", "产权物料"), ("price", "地价"), ("group", "同组名称"),
    ("rents", "各档租金"), ("buildCosts", "逐级建造价"), ("sellValues", "逐级拆除返还"),
)


def register_policy_editor(kind, title, defaults, fields_factory):
    """Register a QWidget factory with set_players(players) and read_rules()."""
    if kind in _EDITORS:
        raise ValueError(f"已注册轮流行动方式：{kind}")
    _EDITORS[kind] = (title, defaults, fields_factory)


def _select(widget, labels, current=None, *, blank="请选择"):
    options = [(blank, None), *((value, value) for value in labels)]
    if current and current not in labels:
        options.append((f"已失效 · {current}", current))
    _options(widget, options, current)


def _button(text, action, *, parent=None):
    button = QPushButton(text, parent)
    button.setAutoDefault(False)
    button.clicked.connect(action)
    return button


def _positive(text, label, minimum=0):
    value = _number(text, label)
    if value < minimum:
        raise ValueError(f"「{label}」须填写{'正' if minimum else '非负'}整数。")
    return value


class SeatBindingsDialog(_FormDialog):
    def __init__(self, seats, columns, parent):
        super().__init__("各席物件", "选择各席独用的物件。", parent, width=520, height=360, accept="暂存各席")
        self.seats, self.columns = seats, columns
        self.bindings = []
        for seat in seats:
            row = {}
            for key, label, allowed in columns:
                combo = _choices({})
                _select(combo, allowed(seat["playerId"]), seat.get(key))
                combo.setAccessibleName(f"{seat['playerId']}的{label}")
                self.form.addRow(f"{seat['playerId']} · {label}", combo)
                row[key] = combo
            self.bindings.append(row)

    def accept(self):
        self.value = [{**seat, **{key: combo.currentData() for key, combo in boxes.items()}}
                      for seat, boxes in zip(self.seats, self.bindings)]
        super().accept()


def _price_list(text, label):
    return [_positive(part, label) for part in re.split(r"[,，\s]+", text.strip()) if part]


class PropertyTableDialog(_FormDialog):
    def __init__(self, rows, regions, deeds, parent):
        super().__init__("地块价格", "按地块编辑价格与同组名称。价表用逗号分隔，"
                         "单级只填一档租金，可升级的填四档租金、三档建造价及三档拆除返还。",
                         parent, width=820, height=460, accept="暂存地块")
        self.rows = []
        self.regions, self.deeds = regions, deeds
        self.table = QTableWidget(0, len(_PROPERTY_COLUMNS))
        self.table.setHorizontalHeaderLabels([label for _, label in _PROPERTY_COLUMNS])
        self.table.setMinimumHeight(200)
        self.table.setAccessibleName("地块价格表")
        for column, width in enumerate((100, 115, 65, 80, 135, 115, 125)):
            self.table.setColumnWidth(column, width)
        self.form.addRow(self.table)
        actions = QHBoxLayout()
        self.add = _button("新增地块", lambda: self._add_row({}))
        self.autoconfigure = _button("添加已摆放的产权", self._import_placed)
        self.remove = _button("移除所选地块", self._remove_row)
        for button in (self.add, self.autoconfigure, self.remove):
            actions.addWidget(button)
        actions.addStretch(1)
        self.form.addRow(actions)
        for row in rows:
            self._add_row(row)

    def _add_row(self, row):
        index = self.table.rowCount()
        self.table.insertRow(index)
        self.rows.append(deepcopy(row))
        region, deed = _choices({}), _choices({})
        _select(region, self.regions, row.get("regionId"))
        _select(deed, self.deeds.get(region.currentData(), ()), row.get("deedId"))
        region.currentIndexChanged.connect(
            lambda: _select(deed, self.deeds.get(region.currentData(), ()),
                            (self.deeds[region.currentData()][0]
                             if len(self.deeds.get(region.currentData(), ())) == 1 else None)))
        self.table.setCellWidget(index, 0, region)
        self.table.setCellWidget(index, 1, deed)
        for column, (key, _) in enumerate(_PROPERTY_COLUMNS[2:], 2):
            value = row.get(key)
            if isinstance(value, list):
                value = "，".join(map(str, value))
            self.table.setItem(index, column, QTableWidgetItem("" if value is None else str(value)))
        self.table.setCurrentCell(index, 2)

    def _import_placed(self):
        configured = {self.table.cellWidget(i, 0).currentData() for i in range(self.table.rowCount())}
        suggestions = [(region, self.deeds[region][0]) for region in self.regions
                       if region not in configured and len(self.deeds.get(region, ())) == 1]
        for region, deed in suggestions:
            self._add_row({"regionId": region, "deedId": deed})
        self.notice.setText(f"已添加 {len(suggestions)} 个地块。请填写价格与租金。" if suggestions
                            else "没有可唯一匹配的新产权。可手动新增地块并选择产权。")

    def _remove_row(self):
        index = self.table.currentRow()
        if index >= 0:
            self.table.removeRow(index)
            self.rows.pop(index)

    def accept(self):
        staged = []
        for row_index, original in enumerate(self.rows):
            row = dict(original)
            row["regionId"] = self.table.cellWidget(row_index, 0).currentData()
            row["deedId"] = self.table.cellWidget(row_index, 1).currentData()
            try:
                if not row["regionId"] or not row["deedId"]:
                    column = 0 if not row["regionId"] else 1
                    raise ValueError("请选择地块与放在此处的产权。")
                for column, (key, label) in enumerate(_PROPERTY_COLUMNS[2:], 2):
                    text = self.table.item(row_index, column).text()
                    if key == "price":
                        row[key] = _positive(text, label, 1)
                    elif key == "group":
                        row[key] = text.strip() or None
                    else:
                        row[key] = _price_list(text, label)
                if len(row["rents"]) not in (1, 4) or not (
                    len(row["buildCosts"]) == len(row["sellValues"]) == len(row["rents"]) - 1
                ):
                    column = 4
                    raise ValueError("单级填一档租金。可升级的需填四档租金及三档建造、拆除价格。")
            except ValueError as error:
                self.table.setCurrentCell(row_index, column)
                self.notice.setText(f"第 {row_index + 1} 行 · {error}")
                return
            staged.append(row)
        self.value = staged
        super().accept()


class PolicyFields(QWidget):
    def __init__(self, project, rules, parent):
        super().__init__(parent)
        self.project, self.rules = project, deepcopy(rules)
        self.definitions, self.materials, self.regions, self.places, self.relations = turn_resources(project)
        self.form = _scroll_form(QVBoxLayout(self))
        self.parameter_widgets = {}
        self.players = []
        self.seats = {row["playerId"]: row for row in rules.get("seats", ())}
        self.seat_button = _button("编辑各席物件…", self._edit_seats)
        self.seat_hint = _label()

    def set_players(self, players):
        self.players = list(players)
        self.seat_button.setEnabled(bool(self.players))
        self.seat_hint.setText(f"{len(self.players)} 席，按上一步的顺序配置。")

    def _edit_seats(self):
        edited = _read_dialog(SeatBindingsDialog(self._seats(), self.seat_columns(), self))
        if edited is not None:
            self.seats.update({row["playerId"]: row for row in edited})
            self.seat_hint.setText(f"已暂存 {len(edited)} 席的配置。")

    def _seats(self):
        return [deepcopy(self.seats.get(player, {"playerId": player})) for player in self.players]


class CardPolicyFields(PolicyFields):
    """Shared controls for policies using a deck, discard region and seat hands."""
    def __init__(self, project, rules, parent):
        super().__init__(project, rules, parent)
        self.deck, self.discard = _choices({}), _choices({})
        _select(self.deck, self.regions, rules.get("deck"))
        _select(self.discard, self.regions, rules.get("discard"))
        self.hand_size = QLineEdit(str(rules.get("handSize", 1)))
        self.form.addRow("牌堆区域", self.deck)
        self.form.addRow("弃牌区域", self.discard)
        self.parameter_widgets["handSize"] = self.hand_size
        self.form.addRow("每席起手数", self.hand_size)
        self.form.addRow(self.seat_button)
        self.form.addRow(self.seat_hint)

    def seat_columns(self):
        return (("handId", "手牌区域", lambda _: self.regions),)

    def read_rules(self):
        return {**self.rules, "deck": self.deck.currentData(), "discard": self.discard.currentData(),
                "handSize": _positive(self.hand_size.text(), "每席起手数"), "seats": self._seats()}


class EstatePolicyFields(PolicyFields):
    def __init__(self, project, rules, parent):
        super().__init__(project, rules, parent)
        self.properties = deepcopy(rules.get("properties", []))
        self.map, self.jail, self.detain, self.cash = (_choices({}) for _ in range(4))
        self.maps = {name: body.get("map", {}).get("locations", []) for name, body in self.materials.items()
                     if body.get("materialKind") == "map"}
        _select(self.map, self.maps, rules.get("mapId"))
        cash_keys = [key for key, definition in self.definitions.items()
                     if definition.get("body", {}).get("materialKind") == "resource"]
        _select(self.cash, cash_keys, rules.get("cashKey"))
        dice = [name for name, body in self.materials.items()
                if body.get("materialKind") == "die" and name in self.places]
        self.dice = [_choices({}), _choices({})]
        saved_dice = rules.get("dice", ())
        for index, combo in enumerate(self.dice):
            _select(combo, dice, saved_dice[index] if index < len(saved_dice) else None)
        self.ring_hint = _label()
        self.property_hint = _label(f"已配置 {len(self.properties)} 个地块。")
        self.seat_button.setText("编辑各席棋子与现金区域…")
        self.property_button = _button("编辑地块价格…", self._edit_properties)
        for button, hint in ((self.seat_button, self.seat_hint), (self.property_button, self.property_hint)):
            line = QHBoxLayout()
            line.addWidget(button)
            line.addWidget(hint, 1)
            self.form.addRow(line)
        self.amounts = {}
        for key, label, value, minimum in (
            ("salary", "经过起点收入", rules.get("salary", 0), 0),
            ("initialCash", "每席初始现金", rules.get("initialCash", 0), 0),
            ("bail", "离开拘留所费用", rules.get("bail", 0), 0),
            ("minimum", "拍卖起价", (rules.get("auction") or {}).get("minimum", 1), 1),
            ("step", "拍卖每次至少加价", (rules.get("auction") or {}).get("step", 1), 1),
        ):
            widget = QLineEdit(str(value))
            self.amounts[key] = (widget, label, minimum)
            self.parameter_widgets[key] = widget
        for label, widget in (
            ("环道地图", self.map), ("地图顺序", self.ring_hint), ("拘留所", self.jail),
            ("移送到拘留所的地块", self.detain), ("现金资源", self.cash),
            ("第一枚骰子", self.dice[0]), ("第二枚骰子", self.dice[1]),
            *((label, widget) for widget, label, _ in self.amounts.values()),
        ):
            self.form.addRow(label, widget)
        self.map.currentIndexChanged.connect(self._load_ring)
        self._load_ring(jail=rules.get("jailRegion"), detain=rules.get("goToJailRegion"))

    def _load_ring(self, _index=None, *, jail=None, detain=None):
        self.ring = list(self.maps.get(self.map.currentData(), ()))
        self.ring_hint.setText(f"从「{self.ring[0]}」出发，共 {len(self.ring)} 格。" if self.ring
                               else "请先选择地图。区域编号须与地图地点一致。")
        self.ring_hint.setToolTip(" → ".join(self.ring))
        _select(self.jail, self.ring[1:], jail or self.jail.currentData())
        _select(self.detain, self.ring[1:], detain or self.detain.currentData())
        self.property_button.setEnabled(bool(self.ring))

    def seat_columns(self):
        start = self.ring[0] if self.ring else None

        def pawns(player):
            return [key for key, body in self.materials.items() if body.get("materialKind") == "pawn"
                    and self.relations.get(("material", key)) == player and self.places.get(key) == start]

        return (("pawnId", "起点棋子", pawns),
                ("cashId", "现金区域", lambda _: [name for name in self.regions if name not in self.ring]))

    def _edit_properties(self):
        reserved = {self.ring[0], self.jail.currentData(), self.detain.currentData()}
        regions = [region for region in self.ring if region not in reserved]
        deeds = {region: [key for key, body in self.materials.items() if body.get("materialKind") == "site_piece"
                          and self.places.get(key) == region and self.relations.get(("material", key)) is None]
                 for region in regions}
        edited = _read_dialog(PropertyTableDialog(self.properties, regions, deeds, self))
        if edited is not None:
            self.properties = edited
            self.property_hint.setText(f"已暂存 {len(edited)} 个地块。")

    def read_rules(self):
        amounts = {key: _positive(widget.text(), label, minimum)
                   for key, (widget, label, minimum) in self.amounts.items()}
        auction = {**(self.rules.get("auction") or {}), "minimum": amounts.pop("minimum"),
                   "step": amounts.pop("step")}
        return {**self.rules, **amounts, "mapId": self.map.currentData(), "ring": self.ring,
                "jailRegion": self.jail.currentData(), "goToJailRegion": self.detain.currentData(),
                "cashKey": self.cash.currentData(), "dice": [combo.currentData() for combo in self.dice],
                "seats": self._seats(), "properties": self.properties, "auction": auction}




def _register_card_policies():
    if "estate/1" not in _EDITORS:
        from .estate_economy_fields import EconomyFields
        register_policy_editor("estate/1", "环道置业", estate_defaults, EconomyFields)
    if "match-discard/1" not in _EDITORS:
        from .match_discard_fields import MatchFields, defaults

        register_policy_editor("match-discard/1", "按颜色或牌面接牌", defaults, MatchFields)
    if "wall-play/1" not in _EDITORS:
        from .wall_fields import WallFields, defaults as wall_defaults
        register_policy_editor("wall-play/1", "牌墙摸打", wall_defaults, WallFields)
    if "trick/1" not in _EDITORS:
        from .trick_fields import TrickFields, defaults as trick_defaults
        register_policy_editor("trick/1", "轮叫与出牌", trick_defaults, TrickFields)


class TurnPolicyDialog(_FormDialog):
    def __init__(self, project, parent=None):
        _register_card_policies()
        super().__init__("轮流行动", "为一个独立开放步骤设置玩家顺序和行动方式。", parent,
                         width=660, height=560, accept="应用到工程")
        self.project = project
        self.original = turn_policy(project)
        data = self.original or {}
        self.states = turn_policy_states(project)
        self.player_list = QListWidget()
        self.player_list.setAccessibleName("玩家行动顺序")
        self.player_list.setMaximumHeight(130)
        self.steps, self.kind = _choices({}), _choices({})
        options = [(f"{flow} / {state}", (flow, state)) for flow, state in self.states]
        selected = (data.get("flowId"), data.get("stateId")) if data else (
            next(iter(self.states)) if len(self.states) == 1 else None
        )
        if data and selected not in self.states:
            options.append((f"已失效 · {selected[0]} / {selected[1]}", selected))
        _options(self.steps, [("选择开放步骤", None), *options], selected)
        old_rules = data.get("rules") or {}
        kind = old_rules.get("kind")
        kinds = [(name, key) for key, (name, _, _) in _EDITORS.items()]
        if kind and kind not in _EDITORS:
            kinds.append((f"未安装编辑器 · {kind}", kind))
        _options(self.kind, kinds, kind)
        self.tabs = QTabWidget()
        self.tabs.setMinimumHeight(250)
        self.parameters = QWidget()
        self.parameters_layout = QVBoxLayout(self.parameters)
        self.parameters_layout.setContentsMargins(0, 0, 0, 0)
        order_panel = QWidget()
        ordering = QVBoxLayout(order_panel)
        ordering.addWidget(self.player_list)
        buttons = QHBoxLayout()
        buttons.addWidget(_button("提前一位", lambda: self._reorder(-1)))
        buttons.addWidget(_button("延后一位", lambda: self._reorder(1)))
        buttons.addStretch()
        ordering.addLayout(buttons)
        ordering.addStretch()
        self.tabs.addTab(order_panel, "玩家顺序")
        self.tabs.addTab(self.parameters, "规则参数")
        if self.original:
            self.tabs.setCurrentWidget(self.parameters)
        self.form.addRow("开放步骤", self.steps)
        self.form.addRow("行动方式", self.kind)
        self.form.addRow(self.tabs)
        self.editors = {}
        self.confirm = self.buttons.button(QDialogButtonBox.StandardButton.Ok)
        if self.original is not None:
            remove = self.buttons.addButton("移除轮流行动", QDialogButtonBox.ButtonRole.ActionRole)
            remove.setAutoDefault(False)
            remove.clicked.connect(lambda: self._adopt(None))
        self.steps.currentIndexChanged.connect(self._change_steps)
        self.kind.currentIndexChanged.connect(self._change_kind)
        self._change_steps(preferred=data.get("players"))
        self._change_kind()

    def focus_parameter(self, key):
        editor = self.editors.get(self.kind.currentData())
        widget = getattr(editor, "parameter_widgets", {}).get(key)
        if widget is None:
            return
        self.tabs.setCurrentWidget(self.parameters)
        widget.setFocus()
        if isinstance(widget, QPushButton):
            widget.click()
            return
        widget.selectAll()
        # The parameter form and the dialog itself scroll independently.
        # Reveal the field in the inner viewport before positioning the outer one.
        parent = widget.parentWidget()
        while parent is not None and parent is not self:
            if isinstance(parent, QScrollArea):
                viewport = parent.viewport()
                center = widget.mapTo(viewport, widget.rect().center())
                bar = parent.verticalScrollBar()
                bar.setValue(bar.value() + center.y() - viewport.height() // 2)
            parent = parent.parentWidget()

    def _players(self):
        return [self.player_list.item(index).text() for index in range(self.player_list.count())]

    def _change_steps(self, _index=None, *, preferred=None):
        current = preferred or self._players()
        selected = self.states.get(self.steps.currentData(), ())
        players = [player for player in current if player in selected]
        players.extend(player for player in selected if player not in players)
        self.player_list.clear()
        self.player_list.addItems(players)
        if players:
            self.player_list.setCurrentRow(0)
        self._refresh_players()

    def _change_kind(self):
        if self.parameters_layout.count():
            current = self.parameters_layout.takeAt(0).widget()
            if current is not None:
                current.hide()
        kind = self.kind.currentData()
        if kind in _EDITORS and kind not in self.editors:
            _, defaults, factory = _EDITORS[kind]
            original = (self.original or {}).get("rules") or {}
            values = original if original.get("kind") == kind else defaults(self.project)
            self.editors[kind] = factory(self.project, values, self.parameters)
        editor = self.editors.get(kind)
        if editor:
            self.parameters_layout.addWidget(editor)
            editor.show()
        self._refresh_players()

    def _refresh_players(self):
        editor = self.editors.get(self.kind.currentData())
        players = self._players()
        if editor:
            editor.set_players(players)
        self.confirm.setEnabled(bool(editor and players))
        if not self.states:
            self.notice.setText("请先在「开局流程与第一步」设置可独立行动的开放步骤。")
        elif not editor:
            self.notice.setText("当前行动方式暂无可用编辑器。")
        else:
            self.notice.clear()

    def _reorder(self, offset):
        index = self.player_list.currentRow()
        target = index + offset
        if index >= 0 and 0 <= target < self.player_list.count():
            self.player_list.insertItem(target, self.player_list.takeItem(index))
            self.player_list.setCurrentRow(target)
            self._refresh_players()

    def _adopt(self, rule):
        result = apply_turn_policy(self.project, rule)
        if not result.ok:
            problem = result.diagnostics[0]
            self.notice.setText(problem.message)
            self.notice.setToolTip(str(problem))
            return
        self.value = result
        super().accept()

    def accept(self):
        if not self.confirm.isEnabled():
            return
        kind = self.kind.currentData()
        try:
            rules = self.editors[kind].read_rules()
        except ValueError as error:
            self.notice.setText(str(error))
            self.tabs.setCurrentWidget(self.parameters)
            return
        flow, state = self.steps.currentData()
        self._adopt({**(self.original or {}), "version": KIND, "flowId": flow, "stateId": state,
                     "players": self._players(), "rules": {**rules, "kind": kind}})


def show_turn_policy_editor(window, section=None, *, parameter_id=None):
    project = window.applied
    if project is None or not supported(project):
        window._set_status("请先新建或打开双 0.2.12 工程。", error=True)
        return False
    dialog = TurnPolicyDialog(project, window)
    if parameter_id:
        QTimer.singleShot(0, dialog, lambda: dialog.focus_parameter(parameter_id))
    result = _read_dialog(dialog)
    if result is None or not result.detail["changed"]:
        return False
    if window.applied is not project:
        window._set_status("工程已变化，请重新打开轮流行动配置。", error=True)
        return False
    window._adopt_agent(result.package)
    window._set_status("轮流行动已应用到草稿。请保存并重新编译开局。")
    return True
