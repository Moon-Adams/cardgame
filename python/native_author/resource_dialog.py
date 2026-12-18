"""Resource authoring and committed quantities in the native rules workspace."""
from __future__ import annotations

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLabel,
    QLineEdit, QListWidget, QListWidgetItem, QPlainTextEdit, QPushButton,
    QScrollArea, QSpinBox, QTabWidget, QVBoxLayout, QWidget,
)

from .action_groups import VERSION, insertion_limit, segment_rows
from .card_ui import style_dialog, tone
from .material_document import SAFE_INTEGER
from .material_rules import (
    KINDS, METHODS, RemoveResourceAction, ResourceAction, StoreEdit, apply_resource_rules,
    resource_choices, resource_profile,
)

USER_DATA = Qt.ItemDataRole.UserRole
OPERATIONS = {
    "transfer": "转移余额或库存", "adjust": "增减余额或库存",
    "convert": "扣减库存并创建实例", "recycle": "保留原实例并移入回收区",
}
METHOD_LABELS = {"Z.QUANTITY": "余额转移", "Z.STOCK": "库存转移",
                 "Z.ADJUST": "数量增减", "T.RECYCLE": "实例回收",
                 "M.CREATE_T": "创建实例"}
SEGMENT_LABELS = {"payment": "支付段", "result": "结果段"}


def _choose(box, options, *, current=None, placeholder=None):
    old = box.currentData() if current is None else current
    with QSignalBlocker(box):
        box.clear()
        if placeholder:
            box.addItem(placeholder, None)
        for key, title in options.items():
            box.addItem(title, key)
        index = box.findData(old)
        box.setCurrentIndex(max(0, index))


def _number(field, caption, *, optional=False):
    text = field.text().strip()
    if optional and not text:
        return None
    digits = text.removeprefix("-")
    if len(digits) > 16 or not digits.isascii() or not digits.isdigit():
        field.setFocus()
        raise ValueError(f"{caption}：请输入最小单位的整数")
    value = int(text)
    if abs(value) > SAFE_INTEGER:
        field.setFocus()
        raise ValueError(f"{caption}：超出允许的整数范围")
    return value


def _quantity(value, unit, precision):
    if not precision:
        return f"{value} {unit}".rstrip()
    scale = 10**precision
    whole, tail = divmod(value, scale)
    return f"{whole}.{tail:0{precision}d} {unit}（最小单位 {value}）"


def show_resource_editor(window):
    project = window.applied
    if not project:
        window._set_status("请先新建或打开规则工程。", error=True)
        return False
    doc = project["document"]
    if doc.get("schemaVersion") != VERSION or doc.get("semanticVersion") != VERSION:
        window._set_status("资源规则需要 0.2.12。请先从「工程与版本」另存升级副本。", error=True)
        return False
    dialog = ResourceEditor(project, window)
    try:
        if dialog.exec() != QDialog.DialogCode.Accepted or not dialog.changed or window.applied is not project:
            return False
        window._adopt_agent(dialog.project)
        window._set_status("资源改动已写入草稿。可从工程历史撤销，或保存后重新编译。")
        return True
    finally:
        dialog.deleteLater()


class ResourceEditor(QDialog):
    def __init__(self, project, parent=None):
        super().__init__(parent)
        self.project = self.original = project
        self.previous = []
        self.setWindowTitle("余额、库存与实例")
        layout = QVBoxLayout(self)
        style_dialog(self, "余额、库存与实例",
                     "先配置各区的开局数量与额度，再把资源动作加入已有事件段。")
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs, 1)
        self._make_store_page()
        self._make_action_page()
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.status)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("确定并应用")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        self.undo_button = buttons.addButton("撤销本窗上次改动", QDialogButtonBox.ButtonRole.ActionRole)
        self.undo_button.clicked.connect(self.undo)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self._store_pending = False
        self._action_pending = False
        self.refresh()
        self.resize(620, 670)

    @property
    def changed(self):
        return self.project != self.original

    def _page(self, title):
        page = QWidget()
        layout = QVBoxLayout(page)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(page)
        self.tabs.addTab(scroll, title)
        return layout

    def _make_store_page(self):
        layout = self._page("初始量与额度")
        self.stores = QListWidget()
        self.stores.setAccessibleName("已配置的区域余额和库存")
        self.stores.setMaximumHeight(115)
        self.stores.itemClicked.connect(self._select_store)
        self.stores.itemActivated.connect(self._select_store)
        layout.addWidget(self.stores)
        form = QFormLayout()
        self.store_type, self.store_template, self.store_region = (QComboBox() for _ in range(3))
        self.unit, self.initial, self.lower, self.upper = (QLineEdit() for _ in range(4))
        self.unit.setMaxLength(128)
        self.unit.setPlaceholderText("如 枚、颗")
        self.upper.setPlaceholderText("留空沿用区域额度")
        self.precision = QSpinBox()
        self.precision.setRange(0, 6)
        for label, widget in (("存储方式", self.store_type), ("物料模板", self.store_template),
                              ("区域", self.store_region), ("计量单位", self.unit),
                              ("小数位数", self.precision), ("初始量", self.initial),
                              ("下限", self.lower), ("上限", self.upper)):
            form.addRow(label, widget)
        layout.addLayout(form)
        note = QLabel("所有数量按最小单位填写整数。例：单位为元，精度为 2，填写 125 表示 1.25 元。单位与精度由同一模板在各区域共享。")
        note.setWordWrap(True)
        layout.addWidget(note)
        row = QHBoxLayout()
        self.store_button = QPushButton("应用区域配置")
        self.remove_store = QPushButton("删除此区域配置")
        self.reset_store = QPushButton("还原输入")
        self.reset_store.clicked.connect(self._reset_store_input)
        self.store_button.clicked.connect(self._save_store)
        self.remove_store.clicked.connect(self._delete_store)
        row.addWidget(self.store_button)
        row.addWidget(self.remove_store)
        row.addWidget(self.reset_store)
        layout.addLayout(row)
        layout.addStretch()
        _choose(self.store_type, KINDS)
        self.store_type.currentIndexChanged.connect(self._update_store_choices)
        self.store_template.currentIndexChanged.connect(self._load_store)
        self.store_region.currentIndexChanged.connect(self._load_store)
        for edit in (self.unit, self.initial, self.lower, self.upper):
            edit.textEdited.connect(self._mark_store)
        self.precision.valueChanged.connect(self._mark_store)

    def _make_action_page(self):
        layout = self._page("事件资源动作")
        form = QFormLayout()
        layout.addLayout(form)
        self.action_form = form
        self.event, self.segment, self.position, self.operation = (QComboBox() for _ in range(4))
        self.kind, self.template, self.source, self.target, self.member = (QComboBox() for _ in range(5))
        self.name, self.amount = QLineEdit(), QLineEdit()
        self.name.setMaxLength(128)
        self.amount.setPlaceholderText("转移与生成填正整数，增减可填负数")
        for text, widget in (("事件", self.event), ("执行段", self.segment), ("插入位置", self.position),
                             ("动作", self.operation), ("调用名称", self.name), ("存储方式", self.kind),
                             ("物料模板", self.template), ("来源区域", self.source),
                             ("目标区域", self.target), ("实例", self.member), ("数量", self.amount)):
            form.addRow(text, widget)
        self.action_note = QLabel()
        self.action_note.setWordWrap(True)
        form.addRow(self.action_note)
        self.actions = QListWidget()
        self.actions.setAccessibleName("当前事件段执行顺序")
        self.actions.setMaximumHeight(115)
        layout.addWidget(self.actions)
        row = QHBoxLayout()
        self.action_button = QPushButton("加入事件段")
        self.remove_action = QPushButton("删除所选资源动作")
        self.action_button.clicked.connect(self._save_action)
        self.remove_action.clicked.connect(self._delete_action)
        self.reset_action = QPushButton("清空输入")
        self.reset_action.clicked.connect(self._reset_action_input)
        row.addWidget(self.action_button)
        row.addWidget(self.remove_action)
        row.addWidget(self.reset_action)
        layout.addLayout(row)
        layout.addStretch()
        _choose(self.operation, OPERATIONS)
        _choose(self.kind, KINDS)
        _choose(self.segment, SEGMENT_LABELS, current="result")
        self.kind.currentIndexChanged.connect(self._update_action)
        self.operation.currentIndexChanged.connect(self._update_action)
        self.template.currentIndexChanged.connect(self._update_action)
        self.source.currentIndexChanged.connect(self._update_action)
        for widget in (self.target, self.member, self.position):
            widget.currentIndexChanged.connect(self._action_enabled)
        self.event.currentIndexChanged.connect(self._update_segment)
        self.segment.currentIndexChanged.connect(self._update_segment)
        self.actions.currentItemChanged.connect(self._action_enabled)
        for edit in (self.name, self.amount):
            edit.textEdited.connect(self._mark_action)

    def _mark_store(self):
        self._store_pending = True

    def _mark_action(self):
        self._action_pending = True

    def _reset_store_input(self):
        self._store_pending = False
        self._load_store()
        self._say("已还原当前区域配置的输入。")

    def _reset_action_input(self):
        self._action_pending = False
        self.name.clear()
        self.amount.clear()
        self._say("已清空准备加入事件段的输入。")

    def refresh(self):
        self.regions, self.templates, self.members = resource_choices(self.project)
        self.profile = resource_profile(self.project)
        self.resources = {row["definitionId"]: row for row in self.profile.get("resources", ())}
        _choose(self.store_region, {key: key for key in self.regions}, placeholder="选择区域")
        self.stores.clear()
        for key, row in self.resources.items():
            for store in row["stores"]:
                text = _quantity(store["initial"], row["unit"], row["precision"])
                item = QListWidgetItem(f"{store['region']}  ·  {KINDS[store['kind']]}  ·  {key}  ·  初始 {text}")
                item.setData(USER_DATA, (key, store["region"], store["kind"]))
                self.stores.addItem(item)
        if not self.stores.count():
            self.stores.addItem("暂无区域数量配置")
        self._update_store_choices()
        events = {row["id"]: f"{row['id']}  ·  {row['flowId']}"
                  for row in self.project["document"].get("events", ())}
        _choose(self.event, events, placeholder=None if events else "请先创建事件")
        _choose(self.member, {key: f"{key}  ·  {template}" for key, template in self.members.items()},
                placeholder="选择实例")
        self._update_segment()
        self._update_action()
        self.undo_button.setEnabled(bool(self.previous))

    def _update_store_choices(self):
        kind = self.store_type.currentData()
        _choose(self.store_template, {key: key for key, material in self.templates.items()
                                      if kind == "stock" or material == "resource"},
                placeholder="选择物料模板")
        self._load_store()

    def _load_store(self):
        key, region, kind = (self.store_template.currentData(), self.store_region.currentData(),
                             self.store_type.currentData())
        resource = self.resources.get(key, {})
        row = next((item for item in resource.get("stores", ()) if (item["region"], item["kind"]) ==
                    (region, kind)), {})
        if not self._store_pending:
            self.unit.setText(resource.get("unit", ""))
            with QSignalBlocker(self.precision):
                self.precision.setValue(resource.get("precision", 0))
            self.initial.setText(str(row.get("initial", 0)))
            self.lower.setText(str(row.get("min", 0)))
            self.upper.setText(str(row.get("max", "")))
        self.store_button.setEnabled(key is not None and region is not None)
        self.remove_store.setEnabled(bool(row))

    def _select_store(self, item):
        entry = item.data(USER_DATA)
        if entry is None:
            return
        if self._store_pending:
            self._say("当前数值尚未应用。请先应用，或还原当前输入后再切换配置。", error=True)
            return
        key, region, kind = entry
        self.store_type.setCurrentIndex(self.store_type.findData(kind))
        self.store_template.setCurrentIndex(self.store_template.findData(key))
        self.store_region.setCurrentIndex(self.store_region.findData(region))

    def _update_segment(self):
        segment, event = self.segment.currentData(), self.event.currentData()
        key = self.actions.currentItem().data(USER_DATA) if self.actions.currentItem() else None
        ids = segment_rows(self.project, event, segment) if event else []
        calls = {row["id"]: row for row in self.project["document"].get("invocations", ())}
        limit = insertion_limit(self.project, ids)
        positions = {index: f"插在 {ids[index]} 前" if index < len(ids) else "段末"
                     for index in range(limit + 1)}
        _choose(self.position, positions, current=limit)
        self.actions.clear()
        groups = {row["debit"]: len(row["create"]) for row in self.profile.get("conversions", ())}
        for name in ids:
            call = calls.get(name, {})
            method = (call.get("methodBinding") or {}).get("methodId")
            label = f"库存转实例（{groups[name]} 件）" if name in groups else METHOD_LABELS.get(method, method or "事件动作")
            item = QListWidgetItem(f"{name}  ·  {label}")
            if method in METHODS:
                item.setData(USER_DATA, name)
            self.actions.addItem(item)
            if key == name:
                self.actions.setCurrentItem(item)
        if not ids:
            self.actions.addItem("此段暂无动作")
        self._action_enabled()

    def _update_action(self):
        operation = self.operation.currentData()
        recycle = operation == "recycle"
        convert = operation == "convert"
        kind = "stock" if convert else self.kind.currentData()
        templates = {key: key for key, material in self.templates.items()
                     if (kind == "stock" or material == "resource") and
                     (not convert or any(s["kind"] == "stock" for s in
                                         self.resources.get(key, {}).get("stores", ())))}
        _choose(self.template, templates, placeholder="选择物料模板")
        allowed = {item["region"] for item in self.resources.get(self.template.currentData(), {}).get("stores", ())
                   if item["kind"] == "stock"} if convert else self.regions
        _choose(self.source, {key: key for key in self.regions if key in allowed}, placeholder="选择来源区域")
        _choose(self.target, {key: key for key in self.regions if operation != "transfer"
                              or key != self.source.currentData()}, placeholder="选择目标区域")
        for widget, shown in ((self.kind, not (recycle or convert)), (self.template, not recycle),
                              (self.source, not recycle), (self.member, recycle),
                              (self.target, operation != "adjust"), (self.amount, not recycle)):
            self.action_form.setRowVisible(widget, shown)
        notes = {
            "convert": "按库存最小单位扣减，每扣一个最小单位创建一件对应模板的实例。整组在同段共同提交。",
            "recycle": "实例身份与朝向保留。事件执行时将实例移入所选区域。",
        }
        self.action_note.setText(notes.get(operation, "数量按最小单位填写。运行时检查当时的可用量和额度。"))
        self._action_enabled()

    def _action_enabled(self):
        op = self.operation.currentData()
        complete = self.member.currentData() if op == "recycle" else (
            self.template.currentData() and self.source.currentData())
        self.action_button.setEnabled(bool(
            self.event.currentData() and complete and (op == "adjust" or self.target.currentData())))
        item = self.actions.currentItem()
        self.remove_action.setEnabled(item is not None and item.data(USER_DATA) is not None)

    def _store_edit(self, remove=False):
        key, region, kind = (self.store_template.currentData(), self.store_region.currentData(),
                             self.store_type.currentData())
        if remove:
            return StoreEdit(key, region, kind, remove=True)
        return StoreEdit(key, region, kind, self.unit.text(), self.precision.value(),
                         _number(self.initial, "初始量"), _number(self.lower, "下限"),
                         _number(self.upper, "上限", optional=True))

    def _save_store(self):
        try:
            edit = self._store_edit()
        except ValueError as error:
            self._say(str(error), error=True)
            return
        self._apply(edit, "区域配置已加入草稿。")

    def _delete_store(self):
        self._apply(self._store_edit(remove=True), "区域配置已删除。")

    def _save_action(self):
        operation = self.operation.currentData()
        try:
            amount = 0 if operation == "recycle" else _number(self.amount, "数量")
        except ValueError as error:
            self._say(str(error), error=True)
            return
        self._apply(ResourceAction(
            self.name.text().strip(), self.event.currentData(), self.segment.currentData(),
            self.position.currentData(), operation, self.kind.currentData() if operation != "convert" else "stock",
            self.template.currentData(), self.source.currentData(), self.target.currentData(),
            amount, self.member.currentData()), "资源动作已加入所选事件段。")

    def _delete_action(self):
        item = self.actions.currentItem()
        if item and item.data(USER_DATA):
            self._apply(RemoveResourceAction(item.data(USER_DATA), self.event.currentData(),
                                             self.segment.currentData()), "所选资源动作已删除。")

    def _apply(self, edit, message):
        result = apply_resource_rules(self.project, edit)
        if not result.ok:
            self._say(str(result.diagnostics[0]), error=True)
            return
        if result.package != self.project:
            self.previous.append(self.project)
            self.project = result.package
        if isinstance(edit, StoreEdit):
            self._store_pending = False
        elif isinstance(edit, ResourceAction):
            self._action_pending = False
            self.name.clear()
            self.amount.clear()
        self.refresh()
        self._say(message)

    def undo(self):
        if not self.previous:
            return
        self.project = self.previous.pop()
        self.refresh()
        self._say("已撤销本窗上次应用的改动。")

    def accept(self):
        if self._store_pending or self._action_pending:
            self.tabs.setCurrentIndex(0 if self._store_pending else 1)
            self._say("还有未应用的输入。请先应用区域配置或加入事件段。", error=True)
            return
        super().accept()

    def _say(self, message, *, error=False):
        self.status.setText(message)
        tone(self.status, "error" if error else "")



def show_resource_inspector(window):
    control = window._debug_session
    session = control.manager.sessions.get(control.session_id) if control and not control.closed else None
    if session is None:
        window._set_status("请先编译并开局，再查看本局资源。", error=True)
        return False
    if not window._debug_use_external and window._debug_generation() != control.generation:
        window._set_status("工程已修改，请重新编译并开局。", error=True)
        return False
    dialog = ResourceInspector(session, window)
    try:
        dialog.exec()
        return True
    finally:
        dialog.deleteLater()


class ResourceInspector(QDialog):
    def __init__(self, session, parent=None):
        super().__init__(parent)
        self.runtime = session.runtime
        document = session.document or {}
        profile = (document.get("initialSetup") or {}).get("resourceRules") or {}
        self.units = {row["definitionId"]: (row["unit"], row["precision"]) for row in profile.get("resources", ())}
        self.setWindowTitle("本局资源与段记录")
        layout = QVBoxLayout(self)
        style_dialog(self, "本局资源与段记录", "作者调试视图 · 显示本局各区与已提交的数量变化。")
        self.region = QComboBox()
        self.region.addItem("全部区域", None)
        areas = set(self.runtime.state.regions)
        areas.update(entry["regionId"] for record in self.runtime.region_records for entry in record.regions)
        for key in sorted(areas):
            self.region.addItem(key, key)
        form = QFormLayout()
        form.addRow("区域", self.region)
        layout.addLayout(form)
        tabs = QTabWidget()
        self.contents, self.log = QPlainTextEdit(), QPlainTextEdit()
        for pane, title in ((self.contents, "当前数量与实例"), (self.log, "已提交的段记录")):
            pane.setReadOnly(True)
            tabs.addTab(pane, title)
        layout.addWidget(tabs)
        self.region.currentIndexChanged.connect(self.refresh)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.button(QDialogButtonBox.StandardButton.Close).setText("返回调试")
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.refresh()
        self.resize(580, 475)

    def _quantity(self, key, value):
        return _quantity(value, *self.units.get(key, ("", 0)))

    def refresh(self):
        state = self.runtime.state
        selected = self.region.currentData()
        lines = []
        for key, region in sorted(state.regions.items()):
            if selected is not None and key != selected:
                continue
            lines.append(f"{key}  ·  实例 {len(region.members)}")
            for label, quantities in (("余额", region.balances), ("库存", region.stocks)):
                lines.extend(f"  {label}  {item}  {self._quantity(item, value)}"
                             for item, value in sorted(quantities.items()))
            for member in region.members:
                template = state.material_instances.get(member)
                if template is None:
                    card_index = self.runtime.compiled.cardIndex or {}
                    entry = card_index.get("instances", {}).get(member, {})
                    template = entry.get("definitionId")
                lines.append(f"  实例  {member}" + (f"  ·  {template}" if template else ""))
            lines.append("")
        self.contents.setPlainText("\n".join(lines).rstrip() or "所选区域当前没有在场。")

        lines = []
        for record in reversed(self.runtime.region_records):
            changes = []
            for entry in record.regions:
                area = entry["regionId"]
                if selected is not None and area != selected:
                    continue
                region_changes = self._changes(entry)
                if region_changes:
                    changes.extend((f"  {area}", *region_changes))
            if changes:
                segment = SEGMENT_LABELS.get(record.segment, record.segment)
                lines.extend((f"{record.eventId}  ·  {segment}  ·  {record.id}", *changes, ""))
        self.log.setPlainText("\n".join(lines).rstrip() or "暂无已提交的数量或实例变化。")

    def _changes(self, entry):
        changes = []
        for field, label in (("balances", "余额"), ("stocks", "库存")):
            before = entry.get(field + "Before") or {}
            after = entry.get(field + "After") or {}
            for key in sorted(set(before) | set(after)):
                old, new = before.get(key, 0), after.get(key, 0)
                if old != new:
                    changes.append(f"    {label}  {key}  {self._quantity(key, old)} → {self._quantity(key, new)}")
        before = set(entry.get("membersBefore") or ())
        after = set(entry.get("membersAfter") or ())
        if before != after:
            changes.append(f"    实例数量  {len(before)} → {len(after)}")
            if after - before:
                changes.append("    放入  " + "、".join(sorted(after - before)))
            if before - after:
                changes.append("    移出  " + "、".join(sorted(before - after)))
        return changes

