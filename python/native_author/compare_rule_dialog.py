"""Native comparison rule forms for locked bids, plays, passes and team scoring."""

from PySide6.QtWidgets import QCheckBox, QDialogButtonBox, QInputDialog, QLineEdit

from rules_v1.compiler.compare_rules import OPERATIONS, TIES, WINNERS, input_options, patterns, result_events, score_fields
from rules_v1.compiler.host_fields import FieldError, compile_fields

from .branch_dialog import _select
from .compare_rules import CompareRuleEdit, apply_compare_rule, compare_rules
from .host_fields_dialog import _choices, _number
from .host_lifecycle_dialog import _read_id
from .host_rules import supported
from .pattern_dialog import _FormDialog, _Rows, _label, _read_dialog
from .rules_assembly import assemble_project


_TITLE = "比牌与阵营分派"
_SECTIONS = {
    "bid": ("叫分与角色分派", "从同一状态封口的整数输入选择最高叫分，并据此分派角色。"),
    "play": ("牌组比较与出牌", "从封口牌型输入打出牌组。输入轮的牌型字典决定比较顺序和压制关系。"),
    "pass": ("过牌与清桌", "指定记录过牌的结果段事件。需要清桌时请选择桌面区和不同的弃牌区。"),
    "award": ("胜负计分", "先配置同一结果段事件的轮积分，并由逐人查询读取贡献属性。"),
}
_AWARD_MODES = {None: "按叫分分队", "winner/1": "仅奖励胜者"}


def _names(values):
    return [(str(value), value) for value in values]


def _current(combo, label):
    selected = combo.currentData()
    if selected is None:
        raise ValueError(f"请选择{label}。")
    return selected


class CompareRuleForm(_FormDialog):
    def __init__(self, project, row, parent, section=None):
        title, hint = _SECTIONS.get(section, (
            _TITLE, "选择事件结果段和结算组。比较次序与压制规则使用输入轮的牌型字典。",
        ))
        super().__init__(title, hint, parent, width=600, height=565)
        self.project, self.original = project, row
        self.doc = project["document"]
        data = row or {}
        self.identifier = QLineEdit(data.get("id", ""))
        self.identifier.setReadOnly(row is not None)
        self.group = QLineEdit(data.get("group", ""))
        operations = {section: title} if section in _SECTIONS else OPERATIONS
        self.operation = _choices(operations)
        self.operation.setCurrentIndex(self.operation.findData(data.get("operation", section or "bid")))
        self.event = _choices({})
        occupied = {item["eventId"] for item in compare_rules(project) if item is not row}
        self.events = {key: event for key, event in result_events(self.doc).items() if key not in occupied}
        _select(self.event, [(f"{event['flowId']} / {key}", key) for key, event in self.events.items()],
                data.get("eventId"))
        self.source, self.discard, self.table = (_choices({}) for _ in range(3))
        self.score = _choices({})
        self.factor_rows = _Rows("牌型倍率", [(key, value) for key, value in data.get("multipliers", {}).items()],
                                 lambda pair: f"{pair[0]}  ×{pair[1]}", self._edit_factor)
        self.min_bid = QLineEdit(str(data.get("minBid", 0)))
        self.max_bid = QLineEdit(str(data.get("maxBid", 3)))
        self.tie = _choices(TIES)
        self.tie.setCurrentIndex(self.tie.findData(data.get("tie", "first")))
        self.clear = QCheckBox("同时把本轮桌面牌移到弃牌区")
        self.clear.setChecked("clearTable" in data)
        self.award_mode = _choices(_AWARD_MODES)
        self.award_mode.setCurrentIndex(self.award_mode.findData(data.get("awardMode")))
        self.winner = _choices(WINNERS)
        self.winner.setCurrentIndex(self.winner.findData(data.get("winner", "lastPlay")))
        self.base_points = QLineEdit(str(data.get("basePoints", 1)))
        self.solo_weight = QLineEdit(str(data.get("soloWeight", 1)))
        self.team_weight = QLineEdit(str(data.get("teamWeight", 1)))
        self.basis = _label()
        for label, widget in (
            ("规则编号", self.identifier), ("结算组编号", self.group), ("操作", self.operation),
            ("结果段事件", self.event), ("封口输入轮", self.source), ("比较基准", self.basis),
            ("过牌时清桌", self.clear), ("要清空的桌面区", self.table), ("弃牌区", self.discard),
            ("牌型倍率", self.factor_rows), ("最低叫分", self.min_bid), ("最高叫分", self.max_bid),
            ("最高分并列", self.tie), ("计分对象", self.award_mode),
            ("胜出者", self.winner), ("基础分", self.base_points),
            ("单人阵营系数", self.solo_weight), ("其他玩家各自系数", self.team_weight),
            ("轮积分读取的贡献属性", self.score),
        ):
            self.form.addRow(label, widget)
            widget.setAccessibleName(label)
        self.region_ids = [d["id"] for d in self.doc["definitions"] if d["kind"] == "region"]
        try:
            assembled = assemble_project(project, include_dependencies=True)
            self.fields, _ = compile_fields(assembled.document) if assembled.ok else ([], [])
        except FieldError:
            self.fields = []
        self.input_items = {}
        self.event.currentIndexChanged.connect(self._refresh)
        self.operation.currentIndexChanged.connect(self._refresh)
        self.clear.toggled.connect(self._refresh)
        self.award_mode.currentIndexChanged.connect(self._refresh)
        self.source.currentIndexChanged.connect(self._refresh_basis)
        self._refresh(data)

    def _spec(self):
        return (self.input_items.get(self.source.currentData()) or {}).get("collection", {})

    def _refresh_basis(self):
        spec = self._spec()
        self.basis.setText(spec.get("tableRegionId") or "请先为输入轮选择桌面区和牌型字典。")
        self.factor_rows.add.setEnabled(bool(patterns(self.doc, spec)))

    def _refresh(self, initial=None):
        initial = initial if isinstance(initial, dict) else {}
        operation = self.operation.currentData()
        event_id = self.event.currentData()
        kind = "pattern" if operation == "play" else "integer"
        self.input_items = input_options(self.doc, self.events.get(event_id, {}), kind)
        _select(self.source, _names(self.input_items), initial.get("inputId", self.source.currentData()))
        _select(self.table, _names(self.region_ids), initial.get("clearTable", self.table.currentData()))
        _select(self.discard, _names(self.region_ids), initial.get("discardRegion", self.discard.currentData()))
        _select(self.score, _names(score_fields(self.doc, self.fields, event_id)),
                initial.get("scoreField", self.score.currentData()))
        self._refresh_basis()
        team_award = operation == "award" and self.award_mode.currentData() is None
        for widget, visible in (
            (self.operation, self.operation.count() > 1),
            (self.source, operation in ("play", "bid")), (self.basis, operation == "play"),
            (self.factor_rows, operation == "play"), (self.clear, operation == "pass"),
            (self.table, operation == "pass" and self.clear.isChecked()),
            (self.discard, operation == "play" or (operation == "pass" and self.clear.isChecked())),
            (self.min_bid, operation == "bid"), (self.max_bid, operation == "bid"),
            (self.tie, operation == "bid"), (self.award_mode, operation == "award"),
            (self.winner, operation == "award"), (self.base_points, operation == "award"),
            (self.solo_weight, team_award), (self.team_weight, team_award), (self.score, operation == "award"),
        ):
            self.form.setRowVisible(widget, visible)

    def _edit_factor(self, existing):
        available = [row["id"] for row in patterns(self.doc, self._spec())
                     if row["id"] not in dict(self.factor_rows.rows) or (existing and row["id"] == existing[0])]
        if not available:
            self.notice.setText("当前字典没有可配置的其他牌型。")
            return None
        current = available.index(existing[0]) if existing and existing[0] in available else 0
        pattern, accepted = QInputDialog.getItem(self, "牌型倍率", "选择触发倍率的牌型", available, current, False)
        if not accepted:
            return None
        factor, accepted = QInputDialog.getText(self, "牌型倍率", "该牌型乘以", text=str(existing[1] if existing else 1))
        if not accepted:
            return None
        try:
            value = _number(factor, "牌型倍率")
            if value < 1:
                raise ValueError("牌型倍率至少为 1。")
        except ValueError as error:
            self.notice.setText(str(error))
            return None
        self.notice.clear()
        return pattern, value

    def accept(self):
        try:
            operation = _current(self.operation, "操作")
            row = dict(id=_read_id(self.identifier.text(), "规则编号"),
                       group=_read_id(self.group.text(), "结算组编号"),
                       eventId=_current(self.event, "结果段事件"), operation=operation)
            if operation in ("play", "bid"):
                row["inputId"] = _current(self.source, "封口输入轮")
            if operation == "play":
                row.update(discardRegion=_current(self.discard, "弃牌区"), multipliers=dict(self.factor_rows.rows))
            if operation == "pass" and self.clear.isChecked():
                row.update(clearTable=_current(self.table, "桌面区"), discardRegion=_current(self.discard, "弃牌区"))
            if operation == "bid":
                row.update(minBid=_number(self.min_bid.text(), "最低叫分"),
                           maxBid=_number(self.max_bid.text(), "最高叫分"), tie=_current(self.tie, "最高分并列处理"))
            if operation == "award":
                row.update(scoreField=_current(self.score, "轮积分的贡献属性"),
                           winner=_current(self.winner, "胜出者来源"),
                           basePoints=_number(self.base_points.text(), "基础分"))
                award_mode = self.award_mode.currentData()
                if award_mode is None:
                    row.update(soloWeight=_number(self.solo_weight.text(), "单人阵营系数"),
                               teamWeight=_number(self.team_weight.text(), "其他玩家各自系数"))
                else:
                    original = self.original or {}
                    row.update(awardMode=award_mode, soloWeight=original.get("soloWeight", 1),
                               teamWeight=original.get("teamWeight", 1))
        except ValueError as error:
            self.notice.setText(str(error))
            return
        result = apply_compare_rule(self.project, CompareRuleEdit(row["id"], row, create=self.original is None))
        if not result.ok:
            self.notice.setText(str(result.diagnostics[0]))
            return
        self.value = row
        super().accept()


class CompareEditorDialog(_FormDialog):
    def __init__(self, project, parent=None, section=None):
        title, hint = _SECTIONS.get(section, (
            _TITLE, "在同一流程用结算组串联叫分、出牌和计分。先配置结果段事件与多人输入。",
        ))
        super().__init__(title, hint, parent, width=620, height=460, accept="应用到工程")
        self.project = self.original = project
        self.section = section
        rules = [row for row in compare_rules(project) if section is None or row["operation"] == section]
        self.rows = _Rows(title if section else "比牌规则", rules,
                          lambda row: f"{row['id']} · {row['eventId']} · {OPERATIONS.get(row['operation'], row['operation'])}",
                          self._edit)
        self.rows.remove.clicked.disconnect()
        self.rows.remove.clicked.connect(self._remove)
        self.form.addRow(self.rows)
        self._refresh()

    def _refresh(self):
        occupied = {row["eventId"] for row in compare_rules(self.project)}
        editable = any(key not in occupied for key in result_events(self.project["document"]))
        self.rows.add.setEnabled(editable)
        self.notice.setText(
            "新增规则需要尚未绑定且有结果段的事件。" if not editable else
            "暂无此类规则，可选择「新增」。" if not self.rows.rows and self.project == self.original else ""
        )
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(self.project != self.original)

    def _edit(self, row):
        original = next((item for item in compare_rules(self.project) if row and item["id"] == row["id"]), None)
        value = _read_dialog(CompareRuleForm(self.project, original, self, self.section))
        if value is None:
            return None
        outcome = apply_compare_rule(self.project, CompareRuleEdit(value["id"], value, original is None))
        if not outcome.ok:
            self.notice.setText(str(outcome.diagnostics[0]))
            return None
        self.project = outcome.package
        self._refresh()
        return value

    def _remove(self):
        index = self.rows.list.currentRow()
        if not 0 <= index < len(self.rows.rows):
            return
        rule_id = self.rows.rows[index]["id"]
        outcome = apply_compare_rule(self.project, CompareRuleEdit(rule_id, None))
        if not outcome.ok:
            self.notice.setText(str(outcome.diagnostics[0]))
            return
        self.project = outcome.package
        self.rows._remove()
        self._refresh()

    def accept(self):
        self.value = self.project
        super().accept()


def show_compare_editor(window, section=None):
    """Open the full editor or a single comparison operation."""
    original = window.applied
    if not original or not supported(original):
        window._set_status("请新建或打开双 0.2.12 工程。", error=True)
        return False
    edited = _read_dialog(CompareEditorDialog(original, window, section))
    if edited is None or edited == original:
        return False
    if window.applied is not original:
        window._set_status("工程已经变化，请重新打开比牌设置。", error=True)
        return False
    window._adopt_agent(edited)
    title = _SECTIONS[section][0] if section in _SECTIONS else "比牌规则"
    window._set_status(f"{title}已写入草稿。保存后重新编译开局。")
    return True

