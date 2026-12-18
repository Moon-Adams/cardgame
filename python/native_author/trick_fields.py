"""Configure bidding, explanations, reserve and scoring in Qt."""
from copy import deepcopy

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QCheckBox, QLineEdit, QPushButton, QSpinBox, QTableWidget, QTableWidgetItem

from rules_v1.compiler.pattern_config import DICTIONARY_KIND

from .host_fields_dialog import _choices
from .pattern_dialog import _FormDialog, _read_dialog
from .turn_policy_dialog import CardPolicyFields, _positive, _select
from .turn_policy_rules import card_policy_defaults


def defaults(project):
    return dict(card_policy_defaults(project, "trick/1"),
                reserveSize=1, minBid=1, maxBid=3, dictionaryId=None)


class PatternOptions(_FormDialog):
    def __init__(self, patterns, runs, factors, parent):
        super().__init__("牌型核心与加倍", "连续核心填前置连续组数，0 使用字典原规则。"
                         "倍率为 1 时不加倍，阵营记分启用后生效。",
                         parent, width=600, height=520, accept="应用牌型参数")
        self.patterns = patterns
        self.table = QTableWidget(len(patterns), 3)
        self.table.setHorizontalHeaderLabels(["牌型", "连续核心组数", "出牌倍率"])
        self.table.setColumnWidth(0, 185)
        self.table.setMinimumHeight(255)
        self.form.addRow(self.table)
        for i, row in enumerate(patterns):
            key = row["id"]
            name = QTableWidgetItem(key)
            name.setFlags(name.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self.table.setItem(i, 0, name)
            groups = row.get("groups", ())
            pack = row.get("distinctGroups") and not row.get("groupKeysConsecutive") and len(groups) > 2
            count = self._number(0, max(2, len(groups) - 1), runs.get(key, 0), f"{key}的连续核心组数")
            count.setEnabled(bool(pack))
            self.table.setCellWidget(i, 1, count)
            factor = QLineEdit(str(factors.get(key, 1)), self)
            factor.setAccessibleName(f"{key}的出牌倍率")
            self.table.setCellWidget(i, 2, factor)

    def _number(self, minimum, maximum, value, name):
        widget = QSpinBox(self)
        widget.setRange(minimum, maximum)
        widget.setValue(value)
        widget.setAccessibleName(name)
        return widget

    def accept(self):
        runs, factors = {}, {}
        for i, row in enumerate(self.patterns):
            count = self.table.cellWidget(i, 1).value()
            try:
                factor = _positive(self.table.cellWidget(i, 2).text(), f"{row['id']}的出牌倍率", 1)
            except ValueError as error:
                self.table.setCurrentCell(i, 2)
                self.notice.setText(str(error))
                return
            if count:
                runs[row["id"]] = count
            if factor != 1:
                factors[row["id"]] = factor
        self.value = runs, factors
        super().accept()


class TrickFields(CardPolicyFields):
    def __init__(self, project, rules, parent):
        super().__init__(project, rules, parent)
        self.form.labelForField(self.deck).setText("牌堆与底牌区")
        self.form.labelForField(self.discard).setText("公开出牌区")
        self.dictionary, self.core = _choices({}), _choices({})
        self.dictionaries = {row["id"]: row for row in project["document"].get("patterns") or ()
                             if row.get("kind") == DICTIONARY_KIND}
        _select(self.dictionary, self.dictionaries, rules.get("dictionaryId"))
        self.form.addRow("牌型字典", self.dictionary)
        self.form.addRow("玩家声明核心的字段", self.core)
        self.dictionary.currentIndexChanged.connect(self._update_core_fields)
        self._update_core_fields(preferred=rules.get("coreField"))
        self.roles = {}
        for field, label in (("soloLabel", "独队身份名称"), ("teamLabel", "同队身份名称")):
            widget = QLineEdit(rules.get(field) or "")
            widget.setMaxLength(40)
            self.roles[field] = widget
            self.form.addRow(label, widget)
        self.numbers = {}
        for field, label, default in (
            ("reserveSize", "底牌张数", 1),
            ("minBid", "最低有效叫分", 1),
            ("maxBid", "满分", 3),
        ):
            widget = QLineEdit(str(rules.get(field, default)))
            self.numbers[field] = widget, label
            self.parameter_widgets[field] = widget
            self.form.addRow(label, widget)

        score = rules.get("scoring") or {}
        self.core_runs = deepcopy(rules.get("coreRuns", {}))
        self.factors = deepcopy(score.get("patternFactors", {}))
        self.scored = QCheckBox("按叫分、牌型及春天结算两队分数")
        self.scored.setChecked(bool(score))
        self.form.addRow(self.scored)
        self.score_numbers = {}
        for field, label, default in (("cap", "总倍率上限", 16), ("springFactor", "春天倍率", 2),
                                      ("counterSpringFactor", "反春倍率", 2)):
            widget = QLineEdit(str(score.get(field, default)))
            widget.setEnabled(self.scored.isChecked())
            self.scored.toggled.connect(widget.setEnabled)
            self.score_numbers[field] = widget, label
            self.parameter_widgets[field] = widget
            self.form.addRow(label, widget)
        self.pattern_options = QPushButton("编辑各牌型的连续核心与倍率…")
        self.pattern_options.setAutoDefault(False)
        self.pattern_options.setEnabled(self.dictionary.currentData() in self.dictionaries)
        self.dictionary.currentIndexChanged.connect(lambda: self.pattern_options.setEnabled(
            self.dictionary.currentData() in self.dictionaries))
        self.pattern_options.clicked.connect(self._edit_pattern_options)
        self.form.addRow(self.pattern_options)

    def _update_core_fields(self, _index=None, *, preferred=None):
        dictionary = self.dictionaries.get(self.dictionary.currentData(), {})
        _select(self.core, dictionary.get("fieldOrders", {}), preferred or self.core.currentData(),
                blank="由字典自动判定")

    def _edit_pattern_options(self):
        patterns = self.dictionaries[self.dictionary.currentData()]["definitions"]
        edited = _read_dialog(PatternOptions(patterns, self.core_runs, self.factors, self))
        if edited is not None:
            self.core_runs, self.factors = edited

    def read_rules(self):
        rules = super().read_rules()
        rules.update({field: _positive(widget.text(), label, 1)
                      for field, (widget, label) in self.numbers.items()})
        rules.update({field: widget.text().strip() for field, widget in self.roles.items()})
        rules["dictionaryId"] = self.dictionary.currentData()
        for key, value in (("coreField", self.core.currentData()), ("coreRuns", self.core_runs)):
            if value:
                rules[key] = value
            else:
                rules.pop(key, None)
        if self.scored.isChecked():
            rules["scoring"] = {field: _positive(widget.text(), label, 1)
                                for field, (widget, label) in self.score_numbers.items()}
            rules["scoring"]["patternFactors"] = self.factors.copy()
        else:
            rules.pop("scoring", None)
        return rules
