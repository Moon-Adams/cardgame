"""Native Qt authoring and local debug inspection for hand-score/1."""
from copy import deepcopy
import json
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QFileDialog, QHBoxLayout, QInputDialog, QLineEdit,
    QListWidget, QListWidgetItem, QPlainTextEdit, QPushButton, QSpinBox, QTabWidget,
    QVBoxLayout, QWidget,
)

from .card_ui import style_dialog
from .hand_score_rules import check_score_part, KIND, HandScoreEdit, apply_hand_score_rule, hand_score_rules
from .host_fields_dialog import _buttons, _choices, _notice, _number, _options, _scroll_form
from .host_rules import declarations, supported
from .input_dialog import _live_session
from .pattern_rules import author_dictionaries


_ITEM_DATA = Qt.ItemDataRole.UserRole
_ROUNDING = {"floor": "向下取整", "ceil": "向上取整", "nearest_ties_away": "最近倍数（正好一半时远离零）"}
_PREDICATES = {"layout": "组合方式", "group_count": "角色组数", "winning_group": "和牌所在组",
               "winning_source": "和牌来源", "fact_equals": "绑定事实等于"}
_OPERATIONS = {"constant": "常量", "term": "计分项值", "sum": "合计", "scale": "整数倍",
               "round": "舍入", "tier": "按档位换算"}
_FACT_TYPES = {"boolean": "布尔", "text": "文本", "integer": "整数"}
_SECTIONS = {
    "source": ("手牌与判定来源", "选择牌型、判定事件和计分需要的属性，再设置计算上限。"),
    "group": ("手牌分组", "设置每组的张数和条件，再选择哪些组能拼成一手牌。"),
    "terms": ("计分项与资格", "为不同组合设置得分和标签，选择哪些组合可以计分。"),
    "formula": ("计分公式与输出", "用计分项或已有节点组成公式。节点按列表顺序计算，可选取任意节点作为具名输出。"),
}


def _button(layout, label, action):
    button = QPushButton(label)
    button.setAutoDefault(False)
    button.clicked.connect(action)
    layout.addWidget(button)
    return button


def _tab(tabs, title):
    content = QWidget()
    form = _scroll_form(QVBoxLayout(content))
    index = tabs.addTab(content, title)
    return form, index


def _picker(labels, current):
    choices = dict(labels)
    if current is not None and current not in choices:
        choices[current] = f"{current}（未配置）"
    picker = _choices({})
    _options(picker, ((label, value) for value, label in choices.items()), current)
    return picker


def _checklist(values, current=()):
    listing = QListWidget()
    listing.setMaximumHeight(100)
    for value in dict.fromkeys([*current, *values]):
        item = QListWidgetItem(str(value), listing)
        item.setData(_ITEM_DATA, value)
        item.setCheckState(Qt.CheckState.Checked if value in current else Qt.CheckState.Unchecked)
    return listing


def _checked(listing):
    return [listing.item(i).data(_ITEM_DATA) for i in range(listing.count())
            if listing.item(i).checkState() == Qt.CheckState.Checked]


class _Entry(QDialog):
    """Small form within a rule. Accept collects its fields before closing."""

    def __init__(self, parent, title, hint=""):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(460, 360)
        layout = QVBoxLayout(self)
        style_dialog(self, title, hint)
        self.form = _scroll_form(layout)
        self.status = _notice()
        self.status.setAccessibleName("校验结果")
        layout.addWidget(self.status)
        self.confirm = _buttons(layout, self, "确认")
        self.collect = None
        self.value = None

    def text(self, label, value=""):
        box = QLineEdit(str(value))
        self.form.addRow(label, box)
        return box

    def choose(self, label, labels, value=None):
        control = _picker(labels, value)
        self.form.addRow(label, control)
        return control

    def accept(self):
        try:
            self.value = self.collect()
        except ValueError as error:
            self.status.setText(str(error))
            return
        super().accept()


class _Rows(QWidget):
    """Ordered list of a single rule component, with a focused editor for each row."""

    def __init__(self, name, rows, editor, summary, *, ordered=False):
        super().__init__()
        self.rows = list(rows)
        self.editor = editor
        self.summary = summary
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.listing = QListWidget()
        self.listing.setAccessibleName(name)
        self.listing.setMinimumHeight(75)
        layout.addWidget(self.listing)
        actions = QHBoxLayout()
        layout.addLayout(actions)
        self.add = _button(actions, "添加", lambda: self.open_row(False))
        self.edit = _button(actions, "编辑", lambda: self.open_row(True))
        self.remove = _button(actions, "移除", self.remove_row)
        self.up = _button(actions, "上移", lambda: self.move(-1)) if ordered else None
        self.down = _button(actions, "下移", lambda: self.move(1)) if ordered else None
        for button in (self.add, self.edit, self.remove, self.up, self.down):
            if button is not None:
                button.setAccessibleName(f"{name} · {button.text()}")
        actions.addStretch()
        self.listing.itemDoubleClicked.connect(lambda _: self.open_row(True))
        self.listing.currentRowChanged.connect(self.sync)
        self.refresh()

    def sync(self):
        index = self.listing.currentRow()
        self.edit.setEnabled(index >= 0)
        self.remove.setEnabled(index >= 0)
        if self.up is not None:
            self.up.setEnabled(index > 0)
            self.down.setEnabled(0 <= index < len(self.rows) - 1)

    def refresh(self, index=0):
        self.listing.clear()
        for i, row in enumerate(self.rows, 1):
            text = self.summary(row)
            item = QListWidgetItem(f"{i}. {text}", self.listing)
            item.setToolTip(text)
        if self.rows:
            self.listing.setCurrentRow(max(0, min(index, len(self.rows) - 1)))
        self.sync()

    def open_row(self, existing):
        index = self.listing.currentRow() if existing else len(self.rows)
        if index < 0:
            return
        dialog = self.editor(self, self.rows[index] if existing else None)
        try:
            if dialog.exec() == QDialog.DialogCode.Accepted:
                self.rows[index:index + 1] = [dialog.value]
                self.refresh(index)
        finally:
            dialog.deleteLater()

    def remove_row(self):
        index = self.listing.currentRow()
        if index >= 0:
            self.rows.pop(index)
            self.refresh(index)

    def move(self, delta):
        index = self.listing.currentRow()
        target = index + delta
        if index >= 0 and 0 <= target < len(self.rows):
            self.rows.insert(target, self.rows.pop(index))
            self.refresh(target)


def _required(value, label):
    if value is None or not value.strip():
        raise ValueError(f"请填写{label}。")
    return value


def _scalar_rows(name, current, items):
    def edit(parent, value):
        dialog = _Entry(parent, name)
        field = dialog.choose(name, {item: item for item in items}, value)
        dialog.collect = lambda: _required(field.currentData(), name)
        return dialog

    return _Rows(name, current, edit, str, ordered=True)


def _as_mapping(rows, key, value):
    result = {}
    for row in rows:
        identifier = row[key]
        if identifier in result:
            raise ValueError(f"编号「{identifier}」重复。")
        result[identifier] = value(row)
    return result


class HandScoreRuleForm(QDialog):
    def __init__(self, project, original=None, parent=None, section=None):
        super().__init__(parent)
        self.project = project
        self.original = original
        self.result_project = None
        title, hint = _SECTIONS.get(section, (
            "和牌计分规则", "先选择牌型字典和和牌来源，再配置分组、计分项和公式。公式按列表顺序计算。",
        ))
        self.setWindowTitle(title)
        self.resize(630, 625)
        layout = QVBoxLayout(self)
        if original is None and section in _SECTIONS:
            hint += " 新建规则时，可切换页签补齐其余必填项。"
        style_dialog(self, title, hint)
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs, 1)
        basic, basic_index = _tab(self.tabs, "来源与预算")
        grouping, group_index = _tab(self.tabs, "分组与组合")
        points, points_index = _tab(self.tabs, "分项与标签")
        outputs, output_index = _tab(self.tabs, "公式与输出")
        initial_tab = {"source": basic_index, "group": group_index, "terms": points_index, "formula": output_index}
        self.tabs.setCurrentIndex(initial_tab.get(section, basic_index))

        row = original or {}
        document = project["document"]
        self.event_ids = [event["id"] for event in document.get("events", ())]
        self.fields = declarations(document)
        self.identifier = QLineEdit(row.get("id", ""))
        self.identifier.setReadOnly(original is not None)
        self.version = QLineEdit(row.get("ruleVersion", "1"))
        dictionaries = {(entry["id"], entry["version"]): entry for entry in author_dictionaries(project)}
        self.dictionaries = dictionaries
        dictionary = row.get("dictionary", {})
        reference = (dictionary["id"], dictionary["version"]) if dictionary else None
        self.dictionary = _picker({key: f"{key[0]} · 版本 {key[1]}" for key in dictionaries}, reference)
        if self.dictionary.count() == 0:
            self.dictionary.addItem("请先配置牌型字典")
            self.dictionary.setEnabled(False)
        self.winning_fact = _picker({event: event for event in self.event_ids}, row.get("winningFactPort"))
        self.enumeration = QSpinBox()
        self.scoring = QSpinBox()
        for name, control in (("enumeration", self.enumeration), ("scoring", self.scoring)):
            control.setRange(1, 100000)
            control.setValue(row.get("maxWork", {}).get(name, 500))
        self.facts = _Rows("事实绑定", [dict(spec, id=key) for key, spec in row.get("factBindings", {}).items()],
                           self.fact_form, lambda entry: f"{entry['id']} ← {entry['port']} · {entry['type']}")
        for label, control in (
            ("规则编号", self.identifier), ("规则版本", self.version), ("牌型字典", self.dictionary),
            ("和牌来源事件", self.winning_fact), ("枚举费用上限", self.enumeration),
            ("计分费用上限", self.scoring), ("事实绑定", self.facts),
        ):
            basic.addRow(label, control)

        self.roles = _Rows("角色", row.get("roles", ()), self.role_form,
                           lambda entry: f"{entry['id']} · {entry['size']} 张")
        self.layouts = _Rows("布局", row.get("layouts", ()), self.layout_form,
                             lambda entry: f"{entry['id']} · " + " → ".join(entry["groups"]))
        grouping.addRow("每组要求", self.roles)
        grouping.addRow("组合方式", self.layouts)

        self.terms = _Rows("计分项", row.get("terms", ()), self.term_form,
                           lambda entry: f"{entry['id']} · {entry['tagId']} · {entry['value']} {entry['unit']}")
        eligibility = row.get("eligibility", {"mode": "always"})
        self.eligibility = _picker({"always": "全部合法解释都有资格", "any_tag": "至少命中一个所选标签"},
                                   eligibility["mode"])
        self.tags = _Rows("资格标签", eligibility.get("tags", ()), self.tag_form, str)
        self.eligibility.currentIndexChanged.connect(self.update_eligibility)
        points.addRow("计分项", self.terms)
        points.addRow("资格规则", self.eligibility)
        points.addRow("资格标签", self.tags)
        self.update_eligibility()

        self.formulas = _Rows("公式", row.get("formulas", ()), self.formula_form,
                              lambda entry: f"{entry['id']} · {_OPERATIONS[entry['op']]}", ordered=True)
        self.outputs = _Rows("具名输出", row.get("outputs", ()), self.output_form,
                             lambda entry: f"{entry['id']} ← {entry['nodeId']}")
        outputs.addRow("有序公式", self.formulas)
        outputs.addRow("具名输出", self.outputs)
        self.copy_sets = {
            group_index: (self.roles, self.layouts),
            points_index: (self.terms, self.tags),
            output_index: (self.formulas, self.outputs),
        }
        self.copy_sources = {rule["id"]: rule for rule in hand_score_rules(project)
                             if rule["id"] != row.get("id")}
        self.part_types = {group_index: "group", points_index: "terms", output_index: "formula"}
        for page, index in ((grouping, group_index), (points, points_index), (outputs, output_index)):
            actions = QHBoxLayout()
            _button(actions, "打开片段…", lambda checked=False, tab=index: self.open_part(tab))
            _button(actions, "另存本页…", lambda checked=False, tab=index: self.save_part(tab))
            if self.copy_sources:
                _button(actions, "从其他规则复制…", lambda checked=False, tab=index: self.copy_page(tab))
            page.insertRow(0, actions)
        self.sections = {
            "dictionary": (basic_index, self.dictionary), "winningFactPort": (basic_index, self.winning_fact),
            "factBindings": (basic_index, self.facts), "roles": (group_index, self.roles),
            "layouts": (group_index, self.layouts), "terms": (points_index, self.terms),
            "eligibility": (points_index, self.tags), "formulas": (output_index, self.formulas),
            "outputs": (output_index, self.outputs), "maxWork": (basic_index, self.enumeration),
        }
        self.status = _notice()
        layout.addWidget(self.status)
        self.confirm = _buttons(layout, self, "检查并确认规则")
        self.confirm.setEnabled(bool(dictionaries))
        if not dictionaries:
            self.status.setText("工程没有牌型字典。配置字典后可新建和牌计分规则。")

    def save_part(self, index):
        from .material_document import _qsavefile_write

        section = self.part_types[index]
        first, second = self.copy_sets[index]
        if section == "group":
            data = dict(roles=first.rows, layouts=second.rows)
        elif section == "terms":
            eligibility = dict(mode=self.eligibility.currentData())
            if eligibility["mode"] == "any_tag":
                eligibility["tags"] = second.rows
            data = dict(terms=first.rows, eligibility=eligibility)
        else:
            data = dict(formulas=first.rows, outputs=second.rows)
        part = dict(format="score-part/1", section=section, **data)
        try:
            check_score_part(part, section)
        except ValueError as error:
            self.status.setText(str(error))
            return
        path, _ = QFileDialog.getSaveFileName(self, "另存本页", self.tabs.tabText(index) + ".json", "JSON (*.json)")
        if path:
            ok, message = _qsavefile_write(Path(path), json.dumps(part, ensure_ascii=False, indent=2) + "\n")
            self.status.setText("本页已单独保存。可以在另一份工程里打开这个片段。" if ok else message)

    def open_part(self, index):
        if any(widget.rows for widget in self.copy_sets[index]):
            self.status.setText("请在空白页打开，或先移除已有条目。")
            return
        path, _ = QFileDialog.getOpenFileName(self, "打开本页片段", "", "JSON (*.json)")
        if not path:
            return
        try:
            rule = json.loads(Path(path).read_text(encoding="utf-8-sig"))
            check_score_part(rule, self.part_types[index])
        except (OSError, ValueError) as error:
            self.status.setText(f"打开失败。{error}")
            return
        self._fill_page(index, rule, Path(path).name)

    def copy_page(self, index):
        widgets = self.copy_sets[index]
        if any(widget.rows for widget in widgets):
            self.status.setText("本页已有内容。请在空白页复制，或先移除不需要的条目。")
            return
        name, ok = QInputDialog.getItem(self, "复制本页", "来源规则", list(self.copy_sources), 0, False)
        if not ok:
            return
        self._fill_page(index, self.copy_sources[name], name)

    def _fill_page(self, index, rule, name):
        widgets = self.copy_sets[index]
        if widgets[0] is self.roles:
            rows = rule["roles"], rule["layouts"]
        elif widgets[0] is self.terms:
            rows = rule["terms"], rule["eligibility"].get("tags", [])
            self.eligibility.setCurrentIndex(self.eligibility.findData(rule["eligibility"]["mode"]))
        else:
            rows = rule["formulas"], rule["outputs"]
        for widget, values in zip(widgets, rows):
            widget.rows = deepcopy(values)
            widget.refresh()
        self.status.setText(f"已从 {name} 复制。请核对本规则使用的属性和计分项，再确认。")

    def update_eligibility(self):
        self.tags.setEnabled(self.eligibility.currentData() == "any_tag")

    def fact_form(self, parent, original):
        row = original or {}
        dialog = _Entry(parent, "事实绑定", "从本局属性绑定真实事实，供计分条件读取。")
        identifier = dialog.text("事实编号", row.get("id", ""))
        kind = dialog.choose("事实类型", _FACT_TYPES, row.get("type"))
        port = dialog.choose("属性端口", {field["id"]: field["id"] for field in self.fields}, row.get("port"))
        dialog.collect = lambda: {"id": _required(identifier.text(), "事实编号"), "type": kind.currentData(),
                                  "port": _required(port.currentData(), "属性端口")}
        return dialog

    def role_form(self, parent, original):
        row = original or {}
        dialog = _Entry(parent, "每组要求", "同一角色在布局中可出现多次。不同的规则职责请使用不同角色编号。")
        identifier = dialog.text("角色编号", row.get("id", ""))
        size = dialog.text("每组张数", row.get("size", 1))
        fixed = dialog.text("固定组标签（可空）", row.get("fixedTag", ""))
        dictionary = self.dictionaries.get(self.dictionary.currentData(), {})
        field_orders = dictionary.get("fieldOrders", {})
        equal = _checklist(field_orders, row.get("equalFields", ()))
        distinct = _checklist(field_orders, row.get("distinctFields", ()))
        dialog.form.addRow("组内同值字段", equal)
        dialog.form.addRow("组内互异字段", distinct)
        sequence = row.get("sequence", {})
        field = dialog.choose("连续序位字段", {"": "不要求连续", **{key: key for key in field_orders}},
                              sequence.get("field", ""))
        step = dialog.text("序位步长", sequence.get("step", 1))
        field.currentIndexChanged.connect(lambda: step.setEnabled(bool(field.currentData())))
        step.setEnabled(bool(field.currentData()))

        def allowed_form(owner, existing):
            entry = existing or {}
            sub = _Entry(owner, "字段允许值", "勾选该字段允许的值。清空全部勾选会禁止该字段的任何值。")
            picker = sub.choose("字典字段", {key: key for key in field_orders}, entry.get("field"))
            saved = {entry["field"]: entry["values"]} if entry else {}
            values = _checklist(field_orders.get(picker.currentData(), ()), entry.get("values", ()))
            sub.form.addRow("允许值", values)

            def switch():
                new = _checklist(field_orders.get(picker.currentData(), ()), saved.get(picker.currentData(), ()))
                values.clear()
                while new.count():
                    values.addItem(new.takeItem(0))
                new.deleteLater()

            picker.currentIndexChanged.connect(switch)
            sub.collect = lambda: {"field": _required(picker.currentData(), "字典字段"), "values": _checked(values)}
            return sub

        allowed = _Rows("字段允许值", [{"field": key, "values": value} for key, value in row.get("allowed", {}).items()],
                        allowed_form, lambda entry: f"{entry['field']} · " + "、".join(map(str, entry["values"])))
        dialog.form.addRow("字段允许域", allowed)

        def collect():
            item = {"id": _required(identifier.text(), "角色编号"), "size": _number(size.text(), "每组张数")}
            if fixed.text():
                item["fixedTag"] = fixed.text()
            for name, listing in (("equalFields", equal), ("distinctFields", distinct)):
                fields = _checked(listing)
                if fields or name in row:
                    item[name] = fields
            if field.currentData():
                item["sequence"] = {"field": field.currentData(), "step": _number(step.text(), "序位步长")}
            if allowed.rows or "allowed" in row:
                item["allowed"] = _as_mapping(allowed.rows, "field", lambda entry: entry["values"])
            return item

        dialog.collect = collect
        return dialog

    def layout_form(self, parent, original):
        row = original or {}
        dialog = _Entry(parent, "组合方式", "按顺序添加角色槽。每个合法解释恰好覆盖全部输入牌。")
        identifier = dialog.text("布局编号", row.get("id", ""))
        groups = _scalar_rows("角色槽", row.get("groups", ()), [role["id"] for role in self.roles.rows])
        dialog.form.addRow("角色槽顺序", groups)
        dialog.collect = lambda: {"id": _required(identifier.text(), "布局编号"), "groups": list(groups.rows)}
        return dialog

    def tag_form(self, parent, original):
        dialog = _Entry(parent, "资格标签")
        picker = dialog.choose("任一标签", {row["tagId"]: row["tagId"] for row in self.terms.rows}, original)
        dialog.collect = lambda: _required(picker.currentData(), "标签")
        return dialog

    def term_form(self, parent, original):
        row = original or {}
        dialog = _Entry(parent, "计分项", "所有条件都成立时计入此项。没有条件时恒成立。")
        identifier = dialog.text("计分项编号", row.get("id", ""))
        tag = dialog.text("规则标签", row.get("tagId", ""))
        unit = dialog.text("单位", row.get("unit", ""))
        value = dialog.text("整数值", row.get("value", 0))
        predicates = _Rows("计分条件", row.get("when", ()), self.predicate_form,
                           lambda entry: _PREDICATES[entry["kind"]] + " · " +
                           " / ".join(str(part) for key, part in entry.items() if key != "kind"))
        dialog.form.addRow("全部满足", predicates)
        dialog.collect = lambda: {
            "id": _required(identifier.text(), "计分项编号"), "tagId": _required(tag.text(), "规则标签"),
            "unit": _required(unit.text(), "单位"), "value": _number(value.text(), "整数值"),
            "when": list(predicates.rows),
        }
        return dialog

    def predicate_form(self, parent, original):
        row = original or {}
        dialog = _Entry(parent, "计分条件")
        kind = dialog.choose("条件类型", _PREDICATES, row.get("kind"))
        layout = dialog.choose("组合方式", {item["id"]: item["id"] for item in self.layouts.rows}, row.get("id"))
        role = dialog.choose("每组要求", {item["id"]: item["id"] for item in self.roles.rows}, row.get("roleId"))
        minimum = dialog.text("最少组数", row.get("min", 0))
        maximum = dialog.text("最多组数", row.get("max", 64))
        source = dialog.choose("来源事件", {item: item for item in self.event_ids}, row.get("sourceKind"))
        fact_types = {item["id"]: item["type"] for item in self.facts.rows}
        fact = dialog.choose("事实编号", {item: item for item in fact_types}, row.get("factId"))
        raw_value = row.get("value", "")
        value = dialog.text("比较值", raw_value if type(raw_value) is not bool else "")
        boolean = dialog.choose("比较值", {True: "是", False: "否"}, raw_value if type(raw_value) is bool else None)

        def sync():
            fields = {
                "layout": (layout,), "group_count": (role, minimum, maximum), "winning_group": (role,),
                "winning_source": (source,), "fact_equals": (fact, boolean if fact_types.get(fact.currentData())
                                                           == "boolean" else value),
            }[kind.currentData()]
            for control in (layout, role, minimum, maximum, source, fact, value, boolean):
                dialog.form.setRowVisible(control, control in fields)

        def collect():
            match kind.currentData():
                case "layout":
                    fields = {"id": _required(layout.currentData(), "布局")}
                case "group_count":
                    fields = {"roleId": _required(role.currentData(), "角色"),
                              "min": _number(minimum.text(), "最少组数"), "max": _number(maximum.text(), "最多组数")}
                case "winning_group":
                    fields = {"roleId": _required(role.currentData(), "角色")}
                case "winning_source":
                    fields = {"sourceKind": _required(source.currentData(), "来源事件")}
                case "fact_equals":
                    fact_id = _required(fact.currentData(), "事实编号")
                    fact_type = fact_types.get(fact_id)
                    typed = (boolean.currentData() if fact_type == "boolean" else
                             _number(value.text(), "比较值") if fact_type == "integer" else value.text())
                    fields = {"factId": fact_id, "value": typed}
            return {"kind": kind.currentData(), **fields}

        kind.currentIndexChanged.connect(sync)
        fact.currentIndexChanged.connect(sync)
        sync()
        dialog.collect = collect
        return dialog

    def formula_form(self, parent, original):
        row = original or {}
        dialog = _Entry(parent, "公式节点", "输入选择之前的公式节点。编辑公式列表可用上移和下移改变顺序。")
        identifier = dialog.text("节点编号", row.get("id", ""))
        op = dialog.choose("运算", _OPERATIONS, row.get("op"))
        unit = dialog.text("输出单位", row.get("unit", ""))
        value = dialog.text("常量值", row.get("value", 0))
        term = dialog.choose("计分项", {item["id"]: item["id"] for item in self.terms.rows}, row.get("termId"))
        previous = []
        for item in self.formulas.rows:
            if item is original:
                break
            previous.append(item["id"])
        source = dialog.choose("输入节点", {item: item for item in previous}, row.get("input"))
        inputs = _scalar_rows("合计输入节点", row.get("inputs", ()), previous)
        dialog.form.addRow("合计输入节点", inputs)
        factor = dialog.text("整数因子", row.get("factor", 1))
        step = dialog.text("舍入步幅", row.get("step", 1))
        rounding = dialog.choose("舍入方式", _ROUNDING, row.get("mode"))
        tiers = _Rows("档位", row.get("tiers", ()), self.tier_form,
                      lambda entry: f"从 {entry['min']} 起 → {entry['value']}", ordered=True)
        dialog.form.addRow("档位（下界递增）", tiers)

        def sync():
            visible = {
                "constant": (unit, value), "term": (term,), "sum": (inputs,),
                "scale": (source, factor), "round": (source, step, rounding),
                "tier": (source, unit, tiers),
            }[op.currentData()]
            for control in (unit, value, term, source, inputs, factor, step, rounding, tiers):
                dialog.form.setRowVisible(control, control in visible)

        def collect():
            match op.currentData():
                case "constant":
                    fields = {"unit": _required(unit.text(), "输出单位"), "value": _number(value.text(), "常量值")}
                case "term":
                    fields = {"termId": _required(term.currentData(), "计分项")}
                case "sum":
                    fields = {"inputs": list(inputs.rows)}
                case "scale":
                    fields = {"input": _required(source.currentData(), "输入节点"),
                              "factor": _number(factor.text(), "整数因子")}
                case "round":
                    fields = {"input": _required(source.currentData(), "输入节点"),
                              "step": _number(step.text(), "舍入步幅"), "mode": rounding.currentData()}
                case "tier":
                    fields = {"input": _required(source.currentData(), "输入节点"),
                              "unit": _required(unit.text(), "输出单位"), "tiers": list(tiers.rows)}
            return {"id": _required(identifier.text(), "节点编号"), "op": op.currentData(), **fields}

        op.currentIndexChanged.connect(sync)
        sync()
        dialog.collect = collect
        return dialog

    def tier_form(self, parent, original):
        row = original or {}
        dialog = _Entry(parent, "公式档位", "取输入不低于下界的最后一档。")
        bound = dialog.text("输入下界（含）", row.get("min", 0))
        value = dialog.text("档位输出", row.get("value", 0))
        dialog.collect = lambda: {"min": _number(bound.text(), "输入下界"), "value": _number(value.text(), "档位输出")}
        return dialog

    def output_form(self, parent, original):
        row = original or {}
        dialog = _Entry(parent, "具名输出")
        identifier = dialog.text("输出编号", row.get("id", ""))
        node = dialog.choose("公式节点", {item["id"]: item["id"] for item in self.formulas.rows}, row.get("nodeId"))
        dialog.collect = lambda: {"id": _required(identifier.text(), "输出编号"),
                                  "nodeId": _required(node.currentData(), "公式节点")}
        return dialog

    def rule(self):
        dictionary = self.dictionary.currentData()
        if dictionary is None:
            raise ValueError("请选择牌型字典。")
        eligibility = {"mode": self.eligibility.currentData()}
        if eligibility["mode"] == "any_tag":
            eligibility["tags"] = list(self.tags.rows)
        return {
            "kind": KIND, "id": _required(self.identifier.text(), "规则编号"),
            "ruleVersion": _required(self.version.text(), "规则版本"),
            "dictionary": dict(zip(("id", "version"), dictionary)),
            "winningFactPort": _required(self.winning_fact.currentData(), "和牌来源事件"),
            "factBindings": _as_mapping(self.facts.rows, "id", lambda row: {"type": row["type"], "port": row["port"]}),
            "roles": list(self.roles.rows), "layouts": list(self.layouts.rows), "terms": list(self.terms.rows),
            "eligibility": eligibility, "formulas": list(self.formulas.rows), "outputs": list(self.outputs.rows),
            "maxWork": {"enumeration": self.enumeration.value(), "scoring": self.scoring.value()},
        }

    def accept(self):
        try:
            row = self.rule()
        except ValueError as error:
            self.status.setText(str(error))
            return
        result = apply_hand_score_rule(self.project, HandScoreEdit(row["id"], row, self.original is None))
        if not result.ok:
            diagnostic = result.diagnostics[0]
            self.status.setText(str(diagnostic))
            parts = diagnostic.path.split("/")
            if len(parts) > 3 and parts[1] == "queries" and parts[3] in self.sections:
                tab, control = self.sections[parts[3]]
                self.tabs.setCurrentIndex(tab)
                if isinstance(control, _Rows):
                    if len(parts) > 4 and parts[4].isdigit():
                        control.listing.setCurrentRow(int(parts[4]))
                    control.listing.setFocus()
                else:
                    control.setFocus()
            return
        self.result_project = result.package
        super().accept()


class HandScoreEditorDialog(QDialog):
    def __init__(self, project, parent=None, section=None):
        super().__init__(parent)
        self.project = project
        self.original = project
        self.section = section
        title, hint = _SECTIONS.get(section, ("和牌计分", "使用现有牌型字典定义解释、计分标签和公式。"))
        self.setWindowTitle(title)
        self.resize(520, 430)
        layout = QVBoxLayout(self)
        style_dialog(self, title, hint)
        self.rules = QListWidget()
        self.rules.setAccessibleName("和牌计分规则")
        layout.addWidget(self.rules, 1)
        actions = QHBoxLayout()
        layout.addLayout(actions)
        self.add = _button(actions, "新建规则", lambda: self.open_form(False))
        self.edit = _button(actions, "编辑规则", lambda: self.open_form(True))
        actions.addStretch()
        self.status = _notice()
        layout.addWidget(self.status)
        self.confirm = _buttons(layout, self, "应用到草稿")
        self.rules.itemDoubleClicked.connect(lambda _: self.open_form(True))
        self.rules.currentRowChanged.connect(lambda index: self.edit.setEnabled(index >= 0))
        self.add.setEnabled(bool(author_dictionaries(project)))
        self.refresh()

    def refresh(self, preferred=None):
        self.rules.clear()
        for row in hand_score_rules(self.project):
            dictionary = row["dictionary"]
            item = QListWidgetItem(f"{row['id']} · 版本 {row['ruleVersion']} · 字典 {dictionary['id']}", self.rules)
            item.setData(_ITEM_DATA, row["id"])
            if row["id"] == preferred:
                self.rules.setCurrentItem(item)
        if self.rules.currentRow() < 0 and self.rules.count():
            self.rules.setCurrentRow(0)
        self.edit.setEnabled(self.rules.currentRow() >= 0)
        self.confirm.setEnabled(self.project != self.original)
        self.status.setText("" if self.rules.count() else (
            "还没有和牌计分规则。" if self.add.isEnabled() else "请先在作者窗口配置牌型字典。"))

    def open_form(self, existing):
        original = None
        if existing:
            item = self.rules.currentItem()
            if item is None:
                return
            original = next(row for row in hand_score_rules(self.project) if row["id"] == item.data(_ITEM_DATA))
        dialog = HandScoreRuleForm(self.project, original, self, self.section)
        try:
            if dialog.exec() == QDialog.DialogCode.Accepted:
                self.project = dialog.result_project
                self.refresh(dialog.identifier.text())
        finally:
            dialog.deleteLater()


def show_hand_score_editor(window, section=None) -> bool:
    """Open hand-score rules with the requested section selected in the rule form."""
    original = window.applied
    if not original or not supported(original):
        window._set_status("请新建或打开双 0.2.12 工程。", error=True)
        return False
    dialog = HandScoreEditorDialog(original, window, section)
    try:
        if dialog.exec() != QDialog.DialogCode.Accepted or dialog.project == original:
            return False
        if window.applied is not original:
            window._set_status("工程已经变化，请重新打开和牌计分配置。", error=True)
            return False
        window._adopt_agent(dialog.project)
        title = _SECTIONS[section][0] if section in _SECTIONS else "和牌计分"
        window._set_status(f"{title}已写入草稿。保存并重新编译后可在调试对局中求值。")
        return True
    finally:
        dialog.deleteLater()



class HandScoreInspectorDialog(QDialog):
    def __init__(self, window, control):
        super().__init__(window)
        self.window = window
        self.control = control
        self.rules = {}
        self.sources = {}
        self.pending = None
        self.result = None
        self.setWindowTitle("调试和牌计分")
        self.resize(710, 650)
        layout = QVBoxLayout(self)
        style_dialog(self, "调试和牌计分", "选择一次摸牌记录，比较不同分组的得分。")
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs, 1)
        setup, _ = _tab(self.tabs, "选择手牌")
        history, self.history_index = _tab(self.tabs, "历史与解释")
        self.rule_picker = _choices({})
        self.source_picker = _choices({})
        self.source_status = _notice()
        self.cards = QListWidget()
        self.cards.setMinimumHeight(110)
        self.cards.setAccessibleName("参与和牌解释的牌")
        self.winning_card = _choices({})
        self.enumeration = QSpinBox()
        self.scoring = QSpinBox()
        for box in (self.enumeration, self.scoring):
            box.setRange(0, 100000)
            box.setSpecialValueText("规则上限")
        for label, control in (
            ("已编译规则", self.rule_picker), ("已提交来源", self.source_picker), ("来源状态", self.source_status),
            ("参与解释的牌（逐项勾选）", self.cards), ("和牌卡", self.winning_card),
            ("枚举预算", self.enumeration), ("计分预算", self.scoring),
        ):
            setup.addRow(label, control)
        self.evaluate = _button(setup, "计算分数并记录", self.evaluate_selection)
        self.retry = _button(setup, "重试同一请求", self.retry_evaluation)
        self.retry.setVisible(False)
        self.record_picker = _choices({})
        history.addRow("历史记录", self.record_picker)
        self.read_history = _button(history, "打开历史记录", self.open_history)
        self.result_status = _notice()
        history.addRow("记录状态", self.result_status)
        self.candidates = QListWidget()
        self.candidates.setAccessibleName("和牌方式列表")
        self.candidates.setMinimumHeight(85)
        history.addRow("合法解释", self.candidates)
        self.details = QPlainTextEdit()
        self.details.setReadOnly(True)
        self.details.setMinimumHeight(150)
        self.details.setAccessibleName("冻结来源、分组、分项、公式值及输出")
        history.addRow(self.details)
        self.status = _notice()
        layout.addWidget(self.status)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.button(QDialogButtonBox.StandardButton.Close).setText("返回调试")
        buttons.rejected.connect(self.reject)
        refresh = buttons.addButton("刷新对局数据", QDialogButtonBox.ButtonRole.ActionRole)
        refresh.clicked.connect(self.refresh)
        layout.addWidget(buttons)

        self.rule_picker.currentIndexChanged.connect(self.sync_sources)
        self.source_picker.currentIndexChanged.connect(self.load_hand)
        self.cards.itemChanged.connect(self.sync_winning_card)
        self.winning_card.currentIndexChanged.connect(self.sync_actions)
        self.record_picker.currentIndexChanged.connect(self.sync_actions)
        self.candidates.currentRowChanged.connect(self.show_candidate)
        self.refresh()

    def _call(self, operation, args, command_id=None):
        if _live_session(self.window, self.control) is None:
            self.status.setText("调试对局已失效。请重新编译并开局。")
            return {}
        try:
            reply = self.control.manager.hand_score_command(
                self.control.session_id, command_id or self.control.next_command_id(), operation, args)
        except OSError:
            self.status.setText("读取对局失败。" if operation != "evaluate" else
                                "求值结果未确认。可用同一请求重试，或刷新后查看历史。")
            return None
        if not reply.get("ok"):
            error = reply.get("error", {})
            self.status.setText(error.get("message", "和牌计分命令失败。"))
            return {}
        return reply["view"]

    def refresh(self):
        self.status.setText("正在读取对局数据…")
        options = self._call("options", {})
        if options is None:
            return
        self.rules = {rule["id"]: rule for rule in options.get("rules", ())}
        self.sources = {source["id"]: source for source in options.get("sources", ())}
        current = self.rule_picker.currentData()
        _options(self.rule_picker, ((rule_id, rule_id) for rule_id in self.rules), current)
        selected = _checked(self.cards)
        self.cards.blockSignals(True)
        self.cards.clear()
        for card in options.get("cards", ()):
            identifier = card["id"] if isinstance(card, dict) else card
            item = QListWidgetItem(identifier, self.cards)
            item.setData(_ITEM_DATA, identifier)
            item.setCheckState(Qt.CheckState.Checked if identifier in selected else Qt.CheckState.Unchecked)
        self.cards.blockSignals(False)
        records = options.get("records", ())
        _options(self.record_picker, ((self._record_label(record), self._record_id(record)) for record in records),
                 self.record_picker.currentData())
        self.sync_sources()
        if options:
            self.status.setText("本次编译没有和牌计分规则。" if not self.rules else "")
        elif not self.rules:
            self.show_result({})
        self.read_history.setToolTip("" if records else "本局还没有已记录的和牌计分结果。")

    @staticmethod
    def _record_id(record):
        return record["id"] if isinstance(record, dict) else record

    @staticmethod
    def _record_label(record):
        if not isinstance(record, dict):
            return record
        label = [record["id"]]
        if record.get("ruleId"):
            label.append(record["ruleId"])
        return " · ".join(label)

    def sync_sources(self):
        rule = self.rules.get(self.rule_picker.currentData(), {})
        rows = [
            (f"{source['eventId']} · {source['id']}", source["id"])
            for source in self.sources.values() if source["eventId"] == rule.get("winningFactPort")
        ]
        _options(self.source_picker, rows, self.source_picker.currentData())
        self.source_picker.setEnabled(bool(rows))
        self.load_hand()

    def load_hand(self):
        source = self.sources.get(self.source_picker.currentData(), {})
        hands = source.get("memberIdsByCard", {})
        if len(hands) == 1:
            card, members = next(iter(hands.items()))
            self.cards.blockSignals(True)
            for i in range(self.cards.count()):
                item = self.cards.item(i)
                item.setCheckState(Qt.Checked if item.data(_ITEM_DATA) in members else Qt.Unchecked)
            self.cards.blockSignals(False)
            self.sync_winning_card()
            self.winning_card.setCurrentIndex(self.winning_card.findData(card))
        else:
            self.sync_winning_card()

    def sync_winning_card(self):
        source = self.sources.get(self.source_picker.currentData())
        if source:
            state = " / ".join(part for part in (source.get("flowId"), source.get("stateId")) if part)
            self.source_status.setText(" · ".join(part for part in (state, source.get("actorId")) if part)
                                       or "已提交，可在求值记录中查看冻结状态。")
        else:
            self.source_status.setText("请先用「代玩家操作」把和牌摸入手牌，再刷新。")
        selected = _checked(self.cards)
        eligible = set(source.get("cardIds", ())) if source else set()
        options = [("请选择和牌卡", None)]
        options.extend((card, card) for card in selected if card in eligible)
        _options(self.winning_card, options, self.winning_card.currentData())
        self.winning_card.setEnabled(len(options) > 1)
        self.sync_actions()

    def sync_actions(self):
        self.evaluate.setEnabled(self.pending is None and self.winning_card.currentData() is not None)
        self.read_history.setEnabled(self.record_picker.currentData() is not None)
        self.retry.setVisible(self.pending is not None)

    def evaluate_selection(self):
        if not self.evaluate.isEnabled():
            return
        rule_id = self.rule_picker.currentData()
        args = {
            "ruleId": rule_id, "sourceRecordId": self.source_picker.currentData(),
            "memberIds": _checked(self.cards), "winningCardId": self.winning_card.currentData(),
        }
        if self.enumeration.value() or self.scoring.value():
            limit = self.rules[rule_id]["maxWork"]
            args["budget"] = {"enumeration": self.enumeration.value() or limit["enumeration"],
                              "scoring": self.scoring.value() or limit["scoring"]}
        self.pending = (self.control.next_command_id(), args)
        self.retry_evaluation()

    def retry_evaluation(self):
        if self.pending is None:
            return
        command_id, args = self.pending
        self.evaluate.setEnabled(False)
        self.retry.setEnabled(False)
        self.status.setText("正在求值…")
        result = self._call("evaluate", args, command_id)
        self.retry.setEnabled(True)
        if result is not None:
            self.pending = None
        self.sync_actions()
        if not result:
            return
        self.refresh()
        self.show_result(result)
        self.tabs.setCurrentIndex(self.history_index)

    def open_history(self):
        record_id = self.record_picker.currentData()
        if record_id is None:
            return
        self.status.setText("正在读取历史…")
        result = self._call("history", {"recordId": record_id})
        if result:
            self.status.clear()
            self.show_result(result)

    def show_result(self, result):
        self.result = result
        self.candidates.clear()
        self.details.clear()
        status = result.get("status")
        if status == "error":
            self.result_status.setText(f"{result['code']} · {result['path']} · {result['message']}")
            return
        if status is None:
            self.result_status.setText("选择历史记录，或切换到「选择手牌」计算分数。")
            return
        record = result["record"]
        self.record_picker.setCurrentIndex(self.record_picker.findData(record["id"]))
        count = len(result["candidates"])
        state = f"{count} 个合法解释" if count else "没有符合布局的解释"
        budget, used = record["budget"], record["used"]
        self.result_status.setText(f"{state} · 枚举 {used['enumeration']}/{budget['enumeration']}"
                                   f" · 计分 {used['scoring']}/{budget['scoring']}")
        self.candidates.addItems([
            f"{index}. {candidate['layoutId']} · " + (" / ".join(
                f"{o['id']} {o['value']}" for o in candidate["outputs"])
                if candidate["status"] == "scored" else "未满足计分条件")
            for index, candidate in enumerate(result["candidates"], 1)
        ])
        if count:
            self.candidates.setCurrentRow(0)
        else:
            self.show_candidate()

    def show_candidate(self):
        result = self.result or {}
        if "record" not in result:
            return
        record = result["record"]
        snapshot = record["snapshot"]
        winning = snapshot["winning"]
        source = winning["source"]
        state = winning["state"]
        lines = [
            f"记录 {record['id']} · 快照 {snapshot['id']}",
            f"规则 {record['rule']['id']} · 字典 {record['dictionary']['id']} · 依据 {self._fields(snapshot['basis'])}",
            f"和牌 {winning['card']['instanceId']} · 玩家 {winning['player']['instanceId']}",
            f"来源 {source['kind']} · 记录 {source['recordId']} · 来源玩家 {source['actor']['instanceId']}",
            f"来源状态 {state['flow']['instanceId']} / {state['realState']['instanceId']} · 记录 {state['recordId']}",
            "", "冻结牌值",
        ]
        lines.extend(f"{card['card']['instanceId']} · {card['definitionId']} · {self._fields(card['fields'])}"
                     f" · 位置凭据 {card['positionEvidenceId']}" for card in snapshot["cards"])
        lines.extend(f"事实 {name} · {entry['value']} · 记录 {entry['recordId']}"
                     for name, entry in snapshot["facts"].items())
        index = self.candidates.currentRow()
        if index >= 0:
            candidate = result["candidates"][index]
            ref = candidate["ref"]
            lines += ["", f"解释 {candidate['layoutId']} · {ref['scopeId']} / {ref['explanationId']}",
                      "标签 " + ("、".join(candidate["tags"]) or "无")]
            for group in candidate["groups"]:
                members = "、".join(member["instanceId"] for member in group["members"])
                fixed = f" · 固定组 {group['fixedGroupId']}" if group.get("fixedGroupId") else ""
                lines.append(f"{group['roleId']} · {members}{fixed}")
            if candidate["status"] == "ineligible":
                lines += ["", "此解释缺少资格标签。"]
            else:
                lines += ["", "命中分项"]
                for term in candidate["terms"]:
                    lines.append(f"{term['termId']} · {term['tagId']} · {term['value']} {term['unit']}")
                    lines.extend(f"  {self._fields(read)}" for read in term["reads"])
                lines += ["", "公式节点值"]
                lines.extend(f"{node['nodeId']} · {node['value']} {node['unit']}" for node in candidate["formulaValues"])
                lines += ["", "具名输出"]
                lines.extend(f"{value['id']} ← {value['nodeId']} · {value['value']} {value['unit']}"
                             for value in candidate["outputs"])
        if index >= 0:
            groups = ["、".join(m["instanceId"] for m in g["members"]) for g in candidate["groups"]]
            overview = ["分组  " + "  /  ".join(groups)]
            if candidate["status"] == "scored":
                overview += ["得分  " + "  ·  ".join(f"{o['id']} {o['value']}" for o in candidate["outputs"])]
            else:
                overview.append("此分组符合牌型，但没有命中规则要求的计分项。")
            lines = overview + ["", "详细依据"] + lines
        self.details.setPlainText("\n".join(lines))

    @staticmethod
    def _fields(values):
        return " · ".join(f"{name}={value}" for name, value in values.items())


def show_hand_score_inspector(window) -> bool:
    control = window._debug_session
    if _live_session(window, control) is None:
        window._set_status("请用当前工程编译并开局，再打开和牌计分调试。", error=True)
        return False
    dialog = HandScoreInspectorDialog(window, control)
    try:
        dialog.exec()
        return True
    finally:
        dialog.deleteLater()

