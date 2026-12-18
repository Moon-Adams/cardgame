"""Qt disclosure authoring and trusted local I6 seat simulation."""
from copy import deepcopy
import json
import sqlite3
from uuid import uuid4

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox, QDialog, QFormLayout, QHBoxLayout, QInputDialog, QLineEdit,
    QListWidget, QPlainTextEdit, QStackedWidget, QTabWidget, QTreeWidget,
    QTreeWidgetItem, QVBoxLayout, QWidget,
)

from rules_v1.application.observer_service import ObserverService
from rules_v1.compiler.observer_rules import REGION_FACETS
from rules_v1.runtime.region_commit import transaction

from .card_ui import style_dialog
from .host_fields_dialog import _buttons, _choices, _notice, _options, _scroll_form, _value_text
from .host_rules import supported
from .input_dialog import _button, _live_session
from .observer_rules import ObserverEdit, apply_observer_rules, observer_rules

_KINDS = {"group": "玩家分组", "region": "区域", "invocation": "输入候选",
          "record": "日志", "result": "结果"}
_FACETS = ("数量", "位置与顺序", "成员身份")
_PHASES = {"intermediate": "阶段结果", "final": "最终结果"}
_PUBLIC = {"kind": "public"}
_BINDING = ("matchId", "snapshotId", "revision", "viewGeneration")
_SERVICE_ERRORS = (OSError, sqlite3.Error, RuntimeError, ValueError)


def _definition_ids(doc, kind):
    return [row["id"] for row in doc.get("definitions", ()) if row.get("kind") == kind]


def _identifiers(combo, ids, value):
    rows = [(key, key) for key in ids]
    if value and value not in ids:
        rows.append((value, value))
    _options(combo, [("请选择", None), *rows], value)


class ObserverRuleForm(QDialog):
    def __init__(self, doc, rows, kind, row, parent=None):
        super().__init__(parent)
        self.kind, self.original = kind, row
        self.row = None
        self.players = _definition_ids(doc, "player")
        self.groups = [item["id"] for item in rows if item.get("kind") == "group"]
        self.rounds = {item["id"]: item for flow in doc.get("flows", ())
                       for item in flow.get("inputRounds") or ()}
        self.setWindowTitle(_KINDS[kind] + "受众")
        self.resize(550, 490)
        layout = QVBoxLayout(self)
        style_dialog(self, self.windowTitle())
        form = _scroll_form(layout)
        self.identifier = QLineEdit(row.get("id", ""))
        if kind == "region":
            self.identifier = QComboBox()
            _identifiers(self.identifier, _definition_ids(doc, "region"), row.get("id"))
        elif kind == "invocation":
            self.identifier = QComboBox()
            _identifiers(self.identifier, list(self.rounds), row.get("id"))
        elif kind == "result":
            self.identifier = _choices(_PHASES)
            if row.get("id") == "final":
                self.identifier.setCurrentIndex(1)
        form.addRow({"region": "区域", "invocation": "输入轮", "record": "日志事件编号",
                     "result": "结果阶段", "group": "分组编号"}[kind], self.identifier)

        if kind == "group":
            self.members = QListWidget()
            self.members.setSelectionMode(QListWidget.SelectionMode.MultiSelection)
            self.members.addItems(self.players)
            for index, player in enumerate(self.players):
                self.members.item(index).setSelected(player in row.get("players", ()))
            form.addRow("分组成员", self.members)
        else:
            self.audience = self._audience(row.get("audience", _PUBLIC))
            form.addRow("整项受众", self.audience)

        if kind == "region":
            self.facets = {}
            for key, label in zip(REGION_FACETS, _FACETS):
                combo = self._audience(row.get(key), inherit=True)
                self.facets[key] = combo
                form.addRow(label, combo)

        if kind in ("region", "record", "result"):
            self.field_rows = []
            field_controls = QWidget()
            self.fields_layout = QVBoxLayout(field_controls)
            self.fields_layout.setContentsMargins(0, 0, 0, 0)
            form.addRow("可读字段及其受众", field_controls)
            for field_id, allowed in row.get("fields", {}).items():
                self.add_field(field_id, allowed)
            actions = QHBoxLayout()
            if kind == "result":
                self.result_metric_picker = QComboBox()
                self.result_metric_picker.setAccessibleName("选择要展示的结果")
                for label, key in (("胜者（按排名）", "winner"), ("获胜阵营", "faction"),
                                   ("结束原因", "reason"), ("轮数", "roundNumber")):
                    self.result_metric_picker.addItem(label, key)
                for player in self.players:
                    for label, key in (("本轮得分", "roundDelta"), ("累计分", "total"), ("名次", "rank")):
                        self.result_metric_picker.addItem(f"{player} · {label}", f"{key}:{player}")
                actions.addWidget(self.result_metric_picker)
                _button(actions, "加入结果", self.add_result_metric)
                _button(actions, "自填字段", lambda: self.add_field())
            else:
                _button(actions, "添加字段", lambda: self.add_field())
            actions.addStretch()
            form.addRow(actions)

        if kind == "record":
            self.identifier.setPlaceholderText("例如输入轮编号")
        if kind == "invocation":
            self.parameter = QLineEdit(row.get("parameterId", ""))
            form.addRow("参数编号", self.parameter)
            self.mode = _choices({"instance": "原选择实例", "position": "原匿名位置"})
            if row.get("positionMode") == "position":
                self.mode.setCurrentIndex(1)
            form.addRow("锁定依据", self.mode)
            self.options = QPlainTextEdit()
            self.options.setMaximumHeight(95)
            self.options.setPlaceholderText('每行一个值，例如 0、1 或 "通过"')
            self.options.setPlainText("\n".join(json.dumps(value, ensure_ascii=False, allow_nan=False)
                                                for value in row.get("options", [])))
            form.addRow("公开选项", self.options)
            self.identifier.currentIndexChanged.connect(self._input_changed)
            self._input_changed()

        self.status = _notice()
        layout.addWidget(self.status)
        self.confirm = _buttons(layout, self, "暂存规则")

    def _audience(self, selected, *, inherit=False):
        rows = [("公开", _PUBLIC)]
        rows.extend((f"玩家 · {key}", {"kind": "player", "playerId": key}) for key in self.players)
        rows.extend((f"分组 · {key}", {"kind": "group", "groupId": key}) for key in self.groups)
        if inherit:
            rows.insert(0, ("沿用整项受众", None))
        if selected is not None and not any(value == selected for _, value in rows):
            rows.append(("已失效的受众", selected))
        combo = QComboBox()
        combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        combo.setMinimumContentsLength(12)
        _options(combo, rows, selected)
        return combo

    def add_result_metric(self):
        key = self.result_metric_picker.currentData()
        for name, _ in self.field_rows:
            if name.text().strip() == key:
                name.setFocus()
                return
        self.add_field(key)

    def add_field(self, field_id="", audience=None):
        controls = QWidget()
        row = QHBoxLayout(controls)
        row.setContentsMargins(0, 0, 0, 0)
        name = QLineEdit(field_id)
        presets = {"region": "例如 rank 或 orientation", "record": "例如 responseCount",
                   "result": "例如 lifecycle 或 score:p1"}
        name.setPlaceholderText(presets[self.kind])
        reader = self._audience(audience or _PUBLIC)
        row.addWidget(name, 1)
        row.addWidget(reader)
        field = (name, reader)
        self.field_rows.append(field)

        def remove():
            self.field_rows.remove(field)
            self.fields_layout.removeWidget(controls)
            controls.hide()
            controls.deleteLater()

        _button(row, "移除", remove)
        self.fields_layout.addWidget(controls)

    def _input_changed(self):
        declaration = self.rounds.get(self.identifier.currentData(), {})
        card = declaration.get("cardChoice") or {}
        collection = declaration.get("collection") or {}
        field = card.get("inputField") or collection.get("field")
        self.parameter.setReadOnly(bool(field))
        if field:
            self.parameter.setText(field)
        self.mode.setEnabled(bool(card))
        self.options.setEnabled(bool(declaration) and not card and collection.get("kind") in (None, "integer"))

    def _value(self):
        identifier = (self.identifier.text().strip() if isinstance(self.identifier, QLineEdit)
                      else self.identifier.currentData())
        if not identifier:
            raise ValueError("请填写或选择编号。")
        row = {"kind": self.kind, "id": identifier}
        if self.kind == "group":
            row["players"] = [item.text() for item in self.members.selectedItems()]
            if not row["players"]:
                raise ValueError("请为分组选择至少一位玩家。")
            return row
        row["audience"] = self.audience.currentData()
        if self.kind == "region":
            row.update((key, combo.currentData()) for key, combo in self.facets.items()
                       if combo.currentData() is not None)
        if self.kind in ("region", "record", "result"):
            fields = {}
            for name, reader in self.field_rows:
                field_id = name.text().strip()
                if not field_id or field_id in fields:
                    name.setFocus()
                    raise ValueError("请填写互不重复的字段编号。")
                fields[field_id] = reader.currentData()
            if fields or "fields" in self.original:
                row["fields"] = fields
        if self.kind == "invocation":
            row["parameterId"] = self.parameter.text().strip()
            if self.mode.isEnabled() and (self.mode.currentData() == "position"
                                          or "positionMode" in self.original):
                row["positionMode"] = self.mode.currentData()
            if self.options.isEnabled():
                values = []
                for index, line in enumerate(self.options.toPlainText().splitlines(), 1):
                    if line.strip():
                        try:
                            values.append(json.loads(line))
                        except (ValueError, RecursionError):
                            self.options.setFocus()
                            raise ValueError(f"第 {index} 行选项无效。文字请用英文双引号括起来。") from None
                row["options"] = values
        return row

    def accept(self):
        try:
            self.row = self._value()
        except ValueError as error:
            self.status.setText(str(error))
            return
        super().accept()


class ObserverEditorDialog(QDialog):
    def __init__(self, project, parent=None):
        super().__init__(parent)
        self.project = self.original = project
        self.rules = deepcopy(observer_rules(project["document"]))
        self.setWindowTitle("观察者受众规则")
        self.resize(610, 410)
        layout = QVBoxLayout(self)
        style_dialog(self, self.windowTitle(), "配置公开、特定玩家或分组可以看到的区域、字段和候选。")
        self.rows = QListWidget()
        layout.addWidget(self.rows, 1)
        actions = QHBoxLayout()
        layout.addLayout(actions)
        _button(actions, "新增规则…", self.add)
        self.edit_button = _button(actions, "编辑…", self.edit)
        self.remove_button = _button(actions, "移除", self.remove)
        actions.addStretch()
        self.status = _notice()
        layout.addWidget(self.status)
        self.confirm = _buttons(layout, self, "应用到工程")
        self.rows.currentRowChanged.connect(self._sync)
        self.rows.itemDoubleClicked.connect(self.edit)
        self._refresh(0)

    def _refresh(self, preferred):
        self.rows.clear()
        for row in self.rules:
            audience = row.get("audience", {})
            subject = {"public": "公开", "player": "玩家 · " + str(audience.get("playerId", "")),
                       "group": "分组 · " + str(audience.get("groupId", ""))}
            scope = subject.get(audience.get("kind"), "指定成员")
            self.rows.addItem(f"{_KINDS[row['kind']]} · {row['id']}   |   {scope}")
        if self.rules:
            self.rows.setCurrentRow(min(preferred, len(self.rules) - 1))
        self.status.setText("" if self.rules else "尚未配置观察者规则。")
        self._sync()

    def _sync(self):
        selected = self.rows.currentRow() >= 0
        self.edit_button.setEnabled(selected)
        self.remove_button.setEnabled(selected)
        self.confirm.setEnabled(self.rules != observer_rules(self.original["document"]))

    def add(self):
        labels = list(_KINDS.values())
        chosen, ok = QInputDialog.getItem(self, "新增观察者规则", "规则类型", labels, 0, False)
        if ok:
            kind = list(_KINDS)[labels.index(chosen)]
            self._open_form(kind, {}, None)

    def edit(self):
        index = self.rows.currentRow()
        if index >= 0:
            row = self.rules[index]
            self._open_form(row["kind"], row, index)

    def _open_form(self, kind, row, index):
        dialog = ObserverRuleForm(self.original["document"], self.rules, kind, row, self)
        try:
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return
            if index is None:
                index = len(self.rules)
                self.rules.append(dialog.row)
            else:
                self.rules[index] = dialog.row
            self._refresh(index)
            self.status.setText("局部改动已暂存。")
        finally:
            dialog.deleteLater()

    def remove(self):
        index = self.rows.currentRow()
        if index >= 0:
            self.rules.pop(index)
            self._refresh(index)
            self.status.setText("已暂存移除此规则。")

    def accept(self):
        result = apply_observer_rules(self.original, ObserverEdit(self.rules))
        if not result.ok:
            diagnostic = result.diagnostics[0]
            self.status.setText(str(diagnostic))
            parts = diagnostic.path.split("/")
            if len(parts) > 3 and parts[3].isdigit():
                self.rows.setCurrentRow(int(parts[3]))
            return
        self.project = result.package
        super().accept()


_PUBLIC_REASONS = {
    "not-available": "该操作当前不可用。请按当前席位视图重试。",
    "view-expired": "视图已过期。请从更新后的候选重新选择。",
    "round-closed": "这一输入轮已关闭。",
    "invalid-input": "本次请求无效，请重新选择。",
    "request-conflict": "请求与先前提交不一致，请重新选择。",
}
_STATUSES = {"accepted": "已接纳", "locked": "已锁定", "rejected": "未接纳", "conflict": "请求冲突"}


def _target_text(target):
    kind = target["kind"]
    if kind == "value":
        return _value_text(target["value"])
    if kind == "object":
        ref = target["ref"]
        return f"{ref['instanceId']} · {ref['kind']}"
    return f"{target['regionRef']['instanceId']} · 位置 {target['slot'] + 1}"


def _branch(parent, label, value=""):
    return QTreeWidgetItem(parent, [str(label), str(value)])


def _fields(node, fields):
    for field in fields:
        _branch(node, field["fieldId"], _value_text(field["value"]))


class ObserverInspectorDialog(QDialog):
    """Simulate one authorized observer at a time over the live author session."""

    def __init__(self, window, control):
        # A standalone modal stays visible while the author window is hidden.
        super().__init__()
        self.window, self.control = window, control
        self.session = _live_session(window, control)
        self.principal = None
        self.view = None
        self.candidates = []
        self.pending = None
        self.setModal(True)
        self.setWindowTitle("模拟席位")
        self.resize(650, 475)
        layout = QVBoxLayout(self)
        style_dialog(self, self.windowTitle())
        self.pages = QStackedWidget()
        layout.addWidget(self.pages, 1)
        self.shield = QWidget()
        screen = QVBoxLayout(self.shield)
        self.pages.addWidget(self.shield)
        handoff = _notice()
        handoff.setText("交给下一座后，请在此选择席位并确认接手。")
        screen.addStretch()
        screen.addWidget(handoff)
        chooser = QFormLayout()
        screen.addLayout(chooser)
        self.seats = QComboBox()
        chooser.addRow("接手席位", self.seats)
        shield_actions = QHBoxLayout()
        screen.addLayout(shield_actions)
        self.take_button = _button(shield_actions, "确认接手", self.take)
        self.revoke_button = _button(shield_actions, "重试撤销旧授权", self.handoff)
        self.leave_button = _button(shield_actions, "返回作者调试", self.reject)
        shield_actions.addStretch()
        self.shield_status = _notice()
        screen.addWidget(self.shield_status)
        screen.addStretch()
        self.seats.currentIndexChanged.connect(self._sync_shield)

        self.active = QWidget()
        self.pages.addWidget(self.active)
        current = QVBoxLayout(self.active)
        self.subject = _notice()
        current.addWidget(self.subject)
        self.tabs = QTabWidget()
        current.addWidget(self.tabs, 1)
        self.trees = {}
        for key, label in (("regions", "区域"), ("objects", "对象"),
                           ("records", "日志"), ("result", "结果")):
            tree = QTreeWidget()
            tree.setHeaderLabels(["项目", "可见值"])
            tree.setUniformRowHeights(True)
            self.trees[key] = tree
            self.tabs.addTab(tree, label)

        inputs = QFormLayout()
        inputs.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        current.addLayout(inputs)
        self.choices = QComboBox()
        self.receipts = QComboBox()
        for combo in (self.choices, self.receipts):
            combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            combo.setMinimumContentsLength(16)
        self.choices.currentIndexChanged.connect(self._sync_active)
        self.receipts.currentIndexChanged.connect(self._sync_active)
        self.invocation_label = _notice()
        inputs.addRow(self.invocation_label, self.choices)
        inputs.addRow("我的提交回执", self.receipts)

        commands = QHBoxLayout()
        current.addLayout(commands)
        self.submit_button = _button(commands, "提交", self.submit)
        self.lock_button = _button(commands, "锁定所选提交", self.lock)
        self.refresh_button = _button(commands, "刷新", self.refresh)
        self.retry_button = _button(commands, "重试上次操作", self.retry)
        commands.addStretch()
        self.handoff_button = _button(commands, "遮屏交接", self.handoff)
        for button in (self.take_button, self.revoke_button, self.leave_button, self.submit_button,
                       self.lock_button, self.refresh_button, self.retry_button, self.handoff_button):
            button.setAutoDefault(False)
        self.status = _notice()
        current.addWidget(self.status)
        self._reset_shield()

    def _reset_shield(self):
        # Seat IDs here belong to the trusted host's scope picker. View contents
        # and active-seat labels come exclusively from the granted projection.
        live = _live_session(self.window, self.control) is self.session and self.session is not None
        rows = [("请选择席位", False)]
        if live:
            rows += [("公开观察者", None), *((seat, seat) for seat in self.session.runtime.state.players)]
        _options(self.seats, rows, False)
        self._sync_shield()
        self.seats.setFocus()

    def _sync_shield(self):
        waiting = self.principal is not None
        self.seats.setEnabled(not waiting and self.seats.count() > 1)
        self.take_button.setEnabled(not waiting and self.seats.currentData() is not False
                                    and self.seats.count() > 1)
        self.revoke_button.setVisible(waiting)
        self.leave_button.setEnabled(not waiting)

    def _live(self):
        return self.session is not None and _live_session(self.window, self.control) is self.session

    def take(self):
        if self.principal is not None or self.seats.currentData() is False:
            return
        if not self._live():
            self.shield_status.setText("调试对局已变化。请返回作者调试后重新打开模拟。")
            self._reset_shield()
            return
        service = ObserverService(self.session.runtime)
        principal = None
        try:
            with transaction(self.session):
                principal = service.grant(self.seats.currentData())
                view = service.project(principal)
        except _SERVICE_ERRORS:
            if principal is not None:
                self.principal = principal
                self.handoff()
                if self.principal is not None:
                    return
            self.shield_status.setText("无法接手该席位，请重试。")
            return
        self.principal = principal
        self.shield_status.clear()
        self._render(view)
        self.pages.setCurrentWidget(self.active)
        self.refresh_button.setFocus()

    def _clear_view(self):
        self.view = None
        self.candidates = []
        _options(self.choices, [])
        _options(self.receipts, [])
        for tree in self.trees.values():
            tree.clear()
        self.tabs.setCurrentIndex(0)
        self.subject.clear()
        self.invocation_label.clear()
        self.status.clear()
        self._sync_active()

    def handoff(self):
        self.pending = None
        self._clear_view()
        self.pages.setCurrentWidget(self.shield)
        self.shield_status.clear()
        if self.principal is not None:
            try:
                with transaction(self.session):
                    ObserverService(self.session.runtime).revoke(self.principal)
            except PermissionError:
                pass
            except _SERVICE_ERRORS:
                self.shield_status.setText("暂时无法撤销旧席位授权。请重试后再交接。")
                self._reset_shield()
                return False
        self.principal = None
        self._reset_shield()
        return True

    def reject(self):
        if self.pages.currentWidget() is self.active or self.principal is not None:
            self.handoff()
            return
        super().reject()

    def _render(self, view):
        self._clear_view()
        self.view = view
        observer = view["observerRef"]
        seat = observer.get("instanceId", "公开观察者")
        self.subject.setText(f"{seat} · 视图 {view['viewGeneration']} · 修订 {view['revision']}")
        regions, objects, records, result = (self.trees[key] for key in self.trees)
        for region in view["visibleRegions"]:
            node = _branch(regions, region["ref"]["instanceId"])
            if "count" in region:
                _branch(node, "数量", region["count"])
            for member in region.get("members", ()):
                _fields(_branch(node, _target_text(member["target"])), member["fields"])
        for obj in view["visibleObjects"]:
            _fields(_branch(objects, obj["ref"]["instanceId"], obj["ref"]["kind"]), obj["fields"])
        for record in view["visibleRecords"]:
            _fields(_branch(records, record["eventCode"]), record["fields"])
        if view["result"] is not None:
            payload = view["result"]
            _fields(_branch(result, _PHASES[payload["phase"]]), payload["fields"])
        for tree, empty in zip((regions, objects, records, result),
                               ("没有可见区域", "没有可见对象", "没有可见日志", "没有可见结果")):
            if not tree.topLevelItemCount():
                _branch(tree, empty)
            tree.expandAll()

        options = []
        parameters = set()
        role_labels = {}
        if view["availableInvocations"] and self.principal is not None:
            from rules_v1.runtime.input_collection import role_phase
            runtime = self.session.runtime
            if phase := role_phase(runtime):
                from rules_v1.runtime.role_rules import choice_options
                role_labels = {n: text for text, n in choice_options(runtime, phase, self.principal.player_id)}
        for entry in view["availableInvocations"]:
            for group in entry["candidateSets"]:
                parameter = group["parameterId"]
                invocation = entry["invocationSpecId"]
                parameters.add(f"{invocation} / {parameter}")
                for option in group["options"]:
                    label = _target_text(option)
                    if option["kind"] == "value" and role_labels:
                        label = role_labels.get(option["value"], label)
                    if len(view["availableInvocations"]) > 1 or len(entry["candidateSets"]) > 1:
                        label = f"{invocation} / {parameter} · {label}"
                    # Qt controls retain only an ordinal. The opaque handle stays in the projection.
                    options.append((label, (invocation, parameter, entry["context"], option)))
        self.candidates = [payload for _, payload in options]
        self.invocation_label.setText("候选 · " + "、".join(sorted(parameters)) if parameters else "候选")
        _options(self.choices, [("请选择候选" if options else "没有可提交候选", None),
                                *((label, index) for index, (label, _) in enumerate(options))])
        receipts = view["publicReceipts"]
        _options(self.receipts, [("请选择回执" if receipts else "暂无回执", None), *(
            (f"提交 {index + 1} · {_STATUSES[item['status']]}", index)
            for index, item in enumerate(receipts)
        )])
        self._sync_active()

    def _sync_active(self):
        choice = self.choices.currentData()
        receipt = self.receipts.currentData()
        ready = self.view is not None and self.pending is None
        can_lock = (ready and receipt is not None
                    and self.view["publicReceipts"][receipt]["status"] == "accepted")
        self.choices.setEnabled(ready and self.choices.count() > 1)
        self.receipts.setEnabled(ready and self.receipts.count() > 1)
        self.submit_button.setEnabled(ready and choice is not None)
        self.lock_button.setEnabled(can_lock)
        self.refresh_button.setEnabled(self.principal is not None and self.pending is None)
        self.retry_button.setEnabled(self.pending is not None)

    def refresh(self):
        if not self._ensure_live() or self.pending is not None:
            return
        self._clear_view()
        try:
            with transaction(self.session):
                view = ObserverService(self.session.runtime).project(self.principal)
        except PermissionError:
            self.handoff()
            self.shield_status.setText("席位授权已失效，请重新接手。")
        except _SERVICE_ERRORS:
            self.status.setText("当前无法获取投影，请刷新重试。")
        else:
            self._render(view)

    def _ensure_live(self):
        if self.principal is None:
            return False
        if not self._live():
            if self.handoff():
                self.shield_status.setText("调试对局已变化。请返回作者调试后重新打开模拟。")
            return False
        return True

    def submit(self):
        index = self.choices.currentData()
        if self.view is None or index is None or self.pending is not None:
            return
        invocation, parameter, context, target = self.candidates[index]
        request = {**{key: self.view[key] for key in _BINDING},
                   "requestId": uuid4().hex, "invocationSpecId": invocation,
                   "parameterId": parameter, "context": context, "choice": target}
        self._perform("submit", deepcopy(request))

    def lock(self):
        index = self.receipts.currentData()
        if self.view is None or index is None or self.pending is not None:
            return
        receipt = self.view["publicReceipts"][index]
        if receipt["status"] == "accepted":
            self._perform("lock", receipt["requestId"])

    def retry(self):
        if self.pending is not None:
            self._perform(*self.pending)

    def _perform(self, operation, payload):
        if not self._ensure_live():
            return
        self._clear_view()
        service = ObserverService(self.session.runtime)
        try:
            with transaction(self.session):
                command = service.submit if operation == "submit" else service.lock
                reply = command(self.principal, payload)
        except _SERVICE_ERRORS:
            self.pending = (operation, payload)
            self.status.setText("结果未明。请重试上次操作，或遮屏交接。")
            self._sync_active()
            return
        self.pending = None
        self.refresh()
        if self.view is not None:
            outcome = _PUBLIC_REASONS.get(reply.get("publicReason"), _STATUSES[reply["status"]])
            self.status.setText(outcome)


def show_observer_editor(window) -> bool:
    original = window.applied
    if not original or not supported(original):
        window._set_status("请新建或打开双 0.2.12 工程。", error=True)
        return False
    rows = observer_rules(original["document"])
    if not isinstance(rows, list) or any(not isinstance(row, dict) or row.get("kind") not in _KINDS
                                         or "id" not in row for row in rows):
        window._set_status("观察者规则格式有误，请检查工程内的 observerRules 条目。", error=True)
        return False
    dialog = ObserverEditorDialog(original, window)
    try:
        if dialog.exec() != QDialog.DialogCode.Accepted or dialog.project == original:
            return False
        if window.applied is not original:
            window._set_status("工程已变化，请重新打开观察者规则。", error=True)
            return False
        window._adopt_agent(dialog.project)
        window._set_status("观察者规则已写入草稿。保存后可重新编译开局。")
        return True
    finally:
        dialog.deleteLater()


def show_observer_inspector(window) -> bool:
    control = window._debug_session
    if _live_session(window, control) is None:
        window._set_status("请用当前工程编译并开局，再模拟观察者席位。", error=True)
        return False
    dialog = ObserverInspectorDialog(window, control)
    was_visible = window.isVisible()
    window.hide()
    try:
        dialog.exec()
        return True
    finally:
        dialog.handoff()
        if was_visible:
            window.show()
        window._after_debug_command()
        dialog.deleteLater()
