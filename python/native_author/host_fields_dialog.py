"""Qt authoring and live inspection of versioned host fields."""
from copy import deepcopy
from pathlib import Path
import re

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
    QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QPlainTextEdit,
    QPushButton, QScrollArea, QSpinBox, QTabWidget, QVBoxLayout, QWidget,
)

from rules_v1.compiler.host_fields import KIND, LIMIT, FieldError, key
from rules_v1.domain.errors import BusinessFailure
from rules_v1.runtime.host_fields import fields, history, read_field

from .action_groups import preview_upgrade, save_upgrade_copy
from .card_ui import style_dialog
from .host_rules import (
    HOST_LABELS, HostFieldEdit, HostWrite, apply_host_fields, declarations, host_choices,
    host_label, host_writes, stage_edit, supported, write_placements,
)


_TYPES = {"integer": "整数", "string": "文字", "bool": "是／否"}
_SOURCES = {"fixed": "固定", "instance": "实例值", "difference": "差值（左减右）"}
_VIEWS = {"public": "所有观察者", "owner": "所属玩家", "rule": "仅规则和作者"}
_OPERATIONS = {"set": "设置", "add": "增加", "subtract": "减少", "reset": "重置"}
_SEGMENTS = {"payment": "支付段", "result": "结果段"}


def _options(combo, rows, preferred=None):
    was_blocked = combo.blockSignals(True)
    try:
        combo.clear()
        for label, value in rows:
            combo.addItem(label, value)
        for index in range(combo.count()):
            if combo.itemData(index) == preferred:
                combo.setCurrentIndex(index)
                break
    finally:
        combo.blockSignals(was_blocked)


def _choices(labels):
    combo = QComboBox()
    combo.setMinimumContentsLength(12)
    combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    _options(combo, ((label, value) for value, label in labels.items()))
    return combo


def _scroll_form(layout, *, maximum_height=None):
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    if maximum_height is not None:
        scroll.setMaximumHeight(maximum_height)
    layout.addWidget(scroll, 1 if maximum_height is None else 0)
    content = QWidget()
    scroll.setWidget(content)
    form = QFormLayout(content)
    form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
    return form


def _notice():
    label = QLabel()
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    return label


def _buttons(layout, owner, text):
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    confirm = buttons.button(QDialogButtonBox.StandardButton.Ok)
    confirm.setText(text)
    confirm.setProperty("accent", True)
    buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
    buttons.accepted.connect(owner.accept)
    buttons.rejected.connect(owner.reject)
    layout.addWidget(buttons)
    return confirm


def _number(raw, name):
    text = raw.strip()
    if not re.fullmatch(r"[+-]?[0-9]{1,16}", text) or abs(int(text)) > LIMIT:
        raise ValueError(f"{name}需要安全整数（±{LIMIT}）。")
    return int(text)


def _value_text(value):
    if value is None:
        return "空值"
    if type(value) is bool:
        return "是" if value else "否"
    if value == "":
        return "空文字"
    return str(value)


class _ValueEdit(QWidget):
    """Keep missing, explicit null, false, zero and empty text distinct."""

    def __init__(self, value_present, value=None):
        super().__init__()
        self.mode = _choices({})
        self.text = QLineEdit()
        self.boolean = _choices({True: "是", False: "否"})
        initial = "null" if value_present and value is None else "value" if value_present else "unset"
        _options(self.mode, [("缺省", "unset"), ("空值", "null"), ("指定值", "value")], initial)
        self.text.setText("" if value is None or type(value) is bool else str(value))
        if type(value) is bool:
            self.boolean.setCurrentIndex(self.boolean.findData(value))
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        for widget in (self.mode, self.text, self.boolean):
            layout.addWidget(widget)
        self.value_type = "integer"
        self.mode.currentIndexChanged.connect(self._refresh)
        self._refresh()

    def configure(self, value_type, nullable, optional):
        current = self.mode.currentData()
        options = [("指定值", "value")]
        if optional:
            options.insert(0, ("沿用默认值", "unset"))
        if nullable:
            options.append(("显式空值", "null"))
        _options(self.mode, options, current)
        self.value_type = value_type
        self._refresh()

    def _refresh(self):
        value = self.mode.currentData() == "value"
        self.text.setVisible(value and self.value_type != "bool")
        self.boolean.setVisible(value and self.value_type == "bool")

    def read(self, name):
        mode = self.mode.currentData()
        if mode == "unset":
            return False, None
        if mode == "null":
            return True, None
        if self.value_type == "bool":
            return True, self.boolean.currentData()
        if self.value_type == "integer":
            return True, _number(self.text.text(), name)
        return True, self.text.text()


class HostFieldForm(QDialog):
    def __init__(self, doc, row=None, parent=None):
        super().__init__(parent)
        self.original = row
        row = row or {}
        self.doc = doc
        self.edit = None
        self.setWindowTitle("配置宿主属性")
        self.resize(500, 585)
        layout = QVBoxLayout(self)
        style_dialog(self, "配置宿主属性", "同名属性按宿主区分。跨宿主引用时请选择属性编号。")
        self.form = _scroll_form(layout)
        self.identifier = QLineEdit(row.get("id", ""))
        self.identifier.setMaxLength(128)
        self.identifier.setReadOnly(self.original is not None)
        self.name = QLineEdit(row.get("field", ""))
        self.name.setMaxLength(128)
        self.target = _choices({})
        targets = list(host_choices(doc))
        _options(self.target, [(host_label(target), target) for target in targets], row.get("target"))
        if "target" in row and row["target"] not in targets:
            self.target.insertItem(0, "原宿主已不存在，请重选")
            self.target.setCurrentIndex(0)
        self.source = _choices(_SOURCES)
        self.source.setCurrentIndex(self.source.findData(row.get("source", "instance")))
        self.kind = _choices(_TYPES)
        self.kind.setCurrentIndex(self.kind.findData(row.get("type", "integer")))
        self.view = _choices(_VIEWS)
        self.view.setCurrentIndex(self.view.findData(row.get("view", "public")))
        self.nullable = QCheckBox("允许空值")
        self.nullable.setChecked(row.get("nullable", False))
        self.unit = QLineEdit(row.get("unit", ""))
        self.unit.setMaxLength(128)
        self.minimum = QLineEdit(str(row.get("min", "")))
        self.maximum = QLineEdit(str(row.get("max", "")))
        self.values = {name: _ValueEdit(name in row, row.get(name)) for name in ("default", "initial", "reset")}
        if self.original is None:
            self.values["default"].text.setText("0")
            self.values["reset"].text.setText("0")
        self.writes = {op: QCheckBox(label) for op, label in _OPERATIONS.items()}
        for op, box in self.writes.items():
            box.setChecked(op in row.get("writes", ("set",)))
        self.left, self.right = _choices({}), _choices({})
        previous_fields = [(f"{host_label(field['target'])} · {field['field']}（{field['id']}）", field["id"])
                           for field in declarations(doc) if field["type"] == "integer"
                           and field["id"] != row.get("id")]
        for side, combo in (("left", self.left), ("right", self.right)):
            _options(combo, [("请选择整数字段", None), *previous_fields], row.get(side))
        controls = [
            ("编号", self.identifier), ("名称", self.name), ("宿主", self.target),
            ("来源", self.source), ("值类型", self.kind), ("查看权限", self.view),
            ("空值", self.nullable), ("单位", self.unit), ("最小值", self.minimum),
            ("最大值", self.maximum), ("默认值", self.values["default"]),
            ("开局覆盖", self.values["initial"]), ("重置后的值", self.values["reset"]),
            ("被减字段", self.left), ("减去字段", self.right),
            ("允许写入", self.writes["set"]), ("允许增减", self.writes["add"]),
            ("", self.writes["subtract"]), ("允许重置", self.writes["reset"]),
        ]
        for name, control in controls:
            self.form.addRow(name, control)
        self.status = _notice()
        layout.addWidget(self.status)
        self.confirm = _buttons(layout, self, "确认属性")
        for combo in (self.source, self.kind):
            combo.currentIndexChanged.connect(self.refresh)
        self.nullable.toggled.connect(self.refresh)
        self.writes["reset"].toggled.connect(self.refresh)
        self.refresh()

    def refresh(self):
        source = self.source.currentData()
        difference = source == "difference"
        instance = source == "instance"
        self.kind.setEnabled(not difference)
        value_type = "integer" if difference else self.kind.currentData()
        integer = value_type == "integer"
        for control in (self.unit, self.minimum, self.maximum):
            self.form.setRowVisible(control, integer)
        for control in (self.left, self.right):
            self.form.setRowVisible(control, difference)
        for op, control in self.writes.items():
            self.form.setRowVisible(control, instance and (integer or op in ("set", "reset")))
        for name, control in self.values.items():
            control.configure(value_type, self.nullable.isChecked(), name == "initial")
            self.form.setRowVisible(control, {
                "default": not difference, "initial": instance,
                "reset": instance and self.writes["reset"].isChecked(),
            }[name])

    def accept(self):
        name = self.name.text().strip()
        identifier = self.original["id"] if self.original else self.identifier.text().strip()
        target, source = self.target.currentData(), self.source.currentData()
        if not name or not identifier or target is None:
            self.status.setText("请填写属性名称、编号和宿主。")
            return
        if self.original is None and any(row["id"] == identifier for row in self.doc.get("queries", ())):
            self.status.setText("该查询编号已占用，请换一个编号。")
            return
        value_type = "integer" if source == "difference" else self.kind.currentData()
        row = {
            "kind": KIND, "id": identifier, "field": name, "target": target, "source": source,
            "type": value_type, "view": self.view.currentData(), "writes": [],
        }
        if self.nullable.isChecked() or (self.original and "nullable" in self.original):
            row["nullable"] = self.nullable.isChecked()
        if source == "instance":
            row["writes"] = [op for op, control in self.writes.items() if control.isChecked()
                             and (value_type == "integer" or op in ("set", "reset"))]
            if self.original and set(row["writes"]) == set(self.original["writes"]):
                row["writes"] = list(self.original["writes"])
        if value_type == "integer" and self.unit.text().strip():
            row["unit"] = self.unit.text().strip()
        try:
            if value_type == "integer":
                for name, entry, title in (("min", self.minimum, "最小值"), ("max", self.maximum, "最大值")):
                    if entry.text().strip():
                        row[name] = _number(entry.text(), title)
            if source == "difference":
                left, right = self.left.currentData(), self.right.currentData()
                if left is None or right is None:
                    raise ValueError("请选择差值公式的两个整数字段。")
                row.update(left=left, right=right)
            for name, title in (("default", "默认值"), ("initial", "开局覆盖"), ("reset", "重置值")):
                control = self.values[name]
                if self.form.isRowVisible(control):
                    present, value = control.read(title)
                    if present:
                        row[name] = value
        except ValueError as error:
            self.status.setText(str(error))
            return
        self.edit = HostFieldEdit("field", identifier, row, create=self.original is None)
        super().accept()


class HostWriteForm(QDialog):
    def __init__(self, doc, call=None, parent=None):
        super().__init__(parent)
        self.original = call
        self.doc = doc
        self.edit = None
        self.setWindowTitle("配置事件写入")
        self.resize(470, 410)
        layout = QVBoxLayout(self)
        style_dialog(self, "配置事件写入", "新写入放在所选段的后部，保留末尾的控制动作。")
        self.form = _scroll_form(layout)
        call = call or {}
        parameters = call.get("parameters") or {}
        self.identifier = QLineEdit(call.get("id", ""))
        self.identifier.setReadOnly(self.original is not None)
        self.event = _choices({})
        _options(self.event, [(event["id"], event["id"]) for event in doc.get("events", ())
                              if isinstance(event.get("segments"), dict)], call.get("eventId"))
        placements = list(write_placements(doc, call.get("id")))
        self.segment = _choices(_SEGMENTS)
        self.segment.setCurrentIndex(self.segment.findData(placements[0][1] if placements else "result"))
        self.field = _choices({})
        self.fields = {row["id"]: row for row in declarations(doc) if row["writes"]}
        preferred_field = next((field_id for field_id, row in self.fields.items()
                                if key(row["target"]) == key(call.get("receiverBinding", {}))
                                and row["field"] == parameters.get("fieldPath")), None)
        _options(self.field, [("请选择可写属性", None), *((f"{host_label(row['target'])} · {row['field']}（{field_id}）",
                  field_id) for field_id, row in self.fields.items())], preferred_field)
        self.operation = _choices({})
        self.value = _ValueEdit("value" in parameters, parameters.get("value"))
        for title, widget in (("动作编号", self.identifier), ("事件", self.event), ("写入段", self.segment),
                              ("宿主属性", self.field), ("操作", self.operation), ("参数值", self.value)):
            self.form.addRow(title, widget)
        self.status = _notice()
        layout.addWidget(self.status)
        self.confirm = _buttons(layout, self, "确认写入")
        self.field.currentIndexChanged.connect(self._refresh_operations)
        self.operation.currentIndexChanged.connect(self._refresh_value)
        self._refresh_operations(preferred=parameters.get("operation"))
        if self.event.count() == 0 or not self.fields:
            self.status.setText("先建立有支付或结果段的事件，并为实例属性开放写入。")
            self.confirm.setEnabled(False)

    def _refresh_operations(self, _index=None, *, preferred=None):
        row = self.fields.get(self.field.currentData(), {})
        _options(self.operation, [(_OPERATIONS[op], op) for op in row.get("writes", ())], preferred)
        self._refresh_value()

    def _refresh_value(self):
        row = self.fields.get(self.field.currentData(), {})
        operation = self.operation.currentData()
        self.value.configure(row.get("type", "integer"), operation == "set" and row.get("nullable", False), False)
        self.form.setRowVisible(self.value, operation not in (None, "reset"))

    def accept(self):
        identifier = self.original["id"] if self.original else self.identifier.text().strip()
        event, field, op = self.event.currentData(), self.field.currentData(), self.operation.currentData()
        if not identifier or not event or not field or not op:
            self.status.setText("请填写动作编号并选择事件、宿主属性和操作。")
            return
        if self.original is None and any(row["id"] == identifier for row in self.doc.get("invocations", ())):
            self.status.setText("该动作编号已占用，请换一个编号。")
            return
        try:
            value = None if op == "reset" else self.value.read("参数值")[1]
        except ValueError as error:
            self.status.setText(str(error))
            return
        write = HostWrite(event, self.segment.currentData(), field, op, value)
        self.edit = HostFieldEdit("write", identifier, write, create=self.original is None)
        super().accept()


class HostFieldsDialog(QDialog):
    def __init__(self, project, parent=None, *, upgrade=False):
        super().__init__(parent)
        self._opened = project
        self._draft = deepcopy(project)
        self.edits = []
        self.project = project
        self.changed = False
        self.setWindowTitle("宿主属性与写入")
        self.resize(590, 450)
        layout = QVBoxLayout(self)
        hint = ("采用改动后，请另存为 0.2.12 工程。" if upgrade else
                "配置开局属性，再选择触发写入的事件和支付段或结果段。")
        style_dialog(self, "宿主属性与写入", hint)
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs, 1)
        self.lists = {}
        self.actions = {}
        for collection, name in (("field", "属性"), ("write", "事件写入")):
            page = QWidget()
            body = QVBoxLayout(page)
            items = self.lists[collection] = QListWidget()
            items.setAccessibleName(name + "列表")
            body.addWidget(items, 1)
            tools = QHBoxLayout()
            body.addLayout(tools)
            add, change, remove = (QPushButton(text) for text in ("新增" + name, "编辑", "移除"))
            for button in (add, change, remove):
                tools.addWidget(button)
            self.actions[collection] = (add, change, remove)
            add.clicked.connect(lambda _, which=collection: self.open_form(which))
            change.clicked.connect(lambda _, which=collection: self.open_form(which, existing=True))
            items.itemDoubleClicked.connect(lambda _, which=collection: self.open_form(which, existing=True))
            remove.clicked.connect(lambda _, which=collection: self.remove(which))
            items.currentItemChanged.connect(lambda *_args, which=collection: self.update_actions(which))
            self.tabs.addTab(page, name)
        self.status = _notice()
        layout.addWidget(self.status)
        self.confirm = _buttons(layout, self, "采用改动")
        self.refresh()
        if not supported(project):
            self.status.setText("宿主属性需要 0.2.12。请先另存升级工程。")

    def refresh(self, collection="", select=None):
        doc = self._draft["document"]
        for which in self.lists:
            box = self.lists[which]
            current = select if collection == which else self.selected(which)
            box.clear()
            rows = declarations(doc) if which == "field" else host_writes(doc)
            for row in rows:
                if which == "field":
                    title = f"{host_label(row['target'])} · {row['field']}（{row['id']}） · {_SOURCES[row['source']]}"
                else:
                    target = host_label(row["receiverBinding"])
                    params = row.get("parameters") or {}
                    places = list(write_placements(doc, row["id"]))
                    section = _SEGMENTS[places[0][1]] if len(places) == 1 else "请检查事件段"
                    op = _OPERATIONS.get(params.get("operation"), "请选择操作")
                    title = (f"{row.get('eventId', '')} · {section} · {target} · "
                             f"{params.get('fieldPath', '')} · {op}（{row['id']}）")
                item = QListWidgetItem(title, box)
                item.setData(Qt.ItemDataRole.UserRole, row["id"])
                item.setToolTip(title)
                if current == row["id"]:
                    box.setCurrentItem(item)
            if box.currentRow() < 0 and box.count():
                box.setCurrentRow(0)
            self.update_actions(which)
        self.confirm.setEnabled(bool(self.edits))

    def selected(self, collection):
        item = self.lists[collection].currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item is not None else None

    def update_actions(self, collection):
        allowed = supported(self._draft)
        add, change, remove = self.actions[collection]
        add.setEnabled(allowed)
        change.setEnabled(allowed and bool(self.selected(collection)))
        remove.setEnabled(change.isEnabled())

    def open_form(self, collection, *, existing=False):
        if not supported(self._draft):
            return
        document = self._draft["document"]
        selected = self.selected(collection) if existing else None
        if existing and not selected:
            return
        rows = declarations(document) if collection == "field" else host_writes(document)
        row = next((one for one in rows if one["id"] == selected), None)
        form = HostFieldForm(document, row, self) if collection == "field" else HostWriteForm(document, row, self)
        try:
            if form.exec() == QDialog.DialogCode.Accepted:
                self.stage(form.edit)
        finally:
            form.deleteLater()

    def remove(self, collection):
        identifier = self.selected(collection)
        if identifier:
            self.stage(HostFieldEdit(collection, identifier, None))

    def stage(self, edit):
        try:
            stage_edit(self._draft, edit)
        except FieldError as error:
            self.status.setText(str(error))
            return False
        self.edits.append(edit)
        self.status.setText("改动已暂存。")
        self.refresh(edit.collection, edit.identifier if edit.value is not None else None)
        return True

    def accept(self):
        if not self.edits:
            return
        result = apply_host_fields(self._opened, self.edits)
        if not result.ok:
            self.status.setText(str(result.diagnostics[0]))
            return
        self.project = result.package
        self.changed = bool(result.detail.get("changed"))
        super().accept()


class HostInspectorDialog(QDialog):
    def __init__(self, runtime, parent=None):
        super().__init__(parent)
        self.runtime = runtime
        self.setWindowTitle("宿主属性检查")
        self.resize(650, 525)
        layout = QVBoxLayout(self)
        style_dialog(self, "宿主属性检查", "读取本次开局的当前值和已提交的写入。切换视角可检查可见范围。")
        self.form = _scroll_form(layout, maximum_height=230)
        self.viewer = _choices({})
        _options(self.viewer, [("作者（完整记录）", ("author", None)), ("公开来访者", ("viewer", None)),
                               *((f"玩家 · {player}", ("viewer", player)) for player in runtime.state.players)])
        self.host = QLineEdit()
        self.host.setPlaceholderText("实际宿主身份，留空查看全部")
        self.request = QLineEdit()
        self.request.setPlaceholderText("留空查看全部")
        self.kind = _choices({"": "全部", **HOST_LABELS})
        self.operation = _choices({"": "全部", **_OPERATIONS})
        self.order = _choices({True: "最新在前", False: "最早在前"})
        self.limit = QSpinBox()
        self.limit.setRange(1, 500)
        self.limit.setValue(50)
        for text, control in (("查看视角", self.viewer), ("历史宿主", self.host), ("请求编号", self.request),
                              ("宿主类型", self.kind), ("历史操作", self.operation),
                              ("历史顺序", self.order), ("历史条数", self.limit)):
            self.form.addRow(text, control)
        refresh = QPushButton("刷新对局数据")
        refresh.clicked.connect(self.refresh)
        layout.addWidget(refresh)
        tabs = QTabWidget()
        self.current = self._output(tabs, "当前值")
        self.records = self._output(tabs, "写入历史")
        layout.addWidget(tabs, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.button(QDialogButtonBox.StandardButton.Close).setText("返回调试")
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        for combo in (self.viewer, self.kind, self.operation, self.order):
            combo.currentIndexChanged.connect(self.refresh)
        self.limit.valueChanged.connect(self.refresh)
        self.host.editingFinished.connect(self.refresh)
        self.request.editingFinished.connect(self.refresh)
        self.refresh()

    @staticmethod
    def _output(tabs, label):
        text = QPlainTextEdit()
        text.setReadOnly(True)
        text.setAccessibleName(label)
        tabs.addTab(text, label)
        return text

    def refresh(self):
        perspective, actor = self.viewer.currentData()
        internal = perspective == "author"
        for control in (self.host, self.request, self.kind):
            self.form.setRowVisible(control, internal)
        rt = self.runtime
        declarations_ = fields(rt.compiled)
        lines = []
        for identifier, row in declarations_.items():
            try:
                value = read_field(rt, identifier, actor=actor, internal=internal)
                display = _value_text(value)
                if row.get("unit") and type(value) is int:
                    display += " " + row["unit"]
            except BusinessFailure as error:
                if not internal:
                    continue
                display = error.message
            title = f"{host_label(row['target'])} · {row['field']}（{identifier}）"
            lines.append(f"{title}　{display}")
        empty = "本次编译没有宿主属性。" if internal else "当前视角没有可查看的属性。"
        self.current.setPlainText("\n".join(lines) or empty)

        try:
            rows = history(rt, host=(self.host.text().strip() or None) if internal else None,
                           request=(self.request.text().strip() or None) if internal else None,
                           kind=(self.kind.currentData() or None) if internal else None,
                           operation=self.operation.currentData() or None, limit=self.limit.value(),
                           newest=self.order.currentData(), actor=actor, internal=internal)
        except BusinessFailure as error:
            self.records.setPlainText(error.message)
            return
        lines = []
        for row in rows:
            field = declarations_[row["fieldId"]]
            values = f"{_value_text(row['before'])} → {_value_text(row['after'])}"
            title = f"{field['field']}（{row['fieldId']}） · {_OPERATIONS[row['operation']]} · {values}"
            if internal:
                event = row["event"]
                segment = _SEGMENTS.get(row["segment"], row["segment"])
                title = (f"第 {row['order']} 条 · {row['host']} · {title}\n"
                         f"  {event} · {segment} · {row['invocation']} · 请求 {row['request']}")
            lines.append(title)
        self.records.setPlainText("\n".join(lines) or "没有符合当前视角和筛选条件的写入记录。")


def show_host_editor(window) -> bool:
    original = window.applied
    if original is None:
        window._set_status("请先新建或打开规则工程。", error=True)
        return False
    doc = original["document"]
    upgrade = doc.get("schemaVersion") == doc.get("semanticVersion") == "0.2.11"
    project = original
    if upgrade:
        result = preview_upgrade(original)
        if not result.ok:
            window._set_status(str(result.diagnostics[0]), error=True)
            return False
        project = result.package
    dialog = HostFieldsDialog(project, window, upgrade=upgrade)
    try:
        if dialog.exec() != QDialog.DialogCode.Accepted or not dialog.changed or original is not window.applied:
            return False
        if not upgrade:
            window._adopt_agent(dialog.project)
            window._set_status("宿主属性已写入草稿。保存后可重新编译并开局。")
            return True
        name, _ = QFileDialog.getSaveFileName(window, "另存 0.2.12 宿主属性工程",
                                              "宿主属性.json", "规则工程 (*.json)")
        if not name or original is not window.applied:
            return False
        target = Path(name)
        result = save_upgrade_copy(dialog.project, window.path or window._legacy_source, target)
        if not result.ok:
            window._set_status(str(result.diagnostics[0]), error=True)
            return False
        if window._read_candidate(target) != dialog.project:
            window._set_status("升级副本重读不一致，当前工程已保留。", error=True)
            return False
        window.assistant.new_document()
        window.history.reset()
        window.path, window._legacy_source = target, None
        window._adopt_agent(dialog.project)
        window._mark_clean()
        window._set_status(f"已打开 0.2.12 副本 · {target.name}")
        return True
    finally:
        dialog.deleteLater()


def show_host_inspector(window) -> bool:
    control = window._debug_session
    live = control.manager.sessions.get(control.session_id) if control and not control.closed else None
    if live is None:
        window._set_status("请先编译并开局，再查看宿主的实际值和历史。", error=True)
        return False
    dialog = HostInspectorDialog(live.runtime, window)
    try:
        dialog.exec()
        return True
    finally:
        dialog.deleteLater()
