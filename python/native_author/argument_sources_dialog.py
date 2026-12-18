"""Edit one live source for a supported argument of an ordinary saved invocation."""
from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass
import re

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QFormLayout, QLabel, QListWidget,
    QListWidgetItem, QScrollArea, QStackedWidget, QVBoxLayout, QWidget,
)

from rules_v1.domain import relation_actions
from rules_v1.query.field_presence import allowed_presence_fields
from rules_v1.runtime.wiring import declared_parameters

from . import material_document as md
from . import rules_document as rd
from .card_ui import style_dialog

_VERSION = "0.2.12"
# The published action-expansion/1 source references use this identifier grammar.
_SOURCE_ID = re.compile(r"[A-Za-z0-9_$.-]{1,80}")
_SUPPORTED = {
    "O.OWNER": ("owner", "归属变更", "新所有者"),
    "Z.FACE": ("member", "设置朝向", "要调整的对象"),
    "Z.TRANSFER": ("members", "区域转移", "要转移的对象"),
}
_ORDINARY_RESULTS = frozenset({"Z.TRANSFER", "Z.FACE", "T.CARD_FLIP", "O.OWNER"})
_LITERAL = "固定值"
_SOURCE_LABELS = {
    "actor": "实际提交的玩家",
    "lockedInput": "本轮已锁定的选牌",
    "query": "已提交状态的公开区域成员",
    "stepResult": "本段较早转移动作实际移入的对象",
}


def _by_id(rows, identifier):
    rows = [row for row in rows or () if isinstance(row, Mapping) and row.get("id") == identifier]
    return rows[0] if len(rows) == 1 else None


def _object(value):
    return value if isinstance(value, Mapping) else {}


def _source_id(value):
    return isinstance(value, str) and _SOURCE_ID.fullmatch(value) is not None


def _method(call):
    return _object(call.get("methodBinding")).get("methodId")


def _supports_version(document):
    return document.get("schemaVersion") == document.get("semanticVersion") == _VERSION


def _source_of(value):
    if isinstance(value, Mapping) and set(value) == {"$source"}:
        return _object(value["$source"])
    return {"source": "literal", "value": value}


@dataclass(frozen=True)
class _Argument:
    call: Mapping
    index: int
    method: str
    name: str
    receiver: str
    current: Mapping
    options: list[tuple[str, dict]]
    unavailable: str


def _active_event(document, call):
    event = _by_id(document.get("events"), call.get("eventId"))
    if event is None or not event.get("id"):
        raise ValueError("调用须属于已有事件")
    if any(key in event for key in ("trigger", "condition", "conditionGraph")):
        raise ValueError("动态来源只适用于由玩家主动发起、没有触发订阅或资格条件的事件")
    segments = _object(event.get("segments"))
    if segments.get("paymentInvocationIds") != []:
        raise ValueError("动态来源暂用于没有支付动作的事件")
    result = segments.get("resultInvocationIds") or []
    if result.count(call["id"]) != 1:
        raise ValueError("调用须在结果段出现一次")
    invocations = [_by_id(document.get("invocations"), call_id) for call_id in result]
    flow = event.get("flowId")
    if (not flow or call.get("flowId") != flow or any(
        row is None or "expansionBinding" in row or row.get("eventId") != event["id"]
        or row.get("flowId") != flow for row in invocations
    )):
        raise ValueError("动态来源需要同一流程和事件的普通结果动作")
    methods = [_method(row) for row in invocations]
    ordinary = methods[:-1] if methods[-1] == "F.TRANSITION" else methods
    if any(method not in _ORDINARY_RESULTS for method in ordinary):
        raise ValueError("结果段只支持区域转移、设置朝向、翻牌、归属变更，以及末尾状态切换")
    setup = _object(document.get("initialSetup"))
    start = _object(setup.get("flowStart"))
    if start.get("flowId") != flow:
        raise ValueError("请在工程的开局流程中配置主动事件")
    states = [row for row in start.get("states") or () if isinstance(row, Mapping)]
    if event["id"] in (start.get("startEvents") or ()) or any(
        event["id"] in (row.get("enterEvents") or ()) for row in states
    ):
        raise ValueError("开局或入场自动执行的事件不能使用这些动态来源")
    state_id = _object(event.get("binding")).get("state")
    leaf = _by_id(states, state_id)
    if not leaf or leaf.get("input") != "open" or not leaf.get("actors"):
        raise ValueError("事件须绑定开放输入且有参与玩家的状态")
    return flow, state_id, invocations[:result.index(call["id"])]


def _query_options(document, receiver):
    public = allowed_presence_fields(
        document.get("definitions") or (), document.get("initialSetup"), "committed_state")
    setup = _object(document.get("initialSetup"))
    policies = _object(_object(setup.get("matchOptions")).get("regions"))
    visibility = _object(_object(policies.get(receiver)).get("visibility"))
    if ("members" not in public.get(("region", receiver), ())
            or visibility.get("order", "public") != "public"):
        return []
    queries = [row for row in document.get("queries") or ()
               if isinstance(row, Mapping) and isinstance(row.get("id"), str)]
    ids = Counter(row["id"] for row in queries)
    choices = []
    for query in queries:
        identity = query["id"]
        graph = _object(query.get("expression"))
        nodes = graph.get("nodes") or ()
        if not _source_id(identity) or ids[identity] != 1 or graph.get("basis") != "committed_state" or graph.get("exits"):
            continue
        if len(nodes) != 1 or not isinstance(nodes[0], Mapping):
            continue
        node = nodes[0]
        value_type = _object(node.get("type"))
        if (node.get("kind") == "read" and node.get("readFrom") == receiver
                and node.get("readField") == "members" and value_type.get("type") == "bounded_set"
                and value_type.get("itemType") == "text"):
            choices.append((f"公开成员查询 · {identity}", {"source": "query", "queryId": identity}))
    return choices


def _read_options(document, call, method, receiver):
    flow, state_id, preceding = _active_event(document, call)
    if method == "O.OWNER":
        setup = _object(document.get("initialSetup"))
        binding = call["receiverBinding"]
        args = declared_parameters(call)
        players = {row["id"] for row in document.get("definitions", []) if row.get("kind") == "player"}
        if not relation_actions.enabled(_VERSION, _VERSION, setup):
            raise ValueError("请先在「归属与控制」启用归属动作")
        if problem := relation_actions.problem(
            method, binding, {**args, "owner": None}, setup, players
        ):
            raise ValueError(problem)
        return [(_SOURCE_LABELS["actor"], {"source": "actor"})]

    if method == "Z.FACE":
        definition = _by_id(document.get("flows"), flow)
        rounds = [row for row in _object(definition).get("inputRounds") or ()
                  if isinstance(row, Mapping) and row.get("stateId") == state_id]
        if len(rounds) == 1:
            round_id = rounds[0].get("id")
            choice = _object(rounds[0].get("cardChoice"))
            field = choice.get("inputField")
            if (_source_id(round_id) and _source_id(field)
                    and receiver in _object(choice.get("regionByPlayer")).values()):
                return [(f"本轮已锁定的选牌 · {round_id} / {field}",
                         {"source": "lockedInput", "roundId": round_id, "field": field})]
        raise ValueError("请先为本流程状态配置唯一输入轮，并将接收区域设为参与玩家的取牌区")

    options = _query_options(document, receiver)
    counts = Counter(row["id"] for row in preceding)
    for earlier in preceding:
        target = _object(earlier.get("parameters")).get("target")
        recv = _object(earlier.get("receiverBinding"))
        call_id = earlier["id"]
        if (_method(earlier) == "Z.TRANSFER" and recv.get("kind") == "region"
                and _source_id(call_id) and counts[call_id] == 1
                and isinstance(recv.get("instanceId"), str) and recv.get("instanceId") != receiver
                and target == {"region": receiver}):
            options.append((f"较早转移 · {call_id} 的实际移入对象",
                            {"source": "stepResult", "stepId": call_id, "output": "movedMembers"}))
    if not options:
        raise ValueError("请选择同一公开区的成员查询，或先安排一个移入本区的结果段动作")
    return options


def _argument(document, invocation_id, name=None):
    if not _supports_version(document):
        raise ValueError("动态参数需要 0.2.12 规则与语义版本")
    rows = document.get("invocations") or []
    call = _by_id(rows, invocation_id)
    if call is None or "expansionBinding" in call:
        raise ValueError("请选择已有的普通调用")
    method = _method(call)
    if method not in _SUPPORTED:
        raise ValueError("该方法暂不支持动态参数来源")
    argument = _SUPPORTED[method][0]
    if name is not None and name != argument:
        raise ValueError("该参数暂不支持动态来源")
    parameters = declared_parameters(call)
    if argument not in parameters:
        raise ValueError("请先在对象动作中填写这个参数的固定值")
    recv = _object(call.get("receiverBinding"))
    receiver = recv.get("instanceId")
    options = []
    try:
        if not isinstance(receiver, str) or not receiver:
            raise ValueError("请先设置固定接收对象")
        if method != "O.OWNER":
            region = _by_id(document.get("definitions"), receiver)
            if recv.get("kind") != "region" or _object(region).get("kind") != "region":
                raise ValueError("请先选择固定的实际接收区域")
        options = _read_options(document, call, method, receiver)
    except ValueError as error:
        unavailable = str(error)
    else:
        unavailable = ""
    return _Argument(call, rows.index(call), method, argument, receiver or "",
                     _source_of(parameters[argument]), options, unavailable)


def _objects(document, method):
    definitions = document.get("definitions") or ()
    if method == "O.OWNER":
        return [(row["id"], row["id"]) for row in definitions if row.get("kind") == "player"]
    setup = _object(document.get("initialSetup"))
    cards = [(row["id"], f"牌 · {row['id']}") for row in setup.get("cards") or ()]
    materials = [(row["id"], f"物料 · {row['id']}") for row in setup.get("materials") or ()]
    other = [(row["id"], f"{'区域' if row['kind'] == 'region' else '玩家'} · {row['id']}")
             for row in definitions if row.get("kind") in ("region", "player")]
    return list(dict(cards + materials + other).items())


def _check_literal(document, method, value):
    objects = {identity for identity, _label in _objects(document, method)}
    if method == "O.OWNER" and value is None:
        return
    if method == "Z.TRANSFER":
        if (not isinstance(value, list) or not value
                or any(not isinstance(item, str) or item not in objects for item in value)
                or len(value) != len(set(value))):
            raise ValueError("请勾选本局实际存在、互不重复的对象")
    elif not isinstance(value, str) or value not in objects:
        raise ValueError("请从工程中选择实际存在的对象")


def apply_source(project, invocation_id, argument, source) -> md.EditResult:
    """Replace one argument atomically; restoring a literal removes its source wrapper."""
    document = _object(_object(project).get("document"))
    path = f"$.document.invocations.{invocation_id}.parameters.{argument}"
    try:
        info = _argument(document, invocation_id, argument)
        if not isinstance(source, Mapping):
            raise ValueError("请选择该参数的来源")
        if source.get("source") == "literal":
            if set(source) != {"source", "value"}:
                raise ValueError("请选择固定值")
            _check_literal(document, info.method, source["value"])
            value = source["value"]
        else:
            if not any(source == option for _label, option in info.options):
                raise ValueError(info.unavailable or "该来源与所选动作、区域或参数不匹配")
            value = {"$source": dict(source)}
    except ValueError as error:
        return md.EditResult(None, [md.Diagnostic(path, str(error))])
    candidate = deepcopy(dict(project))
    updated = candidate["document"]["invocations"][info.index]
    # Ordinary legacy arrays have the same effective keys as the documented mapping.
    parameters = declared_parameters(updated)
    parameters[argument] = deepcopy(value)
    updated["parameters"] = parameters
    problems = rd.validate_rules_project(candidate)
    return md.EditResult(None if problems else candidate, problems,
                         {"changed": not problems and candidate != project})



def _status(text=""):
    label = QLabel(text)
    label.setWordWrap(True)
    label.setTextFormat(Qt.TextFormat.PlainText)
    return label


class _Fields(QWidget):
    def __init__(self, document, info):
        super().__init__()
        self.info = info
        self.dirty = False
        self.source = QComboBox()
        self.source.setAccessibleName("参数来源")
        self.source.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.source.setMinimumContentsLength(16)
        self.source.addItem(_LITERAL, {"source": "literal"})
        for label, value in info.options:
            self.source.addItem(label, value)

        active = dict(info.current)
        self.original_value = active.get("value") if active.get("source") == "literal" else None
        if active.get("source") != "literal":
            index = next((i for i in range(1, self.source.count())
                          if self.source.itemData(i) == active), -1)
            if index < 0:
                self.source.addItem("原来源当前不可用", active)
                index = self.source.count() - 1
                self.source.model().item(index).setEnabled(False)
            self.source.setCurrentIndex(index)

        choices = _objects(document, info.method)
        if info.method == "Z.TRANSFER":
            fixed = QListWidget()
            fixed.setAccessibleName("固定对象列表")
            fixed.setMaximumHeight(180)
            original = self.original_value if isinstance(self.original_value, list) else []
            for key, label in choices:
                item = QListWidgetItem(label)
                item.setData(Qt.ItemDataRole.UserRole, key)
                check = Qt.CheckState.Checked if key in original else Qt.CheckState.Unchecked
                item.setCheckState(check)
                fixed.addItem(item)
            fixed.itemChanged.connect(self.mark_dirty)
        else:
            fixed = QComboBox()
            fixed.setAccessibleName("固定对象")
            fixed.addItem("请选择", None)
            for key, label in choices:
                fixed.addItem(label, key)
            if info.method == "O.OWNER":
                fixed.addItem("清除所有者", None)
            if active.get("source") == "literal":
                if self.original_value is None and info.method == "O.OWNER":
                    fixed.setCurrentIndex(fixed.count() - 1)
                else:
                    index = fixed.findData(self.original_value)
                    if index > 0:
                        fixed.setCurrentIndex(index)
            fixed.currentIndexChanged.connect(self.mark_dirty)

        self.fixed = fixed
        self.form = QFormLayout(self)
        self.form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        self.form.addRow("所属事件", _status(info.call.get("eventId") or ""))
        self.form.addRow("固定接收对象", _status(info.receiver))
        self.form.addRow("参数", _status(_SUPPORTED[info.method][2]))
        self.form.addRow("来源", self.source)
        self.form.addRow(_LITERAL, self.fixed)
        self.hint = _status()
        self.form.addRow(self.hint)
        self.source.currentIndexChanged.connect(self.mark_dirty)
        self.source.currentIndexChanged.connect(self.show_source_hint)
        self.show_source_hint()

    def mark_dirty(self):
        self.dirty = True

    def show_source_hint(self):
        kind = self.source.currentData().get("source")
        self.form.setRowVisible(self.fixed, kind == "literal")
        if not self.source.model().item(self.source.currentIndex()).isEnabled():
            text = self.info.unavailable or "原来源与当前事件不匹配。可改回固定值。"
        elif kind == "literal":
            text = self.info.unavailable
        else:
            text = {
                "actor": "运行时采用真实提交此事件的玩家。",
                "lockedInput": "读取当前已锁定的选牌。执行时选中的牌须在固定接收区域内。",
                "query": "读取该接收区域的已提交公开成员。",
                "stepResult": "读取本结果段前面所选动作实际移入该接收区域的对象。",
            }.get(kind, "")
        self.hint.setText(text)
        self.hint.setVisible(bool(text))

    def read(self):
        source = self.source.currentData()
        if source.get("source") != "literal":
            return source
        if isinstance(self.fixed, QListWidget):
            checked = [
                item.data(Qt.ItemDataRole.UserRole) for i in range(self.fixed.count())
                if (item := self.fixed.item(i)).checkState() == Qt.CheckState.Checked
            ]
            original = self.original_value if isinstance(self.original_value, list) else []
            kept = [item for item in original if item in checked]
            value = kept + [item for item in checked if item not in kept]
        else:
            if self.fixed.currentIndex() <= 0:
                raise ValueError("请为参数选择固定值")
            value = self.fixed.currentData()
        return {"source": "literal", "value": value}


class ArgumentSourcesDialog(QDialog):
    """Select an invocation and adopt all edited parameter sources together."""

    def __init__(self, project, parent=None):
        super().__init__(parent)
        self.setWindowTitle("动作参数来源")
        self.resize(630, 460)
        self._opened = deepcopy(dict(project))
        self.project = deepcopy(dict(project))
        self.changed = False
        self._document = self._opened["document"]
        self._entries = []
        self.pages = {}

        layout = QVBoxLayout(self)
        style_dialog(self, "动作参数来源")
        self.invocation = QComboBox()
        self.invocation.setAccessibleName("事件中的动作")
        self.invocation.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.invocation.setMinimumContentsLength(20)
        self.detail = QStackedWidget()
        self.status = _status()
        layout.addWidget(_status("选择事件中的动作，然后配置一个参数从哪里取值。"))
        layout.addWidget(self.invocation)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(self.detail)
        layout.addWidget(scroll, 1)
        layout.addWidget(self.status)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.confirm = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.confirm.setText("采用")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        disabled = []
        if _supports_version(self._document):
            for call in self._document.get("invocations") or ():
                call_id = call.get("id")
                if not call_id or _method(call) not in _SUPPORTED:
                    continue
                try:
                    entry = _argument(self._document, call_id)
                except ValueError as error:
                    disabled.append(str(error))
                    continue
                if not entry.options and entry.current.get("source") == "literal":
                    disabled.append(entry.unavailable)
                    continue
                label = _SUPPORTED[entry.method][1]
                event = entry.call.get("eventId", "")
                self.invocation.addItem(f"{event} · {label}（{call_id}）", call_id)
                self._entries.append(entry)
        else:
            disabled.append("动态参数需要 0.2.12。请先另存升级工程。")

        self.invocation.currentIndexChanged.connect(self.select)
        self.invocation.setEnabled(bool(self._entries))
        self.confirm.setEnabled(bool(self._entries))
        if self._entries:
            self.select(0)
        else:
            self.detail.hide()
            self.status.setText(next((one for one in disabled if one), "没有可配置的事件动作。"))

    @property
    def current_page(self):
        return self.detail.currentWidget()

    def select(self, index):
        if not 0 <= index < len(self._entries):
            return
        self.status.clear()
        if index not in self.pages:
            page = _Fields(self._document, self._entries[index])
            self.pages[index] = page
            self.detail.addWidget(page)
        self.detail.setCurrentWidget(self.pages[index])

    def accept(self):
        working = self._opened
        for index, page in self.pages.items():
            if not page.dirty:
                continue
            try:
                source = page.read()
                if source == page.info.current:
                    continue
                result = apply_source(working, page.info.call["id"], page.info.name, source)
                if not result.ok:
                    raise ValueError("\n".join(map(str, result.diagnostics)))
            except ValueError as error:
                self.invocation.setCurrentIndex(index)
                self.status.setText(str(error))
                return
            working = result.package
        self.project = deepcopy(working)
        self.changed = working != self._opened
        super().accept()

