"""Use authored card properties rather than embedding a particular card set."""
from PySide6.QtWidgets import QCheckBox, QLineEdit

from .host_fields_dialog import _choices
from .turn_policy_dialog import CardPolicyFields, _positive, _select
from .turn_policy_rules import card_policy_defaults

FIELDS = {
    "colorField": ("颜色属性", "enum"), "rankField": ("数字或符号", "enum"),
    "firstField": ("能作起始牌", "bool"), "wildField": ("能指定颜色", "bool"),
    "restrictedField": ("缺当前色才可出", "bool"),
}


def defaults(project):
    return dict(card_policy_defaults(project, "match-discard/1"), colors=[])


class MatchFields(CardPolicyFields):
    def __init__(self, project, rules, parent):
        super().__init__(project, rules, parent)
        attributes = [row["body"].get("cardAttributes", {}) for row in self.definitions.values()
                      if (row.get("body") or {}).get("materialKind") == "card"]
        self.fields = {}
        for key, (label, kind) in FIELDS.items():
            combo = _choices({})
            names = sorted({k for attrs in attributes for k, decl in attrs.items() if decl.get("type") == kind})
            _select(combo, names, rules.get(key))
            self.fields[key] = combo
            self.form.addRow(label, combo)
        self.colors = QLineEdit("、".join(rules.get("colors", [])))
        self.colors.setPlaceholderText("可指定的颜色，用顿号隔开")
        self.form.addRow("可指定的颜色", self.colors)
        effects = rules.get("effects") or {}
        self.scoring = QCheckBox("启用特殊牌、报一与多局计分")
        self.scoring.setChecked(bool(effects))
        self.form.addRow(self.scoring)
        self.effects, self.amounts = {}, {}
        for key, label, default in (("targetScore", "获胜分数", 200), ("penaltyLimit", "每次最多罚抽", 4),
                                    ("reportPenalty", "漏报罚抽", 2)):
            edit = QLineEdit(str(effects.get(key, default)))
            self.amounts[key] = (edit, label)
            self.parameter_widgets[key] = edit
            self.form.addRow(label, edit)
            self.scoring.toggled.connect(edit.setEnabled)
            edit.setEnabled(bool(effects))
        for key, label, kind in (("draw", "加抽", "integer"), ("skip", "跳过", "bool"),
                                 ("reverse", "反向", "bool"), ("points", "牌分", "integer")):
            combo = _choices({})
            names = sorted({k for attrs in attributes for k, decl in attrs.items() if decl.get("type") == kind})
            _select(combo, names, effects.get(key, label))
            self.effects[key] = combo
            self.form.addRow(label + "属性", combo)
            self.scoring.toggled.connect(combo.setEnabled)
            combo.setEnabled(bool(effects))

    def read_rules(self):
        out = super().read_rules()
        out.update({key: widget.currentData() for key, widget in self.fields.items()})
        out["colors"] = [c.strip() for c in self.colors.text().replace("，", "、").replace(",", "、").split("、")
                         if c.strip()]
        if self.scoring.isChecked():
            out["effects"] = {key: _positive(edit.text(), label, 1)
                              for key, (edit, label) in self.amounts.items()}
            out["effects"].update({key: combo.currentData() for key, combo in self.effects.items()})
        else:
            out.pop("effects", None)
        return out
