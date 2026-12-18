"""Qt form for a card-play result event and its ordered seats."""

import re

from PySide6.QtWidgets import QDialogButtonBox, QInputDialog, QLineEdit, QSpinBox

from rules_v1.compiler.penalty_rules import SHORTAGES, card_field_options, eligible_events

from .host_fields_dialog import _choices, _options
from .host_lifecycle_dialog import _read_id
from .host_rules import supported
from .pattern_dialog import _FormDialog, _Rows, _read_dialog
from .penalty_rules import PenaltyEdit, apply_penalty_rule, penalty_rules
from .rules_locations import _definitions_by_id
from .rules_spatial import region_ids


_TITLE = "出牌规则"
_FIELDS = {
    "colorField": "分类属性", "rankField": "比较属性", "penaltyField": "张数属性",
    "wildField": "万用牌标记（可选）",
}


def _select(combo, choices, current=None, placeholder="请选择"):
    options = [(placeholder, None), *choices]
    if current is not None and not any(current == value for _, value in options):
        options.append((f"已失效 · {current}", current))
    _options(combo, options, current)


def _seat_label(row):
    return f"{row['playerId']} · {row['stateId']} · {row['handId']}"


class PenaltyRuleDialog(_FormDialog):
    def __init__(self, project, row=None, parent=None, section=None):
        super().__init__(_TITLE, "选择出牌事件和出牌区。按需设置与上一张牌的比较条件、抽牌和轮转。",
                         parent, width=555, height=535, accept="应用到工程")
        self.project, self.row = project, row
        data = row or {}
        doc = project["document"]
        events = eligible_events(doc)
        used = {other.get("eventId") for other in penalty_rules(project) if other["id"] != data.get("id")}
        occupied = {
            (event["flowId"], event["binding"]["state"])
            for identifier, (event, _) in events.items() if identifier in used
        }
        self.events = {key: (event, seats) for key, (event, seats) in events.items()
                       if (event["flowId"], event["binding"]["state"]) not in occupied}
        self.identifier = QLineEdit(data.get("id", ""))
        self.identifier.setReadOnly(row is not None)
        self.event, self.deck, self.discard = (_choices({}) for _ in range(3))
        _select(self.event, [(f"{event['flowId']} · {event['binding']['state']} · {key}", key)
                             for key, (event, _) in self.events.items()], data.get("eventId"), "选择出牌事件")
        regions = [(key, key) for key in region_ids(project)]
        _select(self.deck, regions, data.get("deck"), "选择抽牌堆")
        _select(self.discard, regions, data.get("discard"), "选择弃牌区")
        self.seats = _Rows("出牌席序", data.get("seats", ()), _seat_label, self._choose_seat, ordered=True)
        field_doc = dict(doc, definitions=list(_definitions_by_id(doc, project).values()))
        self.available_fields = card_field_options(field_doc)
        self.fields = {key: _choices({}) for key in _FIELDS}
        for key, combo in self.fields.items():
            _select(combo, [(field, field) for field in sorted(self.available_fields[key])],
                    data.get(key), "不使用")
        self.colors = QLineEdit("，".join(data.get("colors", ())))
        self.colors.setPlaceholderText("例如：红，蓝")
        self.color_input = QLineEdit(data.get("colorInput") or "chosenColor")
        self.shortage = _choices(SHORTAGES)
        self.shortage.setCurrentIndex(max(0, self.shortage.findData(data.get("shortage", "reject"))))
        self.section = _choices({"order": "出牌顺序", "match": "出牌条件", "draw": "抽牌与跳过"})
        self.section.setCurrentIndex(max(0, self.section.findData(section or "order")))
        self.mode = _choices({"any": "任一属性相同", "all": "所有属性相同"})
        self.mode.setCurrentIndex(self.mode.findData(data.get("matchMode", "any")))
        self.fixed = QSpinBox()
        self.fixed.setRange(0, 100)
        self.fixed.setSpecialValueText("不抽牌")
        self.fixed.setValue(data.get("fixedDraw", 0))
        self.skip = _choices({"never": "正常轮转", "draw": "抽牌后跳过下一席", "always": "总是跳过下一席"})
        self.skip.setCurrentIndex(self.skip.findData(data.get("skipMode", "draw" if row else "never")))
        self.sections = {}
        for group, label, widget in (
            (None, "规则编号", self.identifier), (None, "出牌事件", self.event),
            (None, "出牌区", self.discard), (None, "设置", self.section),
            ("order", "行动顺序", self.seats),
            ("match", "比较方式", self.mode),
            *(("match", _FIELDS[k], self.fields[k]) for k in ("colorField", "rankField", "wildField")),
            ("match", "允许的分类（逗号分隔）", self.colors), ("match", "替代值输入字段", self.color_input),
            ("draw", "按牌面属性抽牌", self.fields["penaltyField"]),
            ("draw", "下一席固定抽取", self.fixed), ("draw", "抽牌堆", self.deck),
            ("draw", "牌堆不足时", self.shortage), ("draw", "行动顺序", self.skip),
        ):
            widget.setAccessibleName(label)
            self.form.addRow(label, widget)
            if group:
                self.sections[widget] = group
        if row is not None:
            remove = self.buttons.addButton("移除本规则", QDialogButtonBox.ButtonRole.ActionRole)
            remove.setAutoDefault(False)
            remove.clicked.connect(lambda: self._apply(None))
        self.confirm = self.buttons.button(QDialogButtonBox.StandardButton.Ok)
        for combo in (self.section, *self.fields.values()):
            combo.currentIndexChanged.connect(self._refresh_sections)
        self.fixed.valueChanged.connect(self._refresh_sections)
        self.event.currentIndexChanged.connect(self._event_changed)
        self._event_changed(load_existing=row is not None)
        self._refresh_sections()

    def _available_seats(self):
        return {
            state: {key: row[key] for key in ("playerId", "stateId", "handId")}
            for state, row in self.events.get(self.event.currentData(), (None, {}))[1].items()
        }

    def _event_changed(self, _index=None, *, load_existing=False):
        seats = self._available_seats()
        if not load_existing:
            self.seats.rows = list(seats.values())
            self.seats.refresh()
        self.seats.setEnabled(bool(seats))
        self.confirm.setEnabled(len(seats) >= 2)
        if not self.events:
            self.notice.setText("请先在开局步骤中设置每席的选牌状态，并为该状态添加空结果事件。")
        elif not seats:
            self.notice.setText("请选择要设置的出牌事件。")
        elif len(seats) < 2:
            self.notice.setText("请为至少两席分别设置选牌状态。")
        else:
            self.notice.clear()

    def _refresh_sections(self):
        group = self.section.currentData()
        color = bool(self.fields["colorField"].currentData())
        attribute = bool(self.fields["penaltyField"].currentData())
        draw = attribute or self.fixed.value() > 0
        visible = {self.colors: color, self.fields["wildField"]: color,
                   self.color_input: color and bool(self.fields["wildField"].currentData()),
                   self.fixed: not attribute, self.deck: draw, self.shortage: draw,
                   self.mode: color and bool(self.fields["rankField"].currentData())}
        for widget, section in self.sections.items():
            self.form.setRowVisible(widget, group == section and visible.get(widget, True))
        self.skip.model().item(self.skip.findData("draw")).setEnabled(draw)
        if not draw and self.skip.currentData() == "draw":
            self.skip.setCurrentIndex(0)

    def _choose_seat(self, current):
        state = current.get("stateId") if current else None
        used = {row["stateId"] for row in self.seats.rows} - {state}
        options = {_seat_label(row): row for key, row in self._available_seats().items() if key not in used}
        if not options:
            self.notice.setText("当前流程的可用席位已全部加入。可以调整席序或移除席位。")
            return None
        labels = list(options)
        previous = _seat_label(current) if current else None
        selected, ok = QInputDialog.getItem(self, "选择行动席", "玩家 · 实状态 · 手牌区",
                                            labels, labels.index(previous) if previous in labels else 0, False)
        return options[selected] if ok else None

    def _apply(self, value):
        identifier = self.row["id"] if self.row is not None else value["id"]
        outcome = apply_penalty_rule(self.project, PenaltyEdit(identifier, value, create=self.row is None))
        if not outcome.ok:
            self.notice.setText(str(outcome.diagnostics[0]))
            return
        self.value = outcome
        super().accept()

    def accept(self):
        if not self.confirm.isEnabled():
            return
        try:
            identifier = _read_id(self.identifier.text(), "规则编号")
            fields = {key: combo.currentData() for key, combo in self.fields.items()}
            if not fields["colorField"]:
                fields["wildField"] = None
            color_input = _read_id(self.color_input.text(), "改色输入字段") if fields["wildField"] else None
        except ValueError as error:
            self.notice.setText(str(error))
            return
        colors = [part.strip() for part in re.split("[,，]", self.colors.text()) if part.strip()]
        fixed = 0 if fields["penaltyField"] else self.fixed.value()
        draw = bool(fields["penaltyField"] or fixed)
        mode, skip = self.mode.currentData(), self.skip.currentData()
        rule = dict(id=identifier, eventId=self.event.currentData(),
                    deck=self.deck.currentData() if draw else None,
                    discard=self.discard.currentData(), seats=self.seats.rows,
                    colors=colors if fields["colorField"] else [],
                    colorInput=color_input, shortage=self.shortage.currentData() if draw else "reject", **fields)
        if (not all(fields[k] for k in ("colorField", "rankField", "penaltyField"))
                or mode != "any" or skip != "draw" or "playOptionsVersion" in (self.row or {})):
            rule.update(playOptionsVersion=2, matchMode=mode, skipMode=skip, fixedDraw=fixed)
        self._apply(rule)


def show_penalty_editor(window, section=None) -> bool:
    project = window.applied
    if not project or not supported(project):
        window._set_status("请新建或打开双 0.2.12 工程。", error=True)
        return False
    row = None
    rules = penalty_rules(project)
    if rules:
        choices = ["新增出牌规则", *(f"编辑 {rule['id']}" for rule in rules)]
        selection, ok = QInputDialog.getItem(window, _TITLE, "选择出牌规则", choices, 1, False)
        if not ok:
            return False
        index = choices.index(selection)
        if index:
            row = rules[index - 1]
    result = _read_dialog(PenaltyRuleDialog(project, row, window, section))
    if result is None or not result.detail["changed"]:
        return False
    if window.applied is not project:
        window._set_status("工程已经变化，请重新打开出牌。", error=True)
        return False
    window._adopt_agent(result.package)
    window._set_status("出牌规则已应用。保存后可重新编译开局。")
    return True
