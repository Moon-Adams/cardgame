"""Qt author and debug views for facilities and dice."""
from copy import deepcopy

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QHBoxLayout, QLineEdit, QListWidget,
    QListWidgetItem, QPlainTextEdit, QPushButton, QTabWidget, QVBoxLayout, QWidget,
)

from rules_v1.compiler.host_fields import FieldError
from rules_v1.runtime.facilities import facility_level

from .card_ui import style_dialog, tone
from .facility_rules import (
    MATERIAL_KIND, METHODS, METHOD_GROUP, FacilityCall, FacilityOrDiceEdit,
    apply_facility_or_dice, facility_calls, facility_insertion_limit, facility_rows, material_candidates, stage_facility_edit,
)
from .first_use_die import CreateDieDialog
from .host_fields_dialog import _buttons, _choices, _notice, _number, _options, _scroll_form
from .host_rules import SEGMENTS, supported, write_placements
from .material_rules import resource_choices, resource_profile


_TABS = {"facilities": "设施", "dice": "骰面", "calls": "事件动作"}
_SEGMENTS = {"result": "结果段", "payment": "支付段"}
_FACINGS = {"face_up": "正面朝上", "face_down": "背面朝上"}
_COSTS = {None: "免费", "balance": "扣减余额", "stock": "扣减库存"}
_ZONES = {"supplyRegion": "供应区", "siteRegion": "地点区域", "recycleRegion": "回收区"}
_OPERATIONS = {"build": "购买", "upgrade": "升级", "recycle": "回收",
               "roll": "投掷", "reroll": "重掷", "set_face": "指定骰面"}
_USER = Qt.ItemDataRole.UserRole
_CHECKED = Qt.CheckState.Checked
_UNCHECKED = Qt.CheckState.Unchecked


def _picker(rows, preferred=None, *, placeholder=None):
    picker = _choices({})
    _fill(picker, rows, preferred, placeholder=placeholder)
    return picker


def _fill(picker, rows, preferred, *, placeholder=None):
    options = list(rows)
    if placeholder:
        options.insert(0, (placeholder, None))
    if preferred is not None and not any(value == preferred for _, value in options):
        options.append((f"已缺失 · {preferred}", preferred))
    _options(picker, options, preferred)


def _object_label(row):
    identifier = row["id"]
    name = row.get("name") or (row.get("body") or {}).get("name")
    return f"{name} · {identifier}" if name and name != identifier else identifier


def _line(value="", placeholder=""):
    widget = QLineEdit(str(value))
    widget.setPlaceholderText(placeholder)
    return widget


def _required(picker, label):
    value = picker.currentData()
    if value is None:
        raise ValueError(f"请选择{label}。")
    return value


def _row_widget(*widgets):
    group = QWidget()
    row = QHBoxLayout(group)
    row.setContentsMargins(0, 0, 0, 0)
    for widget in widgets:
        row.addWidget(widget)
    return group


class _EditorForm(QDialog):
    def __init__(self, title, hint, parent):
        super().__init__(parent)
        self.edit = None
        self.setWindowTitle(title)
        self.resize(540, 440)
        layout = QVBoxLayout(self)
        style_dialog(self, title, hint)
        self.form = _scroll_form(layout)
        self.status = _notice()
        layout.addWidget(self.status)
        self.confirm = _buttons(layout, self, "暂存")

    def accept(self):
        try:
            self.edit = self.collect()
        except ValueError as error:
            self.status.setText(str(error))
            tone(self.status, "error")
            return
        super().accept()


class _CostFields(QWidget):
    def __init__(self, regions, templates, profile, cost):
        super().__init__()
        cost = cost or {}
        self.templates = templates
        self.stores = {(store["region"], store["kind"], row["definitionId"]): row
                       for row in profile.get("resources", ()) for store in row["stores"]}
        self.kind = _choices(_COSTS)
        self.kind.setCurrentIndex(self.kind.findData(cost.get("kind")))
        self.region = _picker(regions, cost.get("region"), placeholder="选择扣减区域")
        self.key = _choices({})
        self.amount = _line(cost.get("amount", ""), "最小单位")
        self.amount.setAccessibleName("扣减数量（最小单位）")
        self.details = _row_widget(self.region, self.key, self.amount)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.kind)
        layout.addWidget(self.details)
        self.kind.currentIndexChanged.connect(self.refresh)
        self.region.currentIndexChanged.connect(self.refresh)
        self.refresh(preferred=cost.get("key"))

    def refresh(self, _index=None, *, preferred=None):
        kind, region = self.kind.currentData(), self.region.currentData()
        previous = self.key.currentData() if preferred is None else preferred
        self.details.setVisible(kind is not None)
        rows = []
        for key, material in self.templates.items():
            if kind == "balance" and material != "resource":
                continue
            resource = self.stores.get((region, kind, key))
            suffix = f" · {resource['unit']}" if resource and resource["unit"] else ""
            rows.append((key + suffix, key))
        # Switching to a balance clears a stock-only template.
        if preferred is None and previous not in (key for _, key in rows):
            previous = None
        _fill(self.key, rows, previous, placeholder="选择物料")

    def read(self, level):
        kind = self.kind.currentData()
        if kind is None:
            return None
        amount = _number(self.amount.text(), f"{level} 级成本")
        if amount <= 0:
            raise ValueError(f"{level} 级成本须大于 0，免费时请选择「免费」。")
        return {"region": _required(self.region, f"{level} 级扣减区域"), "kind": kind,
                "key": _required(self.key, f"{level} 级扣减物料"), "amount": amount}


class _FaceFields(QWidget):
    def __init__(self, face):
        super().__init__()
        face = face or {}
        value = face.get("value", "")
        self.identifier = _line(face.get("id", ""), "唯一面编号")
        self.identifier.setAccessibleName("骰面编号")
        self.value_type = _choices({"integer": "整数", "symbol": "符号"})
        if isinstance(value, str) and face:
            self.value_type.setCurrentIndex(1)
        self.value = _line(value, "面值")
        self.value.setAccessibleName("骰面值")
        self.weight = _line(face.get("weight", ""), "默认 1")
        self.weight.setAccessibleName("骰面权重")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(_row_widget(self.identifier, self.value_type))
        layout.addWidget(_row_widget(self.value, self.weight))

    def read(self, number):
        identifier, value = self.identifier.text().strip(), self.value.text()
        if not identifier or not value.strip():
            raise ValueError(f"请填写第 {number} 个骰面的编号和值。")
        if self.value_type.currentData() == "integer":
            value = _number(value, f"第 {number} 面的整数值")
        face = {"id": identifier, "value": value}
        raw_weight = self.weight.text().strip()
        if raw_weight:
            weight = _number(raw_weight, f"第 {number} 面的权重")
            if weight <= 0:
                raise ValueError(f"第 {number} 面的权重须大于 0。")
            face["weight"] = weight
        return face


class FacilityProfileForm(_EditorForm):
    def __init__(self, project, collection, row=None, parent=None):
        facility = collection == "facilities"
        label = "设施" if facility else "骰子"
        hint = ("第 1 级是买入成本，其余为升级成本。等级上限等于已配置级数。"
                if facility else "每面需要独立编号。面值可重复，未填写权重时采用 1。")
        super().__init__(("编辑" if row is not None else "新增") + label, hint, parent)
        self.collection = collection
        self.existing = row is not None
        data = row or {}
        present = {item["instanceId"] for item in facility_rows(project, collection)}
        choices = [(f"{identifier} · {template}", identifier)
                   for identifier, template in material_candidates(project, collection).items()
                   if identifier not in present or identifier == data.get("instanceId")]
        self.member = _picker(choices, data.get("instanceId"), placeholder="选择开局实例")
        self.member.setEnabled(not self.existing)
        self.form.addRow("实例", self.member)
        self.rows = []
        if facility:
            regions, templates, _ = resource_choices(project)
            self.regions = [(_object_label(region), identifier) for identifier, region in regions.items()]
            self.templates, self.profile = templates, resource_profile(project)
            self.zone_fields = {}
            for key, caption in _ZONES.items():
                field = self.zone_fields[key] = _picker(self.regions, data.get(key), placeholder=f"选择{caption}")
                self.form.addRow(caption, field)
        self.fields_layout = QVBoxLayout()
        fields = QWidget()
        fields.setLayout(self.fields_layout)
        self.form.addRow(fields)
        noun = "等级" if facility else "骰面"
        self.add_row = QPushButton(f"新增{noun}")
        self.add_row.clicked.connect(lambda: self.append())
        self.remove_row = QPushButton(f"移除末尾{noun}")
        self.remove_row.clicked.connect(self.drop_last)
        self.form.addRow(_row_widget(self.add_row, self.remove_row))
        entries = data.get("costs", [None]) if facility else data.get("faces", [
            {"id": "face1", "value": 1}, {"id": "face2", "value": 2},
        ])
        self.minimum = 1 if facility else 2
        for value in entries:
            self.append(value)

    def append(self, value=None):
        number = len(self.rows) + 1
        if self.collection == "facilities":
            row = _CostFields(self.regions, self.templates, self.profile, value)
            label = "买入（1 级）" if number == 1 else f"升到 {number} 级"
        else:
            row = _FaceFields(value)
            label = f"骰面 {number}"
        title = _notice()
        title.setText(label)
        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(title)
        layout.addWidget(row)
        self.fields_layout.addWidget(container)
        self.rows.append((container, row))
        self.remove_row.setEnabled(len(self.rows) > self.minimum)

    def drop_last(self):
        if len(self.rows) <= self.minimum:
            return
        container, _ = self.rows.pop()
        self.fields_layout.removeWidget(container)
        container.deleteLater()
        self.remove_row.setEnabled(len(self.rows) > self.minimum)

    def collect(self):
        identifier = _required(self.member, "开局实例")
        values = [field.read(index) for index, (_, field) in enumerate(self.rows, 1)]
        if self.collection == "facilities":
            zones = {key: _required(picker, _ZONES[key]) for key, picker in self.zone_fields.items()}
            if zones["siteRegion"] in (zones["supplyRegion"], zones["recycleRegion"]):
                raise ValueError("地点区域须与供应区和回收区分开。")
            row = {"instanceId": identifier, **zones, "maxLevel": len(values), "costs": values}
        else:
            if len({face["id"] for face in values}) != len(values):
                raise ValueError("每个骰面的编号须唯一。")
            row = {"instanceId": identifier, "faces": values}
        return FacilityOrDiceEdit(self.collection, identifier, row, create=not self.existing)


class FacilityCallForm(_EditorForm):
    def __init__(self, project, call=None, parent=None):
        super().__init__("编辑事件动作" if call else "新增事件动作",
                         "选择执行段与接收者。重掷只改变勾选的骰子，并保留原投掷记录。", parent)
        self.project = project
        self.doc = project["document"]
        self.call = call or {}
        self.events = {row["id"]: row for row in self.doc.get("events", ()) if isinstance(row.get("segments"), dict)}
        self.calls = {row["id"]: row for row in self.doc.get("invocations", ())}
        self.rolls = {row["invocationId"]: row for row in facility_rows(project, "rolls")}
        current_id = self.call.get("id", "")
        self.identifier = _line(current_id, "例如 reroll-west")
        self.identifier.setMaxLength(128)
        self.identifier.setReadOnly(bool(call))
        placements = list(write_placements(self.doc, current_id))
        current_segment = placements[0][1] if len(placements) == 1 else "result"
        self.event = _picker(((_object_label(row), key) for key, row in self.events.items()),
                             self.call.get("eventId"), placeholder="选择事件")
        self.segment = _choices(_SEGMENTS)
        self.segment.setCurrentIndex(self.segment.findData(current_segment))
        self.position = _choices({})
        self.method = _choices(METHODS | {"T.ROLL": "掷骰"})
        method = (self.call.get("methodBinding") or {}).get("methodId")
        if not self.call and facility_rows(project, "dice") and not facility_rows(project, "facilities"):
            method = "T.ROLL"
        if method in METHODS:
            self.method.setCurrentIndex(self.method.findData(method))
        self.receiver, self.reroll_of, self.face = (_choices({}) for _ in range(3))
        self.facing = _choices(_FACINGS)
        params = self.call.get("parameters") or {}
        if params.get("facing") in _FACINGS:
            self.facing.setCurrentIndex(self.facing.findData(params["facing"]))
        self.region = _notice()
        self.extras = QListWidget()
        self.extras.setMaximumHeight(110)
        self.extras.setAccessibleName("加入投掷批次的其他骰子")
        self.extras_empty = _notice()
        self.extras_empty.setText("没有其他符合条件的骰子。")
        for label, field in (
            ("动作编号", self.identifier), ("事件", self.event), ("执行段", self.segment),
            ("执行位置", self.position), ("动作", self.method), ("掷骰方式", self.reroll_of),
            ("使用的物料", self.receiver), ("目标区域", self.region), ("放置朝向", self.facing),
            ("骰面", self.face), ("追加骰子（可选）", self.extras), ("", self.extras_empty),
        ):
            self.form.addRow(label, field)
        self.event.currentIndexChanged.connect(self._event_changed)
        self.segment.currentIndexChanged.connect(self._position_choices)
        self.method.currentIndexChanged.connect(self._method_changed)
        self.reroll_of.currentIndexChanged.connect(self._source_changed)
        self.receiver.currentIndexChanged.connect(self._receiver_changed)
        roll = self.rolls.get(current_id, {})
        self._position_choices(preferred=placements[0][2] if len(placements) == 1 else None)
        self._method_changed(source=roll.get("rerollOf"), receiver=(self.call.get("receiverBinding") or {}).get("instanceId"),
                             face=params.get("face"), extras=roll.get("dice", ())[1:])

    def _position_choices(self, _index=None, *, preferred=None):
        event = self.events.get(self.event.currentData(), {})
        ids = [identifier for identifier in (event.get("segments") or {}).get(
            SEGMENTS[self.segment.currentData()], ()) if identifier != self.call.get("id")]
        limit = facility_insertion_limit(self.project, self.segment.currentData(), ids)
        if preferred is None or preferred > limit:
            preferred = limit
        _fill(self.position, ((f"在 {ids[i]} 前" if i < len(ids) else "段末", i)
                              for i in range(limit + 1)), preferred)

    def _event_changed(self):
        self._position_choices()
        self._method_changed(source=self.reroll_of.currentData(), receiver=self.receiver.currentData(),
                             face=self.face.currentData(), extras=self._checked())

    def _method_changed(self, _index=None, *, source=None, receiver=None, face=None, extras=None):
        method = self.method.currentData()
        flow = self.events.get(self.event.currentData(), {}).get("flowId")
        sources = ((f"重掷「{row['id']}」 · {row.get('eventId', '')}", row["id"]) for row in facility_calls(self.project)
                   if (row.get("methodBinding") or {}).get("methodId") == "T.ROLL"
                   and row.get("flowId") == flow and row["id"] != self.call.get("id")
                   and not self.rolls.get(row["id"], {}).get("rerollOf"))
        _fill(self.reroll_of, sources, source, placeholder="首次投掷")
        self.form.setRowVisible(self.reroll_of, method == "T.ROLL")
        self.form.setRowVisible(self.region, method in ("T.PLACE", "T.RECYCLE"))
        self.form.setRowVisible(self.facing, method == "T.PLACE")
        self.form.setRowVisible(self.face, method == "T.SET_FACE")
        self._source_changed(preferred=receiver, face=face, extras=extras)

    def _source_members(self):
        source = self.reroll_of.currentData()
        if source is None or self.method.currentData() != "T.ROLL":
            return None
        call = self.calls.get(source) or {}
        receiver = (call.get("receiverBinding") or {}).get("instanceId")
        return self.rolls.get(source, {}).get("dice", [receiver])

    def _source_changed(self, _index=None, *, preferred=None, face=None, extras=None):
        group = METHOD_GROUP[self.method.currentData()]
        available = material_candidates(self.project, group)
        origin = self._source_members()
        configured = [row["instanceId"] for row in facility_rows(self.project, group)]
        self.available = [(f"{identifier} · {available.get(identifier, '已缺失')}", identifier)
                          for identifier in configured if origin is None or identifier in origin]
        noun = "骰子" if group == "dice" else "设施"
        self.form.labelForField(self.receiver).setText(f"使用的{noun}")
        if preferred is None and group == "dice" and len(self.available) == 1:
            preferred = self.available[0][1]
        _fill(self.receiver, self.available, preferred, placeholder=f"选择{noun}")
        self._receiver_changed(face=face, extras=extras)

    def _checked(self):
        return [self.extras.item(index).data(_USER) for index in range(self.extras.count())
                if self.extras.item(index).checkState() == _CHECKED]

    def _receiver_changed(self, _index=None, *, face=None, extras=None):
        method, member = self.method.currentData(), self.receiver.currentData()
        group = METHOD_GROUP[method]
        config = next((row for row in facility_rows(self.project, group) if row["instanceId"] == member), {})
        if group == "facilities":
            self.region.setText(config.get("siteRegion" if method == "T.PLACE" else "recycleRegion", "—"))
        if method == "T.SET_FACE":
            _fill(self.face, ((f"{item['id']} · {item['value']}", item["id"]) for item in config.get("faces", ())),
                  face, placeholder="选择骰面")
        if extras is None:
            extras = self._checked()
        self.extras.clear()
        options = {identifier: label for label, identifier in self.available if identifier != member}
        # Preserve saved batch order when editing another field. New dice follow in setup order.
        ordered = [*extras, *(identifier for identifier in options if identifier not in extras)]
        for identifier in ordered:
            if identifier in options:
                item = QListWidgetItem(options[identifier], self.extras)
                item.setData(_USER, identifier)
                item.setCheckState(_CHECKED if identifier in extras else _UNCHECKED)
        show_extras = method == "T.ROLL" and member is not None
        self.form.setRowVisible(self.extras, show_extras and bool(self.extras.count()))
        self.form.setRowVisible(self.extras_empty, show_extras and not self.extras.count())

    def collect(self):
        identifier = self.identifier.text().strip()
        if not identifier:
            raise ValueError("请填写动作编号。")
        event = _required(self.event, "事件")
        receiver = _required(self.receiver, self.form.labelForField(self.receiver).text())
        method, segment = self.method.currentData(), self.segment.currentData()
        params, dice, reroll = {}, (), None
        if method in ("T.PLACE", "T.RECYCLE"):
            params["target"] = {"region": self.region.text()}
            if method == "T.PLACE":
                params["facing"] = self.facing.currentData()
        elif method == "T.SET_FACE":
            params["face"] = _required(self.face, "对应骰面")
        else:
            extras = self._checked()
            reroll = self.reroll_of.currentData()
            if extras or reroll is not None:
                dice = (receiver, *extras)
        return FacilityOrDiceEdit("calls", identifier, FacilityCall(
            event, segment, method, receiver, params, dice, reroll, self.position.currentData(),
        ), create=not self.call)


class FacilityEditor(QDialog):
    def __init__(self, project, parent=None):
        super().__init__(parent)
        self.project = self._prepared = project
        self._draft = deepcopy(project)
        self.edits = []
        self.changed = False
        self.setWindowTitle("设施与骰子")
        self.resize(570, 415)
        layout = QVBoxLayout(self)
        style_dialog(self, "设施与骰子", "配置开局实例，再将购买、投掷或重掷绑定到事件。")
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs, 1)
        self.lists, self.actions, self.empty = {}, {}, {}
        for collection, name in _TABS.items():
            page = QWidget()
            body = QVBoxLayout(page)
            empty = self.empty[collection] = _notice()
            empty.setText(f"还没有{name}配置。" if collection != "calls" else "还没有设施或骰子动作。")
            body.addWidget(empty)
            items = self.lists[collection] = QListWidget()
            items.setAccessibleName(name + "列表")
            body.addWidget(items, 1)
            add, edit, remove = buttons = [QPushButton(text) for text in ("新增", "编辑", "移除")]
            self.actions[collection] = buttons
            if collection == "dice":
                self.create_die_button = QPushButton("创建骰子…")
                self.create_die_button.setAutoDefault(False)
                self.create_die_button.clicked.connect(self._create_die)
                body.addWidget(_row_widget(self.create_die_button, *buttons))
            else:
                body.addWidget(_row_widget(*buttons))
            add.clicked.connect(lambda _, which=collection: self.open_form(which))
            edit.clicked.connect(lambda _, which=collection: self.open_form(which, existing=True))
            remove.clicked.connect(lambda _, which=collection: self.remove(which))
            items.itemDoubleClicked.connect(lambda _, which=collection: self.open_form(which, existing=True))
            items.currentItemChanged.connect(lambda *_args, which=collection: self._update_actions(which))
            self.tabs.addTab(page, name)
        self.status = _notice()
        layout.addWidget(self.status)
        self.confirm = _buttons(layout, self, "采用改动")
        self.refresh()

    def _rows(self, collection):
        return facility_calls(self._draft) if collection == "calls" else facility_rows(self._draft, collection)

    def _row_key(self, collection, row):
        return row["id"] if collection == "calls" else row["instanceId"]

    def _selected(self, collection):
        current = self.lists[collection].currentItem()
        return current.data(_USER) if current else None

    def _update_actions(self, collection):
        add, edit, remove = self.actions[collection]
        enabled = supported(self._draft)
        if collection in MATERIAL_KIND:
            existing = {row["instanceId"] for row in self._rows(collection)}
            available = set(material_candidates(self._draft, collection)) - existing
            can_add = bool(available)
            reason = "请先在开局添加相应物料实例，或编辑已配置的实例。"
            if collection == "dice":
                self.create_die_button.setEnabled(enabled)
                reason = "没有待配置的开局骰子。可以直接创建骰子，或编辑已有骰面。"
                self.empty[collection].setText(
                    "已有开局骰子可选。点「新增」配置骰面。"
                    if can_add else "还没有骰子。点「创建骰子」可直接准备一颗，默认六个等权骰面。")
        else:
            events = self._draft["document"].get("events", ())
            has_event = any(isinstance(event.get("segments"), dict) for event in events)
            can_add = has_event and any(facility_rows(self._draft, group) for group in MATERIAL_KIND)
            reason = ("请先到「事件与流程 → 事件」新建事件，再回这里添加动作。"
                      if not has_event else "请先在「设施」或「骰面」配置一个可用实例。")
            self.empty[collection].setText("还没有设施或骰子动作。" if can_add else reason)
        add.setEnabled(enabled and can_add)
        add.setToolTip(reason if enabled and not can_add else "")
        edit.setEnabled(enabled and self._selected(collection) is not None)
        remove.setEnabled(edit.isEnabled())

    def _title(self, collection, row, roller):
        if collection == "facilities":
            return (f"{row['instanceId']} · 最高 {row['maxLevel']} 级 · "
                    f"{row['supplyRegion']} → {row['siteRegion']} → {row['recycleRegion']}")
        if collection == "dice":
            return f"{row['instanceId']} · {len(row['faces'])} 个骰面"
        call_id = row["id"]
        placements = list(write_placements(self._draft["document"], call_id))
        segment = _SEGMENTS[placements[0][1]] if len(placements) == 1 else "待检查执行段"
        receiver = row["receiverBinding"]["instanceId"]
        method = row["methodBinding"]["methodId"]
        action = METHODS[method]
        if method == "T.ROLL":
            roll = roller.get(call_id, {})
            dice = "、".join(roll.get("dice", [receiver]))
            source = roll.get("rerollOf")
            action = f"重掷 · {dice} · 源 {source}" if source else f"投掷 · {dice}"
        elif method == "T.SET_FACE":
            action = f"{action} · {receiver} → {row.get('parameters', {}).get('face', '—')}"
        else:
            action = f"{action} · {receiver}"
        return f"{row.get('eventId', '')} · {segment} · {action}（{call_id}）"

    def refresh(self, edited=None):
        roller = {row["invocationId"]: row for row in facility_rows(self._draft, "rolls")}
        for collection, items in self.lists.items():
            desired = edited.identifier if edited and edited.collection == collection else self._selected(collection)
            items.clear()
            for row in self._rows(collection):
                identity = self._row_key(collection, row)
                title = self._title(collection, row, roller)
                item = QListWidgetItem(title, items)
                item.setToolTip(title)
                item.setData(_USER, identity)
                if desired == identity:
                    items.setCurrentItem(item)
            if items.currentRow() < 0 and items.count():
                items.setCurrentRow(0)
            self.empty[collection].setVisible(not items.count())
            self._update_actions(collection)
        self.confirm.setEnabled(bool(self.edits) or self._prepared != self.project)
        if not supported(self._draft):
            self._say("设施与骰子需要 0.2.12。请先另存升级工程。")

    def _create_die(self):
        form = CreateDieDialog(self._prepared, self)
        try:
            if form.exec() != QDialog.DialogCode.Accepted:
                return
            prepared = form.value.package
            candidate = deepcopy(prepared)
            try:
                for edit in self.edits:
                    stage_facility_edit(candidate, edit)
            except FieldError as error:
                self._say(str(error), error=True)
                return
            self._prepared = prepared
            self._draft = candidate
            name = form.value.detail["instanceId"]
            self.refresh(FacilityOrDiceEdit("dice", name, None))
            if any(isinstance(row.get("segments"), dict) for row in candidate["document"].get("events", ())):
                self._say(f"骰子「{name}」已暂存。可在「事件动作」添加投掷。")
            else:
                self._say(f"骰子「{name}」已暂存。采用改动并创建事件后，可回这里为事件添加投掷。")
        finally:
            form.deleteLater()

    def open_form(self, collection, *, existing=False):
        if not self.actions[collection][1 if existing else 0].isEnabled():
            return
        key = self._selected(collection) if existing else None
        row = next((row for row in self._rows(collection) if self._row_key(collection, row) == key), None)
        form = (FacilityCallForm(self._draft, row, self) if collection == "calls" else
                FacilityProfileForm(self._draft, collection, row, self))
        try:
            if form.exec() == QDialog.DialogCode.Accepted:
                self.stage(form.edit)
        finally:
            form.deleteLater()

    def remove(self, collection):
        key = self._selected(collection)
        if key is not None:
            self.stage(FacilityOrDiceEdit(collection, key, None))

    def _say(self, message, *, error=False):
        self.status.setText(message)
        tone(self.status, "error" if error else "")

    def stage(self, edit):
        candidate = deepcopy(self._draft)
        try:
            stage_facility_edit(candidate, edit)
        except FieldError as error:
            self._say(str(error), error=True)
            return False
        if candidate != self._draft:
            self._draft = candidate
            self.edits.append(edit)
            self.refresh(edit)
            self._say("改动已暂存。")
        return True

    def accept(self):
        if not self.edits and self._prepared == self.project:
            return
        result = apply_facility_or_dice(self._prepared, self.edits)
        if not result.ok:
            self._say(str(result.diagnostics[0]), error=True)
            return
        self.changed = result.package != self.project
        self.project = result.package
        super().accept()


class FacilityInspector(QDialog):
    def __init__(self, session, parent=None):
        super().__init__(parent)
        self.setWindowTitle("本局设施与骰子")
        self.resize(570, 410)
        layout = QVBoxLayout(self)
        style_dialog(self, "本局设施与骰子", "作者调试视图 · 仅显示本局已提交的结果。")
        tabs = QTabWidget()
        self.current, self.history = QPlainTextEdit(), QPlainTextEdit()
        for pane, label in ((self.current, "当前等级与骰面"), (self.history, "已提交操作记录")):
            pane.setReadOnly(True)
            tabs.addTab(pane, label)
        layout.addWidget(tabs)
        state = session.runtime.state
        setup = (session.document or {}).get("initialSetup") or {}
        config = setup.get("facilityDice") or {}
        facts = state.facility_dice
        lines = []
        for row in config.get("facilities", ()):
            member = row["instanceId"]
            site = state.regions.get(row["siteRegion"])
            level = facility_level(site, member) if site is not None else 0
            location = getattr(state.placements.get(member), "region_id", None)
            lines.append(f"设施 {member} · {level} / {row['maxLevel']} 级 · {location or '未放置'}")
        for die in config.get("dice", ()):
            member = die["instanceId"]
            face_id = facts.get("current", {}).get(member)
            face = next((row for row in die["faces"] if row["id"] == face_id), None)
            result = f"{face_id}（{face['value']}）" if face else "尚未投掷或定面"
            lines.append(f"骰子 {member} · {result}")
        self.current.setPlainText("\n".join(lines) or "本局没有配置设施或骰子。")

        lines = []
        for row in reversed(facts.get("records", ())):
            operation = _OPERATIONS.get(row["operation"], row["operation"])
            links = " · ".join(str(row[key]) for key in ("eventId", "invocationId", "itemId") if row.get(key))
            lines.append(f"{operation} · {row['id']}" + (f" · {links}" if links else ""))
            if "results" in row:
                lines.extend(f"  {result['instanceId']} · {result.get('before') or '未定'} → "
                             f"{result['face']}（{result['value']}）" for result in row["results"])
                if row.get("sourceRollId"):
                    lines.append(f"  原投掷 · {row['sourceRollId']}")
            else:
                lines.append(f"  {row['instanceId']} · {row['sourceRegion']} → {row['targetRegion']} · "
                             f"等级 {row['beforeLevel']} → {row['afterLevel']}")
                cost = row.get("cost")
                if cost:
                    lines.append(f"  {_COSTS[cost['kind']]} · {cost['region']} · "
                                 f"{cost['key']} −{cost['amount']}（最小单位）")
            lines.append("")
        self.history.setPlainText("\n".join(lines).rstrip() or "暂无已提交的设施或骰子操作。")
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.button(QDialogButtonBox.StandardButton.Close).setText("返回调试")
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)


def show_facility_editor(window) -> bool:
    original = window.applied
    if original is None:
        window._set_status("请先新建或打开规则工程。", error=True)
        return False
    dialog = FacilityEditor(original, window)
    try:
        if dialog.exec() != QDialog.DialogCode.Accepted or not dialog.changed:
            return False
        if original is not window.applied:
            window._set_status("工程已在其他入口修改，请重新打开设施与骰子。", error=True)
            return False
        window._adopt_agent(dialog.project)
        window._set_status("设施与骰子已写入草稿。请保存并重新编译开局。")
        return True
    finally:
        dialog.deleteLater()


def show_facility_inspector(window) -> bool:
    control = window._debug_session
    session = control.manager.sessions.get(control.session_id) if control and not control.closed else None
    if session is None:
        window._set_status("请先编译并开局，再查看设施和投掷记录。", error=True)
        return False
    if not window._debug_use_external and window._debug_generation() != control.generation:
        window._set_status("工程已修改，请重新编译并开局。", error=True)
        return False
    dialog = FacilityInspector(session, window)
    try:
        dialog.exec()
        return True
    finally:
        dialog.deleteLater()

