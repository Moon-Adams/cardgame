"""Qt editor and trusted debug inspection for instance markers."""
from copy import deepcopy
import json

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QDialogButtonBox, QHBoxLayout, QLineEdit, QListWidget, QListWidgetItem,
    QPlainTextEdit, QPushButton, QTabWidget, QVBoxLayout, QWidget,
)

from rules_v1.compiler.host_fields import FieldError
from rules_v1.compiler.instance_markers import check
from rules_v1.runtime.instance_markers import active_markers

from .card_ui import style_dialog, tone
from .facility_rules import facility_insertion_limit
from .host_fields_dialog import _buttons, _choices, _notice, _number, _options, _scroll_form
from .host_lifecycle_dialog import _read_json, _live_session
from .host_rules import HOST_LABELS, SEGMENTS, supported, write_placements
from .marker_rules import (
    SELECTED, MarkerCall, MarkerEdit, apply_marker_rule, marker_calls, marker_definitions, marker_hosts,
    marker_rules, marker_selectors, marker_sources, stage_marker_edit,
)


_TABS = {"rules": "标记规则", "calls": "事件动作"}
_METHODS = {"H.GRANT": "授予", "T.MARKER_COUNT": "消费或补充", "T.REATTACH": "改挂", "T.MARKER_REMOVE": "移除"}
_REPEAT = {"multiple": "各自并存", "keep": "保留原标记", "replace": "结束原标记并重新授予"}
_OPERATIONS = {"consume": "消费", "replenish": "补充"}
_SEGMENTS = {"payment": "支付段", "result": "结果段"}
_TYPES = {**HOST_LABELS, "card": "卡牌", "pawn": "棋子", "site_piece": "设施", "die": "骰子",
          "marker": "标记", "resource": "资源", "map": "地图", "real_state": "实状态"}
_ENDING = {"depleted": "耗尽", "deadline": "到期", "removed": "移除", "replaced": "替换",
           "ancestorEnded": "宿主结束", "matchEnded": "对局结束"}
_ROLE = Qt.ItemDataRole.UserRole


def _pick(widget, rows, chosen=None, *, blank="请选择"):
    options = [(blank, None), *rows]
    if chosen is not None and chosen not in (value for _, value in options):
        options.append(("原选择已不可用", chosen))
    _options(widget, options, chosen)


def _required(widget, name):
    value = widget.currentData()
    if value is None or widget.currentText() == "原选择已不可用":
        raise ValueError(f"请选择有效的{name}。")
    return value


def _ref_label(ref):
    if not ref:
        return "—"
    if ref["kind"] == "match" and ref["instanceId"] == "$match":
        return "本局"
    return f"{_TYPES.get(ref['kind'], ref['kind'])} · {ref['instanceId']}"


def _json(value):
    return json.dumps(value, ensure_ascii=False)


def _text(value="", placeholder=""):
    widget = QLineEdit(str(value))
    widget.setPlaceholderText(placeholder)
    return widget


def _params(text, label):
    value = _read_json(text or "{}")
    check("Parameters", value, label)
    if any(type(item) is float for item in value.values()):
        raise ValueError(f"{label}的整数请填写为 1 这类写法。")
    return value


class MarkerRuleForm(QDialog):
    def __init__(self, project, row=None, parent=None):
        super().__init__(parent)
        self.existing = row is not None
        row = row or {}
        self.definitions = marker_definitions(project)
        occupied = {rule["definitionId"] for rule in marker_rules(project)}
        self.setWindowTitle("标记规则")
        self.resize(490, 460)
        layout = QVBoxLayout(self)
        style_dialog(self, "标记规则", "允许宿主和初始次数可在物料编辑器中修改。")
        form = _scroll_form(layout)
        self.definition = _choices({})
        _pick(self.definition, [(body.get("name", key) + f" · {key}", key)
                                for key, body in self.definitions.items() if key not in occupied or key == row.get("definitionId")],
              row.get("definitionId"))
        self.definition.setEnabled(not self.existing)
        self.profile = _notice()
        self.repeat = _choices(_REPEAT)
        _options(self.repeat, ((label, value) for value, label in _REPEAT.items()), row.get("repeat"))
        self.defaults = _text(_json(row["defaults"]) if row.get("defaults") else "", '{"次数减免": 1}')
        self.max_uses = _text(row.get("maxUses", ""), "留空表示不能补充")
        self.exhaustion = QCheckBox("用完次数时结束")
        self.exhaustion.setChecked(row.get("endOnExhaustion", False))
        timer = row.get("timer") or {}
        self.has_timer = QCheckBox("按逻辑时钟到期")
        self.has_timer.setChecked("timer" in row)
        self.timer_id = _text(timer.get("timerId", "expiry"))
        self.duration = _text(timer.get("duration", ""), "例：4")
        end = row.get("endAction") or {}
        self.end_event = _choices({})
        _pick(self.end_event, [(e.get("name") or e["id"], e["id"]) for e in project["document"].get("events", ())],
              end.get("eventId"), blank="不触发事件")
        self.end_required = QCheckBox("结束事件必须成功")
        self.end_required.setChecked(end.get("required", False))
        for label, widget in (
            ("物料定义", self.definition), ("物料设置", self.profile), ("重复授予", self.repeat),
            ("参数默认值", self.defaults), ("可补充上限", self.max_uses), ("耗尽", self.exhaustion),
            ("期限", self.has_timer), ("计时器编号", self.timer_id), ("持续逻辑刻", self.duration),
            ("结束事件", self.end_event), ("是否必需", self.end_required),
        ):
            form.addRow(label, widget)
        self.status = _notice()
        layout.addWidget(self.status)
        self.confirm = _buttons(layout, self, "暂存规则")
        self.form = form
        self.definition.currentIndexChanged.connect(self._refresh)
        self.has_timer.toggled.connect(self._refresh)
        self.end_event.currentIndexChanged.connect(self._refresh)
        self._refresh()

    def _refresh(self):
        body = self.definitions.get(self.definition.currentData(), {})
        hosts = "、".join(_TYPES.get(kind, kind) for kind in body.get("attachmentKinds", ())) or "未设置"
        uses = body.get("defaultUses")
        self.profile.setText(f"{hosts} · 初始次数 {'不限' if uses in (None, '') else uses}")
        self.form.setRowVisible(self.timer_id, self.has_timer.isChecked())
        self.form.setRowVisible(self.duration, self.has_timer.isChecked())
        self.form.setRowVisible(self.end_required, self.end_event.currentData() is not None)
        self.confirm.setEnabled(self.definition.currentData() is not None)

    def accept(self):
        try:
            definition = _required(self.definition, "标记物料")
            value = {"definitionId": definition, "repeat": self.repeat.currentData(),
                     "defaults": _params(self.defaults.text(), "参数默认值"), "endOnExhaustion": self.exhaustion.isChecked()}
            if self.max_uses.text().strip():
                value["maxUses"] = _number(self.max_uses.text(), "可补充上限")
            if self.has_timer.isChecked():
                value["timer"] = {"timerId": self.timer_id.text().strip(),
                                  "duration": _number(self.duration.text(), "持续逻辑刻")}
            if self.end_event.currentData() is not None:
                value["endAction"] = {"eventId": _required(self.end_event, "结束事件"),
                                      "required": self.end_required.isChecked()}
            check("MarkerRule", value, "标记规则")
        except ValueError as error:
            self.status.setText(str(error))
            return
        self.edit = MarkerEdit("rules", definition, value, not self.existing)
        super().accept()


class MarkerCallForm(QDialog):
    def __init__(self, project, row=None, parent=None):
        super().__init__(parent)
        self.project = project
        self.existing = row
        row = row or {}
        self.rules = {r["definitionId"]: r for r in marker_rules(project)}
        self.definitions = marker_definitions(project)
        self.host_choices = list(marker_hosts(project))
        doc = project["document"]
        self.events = {e["id"]: e for e in doc.get("events", ()) if isinstance(e.get("segments"), dict)}
        self.grants = {g["id"]: g for g in marker_calls(project) if
                       g["id"] != row.get("id") and g["methodBinding"]["methodId"] == "H.GRANT"}
        setup = doc.get("initialSetup") or {}
        attached = (setup.get("attachedCapacity") or {}).get("hosts", {})
        self.opening = {m["id"]: m["definitionId"] for m in setup.get("materials", ())
                        if m["definitionId"] in self.rules and m["id"] in attached}
        data = row.get("parameters") or {}
        method = (row.get("methodBinding") or {}).get("methodId", "H.GRANT")
        receiver = row.get("receiverBinding")
        selector = marker_selectors(project).get(row.get("id"), {})
        self.setWindowTitle("标记事件动作")
        self.resize(510, 480)
        layout = QVBoxLayout(self)
        style_dialog(self, "标记事件动作", "按授予动作选取时，试玩必须恰好找到一枚符合来源及宿主筛选的标记。")
        form = _scroll_form(layout)
        self.identifier = _text(row.get("id", ""))
        self.identifier.setReadOnly(self.existing is not None)
        self.event = _choices({})
        _pick(self.event, [(e.get("name") or e["id"], e["id"]) for e in self.events.values()], row.get("eventId"))
        self.segment = _choices(_SEGMENTS)
        old = next(write_placements(doc, row.get("id")), None)
        _options(self.segment, ((label, value) for value, label in _SEGMENTS.items()), old[1] if old else "result")
        self.position = _choices({})
        self.method = _choices(_METHODS)
        _options(self.method, ((label, key) for key, label in _METHODS.items()), method)
        self.source_object = _choices({})
        _pick(self.source_object, [(_ref_label(src), src) for src in marker_sources(project)],
              receiver if method == "H.GRANT" else None)
        self.definition = _choices({})
        _pick(self.definition, [(key, key) for key in self.rules], data.get("markerDef"))
        self.target = _choices({})
        self.target_class = _choices({"grant": "按授予动作查找", "opening": "开局标记实例"})
        if receiver and method != "H.GRANT" and receiver["instanceId"] != SELECTED:
            self.target_class.setCurrentIndex(1)
        self.grant = _choices({})
        _pick(self.grant, [(f"{call['eventId']} · {key} · {_ref_label(call.get('receiverBinding'))}", key)
                          for key, call in self.grants.items()], selector.get("grantInvocationId"))
        self.filter_host = _choices({})
        self.opening_marker = _choices({})
        _pick(self.opening_marker, [(key, key) for key in self.opening],
              receiver["instanceId"] if receiver and self.target_class.currentData() == "opening" else None)
        self.params = _text(_json(data["params"]) if data.get("params") else "", "留空使用定义默认值")
        self.operation = _choices(_OPERATIONS)
        _options(self.operation, ((label, key) for key, label in _OPERATIONS.items()), data.get("operation"))
        self.count = _text(data.get("count", 1))
        self.otherwise = _choices({})
        for label, widget in (
            ("动作编号", self.identifier), ("触发事件", self.event), ("执行段", self.segment),
            ("段内顺序", self.position), ("动作", self.method), ("授予来源对象", self.source_object),
            ("标记定义", self.definition), ("目标标记", self.target_class), ("原授予动作", self.grant),
            ("按当前宿主筛选", self.filter_host), ("开局标记", self.opening_marker), ("附着到", self.target),
            ("参数覆盖", self.params), ("计次操作", self.operation), ("次数", self.count), ("没有标记时才执行", self.otherwise),
        ):
            form.addRow(label, widget)
        self.status = _notice()
        layout.addWidget(self.status)
        self.confirm = _buttons(layout, self, "暂存动作")
        self.form = form
        for widget in (self.method, self.definition, self.target_class, self.grant, self.opening_marker):
            widget.currentIndexChanged.connect(self._refresh)
        for widget in (self.event, self.segment):
            widget.currentIndexChanged.connect(self._refresh_position)
        for widget in (self.operation, self.position, self.method, self.target_class):
            widget.currentIndexChanged.connect(self._refresh_otherwise)
        self._refresh(data.get("host"), selector.get("host"))
        self._refresh_position(preferred=old[2] if old else None)
        self._refresh_otherwise(preferred=selector.get("otherwise"))

    def _definition(self):
        if self.method.currentData() == "H.GRANT":
            return self.definition.currentData()
        if self.target_class.currentData() == "opening":
            return self.opening.get(self.opening_marker.currentData())
        return (self.grants.get(self.grant.currentData(), {}).get("parameters") or {}).get("markerDef")

    def _refresh(self, chosen_host=None, chosen_filter=None):
        method = self.method.currentData()
        granting = method == "H.GRANT"
        selecting = self.target_class.currentData() == "grant"
        types = self.definitions.get(self._definition(), {}).get("attachmentKinds", ())
        hosts = [(_ref_label(ref), ref) for ref in self.host_choices if ref["kind"] in types]
        _pick(self.target, hosts, chosen_host if isinstance(chosen_host, dict) else self.target.currentData())
        _pick(self.filter_host, hosts, chosen_filter or self.filter_host.currentData(), blank="不筛选宿主")
        for widget, visible in (
            (self.source_object, granting), (self.definition, granting), (self.params, granting),
            (self.target_class, not granting), (self.grant, not granting and selecting),
            (self.filter_host, not granting and selecting), (self.opening_marker, not granting and not selecting),
            (self.target, granting or method == "T.REATTACH"), (self.operation, method == "T.MARKER_COUNT"),
            (self.count, method == "T.MARKER_COUNT"),
        ):
            self.form.setRowVisible(widget, visible)

    def _segment_order(self):
        event = self.events.get(self.event.currentData(), {})
        segment = self.segment.currentData()
        return [identifier for identifier in (event.get("segments") or {}).get(SEGMENTS[segment], ())
                if identifier != (self.existing or {}).get("id")]

    def _refresh_position(self, _changed=None, *, preferred=None):
        order = self._segment_order()
        limit = facility_insertion_limit(self.project, self.segment.currentData(), order)
        options = [("最先执行" if i == 0 else f"在 {order[i - 1]} 后", i) for i in range(limit + 1)]
        _options(self.position, options, preferred if preferred is not None else limit)
        self.confirm.setEnabled(self.event.currentData() is not None)
        self._refresh_otherwise()

    def _can_choose_otherwise(self):
        return (self.method.currentData() == "T.MARKER_COUNT" and self.operation.currentData() == "consume"
                and self.target_class.currentData() == "grant")

    def _refresh_otherwise(self, _changed=None, *, preferred=None):
        self.form.setRowVisible(self.otherwise, self._can_choose_otherwise())
        order = self._segment_order()
        position = self.position.currentData()
        following = order[position] if position is not None and position < len(order) else None
        choices = [(row["id"], row["id"]) for row in self.project["document"].get("invocations", ())
                   if row["id"] == following and (row.get("methodBinding") or {}).get("methodId") == "H.WRITE"]
        current = self.otherwise.currentData()
        _pick(self.otherwise, choices, preferred if preferred else current if (current, current) in choices else None,
              blank="不配置备用动作")
        self.otherwise.setEnabled(bool(choices))
        self.otherwise.setToolTip("" if choices else "请将消费排在同段的属性写入之前。")

    def accept(self):
        try:
            identifier = self.identifier.text().strip()
            check("Id", identifier, "动作编号")
            method = self.method.currentData()
            params, grant_id, selector_host = {}, None, None
            if method == "H.GRANT":
                receiver = _required(self.source_object, "授予来源对象")
                params = {"markerDef": _required(self.definition, "标记定义"), "host": _required(self.target, "附着宿主"),
                          "params": _params(self.params.text(), "参数覆盖")}
            else:
                if self.target_class.currentData() == "grant":
                    grant_id = _required(self.grant, "授予动作")
                    instance = SELECTED
                    if self.filter_host.currentData() is not None:
                        selector_host = _required(self.filter_host, "筛选宿主")
                else:
                    instance = _required(self.opening_marker, "开局标记")
                receiver = {"kind": "material", "instanceId": instance}
                if method == "T.REATTACH":
                    params["host"] = _required(self.target, "改挂宿主")
                elif method == "T.MARKER_COUNT":
                    params = {"markerRef": {"matchId": "$match", "kind": "marker", "instanceId": instance},
                              "count": _number(self.count.text(), "次数")}
                    check("PositiveCount", params["count"], "次数")
                    if self.operation.currentData() == "replenish":
                        params["operation"] = "replenish"
            call = MarkerCall(_required(self.event, "触发事件"), self.segment.currentData(), method, receiver,
                              params, grant_id, selector_host, self.position.currentData(),
                              self.otherwise.currentData() if self._can_choose_otherwise() else None)
        except ValueError as error:
            self.status.setText(str(error))
            return
        self.edit = MarkerEdit("calls", identifier, call, self.existing is None)
        super().accept()


class MarkerEditor(QDialog):
    def __init__(self, project, parent=None):
        super().__init__(parent)
        self.project, self._draft = project, deepcopy(project)
        self.edits, self.changed = [], False
        self.setWindowTitle("实例标记")
        self.resize(555, 420)
        layout = QVBoxLayout(self)
        style_dialog(self, "实例标记", "配置物料定义的授予、使用和结束时机。改动可一次应用和撤销。")
        self.tabs = QTabWidget()
        self.lists, self.actions, self.empty = {}, {}, {}
        for collection, label in _TABS.items():
            pane = QWidget()
            column = QVBoxLayout(pane)
            self.empty[collection] = _notice()
            column.addWidget(self.empty[collection])
            items = self.lists[collection] = QListWidget()
            column.addWidget(items, 1)
            buttons = QHBoxLayout()
            add, edit, remove = self.actions[collection] = [QPushButton(t) for t in ("新增…", "编辑…", "删除")]
            for button in (add, edit, remove):
                button.setAutoDefault(False)
                buttons.addWidget(button)
            column.addLayout(buttons)
            add.clicked.connect(lambda checked=False, key=collection: self.open_form(key))
            edit.clicked.connect(lambda checked=False, key=collection: self.open_form(key, existing=True))
            remove.clicked.connect(lambda checked=False, key=collection: self.remove(key))
            items.itemDoubleClicked.connect(lambda item, key=collection: self.open_form(key, existing=True))
            items.currentItemChanged.connect(lambda current, previous, key=collection: self._enable(key))
            self.tabs.addTab(pane, label)
        layout.addWidget(self.tabs, 1)
        self.status = _notice()
        layout.addWidget(self.status)
        self.confirm = _buttons(layout, self, "应用到草稿")
        self.refresh()

    def _rows(self, collection):
        return marker_rules(self._draft) if collection == "rules" else marker_calls(self._draft)

    def _identity(self, collection, row):
        return row["definitionId"] if collection == "rules" else row["id"]

    def _selected(self, collection):
        item = self.lists[collection].currentItem()
        return item.data(_ROLE) if item is not None else None

    def _enable(self, collection):
        enabled = supported(self._draft)
        rules = marker_rules(self._draft)
        if collection == "rules":
            choices = set(marker_definitions(self._draft)) - {row["definitionId"] for row in rules}
        else:
            choices = any(isinstance(event.get("segments"), dict)
                          for event in self._draft["document"].get("events", ())) and bool(rules)
        add, edit, remove = self.actions[collection]
        add.setEnabled(enabled and bool(choices))
        can_edit = enabled and self._selected(collection) is not None
        edit.setEnabled(can_edit)
        remove.setEnabled(can_edit)

    def refresh(self, edited=None):
        for collection, items in self.lists.items():
            key = edited.identifier if edited and edited.collection == collection else self._selected(collection)
            items.clear()
            for row in self._rows(collection):
                identifier = self._identity(collection, row)
                if collection == "rules":
                    title = f"{identifier} · {_REPEAT.get(row['repeat'], row['repeat'])}"
                else:
                    method = row["methodBinding"]["methodId"]
                    title = f"{row['eventId']} · {_METHODS[method]} · {identifier}"
                item = QListWidgetItem(title, items)
                item.setToolTip(title)
                item.setData(_ROLE, identifier)
                if key == identifier:
                    items.setCurrentItem(item)
            if items.currentRow() < 0 and items.count():
                items.setCurrentRow(0)
            has_rules = bool(marker_rules(self._draft))
            empty = self.empty[collection]
            empty.setText("请先在物料窗创建或导入标记定义。" if collection == "rules" and
                          not marker_definitions(self._draft) else "请选择物料，新增标记规则。" if collection == "rules" else
                          "请选择事件，新增标记动作。" if has_rules else "请先新增标记规则。")
            empty.setVisible(not items.count())
            self._enable(collection)
        self.confirm.setEnabled(bool(self.edits))
        if not supported(self._draft):
            self._say("实例标记需要 0.2.12。请先另存升级工程。", error=True)

    def open_form(self, collection, *, existing=False):
        if not self.actions[collection][1 if existing else 0].isEnabled():
            return
        key = self._selected(collection) if existing else None
        row = next((r for r in self._rows(collection) if self._identity(collection, r) == key), None)
        form_class = MarkerRuleForm if collection == "rules" else MarkerCallForm
        dialog = form_class(self._draft, row, self)
        try:
            if dialog.exec() == QDialog.DialogCode.Accepted:
                self.stage(dialog.edit)
        finally:
            dialog.deleteLater()

    def remove(self, collection):
        key = self._selected(collection)
        if key is not None:
            self.stage(MarkerEdit(collection, key, None))

    def _say(self, message, *, error=False):
        self.status.setText(message)
        tone(self.status, "error" if error else "")

    def stage(self, edit):
        candidate = deepcopy(self._draft)
        try:
            stage_marker_edit(candidate, edit)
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
        if not self.edits:
            return
        result = apply_marker_rule(self.project, self.edits)
        if not result.ok:
            self._say(str(result.diagnostics[0]), error=True)
            return
        self.project = result.package
        self.changed = result.detail["changed"]
        super().accept()


def _marker_summary(row):
    cause = row["grantedBy"]
    deadline = row.get("expiry")
    remaining = row.get("remaining")
    lines = [f"{row['definitionId']} · 实例 {row['markerRef']['instanceId']}",
             f"宿主 {_ref_label(row['host'])} · 剩余 {remaining if remaining is not None else '不限'} 次",
             f"授予 {cause['nodeId']} · 来源 {_ref_label(cause.get('sourceRef'))} · 事项 {cause['occurrenceId']}"]
    if row.get("params"):
        lines.append(f"参数 {_json(row['params'])}")
    if deadline:
        lines.append(f"到期刻 {deadline['deadline']} · {deadline['timerId']} · 代次 {deadline['generation']}")
    return "\n".join(lines)


def _change_summary(record):
    change, cause = record["change"], record["cause"]
    previous, current = change["previous"], change["current"]
    row = current or previous
    operation = {"grant": "授予", "end": "结束", "reattach": "改挂", **_OPERATIONS}
    lines = [f"{operation.get(change['operation'], change['operation'])} · 实例 {row['markerRef']['instanceId']} · "
             f"{cause['nodeId']} · 事项 {cause['occurrenceId']}"]
    if "remainingBefore" in change:
        lines.append(f"次数 {change['remainingBefore']} → {change['remainingAfter']}")
    if previous and current and previous["host"] != current["host"]:
        lines.append(f"宿主 {_ref_label(previous['host'])} → {_ref_label(current['host'])}")
    ending = change.get("end")
    if ending:
        lines.append(f"结束原因 {_ENDING.get(ending['reason'], ending['reason'])} · "
                     f"取消计时 {len(ending.get('cancelledTimers', ()))} 项 · 释放寄存 {len(ending.get('releases', ()))} 项")
        if ending.get("endWorkId"):
            lines.append(f"结束事件工作 {ending['endWorkId']}")
    if cause.get("sourceRef"):
        lines.append(f"来源 {_ref_label(cause['sourceRef'])}")
    return "\n".join(lines)


class MarkerInspector(QDialog):
    def __init__(self, window, control):
        super().__init__(window)
        self.window, self.control = window, control
        self.setWindowTitle("试玩标记")
        self.resize(555, 430)
        layout = QVBoxLayout(self)
        style_dialog(self, "试玩标记", "作者调试视图 · 显示当前会话已提交的实例和变化。")
        self.status = _notice()
        layout.addWidget(self.status)
        tabs = QTabWidget()
        self.current, self.history, self.receipts = (QPlainTextEdit() for _ in range(3))
        for pane, name in ((self.current, "有效实例"), (self.history, "变更历史"), (self.receipts, "提交回执")):
            pane.setReadOnly(True)
            tabs.addTab(pane, name)
        layout.addWidget(tabs, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.button(QDialogButtonBox.StandardButton.Close).setText("返回调试")
        buttons.rejected.connect(self.reject)
        refresh = buttons.addButton("刷新记录", QDialogButtonBox.ButtonRole.ActionRole)
        refresh.setAutoDefault(False)
        refresh.clicked.connect(self.refresh)
        layout.addWidget(buttons)
        self.refresh()

    def refresh(self):
        session = _live_session(self.window, self.control)
        if session is not None and (self.window._debug_use_external or
                                    self.control.generation == self.window._debug_generation()):
            state = session.runtime.state
            data = state.marker_data
            self.status.setText(f"当前对局 {state.match_id}")
        else:
            state, data = None, {}
            self.status.setText("试玩会话已关闭或工程已修改。请重新编译并开局。")
        self.current.setPlainText("\n\n".join(map(_marker_summary, active_markers(state) if state else ())) or "暂无有效标记。")
        self.history.setPlainText("\n\n".join(map(_change_summary, reversed(data.get("changes", ())))) or "暂无标记变更。")
        index = data.get("receipts", {})
        order = data.get("receiptOrder", sorted(index))
        lines = [f"提交段 {row['segmentId']} · 尝试 {row['attemptId']} · {len(row['changes'])} 项变更"
                 for row in (index[key] for key in reversed(order))]
        self.receipts.setPlainText("\n".join(lines) or "暂无标记提交回执。")


def show_marker_editor(window) -> bool:
    original = window.applied
    if original is None:
        window._set_status("请先新建或打开规则工程。", error=True)
        return False
    dialog = MarkerEditor(original, window)
    try:
        if dialog.exec() != QDialog.DialogCode.Accepted or not dialog.changed:
            return False
        if original is not window.applied:
            window._set_status("工程已在其他入口修改，请重新打开实例标记。", error=True)
            return False
        window._adopt_agent(dialog.project)
        window._set_status("标记规则已写入草稿。请保存并重新编译开局。")
        return True
    finally:
        dialog.deleteLater()


def show_marker_inspector(window) -> bool:
    control = window._debug_session
    if _live_session(window, control) is None:
        window._set_status("请先编译并开局，再查看标记实例。", error=True)
        return False
    if not window._debug_use_external and control.generation != window._debug_generation():
        window._set_status("工程已修改，请重新编译并开局。", error=True)
        return False
    dialog = MarkerInspector(window, control)
    try:
        dialog.exec()
        return True
    finally:
        dialog.deleteLater()
