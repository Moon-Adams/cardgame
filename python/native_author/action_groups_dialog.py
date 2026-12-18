"""Native Qt forms for reusable actions and their event placements."""
from __future__ import annotations

from copy import deepcopy
from functools import partial

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLabel,
    QLineEdit, QListWidget, QListWidgetItem, QPushButton, QScrollArea,
    QTabWidget, QVBoxLayout, QWidget,
)

from . import action_groups as ag
from .rules_assembly import catalog_for_version

_METHODS = {
    "T.CARD_FLIP": ("翻牌", "cardRef"),
    "Z.FACE": ("设置区域内物料的朝向", "regionRef"),
    "Z.TRANSFER": ("区域转移", "regionRef"),
}
_LABELS = {
    "receiver": "接收对象", "member": "区域内对象", "members": "要转移的对象",
    "target": "目标区域", "facing": "朝向",
}
_SEGMENT_LABELS = {"payment": "支付段", "result": "结果段"}
_MEMBER_SET = "bounded_set<objectRef>"
_REF_KIND = {"cardRef": "material", "materialRef": "material",
             "playerRef": "player", "regionRef": "region", "matchRef": "match"}
_OBJECT_TYPES = {"cardRef", "materialRef", "playerRef", "regionRef"}


def _combo(rows=(), selected=None, *, prompt=None):
    combo = QComboBox()
    combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    combo.setMinimumContentsLength(12)
    if prompt:
        combo.addItem(prompt, None)
    for label, value in rows:
        combo.addItem(label, value)
    if selected is not None:
        index = next((i for i in range(combo.count()) if combo.itemData(i) == selected), -1)
        if index < 0:
            combo.addItem(f"不可用 · {selected}", selected)
            index = combo.count() - 1
            combo.model().item(index).setEnabled(False)
        combo.setCurrentIndex(index)
    return combo


def _row(*widgets):
    layout = QHBoxLayout()
    for widget in widgets:
        layout.addWidget(widget)
    return layout


def _status():
    label = QLabel()
    label.setWordWrap(True)
    label.setTextFormat(Qt.TextFormat.PlainText)
    return label


def _buttons(dialog, layout, text="确定"):
    buttons = QDialogButtonBox(
        QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    buttons.button(QDialogButtonBox.StandardButton.Ok).setText(text)
    buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    return buttons.button(QDialogButtonBox.StandardButton.Ok)


def _selected(widget):
    item = widget.currentItem()
    return item.data(Qt.ItemDataRole.UserRole) if item else None


def _fill(widget, rows, selected=None):
    widget.clear()
    for label, value in rows:
        item = QListWidgetItem(label)
        item.setData(Qt.ItemDataRole.UserRole, value)
        widget.addItem(item)
        if value == selected:
            widget.setCurrentItem(item)
    if widget.currentRow() < 0 and widget.count():
        widget.setCurrentRow(0)


def _definitions(project):
    doc = project["document"]
    definitions = list(doc.get("definitions", []))
    for snapshot in project.get("materialImports", []):
        definitions.extend(snapshot.get("materials", []))
    return {row["id"]: row for row in definitions}


def _title(identity, record):
    body = record.get("body") or {}
    title = record.get("name") or body.get("name") or body.get("label")
    return f"{title}（{identity}）" if title and title != identity else identity


def _choices(project, value_type, owner=None):
    definitions = _definitions(project)
    setup = project["document"].get("initialSetup") or {}
    cards = setup.get("cards", [])
    materials = setup.get("materials", [])
    cards_and_objects = [(_title(row["id"], definitions.get(row["definitionId"], {})),
                          {"kind": "material", "instanceId": row["id"]})
                         for row in cards + materials
                         if (owner is None or row["definitionId"] == owner)
                         and (value_type != "cardRef" or row in cards)]
    if value_type in ("cardRef", "materialRef"):
        return cards_and_objects
    if value_type == "owner":
        return [(_title(key, row), key) for key, row in definitions.items()
                if row.get("kind") == "material"
                and (row.get("body") or {}).get("materialKind") == "card"]
    if value_type == "matchRef":
        return [("本局", {"kind": "match", "instanceId": "$match"})]
    kinds = {"region", "player"} if value_type in ("objectRef", _MEMBER_SET) else {
        _REF_KIND.get(value_type)}
    references = [(_title(key, row), {"kind": row["kind"], "instanceId": key})
                  for key, row in definitions.items() if row.get("kind") in kinds]
    return cards_and_objects + references if value_type in ("objectRef", _MEMBER_SET) else references


class _SourceField(QWidget):
    def __init__(self, project, value_type, source=None, *, allow_parameter=False,
                 owner=None, special=False):
        super().__init__()
        self.value_type = value_type
        self.source = source or {}
        self.literal = self.source.get("value")
        label = "选择实例" if value_type in _REF_KIND or value_type == "objectRef" else "固定值"
        modes = [(label, "literal")]
        if allow_parameter:
            modes.append(("由事件挂载时填写", "parameter"))
            if special and value_type in ("cardRef", "objectRef", "materialRef"):
                modes.append(("本动作所属的牌", "specialReceiver"))
        source_kind = self.source.get("source", "literal")
        if source_kind == "parameter" and self.source.get("name") == "receiver":
            source_kind = "specialReceiver"
        self.mode = _combo(modes, source_kind)
        self.name = QLineEdit(self.source.get("name", "") if source_kind == "parameter" else "")
        self.name.setPlaceholderText("参数名，例如 facing")
        self.name.setAccessibleName("参数名")
        self.control = self._literal_editor(project, value_type, owner)
        self.setLayout(_row(self.mode, self.name, self.control))
        self.mode.currentIndexChanged.connect(self._visibility)
        self._visibility()

    def _literal_editor(self, project, value_type, owner):
        if value_type == "string":
            return QLineEdit(self.literal or "")
        if value_type == "enum":
            return _combo([("正面朝上", "face_up"), ("背面朝上", "face_down")],
                          self.literal, prompt="请选择朝向")
        rows = _choices(project, value_type, owner)
        if value_type == _MEMBER_SET:
            widget = QListWidget()
            widget.setAccessibleName("勾选要转移的对象")
            widget.setMaximumHeight(100)
            current = self.literal or []
            for label, value in rows:
                item = QListWidgetItem(label)
                item.setData(Qt.ItemDataRole.UserRole, value)
                checked = value in current or value["instanceId"] in current
                item.setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
                widget.addItem(item)
            return widget
        value = self.literal
        if isinstance(value, str):
            value = next((ref for _, ref in rows if ref["instanceId"] == value), value)
        if isinstance(value, dict) and "region" in value:
            value = {"kind": "region", "instanceId": value["region"]}
        return _combo(rows, value, prompt="请选择对象")

    def _visibility(self):
        mode = self.mode.currentData()
        self.name.setVisible(mode == "parameter")
        self.control.setVisible(mode == "literal")
        if mode == "parameter":
            self.name.setFocus()

    def read(self):
        mode = self.mode.currentData()
        if mode == "parameter":
            name = self.name.text().strip()
            if not name or name == "receiver":
                raise ValueError("请输入参数名。receiver 供牌专属动作保留。")
            return {"source": "parameter", "name": name}
        if mode == "specialReceiver":
            return {"source": "parameter", "name": "receiver"}
        if mode != "literal":
            raise ValueError("此值来源目前不能在表单编辑")
        if isinstance(self.control, QLineEdit):
            value = self.control.text().strip()
        elif isinstance(self.control, QListWidget):
            value = [item.data(Qt.ItemDataRole.UserRole) for i in range(self.control.count())
                     if (item := self.control.item(i)).checkState() == Qt.CheckState.Checked]
        else:
            selected = self.control.currentIndex()
            value = self.control.currentData() if selected >= 0 and (
                self.control.model().item(selected).isEnabled()) else None
        if not value:
            raise ValueError("请选择值")
        if value == self.literal or (
            isinstance(value, dict) and self.literal in (
                value.get("instanceId"), {"region": value.get("instanceId")})):
            value = self.literal
        if self.value_type == _MEMBER_SET and self.literal and [
            item["instanceId"] for item in value
        ] == [one.get("instanceId") if isinstance(one, dict) else one for one in self.literal]:
            value = self.literal
        return {"source": "literal", "value": value}


class _Editor(QDialog):
    def __init__(self, title, parent):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(555, 435)
        layout = QVBoxLayout(self)
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        content = QWidget()
        scroll.setWidget(content)
        self.form = QFormLayout(content)
        self.form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        layout.addWidget(scroll, 1)
        self.status = _status()
        layout.addWidget(self.status)
        self.confirm = _buttons(self, layout)

    def accept(self):
        try:
            self.commit()
        except ValueError as error:
            self.status.setText(str(error))
            return
        super().accept()


def _arguments(editor, project, signature, values, *, allow_parameter=False, special=False):
    fields = {}
    for name, value_type in signature.items():
        field = _SourceField(project, value_type, values.get(name),
                             allow_parameter=allow_parameter, special=special)
        fields[name] = field
        editor.addRow(f"{_LABELS.get(name, name)}", field)
    return fields


def _read_fields(fields):
    values = {}
    for name, field in fields.items():
        try:
            values[name] = field.read()
        except ValueError as error:
            raise ValueError(f"{_LABELS.get(name, name)}：{error}") from error
    return values


class _StepEditor(_Editor):
    def __init__(self, project, definition_id, kind, step, step_id, signatures, parent):
        super().__init__("编辑动作步骤" if step else "添加动作步骤", parent)
        self.project = project
        self.special = kind == "special"
        self.step = step or {}
        self.step_id = step_id
        self.signatures = signatures
        self.targets = {row["id"]: row for row in ag.definitions(project)
                        if row["id"] != definition_id}
        choices = [(label, ("method", key)) for key, (label, _) in _METHODS.items()]
        choices.extend((f"调用{ag.DEFINITION_KINDS[row['kind']]} · {key}", (row["kind"], key))
                       for key, row in self.targets.items())
        selected = (step["kind"], step.get("methodId", step.get("definitionId"))) if step else None
        self.choice = _combo(choices, selected, prompt="请选择动作")
        self.choice.setAccessibleName("动作步骤")
        self.load_form = QFormLayout()
        self.form.addRow("动作", self.choice)
        self.form.addRow(self.load_form)
        self.choice.currentIndexChanged.connect(self.reload_fields)
        self.reload_fields()

    def reload_fields(self):
        while self.load_form.rowCount():
            self.load_form.removeRow(0)
        self.fields = {}
        self.receiver = None
        current = self.choice.currentData()
        if not current or not self.choice.model().item(self.choice.currentIndex()).isEnabled():
            return
        kind, key = current
        existing = self.step if self.step.get("methodId", self.step.get("definitionId")) == key else {}
        owner = None
        if kind == "method":
            receiver_type = _METHODS[key][1]
            signature = self.signatures[key]
        else:
            target = self.targets[key]
            signature = target["parameterTypes"]
            receiver_type = "cardRef" if kind == "special" else None
            owner = target.get("ownerDefinitionId")
        if receiver_type:
            self.receiver = _SourceField(self.project, receiver_type, existing.get("receiver"),
                                         allow_parameter=True, special=self.special, owner=owner)
            self.load_form.addRow("接收对象", self.receiver)
        self.fields = _arguments(self.load_form, self.project, signature,
                                 existing.get("arguments", {}), allow_parameter=True,
                                 special=self.special)

    def commit(self):
        current = self.choice.currentData()
        if not current or not self.choice.model().item(self.choice.currentIndex()).isEnabled():
            raise ValueError("请选择表单支持的动作步骤")
        kind, key = current
        field = "methodId" if kind == "method" else "definitionId"
        self.value = {"kind": kind, "id": self.step_id, field: key,
                      "arguments": _read_fields(self.fields)}
        if self.receiver:
            self.value["receiver"] = _read_fields({"receiver": self.receiver})["receiver"]


def _parameters(steps, signatures, groups, previous):
    inferred = {}
    prior = (previous or {}).get("parameterTypes", {})
    for step in steps:
        key = step.get("methodId")
        if step["kind"] == "method":
            if key not in signatures:
                # Preserve a step authored elsewhere and its declared parameter types.
                used = {value.get("name") for value in (
                    step["receiver"], *step["arguments"].values())}
                inferred.update({name: prior[name] for name in prior if name in used})
                continue
            signature = {"receiver": _METHODS[key][1], **signatures[key]}
        else:
            target = groups[step["definitionId"]]
            signature = dict(target["parameterTypes"])
            if step["kind"] == "special":
                signature["receiver"] = "cardRef"
        sources = dict(step["arguments"])
        if "receiver" in step:
            sources["receiver"] = step["receiver"]
        for field, source in sources.items():
            name = source.get("name")
            if source["source"] != "parameter" or name == "receiver":
                continue
            value_type = signature[field]
            before = inferred.get(name, value_type)
            if before == value_type or (before in _OBJECT_TYPES and value_type == "objectRef"):
                inferred[name] = before
            elif before == "objectRef" and value_type in _OBJECT_TYPES:
                inferred[name] = value_type
            elif {before, value_type} == {"materialRef", "cardRef"}:
                inferred[name] = "cardRef"
            else:
                raise ValueError(f"参数 {name} 在不同步骤需要不同类型，请使用不同名称")
    for name in inferred:
        if inferred[name] == "objectRef" and prior.get(name) in _OBJECT_TYPES:
            inferred[name] = prior[name]
        if inferred[name] == "materialRef" and prior.get(name) == "cardRef":
            inferred[name] = prior[name]
    return inferred


class _DefinitionEditor(_Editor):
    def __init__(self, project, definition, signatures, parent):
        super().__init__("编辑动作定义" if definition else "新建动作定义", parent)
        self.project = project
        self.definition = definition
        self.signatures = signatures
        self.steps = deepcopy((definition or {}).get("steps", []))
        self.identifier = QLineEdit((definition or {}).get("id", ""))
        self.identifier.setAccessibleName("动作名称")
        self.identifier.setPlaceholderText("例如 revealCard")
        self.identifier.setReadOnly(definition is not None)
        self.kind = _combo([(label, key) for key, label in ag.DEFINITION_KINDS.items()],
                           (definition or {}).get("kind"))
        self.kind.setEnabled(definition is None)
        self.owner = _combo(_choices(project, "owner"),
                            (definition or {}).get("ownerDefinitionId"), prompt="请选择牌模板")
        self.owner.setAccessibleName("所属牌模板")
        self.list = QListWidget()
        self.list.setAccessibleName("动作步骤顺序")
        self.list.setMinimumHeight(120)
        self.form.addRow("动作名称（ID）", self.identifier)
        self.form.addRow("类型", self.kind)
        self.form.addRow("所属牌模板", self.owner)
        self.form.addRow(self.list)
        bar = []
        for label, action in (
            ("添加步骤…", partial(self.edit_step, False)),
            ("修改…", partial(self.edit_step, True)),
            ("删除", self.remove_step), ("上移", partial(self.move_step, -1)),
            ("下移", partial(self.move_step, 1)),
        ):
            button = QPushButton(label)
            button.clicked.connect(action)
            bar.append(button)
        (self.add_step_button, self.edit_button, self.remove_button,
         self.up_button, self.down_button) = bar
        self.form.addRow(_row(*bar))
        self.kind.currentIndexChanged.connect(self.toggle_owner)
        self.list.currentRowChanged.connect(self.update_step_buttons)
        self.list.itemDoubleClicked.connect(partial(self.edit_step, True))
        self.toggle_owner()
        self.refresh()

    def toggle_owner(self):
        self.form.setRowVisible(self.owner, self.kind.currentData() == "special")

    def refresh(self, selected=None):
        _fill(self.list, [
            (f"{i + 1}. {_METHODS.get(step.get('methodId'), (step.get('methodId'),))[0]}"
             if step["kind"] == "method" else
             f"{i + 1}. 调用 · {step['definitionId']}", step["id"])
            for i, step in enumerate(self.steps)], selected)
        self.update_step_buttons()

    def update_step_buttons(self):
        row = self.list.currentRow()
        self.edit_button.setEnabled(row >= 0)
        self.remove_button.setEnabled(row >= 0)
        self.up_button.setEnabled(row > 0)
        self.down_button.setEnabled(0 <= row < len(self.steps) - 1)

    def edit_step(self, existing, _item=None):
        row = self.list.currentRow()
        if existing and row < 0:
            return
        step = self.steps[row] if existing else None
        ids = {one["id"] for one in self.steps}
        number = 1
        while f"step{number}" in ids:
            number += 1
        key = step["id"] if existing else f"step{number}"
        dialog = _StepEditor(self.project, self.identifier.text().strip(),
                             self.kind.currentData(), step, key, self.signatures, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        if existing:
            self.steps[row] = dialog.value
        else:
            self.steps.append(dialog.value)
        self.refresh(key)

    def remove_step(self):
        del self.steps[self.list.currentRow()]
        self.refresh()

    def move_step(self, change):
        row = self.list.currentRow()
        target = row + change
        self.steps[row], self.steps[target] = self.steps[target], self.steps[row]
        self.refresh(self.steps[target]["id"])

    def commit(self):
        identity = self.identifier.text().strip()
        if not identity or not self.steps:
            raise ValueError("请输入动作名称并添加至少一个步骤")
        groups = {row["id"]: row for row in ag.definitions(self.project)}
        if self.definition is None and identity in groups:
            raise ValueError("工程里已有同名动作，请另取名称")
        kind = self.kind.currentData()
        value = {"id": identity, "kind": kind, "steps": self.steps,
                 "parameterTypes": _parameters(self.steps, self.signatures, groups, self.definition)}
        if kind == "special":
            owner = self.owner.currentData()
            if owner is None:
                raise ValueError("请选择此动作所属的牌模板")
            value["ownerDefinitionId"] = owner
        result = ag.edit_definition(self.project, identity, definition=value)
        if not result.ok:
            raise ValueError("\n".join(map(str, result.diagnostics)))
        self.result_project = result.package
        self.selection = identity



class _MountEditor(_Editor):
    def __init__(self, project, invocation, default_event, parent):
        super().__init__("修改事件挂载" if invocation else "挂到事件", parent)
        self.project = project
        self.invocation = invocation
        self.binding = (invocation or {}).get("expansionBinding", {})
        self.groups = {one["id"]: one for one in ag.definitions(project)}
        events = project["document"].get("events", [])
        self.event = _combo([(row["id"], row["id"]) for row in events],
                            (invocation or {}).get("eventId", default_event))
        self.event.setAccessibleName("目标事件")
        self.segment = _combo([(label, key) for key, label in _SEGMENT_LABELS.items()], "result")
        self.segment.setAccessibleName("事件段")
        self.position = _combo()
        self.position.setAccessibleName("段内位置")
        self.definition = _combo([(f"{key} · {ag.DEFINITION_KINDS[row['kind']]}", key)
                                  for key, row in self.groups.items()],
                                 self.binding.get("definitionId"))
        self.definition.setAccessibleName("要挂载的动作")
        self.identifier = QLineEdit((invocation or {}).get("id", ""))
        self.identifier.setAccessibleName("挂载名称")
        self.identifier.setPlaceholderText("留空时自动生成")
        self.identifier.setReadOnly(invocation is not None)
        self.form.addRow("要挂载的动作", self.definition)
        self.form.addRow("挂载名称（ID）", self.identifier)
        self.form.addRow("事件", self.event)
        self.form.addRow("事件段", self.segment)
        self.form.addRow("段内位置", self.position)
        self.inputs = QFormLayout()
        self.form.addRow(self.inputs)
        if invocation:
            for segment in ag.SEGMENTS:
                if invocation["id"] in ag.segment_rows(project, self.event.currentData(), segment):
                    self.segment.setCurrentIndex(self.segment.findData(segment))
                    break
        self.event.currentIndexChanged.connect(self.update_positions)
        self.segment.currentIndexChanged.connect(self.update_positions)
        self.definition.currentIndexChanged.connect(self.update_fields)
        self.update_positions()
        self.update_fields()

    def update_positions(self):
        event_id = self.event.currentData()
        segment = self.segment.currentData()
        invocation_id = (self.invocation or {}).get("id")
        whole = ag.segment_rows(self.project, event_id, segment)
        ids = ag.segment_rows(self.project, event_id, segment, excluding=invocation_id)
        limit = ag.insertion_limit(self.project, ids)
        self.position.clear()
        for at in range(limit + 1):
            before = f"在 {ids[at]} 之前" if at < len(ids) else "段末尾"
            self.position.addItem(f"第 {at + 1} 位 · {before}", at)
        current = whole.index(invocation_id) if invocation_id in whole else limit
        self.position.setCurrentIndex(min(current, limit))

    def update_fields(self):
        while self.inputs.rowCount():
            self.inputs.removeRow(0)
        group = self.groups.get(self.definition.currentData())
        self.receiver = None
        self.fields = {}
        if group is None:
            return
        binding = self.binding if self.binding.get("definitionId") == group["id"] else {}
        if group["kind"] == "special":
            self.receiver = _SourceField(self.project, "cardRef", binding.get("receiver"),
                                         owner=group["ownerDefinitionId"])
            self.inputs.addRow("接收的牌", self.receiver)
        self.fields = _arguments(self.inputs, self.project, group["parameterTypes"],
                                 binding.get("arguments", {}))

    def commit(self):
        key = self.definition.currentData()
        event = self.event.currentData()
        if key is None or event is None:
            raise ValueError("请选择已有的动作定义与事件")
        group = self.groups[key]
        binding = {"kind": group["kind"], "definitionId": key,
                   "arguments": _read_fields(self.fields)}
        if self.receiver:
            binding["receiver"] = _read_fields({"receiver": self.receiver})["receiver"]
        identity = self.identifier.text().strip()
        existing_ids = {one["id"] for one in self.project["document"].get("invocations", [])}
        if self.invocation is None and identity in existing_ids:
            raise ValueError("已有同名调用，请使用另一个挂载名称")
        if not identity:
            number = 1
            while f"actionMount{number}" in existing_ids:
                number += 1
            identity = f"actionMount{number}"
        result = ag.edit_mount(self.project, identity, binding=binding, event_id=event,
                               segment=self.segment.currentData(),
                               position=self.position.currentData())
        if not result.ok:
            raise ValueError("\n".join(map(str, result.diagnostics)))
        self.result_project = result.package
        self.selection = identity


def _list_page(widget, actions):
    page = QWidget()
    layout = QVBoxLayout(page)
    layout.addWidget(widget, 1)
    buttons = []
    for label, action in actions:
        button = QPushButton(label)
        button.clicked.connect(action)
        buttons.append(button)
    layout.addLayout(_row(*buttons))
    return page, buttons


class ActionGroupsDialog(QDialog):
    """Adopt the edited project only on confirmation."""

    def __init__(self, project, parent=None, *, event_id=None):
        super().__init__(parent)
        self.setWindowTitle("组合动作与牌专属动作")
        self.resize(655, 495)
        self._opened = deepcopy(dict(project))
        self._candidate = deepcopy(dict(project))
        self._default_event = event_id
        self._adopted = False
        document = project["document"]
        self._version_pair = (document.get("schemaVersion"), document.get("semanticVersion"))
        self.signatures = None

        layout = QVBoxLayout(self)
        self.migration = QPushButton("预览升级到 0.2.12")
        self.migration.clicked.connect(self.preview_upgrade)
        layout.addWidget(self.migration)
        self.status = _status()
        layout.addWidget(self.status)
        self.tabs = QTabWidget()
        self.definitions = QListWidget()
        self.definitions.setAccessibleName("动作定义")
        self.mounts = QListWidget()
        self.mounts.setAccessibleName("事件挂载")
        action_page, action_buttons = _list_page(self.definitions, (
            ("新建动作…", partial(self.open_definition, False)),
            ("修改…", partial(self.open_definition, True)),
            ("删除定义", self.remove_definition),
        ))
        self.add_definition, self.edit_definition, self.delete_definition = action_buttons
        self.tabs.addTab(action_page, "动作定义")
        mount_page, mount_buttons = _list_page(self.mounts, (
            ("挂到事件…", partial(self.open_mount, False)),
            ("修改…", partial(self.open_mount, True)),
            ("拆除挂载", self.remove_mount),
        ))
        self.add_mount, self.edit_mount, self.delete_mount = mount_buttons
        self.tabs.addTab(mount_page, "事件挂载")
        layout.addWidget(self.tabs, 1)
        self.confirm = _buttons(self, layout, "采用")
        self.definitions.currentRowChanged.connect(self.update_buttons)
        self.mounts.currentRowChanged.connect(self.update_buttons)
        self.definitions.itemDoubleClicked.connect(partial(self.open_definition, True))
        self.mounts.itemDoubleClicked.connect(partial(self.open_mount, True))
        self.refresh()
        if self.ready:
            self.status.setText("先定义动作步骤，再选择事件、支付段或结果段及位置。")
        elif self._version_pair == ("0.2.11", "0.2.11"):
            self.status.setText("组合动作需要 0.2.12。可预览升级并编辑，采用后另存为新文件。")
        else:
            self.status.setText("此工程的规则版本不支持组合动作。")

    @property
    def ready(self):
        doc = self._candidate["document"]
        return doc.get("schemaVersion") == doc.get("semanticVersion") == ag.VERSION

    @property
    def project(self):
        return self._candidate if self._adopted else self._opened

    @property
    def changed(self):
        return self._adopted and self._candidate != self._opened

    def accept(self):
        if not self.confirm.isEnabled():
            return
        self._adopted = True
        super().accept()

    def reject(self):
        self._adopted = False
        super().reject()

    def preview_upgrade(self):
        result = ag.preview_upgrade(self._candidate)
        self.apply_result(result, "正在编辑 0.2.12 副本。采用后请另存为新文件。")

    def refresh(self, *, definition=None, mount=None):
        self.migration.setVisible(not self.ready and self._version_pair == ("0.2.11", "0.2.11"))
        self.tabs.setEnabled(self.ready)
        doc = self._candidate["document"]
        groups = ag.definitions(self._candidate)
        _fill(self.definitions, [(f"{one['id']} · {ag.DEFINITION_KINDS[one['kind']]}"
                                  f" · {len(one['steps'])} 步", one["id"])
                                 for one in groups], definition or _selected(self.definitions))
        invocations = {one["id"]: one for one in doc.get("invocations", [])
                       if "expansionBinding" in one}
        rows = []
        for event in doc.get("events", []):
            for segment, label in _SEGMENT_LABELS.items():
                for i, identity in enumerate(ag.segment_rows(self._candidate, event["id"], segment)):
                    if identity in invocations:
                        binding = invocations[identity]["expansionBinding"]
                        rows.append((f"{event['id']} · {label}第 {i + 1} 位 · "
                                     f"{binding['definitionId']}（{identity}）", identity))
        self._mount_by_id = invocations
        _fill(self.mounts, rows, mount or _selected(self.mounts))
        self.update_buttons()

    def update_buttons(self):
        definition = _selected(self.definitions) is not None
        mount = _selected(self.mounts) is not None
        self.edit_definition.setEnabled(definition)
        self.delete_definition.setEnabled(definition)
        self.add_mount.setEnabled(self.definitions.count() > 0
                                  and bool(self._candidate["document"].get("events")))
        self.edit_mount.setEnabled(mount)
        self.delete_mount.setEnabled(mount)
        self.confirm.setEnabled(self.ready and self._candidate != self._opened)

    def apply_result(self, result, message, **selection):
        if not result.ok:
            self.status.setText("\n".join(map(str, result.diagnostics)))
            return
        self._candidate = result.package
        self.refresh(**selection)
        self.status.setText(message)

    def open_definition(self, existing, _item=None):
        if not self.ready:
            return
        identity = _selected(self.definitions) if existing else None
        definition = next((one for one in ag.definitions(self._candidate)
                           if one["id"] == identity), None)
        if self.signatures is None:
            catalog, _ = catalog_for_version(ag.VERSION)
            self.signatures = {
                row["methodId"]: {p["name"]: p["type"] for p in row["parameters"]}
                for row in catalog["methods"] if row["methodId"] in _METHODS
            }
        dialog = _DefinitionEditor(self._candidate, definition, self.signatures, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self._candidate = dialog.result_project
            self.refresh(definition=dialog.selection)
            self.status.setText("动作定义已更新。")

    def open_mount(self, existing, _item=None):
        if not self.ready or not self.add_mount.isEnabled():
            return
        key = _selected(self.mounts) if existing else None
        dialog = _MountEditor(self._candidate, self._mount_by_id.get(key), self._default_event, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self._candidate = dialog.result_project
            self.refresh(mount=dialog.selection)
            self.status.setText("挂载及段内顺序已更新。")

    def remove_definition(self):
        identity = _selected(self.definitions)
        if identity is not None:
            self.apply_result(ag.edit_definition(self._candidate, identity, definition=None),
                              f"已删除动作定义 {identity}。")

    def remove_mount(self):
        identity = _selected(self.mounts)
        if identity is not None:
            self.apply_result(ag.edit_mount(self._candidate, identity, binding=None),
                              f"已拆除 {identity}，可继续复用其动作定义。")

