"""Native author controls for optional ring expenses, assets and chance cards."""
from copy import deepcopy

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QHBoxLayout, QLineEdit, QListWidget, QListWidgetItem,
    QTableWidget, QTableWidgetItem,
)

from .host_fields_dialog import _choices, _number, _options
from .pattern_dialog import _FormDialog, _label, _read_dialog
from .turn_policy_dialog import EstatePolicyFields, _button, _positive, _select


_EFFECTS = [("增减现金", "cash"), ("前进到起点", "start"), ("直接拘留", "detain"), ("前进到下一同组地产", "next")]


class EconomyDialog(_FormDialog):
    def __init__(self, economy, regions, groups, parent):
        super().__init__("经济与机会", "填写税额和赎回费用。机会事项可改变现金、移动棋子或送入拘留所。",
                         parent, width=735, height=610, accept="暂存经济规则")
        self.regions, self.groups = regions, groups
        self.fee = QLineEdit(str(economy["mortgageFee"]))
        self.form.addRow("赎回附加费", self.fee)
        self.fee.setFocus()
        self.fee.selectAll()

        self.taxes = QTableWidget(0, 2)
        self.taxes.setHorizontalHeaderLabels(["收费区域", "金额"])
        self.taxes.setColumnWidth(0, 180)
        self.taxes.setAccessibleName("收费区域与金额")
        self.taxes.setMinimumHeight(94)
        self.form.addRow("收费格", self.taxes)
        self._buttons(self.taxes, "收费格", lambda: self._add_tax({}))
        for row in economy["taxes"]:
            self._add_tax(row)

        self.chance = QListWidget()
        self.chance.setAccessibleName("机会格")
        self.chance.setMaximumHeight(115)
        selected = economy["chanceRegions"]
        for location in dict.fromkeys([*regions, *selected]):
            title = location if location in regions else f"已失效 · {location}"
            item = QListWidgetItem(title)
            item.setData(Qt.ItemDataRole.UserRole, location)
            item.setCheckState(Qt.CheckState.Checked if location in selected else Qt.CheckState.Unchecked)
            self.chance.addItem(item)
        self.form.addRow("机会格", self.chance)

        self.cards = QTableWidget(0, 4)
        self.cards.setHorizontalHeaderLabels(["事项名称", "效果", "现金增减", "目标地产组"])
        self.cards.setAccessibleName("机会事项")
        self.cards.setMinimumHeight(122)
        for i, width in enumerate((126, 158, 70, 102)):
            self.cards.setColumnWidth(i, width)
        self.form.addRow("机会事项", self.cards)
        self._buttons(self.cards, "机会事项", lambda: self._add_card({}))
        for row in economy["cards"]:
            self._add_card(row)

    def _buttons(self, table, noun, add):
        line = QHBoxLayout()
        line.addWidget(_button(f"添加{noun}", add))
        line.addWidget(_button("移除所选行", lambda: self._remove(table)))
        line.addStretch(1)
        self.form.addRow(line)

    @staticmethod
    def _remove(table):
        if table.currentRow() >= 0:
            table.removeRow(table.currentRow())

    def _add_tax(self, row):
        index = self.taxes.rowCount()
        self.taxes.insertRow(index)
        location = _choices({})
        _select(location, self.regions, row.get("regionId"))
        self.taxes.setCellWidget(index, 0, location)
        self.taxes.setItem(index, 1, QTableWidgetItem(str(row.get("amount", ""))))
        self.taxes.setCurrentCell(index, 1)

    def _add_card(self, row):
        index = self.cards.rowCount()
        self.cards.insertRow(index)
        self.cards.setItem(index, 0, QTableWidgetItem(row.get("label", "")))
        effect, group = _choices({}), _choices({})
        _options(effect, _EFFECTS, row.get("effect", "cash"))
        _select(group, self.groups, row.get("group"))
        amount = QLineEdit(str(row.get("amount", "")))
        amount.setAccessibleName("机会现金增减")
        group.setAccessibleName("机会目标地产组")

        def update():
            amount.setEnabled(effect.currentData() == "cash")
            group.setEnabled(effect.currentData() == "next")

        effect.currentIndexChanged.connect(update)
        update()
        for column, widget in enumerate((effect, amount, group), 1):
            self.cards.setCellWidget(index, column, widget)
        self.cards.setCurrentCell(index, 0)

    def _read_taxes(self, chance):
        used = set(chance)
        rows = []
        for i in range(self.taxes.rowCount()):
            location = self.taxes.cellWidget(i, 0).currentData()
            if location not in self.regions or location in used:
                self.taxes.setCurrentCell(i, 0)
                raise ValueError(f"第 {i + 1} 个收费格与现有地块冲突，或区域已失效。")
            try:
                amount = _positive(self.taxes.item(i, 1).text(), "税额", 1)
            except ValueError:
                self.taxes.setCurrentCell(i, 1)
                raise
            used.add(location)
            rows.append(dict(regionId=location, amount=amount))
        return rows

    def _read_cards(self):
        rows = []
        for i in range(self.cards.rowCount()):
            label = self.cards.item(i, 0).text().strip()
            effect = self.cards.cellWidget(i, 1).currentData()
            result = dict(label=label, effect=effect)
            if not label:
                self.cards.setCurrentCell(i, 0)
                raise ValueError(f"请填写第 {i + 1} 条机会事项的名称。")
            if effect == "cash":
                try:
                    result["amount"] = _number(self.cards.cellWidget(i, 2).text(), "现金增减")
                except ValueError:
                    self.cards.setCurrentCell(i, 2)
                    raise
            elif effect == "next":
                group = self.cards.cellWidget(i, 3).currentData()
                if group not in self.groups:
                    self.cards.setCurrentCell(i, 3)
                    raise ValueError(f"请选择第 {i + 1} 条机会事项的目标地产组。")
                result["group"] = group
            rows.append(result)
        return rows

    def accept(self):
        try:
            fee = _positive(self.fee.text(), "赎回附加费")
            chance = [item.data(Qt.ItemDataRole.UserRole) for i in range(self.chance.count())
                      if (item := self.chance.item(i)).checkState() == Qt.CheckState.Checked]
            if set(chance) - set(self.regions):
                raise ValueError("请取消勾选已失效的机会格。")
            taxes = self._read_taxes(chance)
            cards = self._read_cards()
            if chance and not cards:
                raise ValueError("设置机会格后，至少添加一条机会事项。")
        except ValueError as error:
            self.notice.setText(str(error))
            return
        self.value = dict(mortgageFee=fee, taxes=taxes, chanceRegions=chance, cards=cards)
        super().accept()


class EconomyFields(EstatePolicyFields):
    def __init__(self, project, rules, parent):
        super().__init__(project, rules, parent)
        self.economy = deepcopy(rules.get("economy", dict(mortgageFee=0, taxes=[], chanceRegions=[], cards=[])))
        self.economy_enabled = QCheckBox("启用经济结算")
        self.economy_enabled.setChecked("economy" in rules)
        self.economy_button = _button("编辑税费与机会…", self._edit_economy)
        self.economy_hint = _label()
        self.parameter_widgets["mortgageFee"] = self.economy_button
        self.economy_enabled.toggled.connect(self._refresh_economy)
        self.form.addRow(self.economy_enabled)
        row = QHBoxLayout()
        row.addWidget(self.economy_button)
        row.addWidget(self.economy_hint, 1)
        self.form.addRow(row)
        self._refresh_economy()

    def _refresh_economy(self):
        enabled = self.economy_enabled.isChecked()
        self.economy_button.setEnabled(enabled)
        self.economy_hint.setText(
            f"{len(self.economy['taxes'])} 个收费格 · {len(self.economy['chanceRegions'])} 个机会格"
            if enabled else "仅使用基本回合")

    def _edit_economy(self):
        excluded = {self.jail.currentData(), self.detain.currentData(),
                    *(row["regionId"] for row in self.properties)}
        allowed = [key for key in self.ring[1:] if key not in excluded and key in self.regions]
        groups = list(dict.fromkeys(row["group"] for row in self.properties if row.get("group")))
        draft = _read_dialog(EconomyDialog(self.economy, allowed, groups, self))
        if draft is not None:
            self.economy = draft
            self._refresh_economy()

    def read_rules(self):
        rules = super().read_rules()
        if self.economy_enabled.isChecked():
            rules["economy"] = deepcopy(self.economy)
        else:
            rules.pop("economy", None)
        return rules

