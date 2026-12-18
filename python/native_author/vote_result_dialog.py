"""Author a tally over an existing integer input round and result event."""

from collections.abc import Mapping
from copy import deepcopy

from PySide6.QtWidgets import QDialogButtonBox, QInputDialog, QLineEdit

from rules_v1.compiler.host_fields import FieldError, compile_fields
from rules_v1.compiler.vote_result import (
    DISCLOSURES, PATH, compile_votes, field_options, input_options, result_events_for,
)

from .host_fields_dialog import _choices, _number, _options
from .host_lifecycle_dialog import _read_id
from .host_rules import declarations, host_label, supported
from .material_document import Diagnostic, EditResult
from .pattern_dialog import _FormDialog, _read_dialog
from .rules_assembly import assemble_project
from .rules_document import validate_rules_project


_TITLE = "投票计票"


def vote_rules(project):
    rows = (project["document"].get("initialSetup") or {}).get("voteRules", [])
    return tuple(row for row in rows if isinstance(row, dict) and isinstance(row.get("id"), str)) \
        if isinstance(rows, list) else ()


def apply_vote_rule(project, value, previous_id=None):
    """Return one validated author draft while preserving the original on failure."""
    if not supported(project):
        return EditResult(None, [Diagnostic("$.document.schemaVersion", "投票计票需要 0.2.12 工程。")])
    candidate = deepcopy(project)
    try:
        doc = candidate["document"]
        setup = doc.setdefault("initialSetup", {})
        rows = setup.setdefault("voteRules", [])
        if not isinstance(rows, list):
            raise FieldError(PATH, "计票规则需要是列表。")
        indexes = [i for i, row in enumerate(rows) if isinstance(row, Mapping) and row.get("id") == previous_id]
        if previous_id is None and isinstance(value, Mapping):
            rows.append(deepcopy(dict(value)))
        elif len(indexes) != 1 or (value is not None and (
                not isinstance(value, Mapping) or value.get("id") != previous_id)):
            raise FieldError(PATH, "找不到已有规则或规则编号已被修改。")
        elif value is None:
            rows.pop(indexes[0])
            if not rows:
                setup.pop("voteRules")
        else:
            rows[indexes[0]] = deepcopy(dict(value))
        diagnostics = validate_rules_project(candidate)
        if diagnostics:
            return EditResult(None, diagnostics)
        if value is not None:
            assembled = assemble_project(candidate, include_dependencies=True)
            if not assembled.ok:
                return EditResult(None, assembled.diagnostics)
            compile_votes(assembled.document, compile_fields(assembled.document)[0])
    except FieldError as error:
        return EditResult(None, [Diagnostic(error.path, str(error).partition(" · ")[2])])
    return EditResult(candidate, detail={"changed": candidate != project})


def _select(combo, rows, current, prompt):
    options = [(prompt, None), *rows]
    if current is not None and not any(current == value for _, value in options):
        options.append((f"已失效 · {current}", current))
    _options(combo, options, current)


class VoteResultDialog(_FormDialog):
    def __init__(self, project, row=None, parent=None):
        super().__init__(_TITLE, "统计锁定后等于指定整数的票数，把总数写入选定属性。",
                         parent, width=540, height=430, accept="应用到工程")
        self.project, self.row = project, row
        data = row or {}
        self.doc = project["document"]
        self.identifier = QLineEdit(data.get("id", ""))
        self.identifier.setReadOnly(row is not None)
        self.source, self.event, self.target = (_choices({}) for _ in range(3))
        self.value_edit = QLineEdit(str(data.get("value", 1)))
        self.disclosure = _choices(DISCLOSURES)
        disclosure = self.disclosure.findData(data.get("disclosure", "anonymous"))
        if disclosure >= 0:
            self.disclosure.setCurrentIndex(disclosure)
        others = [rule for rule in vote_rules(project) if rule["id"] != data.get("id")]
        used_sources = {(rule.get("flowId"), rule.get("inputId")) for rule in others}
        self.used_events = {rule.get("eventId") for rule in others}
        self.inputs = {source: item for source, item in input_options(self.doc).items()
                       if source not in used_sources}
        self.fields = field_options(declarations(self.doc))
        _select(self.source, [
            (f"{flow} · {item['stateId']} / {identifier}", (flow, identifier))
            for (flow, identifier), item in self.inputs.items()
        ], (data.get("flowId"), data.get("inputId")) if row else None, "选择整数输入轮")
        _select(self.target, [
            (f"{host_label(field['target'])} · {field['field']}（{identifier}）", identifier)
            for identifier, field in self.fields.items()
        ], data.get("fieldId"), "选择可设置的整数字段")
        for label, control in (
            ("规则编号", self.identifier), ("投票输入轮", self.source), ("独立计票事件", self.event),
            ("要计数的票值", self.value_edit), ("写入票数的属性", self.target), ("结果披露", self.disclosure),
        ):
            control.setAccessibleName(label)
            self.form.addRow(label, control)
        if row is not None:
            remove = self.buttons.addButton("移除本规则", QDialogButtonBox.ButtonRole.ActionRole)
            remove.setAutoDefault(False)
            remove.clicked.connect(lambda: self._apply(None))
        self.confirm = self.buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.source.currentIndexChanged.connect(self._load_events)
        self.event.currentIndexChanged.connect(self._availability)
        self.target.currentIndexChanged.connect(self._availability)
        self._load_events(selected=data.get("eventId"))

    def _load_events(self, _index=None, *, selected=None):
        source = self.source.currentData()
        events = result_events_for(self.doc, source, self.inputs[source]) if source in self.inputs else {}
        self.events = {key: event for key, event in events.items() if key not in self.used_events}
        rows = [(f"{event.get('name') or key}（{key}）", key) for key, event in self.events.items()]
        _select(self.event, rows, selected or self.event.currentData(), "选择结果事件")
        self._availability()

    def _availability(self):
        can_apply = self.event.currentData() in self.events and self.target.currentData() in self.fields
        self.confirm.setEnabled(can_apply)
        message = ""
        if not self.inputs:
            message = "请先在「多人输入」配置整数输入轮。"
        elif not self.fields:
            message = "请先在「宿主属性」声明允许设置的整数实例属性。"
        elif self.source.currentData() not in self.inputs:
            message = "请选择整数投票输入轮。"
        elif not self.events:
            message = "请在输入实状态或锁定出口配置一个带结果段的事件。"
        self.notice.setText(message)

    def _apply(self, draft):
        result = apply_vote_rule(self.project, draft, self.row["id"] if self.row is not None else None)
        if not result.ok:
            self.notice.setText(str(result.diagnostics[0]))
            return
        self.value = result
        super().accept()

    def accept(self):
        if not self.confirm.isEnabled():
            return
        try:
            identifier = _read_id(self.identifier.text(), "规则编号")
            value = _number(self.value_edit.text(), "票值")
        except ValueError as error:
            self.notice.setText(str(error))
            return
        flow, source = self.source.currentData()
        self._apply(dict(id=identifier, flowId=flow, inputId=source, eventId=self.event.currentData(),
                         value=value, fieldId=self.target.currentData(), disclosure=self.disclosure.currentData()))


def show_vote_result_editor(window) -> bool:
    project = window.applied
    if not project or not supported(project):
        window._set_status("请新建或打开双 0.2.12 工程。", error=True)
        return False
    rules = vote_rules(project)
    row = None
    if rules:
        options = ["新增计票规则", *(f"编辑 {rule['id']} · {rule.get('eventId', '未绑定')}" for rule in rules)]
        label, accepted = QInputDialog.getItem(window, _TITLE, "选择计票规则", options, 1, False)
        if not accepted:
            return False
        index = options.index(label)
        if index:
            row = rules[index - 1]
    result = _read_dialog(VoteResultDialog(project, row, window))
    if result is None or not result.detail["changed"]:
        return False
    if window.applied is not project:
        window._set_status("工程已经变化，请重新打开投票计票。", error=True)
        return False
    window._adopt_agent(result.package)
    window._set_status("计票规则已应用到工程草稿。请保存并重新编译开局。")
    return True
