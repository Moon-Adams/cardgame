"""Configure private tile hands, public river areas, and a divided wall in Qt."""

import re

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QCheckBox, QLineEdit, QPlainTextEdit, QTableWidget, QTableWidgetItem

from rules_v1.query.tile_score import HAN, LIMITS
from rules_v1.runtime.wall_policy import KIND

from .host_fields_dialog import _choices
from .pattern_dialog import _FormDialog, _label, _read_dialog, _spin
from .turn_policy_dialog import PolicyFields, _button, _positive, _select
from .turn_policy_rules import card_policy_defaults


_NUMBERS = (
    ("handSize", "每席起手数", 13, 1),
    ("replacementCount", "王牌补牌数", 4, 0),
    ("indicatorPairs", "表里指示牌对数", 5, 1),
    ("copiesPerTile", "每种牌张数", 4, 1),
    ("initialPoints", "每席初始点数", 25000, 0),
)
_HONORS = list("东南西北白发中")
_YAKU = (*HAN, *LIMITS)


def defaults(project):
    rules = card_policy_defaults(project, KIND)
    rules.pop("discard")
    rules.update({key: value for key, _, value, _ in _NUMBERS})
    return dict(rules, deadWall=None, indicatorRegion=None, tileSuitField=None,
                tileRankField=None, sequenceSuits=[], yakuDeclarations=[])


class WallYakuDialog(_FormDialog):
    def __init__(self, selected, han, parent):
        super().__init__("麻将役与番数", "勾选本桌采用的役。普通役填写门清番数，役满每项计一倍。",
                         parent, width=510, height=470, accept="暂存役与番数")
        table = QTableWidget(len(_YAKU), 2)
        table.setAccessibleName("役与番数")
        table.setHorizontalHeaderLabels(["启用的役", "门清番数"])
        table.setMinimumHeight(230)
        table.setColumnWidth(0, 200)
        self.rows = {}
        for row, name in enumerate(_YAKU):
            item = QTableWidgetItem(name)
            item.setFlags((item.flags() & ~Qt.ItemFlag.ItemIsEditable) | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked if name in selected else Qt.CheckState.Unchecked)
            table.setItem(row, 0, item)
            spin = None
            if name in HAN:
                spin = _spin(1, 13, han[name])
                spin.setAccessibleName(f"{name}番数")
                table.setCellWidget(row, 1, spin)
            else:
                label = QTableWidgetItem("役满")
                label.setFlags(label.flags() & ~Qt.ItemFlag.ItemIsEditable)
                table.setItem(row, 1, label)
            self.rows[name] = item, spin
        self.form.addRow(table)

    def accept(self):
        enabled = [name for name, (item, _) in self.rows.items() if item.checkState() == Qt.CheckState.Checked]
        if not enabled:
            self.notice.setText("请至少选一种役。")
            return
        self.value = enabled, {name: spin.value() for name, (_, spin) in self.rows.items() if spin is not None}
        super().accept()


class WallFields(PolicyFields):
    def __init__(self, project, rules, parent):
        super().__init__(project, rules, parent)
        tile_fields = sorted({field for definition in self.definitions.values()
                              if (body := definition.get("body") or {}).get("materialKind") == "card"
                              for field in body.get("cardAttributes", {})})
        choices = (
            ("deck", "活牌墙", self.regions), ("deadWall", "未揭示王牌区", self.regions),
            ("indicatorRegion", "公开指示牌区", self.regions),
            ("tileSuitField", "花色属性", tile_fields), ("tileRankField", "牌面属性", tile_fields),
        )
        self.selectors = {}
        for key, label, items in choices:
            selector = _choices({})
            _select(selector, items, rules.get(key))
            selector.setAccessibleName(label)
            self.selectors[key] = selector
            self.form.addRow(label, selector)
        self.numbers = {}
        for key, label, default, minimum in _NUMBERS:
            field = QLineEdit(str(rules.get(key, default)))
            field.setAccessibleName(label)
            self.numbers[key] = (field, label, minimum)
            self.parameter_widgets[key] = field
            self.form.addRow(label, field)
        self.sequence = QLineEdit("，".join(rules.get("sequenceSuits", [])))
        self.sequence.setPlaceholderText("花色以逗号分隔，例如 万，筒，索")
        self.sequence.setAccessibleName("可组成顺子的花色")
        self.form.addRow("可组成顺子的花色", self.sequence)
        self.yaku = QPlainTextEdit("\n".join(rules.get("yakuDeclarations", [])))
        self.yaku.setPlaceholderText("每行填写一项役声明")
        self.yaku.setAccessibleName("役声明")
        self.yaku.setMaximumHeight(110)
        self.form.addRow("役声明", self.yaku)
        self._setup_settlement(rules)
        self.seat_button.setText("编辑各席手牌、牌河和副露区…")
        self.form.addRow(self.seat_button)
        self.form.addRow(self.seat_hint)

    def _setup_settlement(self, rules):
        settlement = rules.get("settlement") or {}
        self.settlement = QCheckBox("启用四席计分与场次推进")
        self.settlement.setChecked(bool(settlement))
        self.target = _spin(1, 1000000, settlement.get("target", 30000))
        self.target.setAccessibleName("终场目标点")
        self.deposit = _spin(1, 1000000, settlement.get("deposit", 1000))
        self.deposit.setAccessibleName("立直棒点数")
        self.parameter_widgets.update(target=self.target, deposit=self.deposit)
        self.honors = QLineEdit("，".join(settlement.get("honors", _HONORS)))
        self.honors.setAccessibleName("字牌顺序")
        self.honors.setToolTip("以逗号分隔，依次填写东、南、西、北、白、发、中的对应牌面。")
        self.han = {**HAN, **settlement.get("han", {})}
        self.scoring_yaku = list(rules.get("yakuDeclarations", [])) if settlement else None
        self.yaku_button = _button("编辑役与番数…", self._edit_yaku)
        self.yaku_summary = _label()
        self.form.addRow(self.settlement)
        self.form.addRow("终场目标点", self.target)
        self.form.addRow("立直棒点数", self.deposit)
        self.form.addRow("字牌顺序（四风、三元）", self.honors)
        self.form.addRow(self.yaku_button, self.yaku_summary)
        self.settlement.toggled.connect(self._show_settlement)
        self._show_settlement(self.settlement.isChecked())

    def _show_settlement(self, enabled):
        self.form.setRowVisible(self.yaku, not enabled)
        for field in (self.target, self.deposit, self.honors, self.yaku_button):
            self.form.setRowVisible(field, enabled)
        if enabled and self.scoring_yaku is None:
            known = [name for name in self._declared_yaku() if name in _YAKU]
            self.scoring_yaku = known or list(_YAKU)
        if enabled:
            self.yaku_summary.setText(f"采用 {len(self.scoring_yaku)} 项役")

    def _edit_yaku(self):
        value = _read_dialog(WallYakuDialog(self.scoring_yaku, self.han, self))
        if value is not None:
            self.scoring_yaku, self.han = value
            self.yaku_summary.setText(f"采用 {len(self.scoring_yaku)} 项役")

    def _declared_yaku(self):
        return [line.strip() for line in self.yaku.toPlainText().splitlines() if line.strip()]

    def seat_columns(self):
        return (
            ("handId", "手牌区", lambda player: [
                region for region in self.regions if self.relations.get(("region", region)) == player
            ]),
            ("riverId", "公开牌河", lambda _: self.regions),
            ("meldId", "公开副露区", lambda _: self.regions),
        )

    def read_rules(self):
        choices = {key: selector.currentData() for key, selector in self.selectors.items()}
        numbers = {key: _positive(field.text(), label, minimum)
                   for key, (field, label, minimum) in self.numbers.items()}
        sequence = [item.strip() for item in re.split("[，,]", self.sequence.text()) if item.strip()]
        rules = dict(self.rules, **choices, **numbers, seats=self._seats(), sequenceSuits=sequence)
        if self.settlement.isChecked():
            honors = [item.strip() for item in re.split("[，,]", self.honors.text()) if item.strip()]
            rules.update(settlement=dict(target=self.target.value(), deposit=self.deposit.value(),
                                         honors=honors, han=dict(self.han)),
                         yakuDeclarations=list(self.scoring_yaku))
        else:
            rules.pop("settlement", None)
            rules["yakuDeclarations"] = self._declared_yaku()
        return rules
