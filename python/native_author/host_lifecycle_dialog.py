"""Qt author forms and trusted debug controls for host lifecycle slots."""
from copy import deepcopy
import json

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QPlainTextEdit, QPushButton, QSpinBox, QTabWidget,
    QVBoxLayout, QWidget,
)

from .card_ui import style_dialog
from .host_fields_dialog import _buttons, _choices, _notice, _number, _options, _scroll_form
from .host_rules import host_label, supported, write_placements
from .lifecycle_rules import (
    METHODS, OPERATIONS, SLOT_IDS, LifecycleCall, LifecycleEdit, LifecycleEditError,
    apply_host_lifecycle, call_parameters, lifecycle_calls, lifecycle_hosts, lifecycle_rows,
    slot_key, stage_lifecycle_edit,
)
from .material_document import _check_bounded, _reject_constant, _strict_pairs


_TABS = {"timers": "计时器", "registers": "寄存器", "calls": "事件动作"}
_SEGMENTS = {"payment": "支付段", "result": "结果段"}
_UNITS = {"tick": "逻辑刻", "second": "秒", "millisecond": "毫秒"}
_SERVICES = {"clock": "独立计时", "input": "输入批次", "register": "同宿主寄存器"}
_TYPES = {"integer": "整数", "bool": "是／否", "string": "文字", "enum": "枚举",
          "reference": "对象引用", "record": "记录", "list": "列表"}
_LIVE_TABS = {"timers": "计时器", "registers": "寄存器", "rounds": "到期轮次",
              "releases": "释放收据", "pending": "待处理事件", "records": "操作记录"}
_TIMER_STATUS = {"ready": "待启动", "running": "运行中", "paused": "已暂停",
                 "expired": "已到期", "cancelled": "已取消"}


def _choose(rows, preferred=None):
    combo = _choices({})
    _options(combo, rows, preferred)
    return combo


def _label(value, labels):
    return labels.get(value, str(value or "—"))


def _json(value):
    return json.dumps(value, ensure_ascii=False)


def _read_json(text):
    try:
        value = json.loads(text, object_pairs_hook=_strict_pairs, parse_constant=_reject_constant)
        _check_bounded(value)
    except ValueError as error:
        raise ValueError("请填写有效的 JSON 值。") from error
    return value


def _read_id(text, label):
    value = text.strip()
    if not 1 <= len(value) <= 128:
        raise ValueError(f"{label}需要 1–128 个字符。")
    return value


def _event_picker(doc, current):
    rows = [(row.get("name") or row["id"], row["id"]) for row in doc.get("events", ())]
    if current and not any(value == current for _, value in rows):
        rows.append((f"未找到 · {current}", current))
    return _choose([("不触发事件", None), *rows], current)


def _reference_targets(doc):
    return [target for target in lifecycle_hosts(doc) if target["kind"] in ("player", "region", "material")]


def _rule_title(collection, row):
    return f"{host_label(row['target'])} · {row[SLOT_IDS[collection]]}"


class _ValueInput(QWidget):
    def __init__(self, value=None, *, initial_type="json", reference_targets=()):
        super().__init__()
        self.reference_targets = reference_targets
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.text = QLineEdit()
        self.dropdown = _choices({})
        layout.addWidget(self.text)
        layout.addWidget(self.dropdown)
        if value is not None:
            self.text.setText(str(value) if initial_type in ("string", "enum", "integer") else _json(value))
        self.configure(initial_type, preferred=value)

    def configure(self, value_type, enum_values=(), *, preferred=None):
        if preferred is None:
            preferred = self.dropdown.currentData()
        self.value_type = value_type
        options = []
        if value_type == "bool":
            options = [("否", False), ("是", True)]
        elif value_type == "enum":
            options = [(value, value) for value in enum_values]
        elif value_type == "reference" and self.reference_targets:
            options = [(host_label(target), {"matchId": "$match", **target}) for target in self.reference_targets]
            if isinstance(preferred, dict) and preferred not in (value for _, value in options):
                options.append((f"{host_label(preferred)} · 已有引用", preferred))
        _options(self.dropdown, options, preferred)
        self.is_selection = value_type in ("bool", "enum") or bool(options)
        self.dropdown.setVisible(self.is_selection)
        self.text.setVisible(not self.is_selection)
        self.text.setPlaceholderText({
            "integer": "例如 3", "string": "输入文字，可为空", "list": '[1, "甲"]',
            "record": '{"票数": 1}', "reference": '{"matchId":"$match","kind":"player","instanceId":"…"}',
            "json": '例如 3、"超时"、true 或 null',
        }.get(value_type, ""))

    def read(self):
        if self.is_selection:
            selected = self.dropdown.currentData()
            if selected is None:
                raise ValueError("请先配置并选择一个候选值。")
            return selected
        if self.value_type == "integer":
            return _number(self.text.text(), "值")
        if self.value_type == "string":
            return self.text.text()
        return _read_json(self.text.text())


class LifecycleSlotForm(QDialog):
    def __init__(self, doc, collection, row=None, parent=None):
        super().__init__(parent)
        self.doc, self.collection = doc, collection
        self.original = deepcopy(row) if row is not None else None
        data = row or {}
        label = _TABS[collection]
        title = ("编辑" if row else "新增") + label
        self.setWindowTitle(title)
        self.resize(480, 500)
        layout = QVBoxLayout(self)
        style_dialog(self, title)
        self.form = _scroll_form(layout)
        targets = list(lifecycle_hosts(doc))
        target = data.get("target")
        if target and target not in targets:
            targets.append(target)
        self.host = _choose(((host_label(item), item) for item in targets), target)
        self.identifier = QLineEdit(data.get(SLOT_IDS[collection], ""))
        self.identifier.setMaxLength(128)
        self.host.setEnabled(row is None)
        self.identifier.setReadOnly(row is not None)
        self.form.addRow("宿主", self.host)
        self.form.addRow("能力编号", self.identifier)
        if collection == "timers":
            self._timer(data)
        else:
            self._register(data)
        permissions = QWidget()
        choices = QHBoxLayout(permissions)
        choices.setContentsMargins(0, 0, 0, 0)
        self.allowed = {}
        for operation, name in OPERATIONS[collection].items():
            checkbox = self.allowed[operation] = QCheckBox(name)
            checkbox.setChecked(operation in data.get("allowed", OPERATIONS[collection]))
            choices.addWidget(checkbox)
        self.form.addRow("允许的操作", permissions)
        self.status = _notice()
        layout.addWidget(self.status)
        self.confirm = _buttons(layout, self, "暂存")
        self.identifier.setFocus()

    def _timer(self, data):
        self.unit = _choose(((label, value) for value, label in _UNITS.items()), data.get("unit"))
        self.duration = QLineEdit(str(data.get("duration", 0)))
        self.start = _choose([("自动启动", "automatic"), ("由方法启动", "manual")], data.get("start"))
        self.running = _choose([("持续走时", "always"), ("拥有行动资格时走时", "eligible")], data.get("while"))
        self.suspension = _choose([("暂停走时", "pause"), ("继续走时", "continue")], data.get("suspension"))
        service = data.get("service") or {}
        self.service = _choose(((label, value) for value, label in _SERVICES.items()), service.get("kind"))
        self.service_id = _choices({})
        self.service_id.setEditable(True)
        self.output = _choose([("空结果", "empty"), ("缺省结果", "default"),
                               ("指定值", "specified")], data.get("output"))
        self.value = _ValueInput(data.get("value"))
        if "value" in data and data["value"] is None:
            self.value.text.setText("null")
        self.event = _event_picker(self.doc, data.get("eventId"))
        self.delivery = _choose([("全局订阅", "global"), ("当前实状态实例", "state"),
                                 ("实状态与全局订阅", "both")], data.get("delivery"))
        for label, control in (
            ("计时单位", self.unit), ("时长", self.duration), ("启动方式", self.start),
            ("走时条件", self.running), ("宿主挂起时", self.suspension), ("服务对象", self.service),
            ("批次／寄存编号", self.service_id), ("到期结果", self.output), ("结果值", self.value),
            ("到期事件", self.event), ("投递范围", self.delivery),
        ):
            self.form.addRow(label, control)
        self.service.currentIndexChanged.connect(lambda: self._timer_options())
        self.host.currentIndexChanged.connect(lambda: self._timer_options())
        self.output.currentIndexChanged.connect(lambda: self._timer_options())
        self._timer_options(service.get("id", ""))
        if not self.original:
            self.host.currentIndexChanged.connect(self._default_delivery)
            self._default_delivery()

    def _default_delivery(self):
        index = self.delivery.findData("both" if (self.host.currentData() or {}).get("stateId") else "global")
        self.delivery.setCurrentIndex(index)

    def _timer_options(self, preferred=None):
        service = self.service.currentData()
        previous = self.service_id.currentText() if preferred is None else preferred
        declarations = lifecycle_rows(self.doc, "registers")
        if service == "register":
            ids = [row["registerId"] for row in declarations
                   if row["target"] == self.host.currentData() and row["release"] == "deadline"]
        elif service == "input":
            ids = list(dict.fromkeys(
                row if isinstance(row, str) else row["id"]
                for flow in self.doc.get("flows", ()) for row in flow.get("inputRounds", ())
            ))
        else:
            ids = []
        _options(self.service_id, ((identifier, identifier) for identifier in ids), previous)
        if previous or not ids:
            self.service_id.setEditText(previous)
        self.form.setRowVisible(self.service_id, service != "clock")
        self.form.setRowVisible(self.value, self.output.currentData() != "empty")
        hint = ('留空使用空值，或填写 JSON 缺省值' if self.output.currentData() == "default"
                else '例如 3、"超时"、true 或 null')
        self.value.text.setPlaceholderText(hint)

    def _register(self, data):
        self.value_type = _choose(((label, value) for value, label in _TYPES.items()), data.get("type"))
        self.enum_values = QLineEdit("、".join(data.get("enumValues", ())))
        self.enum_values.setPlaceholderText("用顿号分隔，例如 同意、反对")
        self.capacity = QSpinBox()
        self.capacity.setRange(1, 256)
        self.capacity.setValue(data.get("capacity", 1))
        self.write = _choose([("逐条追加", "append"), ("同一提交者覆盖自己的条目", "replaceOwn")], data.get("write"))
        self.has_default = QCheckBox("无条目时使用缺省值")
        self.has_default.setChecked("default" in data)
        self.value = _ValueInput(data.get("default"), initial_type=self.value_type.currentData(),
                                 reference_targets=_reference_targets(self.doc))
        self.release = _choose([("手动释放", "manual"), ("同宿主计时到期", "deadline"),
                                ("达到容量", "capacity")], data.get("release"))
        self.event = _event_picker(self.doc, data.get("eventId"))
        self.end_event = _event_picker(self.doc, data.get("endEventId"))
        self.end_required = QCheckBox("列为终结时的必需工作")
        self.end_required.setChecked(data.get("endRequired", False))
        self.view = _choose([("仅规则和作者", "rule"), ("所属玩家", "owner"),
                             ("所有观察者", "public")], data.get("view"))
        for label, control in (
            ("内容类型", self.value_type), ("枚举候选", self.enum_values), ("条目容量", self.capacity),
            ("写入方式", self.write), ("缺省结果", self.has_default), ("缺省值", self.value),
            ("释放条件", self.release), ("正常释放事件", self.event), ("宿主结束事件", self.end_event),
            ("终结要求", self.end_required), ("可见范围", self.view),
        ):
            self.form.addRow(label, control)
        for signal in (self.value_type.currentIndexChanged, self.enum_values.textChanged, self.has_default.toggled):
            signal.connect(lambda: self._register_options())
        self._register_options(data.get("default"))

    def _enum_choices(self):
        text = self.enum_values.text()
        if self.original and text == "、".join(self.original.get("enumValues", ())):
            return list(self.original.get("enumValues", ()))
        return [part.strip() for part in text.split("、") if part.strip()]

    def _register_options(self, preferred=None):
        value_type = self.value_type.currentData()
        self.form.setRowVisible(self.enum_values, value_type == "enum")
        self.form.setRowVisible(self.value, self.has_default.isChecked())
        self.value.configure(value_type, self._enum_choices(), preferred=preferred)

    def _collect(self):
        target = self.host.currentData()
        if not target:
            raise ValueError("请选择宿主。")
        original = self.original or {}
        identifier = original[SLOT_IDS[self.collection]] if self.original else _read_id(
            self.identifier.text(), "能力编号")
        allowed = [key for key, check in self.allowed.items() if check.isChecked()]
        if "allowed" in original and set(allowed) == set(original["allowed"]):
            allowed = original["allowed"]
        row = {"target": target, SLOT_IDS[self.collection]: identifier, "allowed": allowed}
        if self.event.currentData():
            row["eventId"] = self.event.currentData()
        if self.collection == "timers":
            duration = _number(self.duration.text(), "时长")
            if duration < 0:
                raise ValueError("时长不能小于 0。")
            service = {"kind": self.service.currentData()}
            if service["kind"] != "clock":
                service["id"] = _read_id(self.service_id.currentText(), "服务对象编号")
            elif original.get("service", {}).get("kind") == "clock" and "id" in original["service"]:
                service["id"] = original["service"]["id"]
            row.update(unit=self.unit.currentData(), duration=duration, start=self.start.currentData(),
                       suspension=self.suspension.currentData(), service=service,
                       output=self.output.currentData(), delivery=self.delivery.currentData())
            row["while"] = self.running.currentData()
            if row["output"] == "specified" or (row["output"] == "default" and self.value.text.text().strip()):
                row["value"] = self.value.read()
            elif row["output"] == "empty" and row["output"] == original.get("output") and "value" in original:
                row["value"] = original["value"]
        else:
            row.update(type=self.value_type.currentData(), capacity=self.capacity.value(),
                       write=self.write.currentData(), release=self.release.currentData(),
                       view=self.view.currentData())
            if row["type"] == "enum":
                row["enumValues"] = self._enum_choices()
            if self.has_default.isChecked():
                row["default"] = self.value.read()
            if self.end_event.currentData():
                row["endEventId"] = self.end_event.currentData()
            if self.end_required.isChecked() or "endRequired" in original:
                row["endRequired"] = self.end_required.isChecked()
        return LifecycleEdit(self.collection, slot_key(self.collection, row), row, self.original is None)

    def accept(self):
        try:
            self.edit = self._collect()
        except ValueError as error:
            self.status.setText(str(error))
            return
        super().accept()


class _OperationFields:
    """The event editor and live debugger produce exactly the same method arguments."""

    def __init__(self, form, *, parameters=None, reference_targets=()):
        self.form = form
        self.original = parameters or {}
        self.operation = _choices({})
        self.deadline_label = QLabel("截止刻")
        self.deadline = QLineEdit(str(self.original.get("deadline", 0)))
        self.reason = QLineEdit((self.original.get("slotRef") or {}).get("reason", ""))
        self.reason.setMaxLength(128)
        self.value = _ValueInput(reference_targets=reference_targets)
        self.form.addRow("操作", self.operation)
        self.form.addRow(self.deadline_label, self.deadline)
        self.form.addRow("原因（可选）", self.reason)
        self.form.addRow("写入值", self.value)
        self.operation.currentIndexChanged.connect(self._refresh)
        self.configure(None, {})

    def configure(self, collection, row, *, initial=False):
        self.collection = collection
        self.row = row
        preferred = (self.original.get("slotRef", {}).get("operation") if initial else
                     self.operation.currentData())
        labels = OPERATIONS.get(collection, {})
        allowed = row.get("allowed", ())
        _options(self.operation, ((label, name) for name, label in labels.items() if name in allowed), preferred)
        if collection == "registers":
            kind = row.get("type")
            value = self.original.get("value") if initial else None
            if initial and value is not None:
                self.value.text.setText(str(value) if kind in ("string", "enum", "integer") else _json(value))
            self.value.configure(kind, row.get("enumValues", ()), preferred=value)
        self._refresh()

    def _refresh(self):
        operation = self.operation.currentData()
        timer = self.collection == "timers"
        self.deadline_label.setText("截止刻（绝对时间）" if operation == "start" else "时长变化（逻辑刻）")
        self.form.setRowVisible(self.deadline, timer and operation in ("start", "adjust"))
        self.form.setRowVisible(self.reason, timer and operation is not None)
        self.form.setRowVisible(self.value, self.collection == "registers" and operation == "write")

    def read(self):
        operation = self.operation.currentData()
        if operation is None:
            raise ValueError("该能力没有开放的操作。")
        deadline = _number(self.deadline.text(), "计时参数") if operation in ("start", "adjust") else 0
        if operation == "start" and deadline < 0:
            raise ValueError("绝对截止刻不能小于 0。")
        value = self.value.read() if operation == "write" else None
        return call_parameters(self.collection, self.row[SLOT_IDS[self.collection]], operation,
                               deadline=deadline, reason=self.reason.text().strip(), value=value)


class LifecycleCallForm(QDialog):
    def __init__(self, doc, call=None, parent=None):
        super().__init__(parent)
        self.doc, self.call = doc, call
        data = call or {}
        places = list(write_placements(doc, data["id"])) if call else []
        event_id, segment = (places[0][0]["id"], places[0][1]) if places else (data.get("eventId"), "result")
        title = "编辑事件动作" if call else "新增事件动作"
        self.setWindowTitle(title)
        self.resize(460, 400)
        layout = QVBoxLayout(self)
        style_dialog(self, title)
        form = _scroll_form(layout)
        self.identifier = QLineEdit(data.get("id", ""))
        self.identifier.setMaxLength(128)
        self.identifier.setReadOnly(call is not None)
        self.event = _choose(((row["id"], row["id"]) for row in doc.get("events", ())
                              if isinstance(row.get("segments"), dict)), event_id)
        self.segment = _choose(((label, name) for name, label in _SEGMENTS.items()), segment)
        method = (data.get("methodBinding") or {}).get("methodId")
        collection = next((key for key, value in METHODS.items() if value == method), None)
        if not collection:
            collection = next((key for key in METHODS if lifecycle_rows(doc, key)), "timers")
        self.collection = _choose(((_TABS[key], key) for key in METHODS), collection)
        self.slot = _choices({})
        for label, control in (("动作编号", self.identifier), ("事件", self.event), ("事件段", self.segment),
                               ("能力类型", self.collection), ("宿主与能力", self.slot)):
            form.addRow(label, control)
        parameters = data.get("parameters") or {}
        ref = parameters.get("slotRef") or {}
        self.operation_fields = _OperationFields(form, parameters=parameters,
                                                  reference_targets=_reference_targets(doc))
        preferred = (*tuple((data.get("receiverBinding") or {}).get(key) for key in
                            ("kind", "instanceId", "stateId")), ref.get(SLOT_IDS[collection]))
        self.collection.currentIndexChanged.connect(lambda: self._fill_slots())
        self.slot.currentIndexChanged.connect(lambda: self._fill_operations())
        self._fill_slots(preferred, initial=True)
        self.status = _notice()
        layout.addWidget(self.status)
        self.confirm = _buttons(layout, self, "暂存")
        if not self.event.count():
            self.status.setText("请先创建带事件段的事件。")
            self.confirm.setEnabled(False)

    def _fill_slots(self, preferred=None, *, initial=False):
        collection = self.collection.currentData()
        rows = [row for row in lifecycle_rows(self.doc, collection) if row["allowed"]]
        preferred_row = next((row for row in rows if slot_key(collection, row) == preferred), None)
        _options(self.slot, ((_rule_title(collection, row), row) for row in rows), preferred_row)
        self._fill_operations(initial=initial)

    def _fill_operations(self, *, initial=False):
        self.operation_fields.configure(self.collection.currentData(), self.slot.currentData() or {}, initial=initial)

    def accept(self):
        try:
            identifier = self.call["id"] if self.call else _read_id(self.identifier.text(), "动作编号")
            slot = self.slot.currentData()
            if not self.event.currentData() or not slot:
                raise ValueError("请选择事件和已开放操作的宿主能力。")
            value = LifecycleCall(self.event.currentData(), self.segment.currentData(),
                                  self.collection.currentData(), slot["target"], self.operation_fields.read())
            self.edit = LifecycleEdit("calls", identifier, value, self.call is None)
        except ValueError as error:
            self.status.setText(str(error))
            return
        super().accept()


class HostLifecycleDialog(QDialog):
    def __init__(self, project, parent=None):
        super().__init__(parent)
        self.project = project
        self._draft = deepcopy(project)
        self.edits = []
        self.changed = False
        self.setWindowTitle("宿主计时与寄存")
        self.resize(570, 410)
        layout = QVBoxLayout(self)
        style_dialog(self, "宿主计时与寄存", "先为宿主添加能力，再把开放的操作绑定到事件段。")
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs, 1)
        self.lists, self.actions, self.empty = {}, {}, {}
        for collection, name in _TABS.items():
            page = QWidget()
            body = QVBoxLayout(page)
            empty = self.empty[collection] = _notice()
            empty.setText(f"还没有{name}。")
            body.addWidget(empty)
            items = self.lists[collection] = QListWidget()
            items.setAccessibleName(name + "列表")
            body.addWidget(items, 1)
            actions = QHBoxLayout()
            body.addLayout(actions)
            buttons = self.actions[collection] = [QPushButton(text) for text in ("新增", "编辑", "移除")]
            for button in buttons:
                actions.addWidget(button)
            buttons[0].clicked.connect(lambda _, which=collection: self.open_form(which))
            buttons[1].clicked.connect(lambda _, which=collection: self.open_form(which, existing=True))
            buttons[2].clicked.connect(lambda _, which=collection: self.remove(which))
            items.itemDoubleClicked.connect(lambda _, which=collection: self.open_form(which, existing=True))
            items.currentItemChanged.connect(lambda *_args, which=collection: self._update_actions(which))
            self.tabs.addTab(page, name)
        self.status = _notice()
        layout.addWidget(self.status)
        self.confirm = _buttons(layout, self, "采用改动")
        self.refresh()

    def _rows(self, collection):
        doc = self._draft["document"]
        if collection == "calls":
            return lifecycle_calls(doc)
        return lifecycle_rows(doc, collection)

    def _identity(self, collection, row):
        return row["id"] if collection == "calls" else slot_key(collection, row)

    def _selected(self, collection):
        current = self.lists[collection].currentItem()
        return current.data(Qt.ItemDataRole.UserRole) if current else None

    def _update_actions(self, collection):
        add, edit, remove = self.actions[collection]
        can_edit = supported(self._draft)
        add.setEnabled(can_edit)
        edit.setEnabled(can_edit and self._selected(collection) is not None)
        remove.setEnabled(edit.isEnabled())

    def refresh(self, edited=None):
        document = self._draft["document"]
        for collection, items in self.lists.items():
            desired = edited.identifier if edited and edited.collection == collection else self._selected(collection)
            items.clear()
            for row in self._rows(collection):
                identity = self._identity(collection, row)
                if collection == "calls":
                    placements = list(write_placements(document, row["id"]))
                    segment = _SEGMENTS[placements[0][1]] if len(placements) == 1 else "待检查事件段"
                    ref = (row.get("parameters") or {}).get("slotRef") or {}
                    family = "timers" if "timerId" in ref else "registers"
                    title = (f"{row.get('eventId', '')} · {segment} · {host_label(row['receiverBinding'])} · "
                             f"{ref.get(SLOT_IDS[family], '—')} {_label(ref.get('operation'), OPERATIONS[family])}"
                             f"（{row['id']}）")
                else:
                    detail = (f"{row['duration']} {_UNITS[row['unit']]}" if collection == "timers" else
                              f"{_TYPES[row['type']]} · 容量 {row['capacity']}")
                    title = f"{_rule_title(collection, row)} · {detail}"
                item = QListWidgetItem(title, items)
                item.setToolTip(title)
                item.setData(Qt.ItemDataRole.UserRole, identity)
                if desired == identity:
                    items.setCurrentItem(item)
            if items.currentRow() < 0 and items.count():
                items.setCurrentRow(0)
            self.empty[collection].setVisible(not items.count())
            self._update_actions(collection)
        self.confirm.setEnabled(bool(self.edits))
        if not supported(self._draft):
            self.status.setText("计时与寄存需要 0.2.12。请先另存升级工程。")

    def open_form(self, collection, *, existing=False):
        if not supported(self._draft):
            return
        identifier = self._selected(collection) if existing else None
        row = next((row for row in self._rows(collection) if self._identity(collection, row) == identifier), None)
        if existing and row is None:
            return
        document = self._draft["document"]
        form = (LifecycleCallForm(document, row, self) if collection == "calls" else
                LifecycleSlotForm(document, collection, row, self))
        try:
            if form.exec() == QDialog.DialogCode.Accepted:
                self.stage(form.edit)
        finally:
            form.deleteLater()

    def remove(self, collection):
        identifier = self._selected(collection)
        if identifier is not None:
            self.stage(LifecycleEdit(collection, identifier, None))

    def stage(self, edit):
        try:
            stage_lifecycle_edit(self._draft, edit)
        except LifecycleEditError as error:
            self.status.setText(str(error))
            return False
        self.edits.append(edit)
        self.refresh(edit)
        self.status.setText("改动已暂存。")
        return True

    def accept(self):
        if not self.edits:
            return
        result = apply_host_lifecycle(self.project, self.edits)
        if not result.ok:
            self.status.setText(str(result.diagnostics[0]))
            return
        self.project = result.package
        self.changed = bool(result.detail["changed"])
        super().accept()


class _LiveOperationDialog(QDialog):
    def __init__(self, collection, row, parent=None, *, reference_targets=()):
        super().__init__(parent)
        self.setWindowTitle("执行宿主操作")
        self.resize(425, 280)
        layout = QVBoxLayout(self)
        style_dialog(self, "执行宿主操作", _rule_title(collection, row))
        self.fields = _OperationFields(_scroll_form(layout), reference_targets=reference_targets)
        self.fields.configure(collection, row)
        self.status = _notice()
        layout.addWidget(self.status)
        self.confirm = _buttons(layout, self, "执行")
        self.confirm.setEnabled(self.fields.operation.count() > 0)

    def accept(self):
        try:
            self.parameters = self.fields.read()
        except ValueError as error:
            self.status.setText(str(error))
            return
        super().accept()


def _live_rows(slots, collection):
    for row in slots.get(collection, ()):
        if isinstance(row.get("target"), dict):
            yield row


def _runtime_title(collection, row):
    if row.get("markerExpiry"):
        return f"标记 {row['hostRef']['instanceId']} · {row['timerId']}（到期自动移除）"
    title = _rule_title(collection, row) if isinstance(row.get("target"), dict) else str(row.get(SLOT_IDS[collection], "—"))
    reference = (row.get("hostRef") or {}).get("instanceId")
    return f"{title} · 实例 {reference}" if reference else title


def _runtime_text(collection, rows):
    if not rows:
        return "暂无记录。"
    lines = []
    for row in rows:
        if collection == "timers":
            deadline = row.get("deadline")
            lines.append(
                f"{_runtime_title(collection, row)}\n"
                f"{_label(row.get('status'), _TIMER_STATUS)} · 代次 {row.get('generation', '—')} "
                f"· 调度 {row.get('schedule', '—')} · 截止 {deadline if deadline is not None else '—'} "
                f"· 剩余 {row.get('remaining', '—')} 刻"
            )
        elif collection == "registers":
            status = row.get("status") or ("已封存" if row.get("sealed") else "可写入")
            entries = row.get("entries", [])
            lines.append(
                f"{_runtime_title(collection, row)}\n"
                f"{_label(status, {'open': '可写入', 'sealed': '已封存', 'released': '已释放'})} "
                f"· 代次 {row.get('generation', '—')} · 条目 {len(entries)}\n{_json(entries)}"
            )
        elif collection == "rounds":
            lines.append(f"逻辑刻 {row.get('at', '—')} · {len(row.get('items', ()))} 项到期\n{_json(row)}")
        elif collection == "releases":
            reason = _label(row.get("reason"),
                            {"normal": "手动", "capacity": "满额", "deadline": "到期", "end": "宿主结束"})
            lines.append(
                f"{row.get('registerId', '—')} · {reason} · 收据 {row.get('releaseId', '—')}"
                f"{' · 使用缺省' if row.get('usedDefault') else ''}\n{_json(row)}"
            )
        else:
            lines.append(_json(row))
    return "\n\n".join(lines)


class HostLifecycleInspector(QDialog):
    def __init__(self, window, control):
        super().__init__(window)
        self.window, self.control = window, control
        self.setWindowTitle("试玩计时与寄存")
        self.resize(620, 520)
        layout = QVBoxLayout(self)
        style_dialog(self, "试玩计时与寄存", "作者调试视图 · 显示当前会话中的完整记录。")
        self.clock = _notice()
        layout.addWidget(self.clock)
        form = _scroll_form(layout, maximum_height=132)
        clock_row = QWidget()
        clock_layout = QHBoxLayout(clock_row)
        clock_layout.setContentsMargins(0, 0, 0, 0)
        self.now = QLineEdit()
        self.now.setPlaceholderText("绝对逻辑刻")
        self.advance_button = QPushButton("推进时钟")
        self.advance_button.setAutoDefault(False)
        self.advance_button.clicked.connect(self.advance)
        clock_layout.addWidget(self.now, 1)
        clock_layout.addWidget(self.advance_button)
        form.addRow("推进到", clock_row)
        operation_row = QWidget()
        operation_layout = QHBoxLayout(operation_row)
        operation_layout.setContentsMargins(0, 0, 0, 0)
        self.slot = _choices({})
        self.operate_button = QPushButton("选择操作…")
        self.operate_button.setAutoDefault(False)
        self.operate_button.clicked.connect(self.choose_operation)
        operation_layout.addWidget(self.slot, 1)
        operation_layout.addWidget(self.operate_button)
        form.addRow("调试宿主", operation_row)
        tabs = QTabWidget()
        layout.addWidget(tabs, 1)
        self.outputs = {}
        for field, label in _LIVE_TABS.items():
            output = self.outputs[field] = QPlainTextEdit()
            output.setReadOnly(True)
            tabs.addTab(output, label)
        self.status = _notice()
        layout.addWidget(self.status)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.button(QDialogButtonBox.StandardButton.Close).setText("关闭")
        buttons.rejected.connect(self.reject)
        refresh = buttons.addButton("刷新记录", QDialogButtonBox.ButtonRole.ActionRole)
        refresh.setAutoDefault(False)
        refresh.clicked.connect(self.refresh)
        layout.addWidget(buttons)
        self.refresh()

    def _slots(self):
        live = _live_session(self.window, self.control)
        return getattr(live.runtime.state, "host_slots", None) if live is not None else None

    def refresh(self):
        slots = self._slots()
        available = isinstance(slots, dict) and "now" in slots
        self.advance_button.setEnabled(available)
        self.now.setEnabled(available)
        if not available:
            self.clock.setText("当前会话没有可用的计时与寄存状态。请编译并重新开局。")
            slots = {}
        else:
            current = slots["now"]
            until = slots.get("until", current)
            pending = f" · 待推进至 {until}" if until > current else ""
            self.clock.setText(f"当前逻辑刻 {current} · 1 刻 = 1 毫秒{pending}")
            self.now.setPlaceholderText(f"不早于 {slots['now']}")
        selected = self.slot.currentData()
        rows = []
        for collection in METHODS:
            for row in _live_rows(slots, collection):
                if row.get("allowed") and not row.get("ended"):
                    token = (collection, slot_key(collection, row), (row.get("hostRef") or {}).get("instanceId"))
                    rows.append((_runtime_title(collection, row), token))
        _options(self.slot, rows, selected)
        self.slot.setEnabled(bool(rows))
        self.operate_button.setEnabled(bool(rows))
        for collection, output in self.outputs.items():
            output.setPlainText(_runtime_text(collection, slots.get(collection, ())))

    def _dispatch(self, operation, *args):
        if "now" not in (self._slots() or {}):
            self.status.setText("试玩会话已关闭或更换。请重新打开检查器。")
            self.refresh()
            return
        control = self.control
        try:
            result = operation(control.session_id, control.next_command_id(), *args)
        except (OSError, RuntimeError):
            self.status.setText("操作结果未明。已刷新记录，请核对当前状态后再决定是否重试。")
        else:
            error = result.get("error") or {}
            if result.get("ok"):
                self.status.setText("操作已执行。")
            else:
                stage = _label(result.get("stage"), {"advance_clock": "推进时钟", "operate_host": "宿主操作",
                                                      "deadline": "到期调度", "session": "会话"})
                message = error.get("message") if isinstance(error, dict) else str(error)
                self.status.setText(f"{stage} · {message or '操作未通过。'}")
        self.refresh()
        self.window._after_debug_command()

    def advance(self):
        slots = self._slots()
        try:
            now = _number(self.now.text(), "目标逻辑刻")
            if not isinstance(slots, dict) or "now" not in slots:
                raise ValueError("当前没有可推进的试玩时钟。")
            if now < slots["now"]:
                raise ValueError("目标逻辑刻不能早于当前时钟。")
        except ValueError as error:
            self.status.setText(str(error))
            return
        self._dispatch(self.control.manager.advance_clock, now)

    def choose_operation(self):
        selected = self.slot.currentData()
        if not selected:
            return
        collection, identifier, instance = selected
        row = next((row for row in _live_rows(self._slots() or {}, collection)
                    if slot_key(collection, row) == identifier
                    and (row.get("hostRef") or {}).get("instanceId") == instance), None)
        if row is None or row.get("ended"):
            self.status.setText("该宿主实例已经失效，请重新选择。")
            self.refresh()
            return
        state = _live_session(self.window, self.control).runtime.state
        targets = [
            {"kind": kind, "instanceId": identifier}
            for kind, objects in (("player", state.players), ("region", state.regions),
                                  ("material", state.member_kinds))
            for identifier in objects
        ]
        dialog = _LiveOperationDialog(collection, row, self, reference_targets=targets)
        try:
            if dialog.exec() == QDialog.DialogCode.Accepted:
                current = self._slots() or {}
                still_live = any(slot_key(collection, item) == identifier and not item.get("ended")
                                 and (item.get("hostRef") or {}).get("instanceId") == instance
                                 for item in _live_rows(current, collection))
                if not still_live:
                    self.status.setText("该宿主实例已经失效，请重新选择。")
                    self.refresh()
                    return
                self._dispatch(self.control.manager.operate_host, row["target"], METHODS[collection],
                               dialog.parameters)
        finally:
            dialog.deleteLater()


def _live_session(window, control):
    if control is None or control is not window._debug_session or control.closed:
        return None
    return control.manager.sessions.get(control.session_id)


def show_lifecycle_editor(window) -> bool:
    original = window.applied
    if original is None:
        window._set_status("请先新建或打开规则工程。", error=True)
        return False
    dialog = HostLifecycleDialog(original, window)
    try:
        if dialog.exec() != QDialog.DialogCode.Accepted or not dialog.changed or original is not window.applied:
            return False
        window._adopt_agent(dialog.project)
        window._set_status("计时与寄存已写入草稿。请保存并重新编译开局。")
        return True
    finally:
        dialog.deleteLater()


def show_lifecycle_inspector(window) -> bool:
    control = window._debug_session
    if _live_session(window, control) is None:
        window._set_status("请先编译并开局，再查看计时和寄存记录。", error=True)
        return False
    dialog = HostLifecycleInspector(window, control)
    try:
        dialog.exec()
        return True
    finally:
        dialog.deleteLater()
