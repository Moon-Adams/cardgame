"""Native author forms and committed-state pattern inspection."""
from __future__ import annotations

from copy import deepcopy
import json

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout,
    QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem, QPlainTextEdit,
    QPushButton, QScrollArea, QSpinBox, QVBoxLayout, QWidget,
)

from rules_v1.compiler.material_index import material_kind_of
from rules_v1.compiler.pattern_config import DICTIONARY_KIND, check_shape
from rules_v1.query.pattern_session import PatternQueryError, PatternSession

from .card_ui import style_dialog
from .pattern_rules import VERSION, DictionaryEdit, apply_dictionary, author_dictionaries
from .rules_assembly import assemble_project


def _label(text=""):
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    return label


def _lines(values):
    def render(value):
        if isinstance(value, str) and value == value.strip() and len(value.splitlines()) == 1 \
                and not value.startswith('"'):
            return value
        return json.dumps(value, ensure_ascii=True)
    return "\n".join(map(render, values))


def _values(text, integer=False):
    values = []
    for i, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        try:
            value = int(line) if integer else json.loads(line) if line.startswith('"') else line
        except ValueError as error:
            raise ValueError(f"第 {i} 行需要有效的{'整数' if integer else '文字'}。") from error
        if value == "":
            raise ValueError(f"第 {i} 行的文字不能为空。")
        values.append(value)
    return values


def _text_lines(name, values=()):
    field = QPlainTextEdit()
    field.setAccessibleName(name)
    field.setPlaceholderText("每行一个值")
    field.setTabChangesFocus(True)
    field.setMaximumHeight(108)
    field.setPlainText(_lines(values))
    return field


def _type_box(integer=False):
    box = QComboBox()
    box.addItem("整数", True)
    box.addItem("文字", False)
    box.setCurrentIndex(0 if integer else 1)
    return box


def _spin(minimum, maximum, value):
    spin = QSpinBox()
    spin.setRange(minimum, maximum)
    spin.setValue(value)
    return spin


def _save_options(base, options):
    return {key: value for key, (value, default) in options.items()
            if key in base or value != default}


class _FormDialog(QDialog):
    def __init__(self, title, hint, parent, *, width=600, height=480, accept="确定"):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(width, height)
        outer = QVBoxLayout(self)
        style_dialog(self, title, hint)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        content = QWidget()
        scroll.setWidget(content)
        self.form = QFormLayout(content)
        self.form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        outer.addWidget(scroll, 1)
        self.notice = _label()
        outer.addWidget(self.notice)
        self.buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.buttons.button(QDialogButtonBox.Ok).setText(accept)
        self.buttons.button(QDialogButtonBox.Cancel).setText("取消")
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        outer.addWidget(self.buttons)
        self.value = None


class _Rows(QWidget):
    """A list with explicit add, edit and remove commands."""

    def __init__(self, name, rows, summary, edit, *, ordered=False):
        super().__init__()
        self.rows = deepcopy(list(rows))
        self.summary = summary
        self.edit = edit
        self.list = QListWidget()
        self.list.setAccessibleName(name)
        self.list.setMinimumHeight(110)
        row = QHBoxLayout()
        buttons = QVBoxLayout()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addLayout(row)
        row.addWidget(self.list, 1)
        row.addLayout(buttons)
        self.add = QPushButton("新增")
        self.change = QPushButton("编辑")
        self.remove = QPushButton("移除")
        for button in (self.add, self.change, self.remove):
            button.setAccessibleName(f"{button.text()}{name}")
            button.setAutoDefault(False)
            buttons.addWidget(button)
        self.up = self.down = None
        if ordered:
            self.up = QPushButton("上移")
            self.down = QPushButton("下移")
            for button, offset in ((self.up, -1), (self.down, 1)):
                button.setAccessibleName(f"{button.text()}{name}")
                button.setAutoDefault(False)
                button.clicked.connect(lambda _, offset=offset: self._move(offset))
                buttons.addWidget(button)
        buttons.addStretch()
        self.add.clicked.connect(lambda: self._open(-1))
        self.change.clicked.connect(lambda: self._open(self.list.currentRow()))
        self.remove.clicked.connect(self._remove)
        self.list.itemDoubleClicked.connect(lambda: self._open(self.list.currentRow()))
        self.list.currentRowChanged.connect(self._refresh_buttons)
        self.refresh()

    def _refresh_buttons(self, index):
        self.change.setEnabled(index >= 0)
        self.remove.setEnabled(index >= 0)
        if self.up is not None:
            self.up.setEnabled(index > 0)
            self.down.setEnabled(0 <= index < len(self.rows) - 1)

    def _move(self, offset):
        index = self.list.currentRow()
        next_index = index + offset
        if index >= 0 and 0 <= next_index < len(self.rows):
            self.rows[index], self.rows[next_index] = self.rows[next_index], self.rows[index]
            self.refresh(next_index)

    def refresh(self, current=-1):
        self.list.clear()
        self.list.addItems([self.summary(row) for row in self.rows])
        self.list.setCurrentRow(current)
        self._refresh_buttons(current)

    def _remove(self):
        index = self.list.currentRow()
        if index >= 0:
            self.rows.pop(index)
            self.refresh(min(index, len(self.rows) - 1))

    def _open(self, index):
        value = self.edit(self.rows[index] if index >= 0 else None)
        if value is None:
            return
        if index < 0:
            index = len(self.rows)
            self.rows.append(value)
        else:
            self.rows[index] = value
        self.refresh(index)


def _read_dialog(dialog):
    try:
        return dialog.value if dialog.exec() else None
    finally:
        dialog.deleteLater()


class FieldOrderDialog(_FormDialog):
    def __init__(self, row, parent=None):
        super().__init__("字段次序", "从最小到最大填写，每行一个值。", parent, height=350)
        field, values = row or ("", [])
        self.field = QComboBox()
        self.field.setEditable(True)
        self.field.addItems(["rank", "suit"])
        self.field.setEditText(field)
        self.kind = _type_box(type(values[0]) is int if values else field != "suit")
        self.values = _text_lines("字段值次序", values)
        self.field.currentTextChanged.connect(self._preset_type)
        self.form.addRow("字段标识", self.field)
        self.form.addRow("值的类型", self.kind)
        self.form.addRow("值的次序", self.values)

    def _preset_type(self, field):
        if field in ("rank", "suit"):
            self.kind.setCurrentIndex(0 if field == "rank" else 1)

    def accept(self):
        field = self.field.currentText().strip()
        try:
            values = _values(self.values.toPlainText(), self.kind.currentData())
            if not field or not values:
                raise ValueError("请填写字段标识和至少一个值。")
            if len(set(values)) != len(values):
                raise ValueError("字段次序中的值不能重复。")
        except ValueError as error:
            self.notice.setText(str(error))
            return
        self.value = (field, values)
        super().accept()


class _SpecForm(QWidget):
    def __init__(self, spec, orders, *, sequence=False):
        super().__init__()
        self.sequence = sequence
        self.spec = spec
        form = QFormLayout(self)
        form.setContentsMargins(0, 0, 0, 0)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        default_field = "rank" if spec or "rank" in orders else next(iter(orders), "rank")
        field = spec.get("field", default_field)
        self.field = QComboBox()
        self.field.setEditable(not sequence)
        self.field.addItems(list(dict.fromkeys([*orders, field])))
        self.field.setCurrentText(field)
        count_key = "length" if sequence else "count"
        self.count = _spin(1, 64, spec.get(count_key, 3 if sequence else 1))
        if sequence:
            self.detail = _spin(1, 64, spec.get("step", 1))
        else:
            self.detail = QCheckBox("组内该字段取值相同")
            self.detail.setChecked(spec.get("sameValue", True))
        allowed = spec.get("allowed", [])
        sample = next(iter(allowed or orders.get(field, [])), "")
        self.kind = _type_box(type(sample) is int)
        self.field.currentTextChanged.connect(lambda name: self.kind.setCurrentIndex(
            0 if type(next(iter(orders.get(name, [])), "")) is int else 1))
        self.allowed = _text_lines("允许值", allowed)
        self.allowed.setPlaceholderText("留空不限，每行一个值")
        form.addRow("连续张数" if sequence else "组内张数", self.count)
        form.addRow("字段标识", self.field)
        form.addRow("连续步长" if sequence else "同值要求", self.detail)
        form.addRow("允许值类型", self.kind)
        form.addRow("允许值", self.allowed)

    def value(self):
        field = self.field.currentText().strip()
        if not field:
            raise ValueError("请填写字段标识。")
        allowed = _values(self.allowed.toPlainText(), self.kind.currentData())
        if self.sequence:
            key, option = "length", {"step": (self.detail.value(), 1)}
        else:
            key, option = "count", {"sameValue": (self.detail.isChecked(), True)}
        return {key: self.count.value(), **_save_options(self.spec, {
            "field": (field, "rank"), "allowed": (allowed, []), **option,
        })}


class GroupDialog(_FormDialog):
    def __init__(self, spec, orders, parent=None):
        super().__init__("分组条件", "每组指定张数、判定字段与可选范围。", parent, height=380)
        self.spec = _SpecForm(spec or {}, orders)
        self.form.addRow(self.spec)

    def accept(self):
        try:
            result = self.spec.value()
            check_shape(result, "Group")
        except ValueError as error:
            self.notice.setText(str(error))
            return
        self.value = result
        super().accept()


def _group_summary(row):
    allowed = row.get("allowed", [])
    constraint = "同值" if row.get("sameValue", True) else "可不同"
    limits = " · " + "、".join(map(str, allowed)) if allowed else ""
    return f"{row['count']} 张 · {row.get('field', 'rank')} · {constraint}{limits}"


class PatternDefinitionDialog(_FormDialog):
    def __init__(self, definition, orders, parent=None):
        super().__init__("牌型定义", "选用分组或连续序列。所有输入牌必须恰好用一次。",
                         parent, height=620)
        self.base = row = definition or {}
        self.pattern_id = QLineEdit(row.get("id", ""))
        self.kind = QComboBox()
        self.kind.addItems(["分组", "连续序列"])
        self.kind.setCurrentIndex(int("sequence" in row))
        self.groups = _Rows("分组", row.get("groups", ()), _group_summary,
                            lambda group: _read_dialog(GroupDialog(group, orders, self)), ordered=True)
        self.sequence = _SpecForm(row.get("sequence", {}), orders, sequence=True)
        self.distinct = QCheckBox("各组键互不相同")
        self.distinct.setChecked(row.get("distinctGroups", False))
        self.consecutive = QCheckBox("各组键按字段次序连续")
        self.consecutive.setChecked(row.get("groupKeysConsecutive", False))
        default_field = "rank" if row or "rank" in orders else next(iter(orders), "rank")
        self.compare_fields = _text_lines("比较字段次序", row.get("compareFields", [default_field]))
        self.key_rule = QComboBox()
        for text, rule in (("主组优先", "dominant"), ("最大值", "max"), ("最小值", "min")):
            self.key_rule.addItem(text, rule)
        self.key_rule.setCurrentIndex(self.key_rule.findData(row.get("keyRule", "dominant")))
        self.order = QLineEdit(str(row.get("order", 0)))
        self.tier = QLineEdit(str(row.get("tier", 0)))
        self.count = _label()
        for name, widget in (
            ("牌型标识", self.pattern_id), ("构成方式", self.kind), ("分组", self.groups),
            ("连续序列", self.sequence), ("组键互异", self.distinct), ("组键连续", self.consecutive),
            ("合法张数", self.count), ("比较字段（依次比较）", self.compare_fields),
            ("比较键取法", self.key_rule), ("显示次序", self.order), ("跨型等级", self.tier),
        ):
            self.form.addRow(name, widget)
        self.kind.currentIndexChanged.connect(self._refresh_kind)
        self.groups.list.model().modelReset.connect(self._refresh_kind)
        self.groups.list.model().rowsInserted.connect(self._refresh_kind)
        self.groups.list.model().rowsRemoved.connect(self._refresh_kind)
        self.sequence.count.valueChanged.connect(self._refresh_kind)
        self._refresh_kind()

    def _refresh_kind(self):
        group = self.kind.currentIndex() == 0
        for widget in (self.groups, self.distinct, self.consecutive):
            self.form.setRowVisible(widget, group)
        self.form.setRowVisible(self.sequence, not group)
        count = sum(row["count"] for row in self.groups.rows) if group else self.sequence.count.value()
        self.count.setText(f"{count} 张")

    def accept(self):
        try:
            order, tier = int(self.order.text()), int(self.tier.text())
        except ValueError:
            self.notice.setText("显示次序和跨型等级都需要填写整数。")
            return
        try:
            result = {"id": self.pattern_id.text().strip(), **_save_options(self.base, {
                "order": (order, 0), "tier": (tier, 0),
                "compareFields": (_values(self.compare_fields.toPlainText()), ["rank"]),
                "keyRule": (self.key_rule.currentData(), "dominant"),
            })}
            if self.kind.currentIndex() == 0:
                if not self.groups.rows:
                    raise ValueError("请至少新增一个分组。")
                result.update(groups=self.groups.rows, **_save_options(self.base, {
                    "distinctGroups": (self.distinct.isChecked(), False),
                    "groupKeysConsecutive": (self.consecutive.isChecked(), False),
                }))
            else:
                result["sequence"] = self.sequence.value()
            check_shape(result, "PatternDefinition")
        except ValueError as error:
            self.notice.setText(str(error))
            return
        self.value = result
        super().accept()


class SuppressionDialog(_FormDialog):
    def __init__(self, row, patterns, parent=None):
        super().__init__("直接压制", "强牌型可以压制指定弱牌型，只比较这条关系的两端。",
                         parent, height=260)
        self.winner = QComboBox()
        self.loser = QComboBox()
        for key, control in (("winner", self.winner), ("loser", self.loser)):
            control.addItems(["", *patterns])
            if row:
                control.setCurrentText(row[key])
        self.form.addRow("强牌型", self.winner)
        self.form.addRow("弱牌型", self.loser)

    def accept(self):
        winner, loser = self.winner.currentText(), self.loser.currentText()
        if not winner or not loser or winner == loser:
            self.notice.setText("请选择两个不同的牌型。")
            return
        self.value = {"winner": winner, "loser": loser}
        super().accept()


def _pattern_summary(row):
    if "sequence" in row:
        return f"{row['id']} · 连续 {row['sequence']['length']} 张"
    groups = " + ".join(str(group["count"]) for group in row["groups"])
    return f"{row['id']} · 分组 {groups} 张"


class PatternEditorDialog(_FormDialog):
    def __init__(self, project, dictionary=None, parent=None):
        super().__init__("牌型字典", "设置从小到大的字段次序，再定义牌型、比较和枚举预算。",
                         parent, width=690, height=680, accept="应用到工程")
        self.project = project
        self.base = row = dictionary or {}
        self.previous_id = row.get("id")
        self.dictionary_id = QLineEdit(row.get("id", ""))
        self.version = QLineEdit(row.get("version", "1"))
        self.version.setToolTip("规则修改后可递增版本，方便区分引用。")
        self.budget = _spin(1, 100000, row.get("maxWork", 1000))
        self.orders = _Rows(
            "字段次序", row.get("fieldOrders", {}).items(),
            lambda order: f"{order[0]} · " + " < ".join(map(str, order[1])),
            lambda order: _read_dialog(FieldOrderDialog(order, self)),
        )
        self.patterns = _Rows("牌型", row.get("definitions", ()), _pattern_summary, self._edit_pattern)
        self.edges = _Rows("压制关系", row.get("suppressions", ()),
                           lambda edge: f"{edge['winner']}  >  {edge['loser']}", self._edit_edge)
        self.tiers = QCheckBox("直接压制之外，按跨型等级比较")
        self.tiers.setChecked(row.get("crossTierCompare", False))
        self.limit_materials = QCheckBox("限选指定卡牌物料")
        self.limit_materials.setChecked("allowedDefinitionIds" in row)
        self.materials = QListWidget()
        self.materials.setAccessibleName("允许的卡牌物料")
        self.materials.setMaximumHeight(110)
        assembly = assemble_project(project, include_dependencies=True)
        definitions = (assembly.document if assembly.ok else project["document"]).get("definitions", ())
        allowed = set(row.get("allowedDefinitionIds", ()))
        available = {definition["id"] for definition in definitions
                     if definition.get("kind") == "material" and material_kind_of(definition) == "card"}
        for material in sorted(available | allowed):
            item = QListWidgetItem(material, self.materials)
            item.setCheckState(Qt.CheckState.Checked if material in allowed else Qt.CheckState.Unchecked)
        self.materials.setEnabled(self.limit_materials.isChecked())
        self.limit_materials.toggled.connect(self.materials.setEnabled)
        for name, widget in (
            ("字典标识", self.dictionary_id), ("字典版本", self.version), ("枚举预算", self.budget),
            ("字段次序", self.orders), ("牌型定义", self.patterns), ("直接压制", self.edges),
            ("等级比较", self.tiers), ("物料范围", self.limit_materials), ("可用卡牌", self.materials),
        ):
            self.form.addRow(name, widget)

    def _edit_pattern(self, row):
        if not self.orders.rows:
            self.notice.setText("请先新增字段次序。")
            return None
        return _read_dialog(PatternDefinitionDialog(row, dict(self.orders.rows), self))

    def _edit_edge(self, row):
        pattern_ids = [pattern["id"] for pattern in self.patterns.rows]
        if len(set(pattern_ids)) < 2:
            self.notice.setText("直接压制需要两个不同的牌型。")
            return None
        return _read_dialog(SuppressionDialog(row, pattern_ids, self))

    def accept(self):
        orders = dict(self.orders.rows)
        if len(orders) != len(self.orders.rows):
            self.notice.setText("每个字段只能声明一份次序。")
            self.orders.list.setFocus()
            return
        dictionary = {
            "kind": DICTIONARY_KIND, "id": self.dictionary_id.text().strip(),
            "version": self.version.text().strip(), "maxWork": self.budget.value(),
            "fieldOrders": orders, "definitions": self.patterns.rows,
            **_save_options(self.base, {
                "suppressions": (self.edges.rows, []),
                "crossTierCompare": (self.tiers.isChecked(), False),
            }),
        }
        if self.limit_materials.isChecked():
            dictionary["allowedDefinitionIds"] = [
                self.materials.item(i).text() for i in range(self.materials.count())
                if self.materials.item(i).checkState() == Qt.CheckState.Checked
            ]
        result = apply_dictionary(self.project, DictionaryEdit(dictionary, self.previous_id))
        if not result.ok:
            self.notice.setText("\n".join(map(str, result.diagnostics)))
            return
        self.value = result.package
        super().accept()


_CONTEXT = "qt-author-pattern-inspector"
_RELATIONS = {"greater": "更大", "less": "更小", "equal": "相同", "incomparable": "不可比"}


class _PatternTrial:
    """Keep a diagnostic table and its original explanation for one open debug match."""

    def __init__(self, runtime):
        self.patterns = PatternSession(runtime)
        self.table = None
        self.table_choice = None


def _instance_names(members):
    return "、".join(member["instanceId"] for member in members)


def _describe_explanation(candidate):
    groups = " / ".join(f"〔{_instance_names(group)}〕" for group in candidate["groups"])
    keys = "，".join(f"{key['field']} = {key['value']}" for key in candidate["compareKeys"])
    relation = _RELATIONS.get(candidate.get("relation"), "识别")
    return f"{candidate['patternId']} · {relation}\n分组 {groups}\n比较键 {keys}"


def _permutation_signature(result):
    if result["status"] == "error":
        return result
    return (
        result["status"], result["legalExplanationIds"], result["context"]["requiredWork"],
        [{key: value for key, value in candidate.items() if key != "ref"}
         for candidate in result["candidates"]],
        [candidate["ref"]["explanationId"] for candidate in result["candidates"]],
    )


class PatternInspectorDialog(QDialog):
    def __init__(self, session, parent=None):
        super().__init__(parent)
        self.session = session
        trial = getattr(session, "_pattern_trial", None)
        if trial is None or trial.patterns.runtime is not session.runtime:
            trial = session._pattern_trial = _PatternTrial(session.runtime)
        self.trial = trial
        self.result = None
        self.chosen_ref = None
        self.setWindowTitle("牌型试算")
        self.resize(720, 680)
        layout = QVBoxLayout(self)
        style_dialog(self, "牌型试算", "读取本局公开卡牌。选定解释后可以设为试算桌面的基准。")
        form = QFormLayout()
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        self.dictionary = QComboBox()
        for row in session.runtime.compiled.readPlans or ():
            if row.get("kind") == DICTIONARY_KIND:
                self.dictionary.addItem(f"{row['id']} · 版本 {row['version']}",
                                        {"id": row["id"], "version": row["version"]})
        self.members = _text_lines("公开卡牌实例")
        self.members.setPlaceholderText("每行一个实例标识，例如 card-1")
        self.table = _label()
        form.addRow("字典", self.dictionary)
        form.addRow("公开卡牌实例", self.members)
        form.addRow("桌面基准", self.table)
        layout.addLayout(form)

        self.run = QPushButton("试算")
        self.run.setProperty("accent", True)
        self.reverse = QPushButton("倒序复算")
        self.clear = QPushButton("清除桌面基准")
        query_buttons = QHBoxLayout()
        for button in (self.run, self.reverse, self.clear):
            button.setAutoDefault(False)
            query_buttons.addWidget(button)
        query_buttons.addStretch()
        layout.addLayout(query_buttons)
        self.notice = _label()
        layout.addWidget(self.notice)

        self.candidates = QListWidget()
        self.candidates.setAccessibleName("全部解释")
        self.details = _label()
        self.details.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.choose = QPushButton("确认所选解释")
        self.use_table = QPushButton("设为桌面基准")
        layout.addWidget(self.candidates, 1)
        layout.addWidget(self.details)
        footer = QHBoxLayout()
        for button in (self.choose, self.use_table):
            button.setAutoDefault(False)
            footer.addWidget(button)
        footer.addStretch()
        close = QPushButton("返回调试")
        close.clicked.connect(self.reject)
        footer.addWidget(close)
        layout.addLayout(footer)

        self.run.clicked.connect(self.evaluate)
        self.reverse.clicked.connect(self.evaluate_reversed)
        self.clear.clicked.connect(self.clear_table)
        self.choose.clicked.connect(self.select)
        self.use_table.clicked.connect(self.use_as_table)
        self.dictionary.currentIndexChanged.connect(self._invalidate)
        self.members.textChanged.connect(self._invalidate)
        self.candidates.currentRowChanged.connect(self._candidate_changed)
        self._refresh_table()
        self._invalidate()

    def _current_runtime(self):
        if self.session.runtime is not self.trial.patterns.runtime:
            self.notice.setText("调试对局已经更换，请重新打开牌型试算。")
            return False
        return True

    def _refresh_table(self):
        choice = self.trial.table_choice
        if choice is None:
            self.table.setText("暂无基准 · 识别所有合法解释")
        else:
            revision = self.trial.table["contextRevision"]
            self.table.setText(f"版本 {revision} · 跟牌只接受「更大」\n{_describe_explanation(choice)}")
        self.clear.setEnabled(choice is not None)

    def _invalidate(self):
        self.result = None
        self.chosen_ref = None
        self.candidates.clear()
        self._candidate_changed(-1)
        available = self.dictionary.currentData() is not None
        count = sum(bool(line.strip()) for line in self.members.toPlainText().splitlines())
        self.run.setEnabled(available and count > 0)
        self.reverse.setEnabled(available and count > 1)
        if not available:
            message = "本局没有已编译的牌型字典。请应用字典，再编译并开局。"
        else:
            message = "填写本局的公开卡牌实例后试算。" if not count else ""
        self.notice.setText(message)

    def _request(self, members):
        patterns = self.trial.patterns
        basis = patterns.committed_basis()
        request = {
            "mode": "recognize", "dictionary": self.dictionary.currentData(), "basis": basis,
            "members": [{"kind": "card", "matchId": basis["matchId"], "instanceId": member}
                        for member in members],
        }
        if self.trial.table is not None:
            request.update(mode="against_table", table=self.trial.table, acceptedRelations=["greater"])
        return patterns.query(request, table_context_id=_CONTEXT)

    def _parsed_members(self):
        return _values(self.members.toPlainText())

    def evaluate(self):
        self._evaluate(reversed_order=False)

    def evaluate_reversed(self):
        self._evaluate(reversed_order=True)

    def _evaluate(self, *, reversed_order):
        if not self._current_runtime():
            return
        try:
            members = self._parsed_members()
        except ValueError as error:
            self.notice.setText(str(error))
            return
        result = self._request(members)
        comparison = ""
        if reversed_order and result["status"] != "error":
            reversed_result = self._request(list(reversed(members)))
            if reversed_result["status"] == "error":
                self._render(reversed_result)
                return
            same = _permutation_signature(result) == _permutation_signature(reversed_result)
            comparison = (" · 倒序复算一致" if same else " · 倒序复算结果有差异")
            result = reversed_result
        self._render(result, comparison)

    def _render(self, result, comparison=""):
        self.result = result
        self.chosen_ref = None
        self.candidates.clear()
        self._candidate_changed(-1)
        if result["status"] == "error":
            self.notice.setText(f"{result['message']} · {result['code']} · {result['path']}")
            return
        legal = set(result["legalExplanationIds"])
        context = result["context"]
        budget = f"预算 {context['requiredWork']} / {context['maxWork']}"
        count = len(result["candidates"])
        status = f"{count} 种解释，{len(legal)} 种可选" if count else "未命中任何牌型"
        self.notice.setText(f"{status} · {budget}{comparison}")
        for candidate in result["candidates"]:
            name = candidate["patternId"]
            groups = " / ".join(_instance_names(group) for group in candidate["groups"])
            relation = _RELATIONS.get(candidate.get("relation"), "可选")
            if candidate["ref"]["explanationId"] not in legal:
                relation += "，不可选"
            self.candidates.addItem(f"{name} · {relation} · {groups}")
        self.candidates.setCurrentRow(-1)

    def _candidate(self, index):
        if self.result is None or index < 0:
            return None
        rows = self.result.get("candidates", ())
        return rows[index] if index < len(rows) else None

    def _candidate_changed(self, index):
        candidate = self._candidate(index)
        if candidate is None:
            self.details.setText("")
            self.choose.setEnabled(False)
            self.use_table.setEnabled(False)
            return
        ref = candidate["ref"]
        adopted = ref == self.chosen_ref
        valid = ref["explanationId"] in self.result["legalExplanationIds"]
        self.details.setText(_describe_explanation(candidate) +
                             ("\n已确认" if adopted else "\n可确认" if valid else "\n不满足本次跟牌条件"))
        self.choose.setText("重新核验所选解释" if adopted else "确认所选解释")
        self.choose.setEnabled(valid and (self.chosen_ref is None or adopted))
        self.use_table.setEnabled(adopted)

    def select(self):
        candidate = self._candidate(self.candidates.currentRow())
        if candidate is None or not self._current_runtime():
            return
        try:
            chosen = self.trial.patterns.select(candidate["ref"])
        except PatternQueryError as error:
            self._choice_error(error)
            return
        self.chosen_ref = chosen["ref"]
        self._candidate_changed(self.candidates.currentRow())
        self.notice.setText("已确认解释。可重新核验或设为试算桌面基准。")

    def use_as_table(self):
        if self.chosen_ref is None or not self._current_runtime():
            return
        candidate = self._candidate(self.candidates.currentRow())
        if candidate is None or candidate["ref"] != self.chosen_ref:
            return
        try:
            self.trial.table = self.trial.patterns.set_table(_CONTEXT, self.chosen_ref)
        except PatternQueryError as error:
            self._choice_error(error)
            return
        self.trial.table_choice = candidate
        self._refresh_table()
        self._invalidate()
        self.notice.setText("桌面基准已更新。请试算下一组牌。")

    def _choice_error(self, error):
        self.chosen_ref = None
        self._candidate_changed(self.candidates.currentRow())
        self.notice.setText(f"{error.message} · {error.code} · {error.path}。请重新试算。")

    def clear_table(self):
        if not self._current_runtime():
            return
        try:
            self.trial.patterns.clear_table(_CONTEXT)
        except PatternQueryError as error:
            self._choice_error(error)
            return
        self.trial.table = self.trial.table_choice = None
        self._refresh_table()
        self.notice.setText("桌面基准已清除。重新试算可取得新解释。")


def show_pattern_editor(window):
    """Apply one form edit through the host's author history."""
    project = window.applied
    document = (project or {}).get("document", {})
    if (document.get("schemaVersion"), document.get("semanticVersion")) != (VERSION, VERSION):
        window._set_status("请在「工程与版本」使用 0.2.12 工程编辑牌型字典。", error=True)
        return False
    rows = author_dictionaries(project)
    row = None
    if rows:
        options = ["新建牌型字典", *(f"编辑 {item['id']} · 版本 {item['version']}" for item in rows)]
        option, accepted = QInputDialog.getItem(window, "牌型字典", "选择操作", options, 1, False)
        if not accepted:
            return False
        index = options.index(option)
        if index > 0:
            row = rows[index - 1]
    candidate = _read_dialog(PatternEditorDialog(project, row, window))
    if candidate is None or candidate == project:
        return False
    window._adopt_agent(candidate)
    window._set_status("牌型字典已应用到工程草稿。保存后可重开，重新编译开局后可试算。")
    return True


def show_pattern_inspector(window):
    """Inspect the current open debug match without starting or changing it."""
    control = window._debug_session
    session = control.manager.sessions.get(control.session_id) if control and not control.closed else None
    if session is None:
        window._set_status("请先「编译并开局」，再进行牌型试算。", error=True)
        return
    if not window._debug_use_external and window._debug_generation() != control.generation:
        window._set_status("工程已修改，请重新编译并开局后试算。", error=True)
        return
    dialog = PatternInspectorDialog(session, window)
    try:
        dialog.exec()
    finally:
        dialog.deleteLater()
