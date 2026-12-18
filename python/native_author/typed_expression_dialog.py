"""Native form for editing graph nodes without writing a rule expression."""
from __future__ import annotations

from copy import deepcopy
import json
import re

from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QFormLayout, QLabel,
    QLineEdit, QPlainTextEdit, QScrollArea, QSpinBox, QVBoxLayout, QWidget,
)
from rules_v1.model.expression import DEFAULT_VERSION, catalog_path_for

from . import material_document as md
from . import query_pipeline as qp
from . import typed_expression as te


TYPE_LABELS = {
    "bool": "布尔", "integer": "整数", "fixed": "定点数", "text": "文本",
    "enum": "枚举", "ref": "对象引用", "bounded_set": "有界集合",
}
COLLECTION_TYPES = ("integer", "bool", "text", "enum")
TOOL_DESCRIPTIONS = {
    "add": "加法，使用相同单位",
    "sub": "减法，使用相同单位",
    "mul": "乘法，使用无单位整数",
    "div": "除法，向下取整，除零报错",
    "sum": "整数求和，空集合为 0",
    "if": "仅计算选中的分支",
    "present": "检查当前快照是否包含已授权字段",
}


def pick(box, value):
    index = next((index for index in range(box.count()) if box.itemData(index) == value), -1)
    box.setCurrentIndex(index)


def confirm(dialog, layout, save):
    hint = QLabel()
    hint.setObjectName("expressionError")
    hint.setStyleSheet("color:#b00020;")
    hint.setWordWrap(True)
    layout.addWidget(hint)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                               | QDialogButtonBox.StandardButton.Cancel)
    buttons.button(QDialogButtonBox.StandardButton.Ok).setText("确定")
    buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")

    def submit():
        try:
            save()
        except ValueError as error:
            hint.setText(str(error))
            return
        dialog.accept()

    buttons.accepted.connect(submit)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)


def _types(box, labels, kinds):
    for kind in kinds:
        box.addItem(labels.get(kind, kind), kind)


def _type_description(decl):
    kind = decl.get("type")
    label = TYPE_LABELS.get(kind, kind or "")
    detail = decl.get("unit") or decl.get("refKind")
    if kind == "enum":
        detail = " / ".join(decl.get("enumValues") or [])
    elif kind == "bounded_set":
        item = decl.get("itemType")
        detail = " · ".join(part for part in (TYPE_LABELS.get(item, item), detail) if part)
    return f"{label}（{detail}）" if detail else label


def _optional_int(editor):
    raw = editor.text().strip()
    if not raw:
        return None
    if not re.fullmatch(r"[+-]?[0-9]+", raw):
        raise ValueError(f"需要十进制整数：{raw}")
    parsed = int(raw)
    if abs(parsed) > 9007199254740991:
        raise ValueError("整数超出安全范围。")
    return parsed


def _int_text(value):
    return "" if value is None else str(value)


class ExpressionNodeDialog(QDialog):
    def __init__(self, project, graph, kind, apply, parent=None, *, node=None, event_id=None):
        super().__init__(parent)
        self.setWindowTitle("编辑判定节点" if node else "添加判定节点")
        self.resize(510, 440)
        self.node = deepcopy(node or {})
        self.kind = kind
        self.tools = te.available_tools(project)
        self.version = (project.get("document") or {}).get("schemaVersion")
        self.prior = te.prior_nodes(graph, self.node.get("id"))
        self.basis = graph.get("basis")
        self.read_choices = te.read_choices(project, graph, event_id=event_id)
        self.presence_locked = graph.get("basis") == "locked_input"
        self.presence_scopes = te.presence_scopes(project, graph, event_id=event_id)
        self.presence_choices = te.presence_choices(project, graph, scopes=self.presence_scopes)
        self.previous_presence = (te.existing_presence_choice(graph, self.node["id"])
                                  if self.node.get("tool") == "present" else None)
        self.apply = apply
        self.args = []

        layout = QVBoxLayout(self)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        layout.addWidget(scroll)
        self.content = QWidget()
        scroll.setWidget(self.content)
        self.form = QFormLayout(self.content)
        self.node_id = QLineEdit(self.node.get("id", ""))
        self.node_id.setObjectName("nodeId")
        self.form.addRow("节点 ID", self.node_id)
        if kind == "constant":
            self._constant_rows()
        elif kind == "read":
            self._read_rows()
        else:
            self._tool_rows()
        confirm(self, layout, self._save)

    def _constant_rows(self):
        decl = self.node.get("type") or {}
        self.constant_kind = QComboBox()
        self.constant_kind.setObjectName("type")
        _types(self.constant_kind, TYPE_LABELS, TYPE_LABELS)
        pick(self.constant_kind, decl.get("type", "integer"))
        self.form.addRow("值类型", self.constant_kind)
        self.value_panel = QFormLayout()
        self.form.addRow(self.value_panel)
        self.constant_kind.currentIndexChanged.connect(lambda: self._literal_rows({}))
        self._literal_rows(self.node)

    def _literal_rows(self, node):
        while self.value_panel.rowCount():
            self.value_panel.removeRow(0)
        kind = self.constant_kind.currentData()
        decl = node.get("type") or {}
        value = (node.get("literal") or {}).get("value")
        if kind == "bool":
            self.value = QComboBox()
            self.value.addItem("真", True)
            self.value.addItem("假", False)
            pick(self.value, value if value is not None else False)
        elif kind == "text":
            self.value = QPlainTextEdit(value if isinstance(value, str) else "")
            self.value.setFixedHeight(75)
        elif kind == "ref":
            ref = value if isinstance(value, dict) else {}
            self.ref_kind = QComboBox()
            path = catalog_path_for(
                self.version if self.version in te.expression.SUPPORTED_TOOL_VERSIONS
                else DEFAULT_VERSION).with_name("identity.schema.json")
            kinds = json.loads(path.read_text(encoding="utf-8"))["$defs"]["objectKind"]["enum"]
            self.ref_kind.addItem("请选择对象种类", None)
            _types(self.ref_kind, {}, kinds)
            pick(self.ref_kind, ref.get("kind", decl.get("refKind")))
            self.match_id = QLineEdit(ref.get("matchId", ""))
            self.value_panel.addRow("对象种类", self.ref_kind)
            self.value_panel.addRow("对局 ID", self.match_id)
            self.value = QLineEdit(ref.get("instanceId", ""))
        elif kind == "bounded_set":
            self.item_kind = QComboBox()
            _types(self.item_kind, TYPE_LABELS, COLLECTION_TYPES)
            existing_item = decl.get("itemType", "integer")
            if existing_item not in COLLECTION_TYPES:
                self.item_kind.addItem(f"{existing_item}（已有配置）", existing_item)
            pick(self.item_kind, existing_item)
            self.value_panel.addRow("集合元素类型", self.item_kind)
            self.domain = QPlainTextEdit("\n".join(decl.get("enumValues") or []))
            self.domain.setFixedHeight(72)
            self.value_panel.addRow("枚举成员（依序每行一项）", self.domain)

            def show_domain():
                self.value_panel.setRowVisible(self.domain, self.item_kind.currentData() == "enum")

            self.item_kind.currentIndexChanged.connect(show_domain)
            show_domain()
            self.lower = QLineEdit(_int_text(decl.get("minCount")))
            self.upper = QLineEdit(_int_text(decl.get("maxCount")))
            self.value_panel.addRow("最少项数（可留空）", self.lower)
            self.value_panel.addRow("最多项数（可留空）", self.upper)
            existing = value if isinstance(value, list) else []
            self.value = QPlainTextEdit("\n".join(
                str(item).lower() if type(item) is bool else str(item) for item in existing))
            self.value.setReadOnly(existing_item not in COLLECTION_TYPES)
            self.item_kind.currentIndexChanged.connect(lambda: self.value.setReadOnly(
                self.item_kind.currentData() not in COLLECTION_TYPES))
            self.value.setPlaceholderText("每行一个值，留空表示空集合")
            self.value.setFixedHeight(92)
        else:
            if kind == "enum":
                self.domain = QPlainTextEdit("\n".join(decl.get("enumValues") or []))
                self.domain.setFixedHeight(72)
                self.value_panel.addRow("枚举成员（依序每行一项）", self.domain)
            if kind == "fixed":
                self.scale = QSpinBox()
                self.scale.setRange(0, 18)
                self.scale.setValue(decl.get("scale", 0))
                self.value_panel.addRow("小数位数", self.scale)
            if kind == "integer":
                self.lower = QLineEdit(_int_text(decl.get("integerMin")))
                self.upper = QLineEdit(_int_text(decl.get("integerMax")))
                self.value_panel.addRow("最小值（可留空）", self.lower)
                self.value_panel.addRow("最大值（可留空）", self.upper)
            self.value = QLineEdit(_int_text(value))
        if kind in {"integer", "fixed", "bounded_set"}:
            self.unit = QLineEdit(decl.get("unit") or "")
            self.unit.setObjectName("unit")
            self.value_panel.addRow("单位（可留空）", self.unit)
        self.value.setObjectName("value")
        label = {"ref": "实例 ID", "fixed": "缩放后的整数", "bounded_set": "集合内容"}.get(kind, "值")
        self.value_panel.addRow(label, self.value)

    def _range_values(self, decl, low_key, high_key, value, *, nonnegative=False):
        low, high = _optional_int(self.lower), _optional_int(self.upper)
        if nonnegative and any(bound is not None and bound < 0 for bound in (low, high)):
            raise ValueError("集合项数必须为非负整数。")
        if low is not None and high is not None and low > high:
            raise ValueError("最小值不能大于最大值。")
        for key, bound in ((low_key, low), (high_key, high)):
            if bound is not None:
                decl[key] = bound
            else:
                decl.pop(key, None)
        if (low is not None and value < low) or (high is not None and value > high):
            raise ValueError("填写的值超出声明范围。")

    def _collection(self, decl):
        item_type = self.item_kind.currentData()
        if item_type not in COLLECTION_TYPES:
            raise ValueError("此集合元素类型目前只能保留。")
        decl["itemType"] = item_type
        lines = self.value.toPlainText().splitlines()
        if item_type in ("text", "enum"):
            result = lines
            if item_type == "enum":
                domain = self.domain.toPlainText().splitlines()
                if not domain or len(domain) != len(set(domain)) or any(
                        item not in domain for item in result):
                    raise ValueError("请填写不重复的枚举成员。集合值必须属于该声明域。")
                decl["enumValues"] = domain
            else:
                decl.pop("enumValues", None)
        else:
            result = []
            for line in lines:
                members = qp.parse_collection(line, item_type)
                if len(members) != 1:
                    raise ValueError("集合每行只能有一个值。")
                result.append(members[0])
        self._range_values(decl, "minCount", "maxCount", len(result), nonnegative=True)
        return result

    def _constant(self):
        kind = self.constant_kind.currentData()
        old_type = self.node.get("type") or {}
        decl = dict(old_type) if old_type.get("type") == kind else {"type": kind}
        old_literal = self.node.get("literal") or {}
        old_value = old_literal.get("value")
        if kind == "bounded_set" and self.item_kind.currentData() == decl.get("itemType"):
            # QPlainTextEdit cannot round-trip a final empty row or embedded newlines.
            item_kind = self.item_kind.currentData()
            if isinstance(old_value, list) and not self.value.document().isModified() and (
                    item_kind not in COLLECTION_TYPES or any(
                        isinstance(item, str) and (not item or "\n" in item or "\r" in item)
                        for item in old_value)):
                if self.domain.document().isModified():
                    raise ValueError("正在保留旧集合；请先调整集合内容，再改变枚举成员。")
                self._range_values(decl, "minCount", "maxCount", len(old_value), nonnegative=True)
                self._apply_unit(decl)
                return decl, old_literal
        if kind == "bool":
            value = self.value.currentData()
        elif kind == "text":
            value = (old_value if isinstance(old_value, str) and not self.value.document().isModified()
                     else self.value.toPlainText())
        elif kind == "enum":
            domain = self.domain.toPlainText().splitlines()
            value = self.value.text()
            if not domain or len(set(domain)) != len(domain) or value not in domain:
                raise ValueError("请填写不重复的枚举成员，并使用声明中的值。")
            decl["enumValues"] = domain
        elif kind == "ref":
            kind_text = self.ref_kind.currentData()
            value = {"matchId": self.match_id.text().strip(), "kind": kind_text,
                     "instanceId": self.value.text().strip()}
            if not all(value.values()):
                raise ValueError("请填写有效的对象种类、对局 ID 和实例 ID。")
            decl["refKind"] = kind_text
        elif kind == "bounded_set":
            value = self._collection(decl)
        else:
            value = _optional_int(self.value)
            if value is None:
                raise ValueError("请填写整数值。")
            if kind == "integer":
                self._range_values(decl, "integerMin", "integerMax", value)
        if kind in {"integer", "fixed", "bounded_set"}:
            self._apply_unit(decl)
        literal = {"type": kind, "value": value}
        if kind == "fixed":
            decl["scale"] = literal["scale"] = self.scale.value()
        return decl, literal

    def _apply_unit(self, decl):
        value = self.unit.text()
        if value:
            decl["unit"] = value
        elif self.unit.isModified():
            decl.pop("unit", None)

    def _read_rows(self):
        self.read_source = QComboBox()
        self.read_source.setObjectName("readSource")
        self.read_source.addItem("请选择已声明的读取字段", None)
        for one in self.read_choices:
            self.read_source.addItem(one.label, one)
        source, field = self.node.get("readFrom"), self.node.get("readField")
        current = next((one for one in self.read_choices
                        if one.source == source and one.field == field), None)
        if current is None and source and field:
            current = te.ReadChoice(source, field, self.node.get("type"))
            self.read_source.addItem(f"{current.label}（已有绑定）", current)
        pick(self.read_source, current)
        self.form.addRow("来源与字段", self.read_source)
        self.read_type = QComboBox()
        self.read_type.setObjectName("type")
        _types(self.read_type, TYPE_LABELS, TYPE_LABELS)
        pick(self.read_type, (self.node.get("type") or {}).get("type", "integer"))
        self.form.addRow("值类型", self.read_type)
        self.read_source.currentIndexChanged.connect(self._sync_read_type)
        self._sync_read_type()

    def _sync_read_type(self):
        choice = self.read_source.currentData()
        inferred = choice.declaration if choice and self.basis in ("committed_state", "history", "plan_state") else None
        self.read_type.setEnabled(not inferred)
        if inferred:
            pick(self.read_type, inferred["type"])

    def _tool_rows(self):
        self.tool = QComboBox()
        self.tool.setObjectName("tool")
        self.tool.addItem("请选择工具", None)
        for name, spec in self.tools.items():
            if (name == "present" and not self.presence_choices and not self.presence_locked
                    and self.node.get("tool") != name):
                continue
            output = ("分支类型" if spec.get("resultFrom")
                      else TYPE_LABELS.get(spec["result"], spec["result"]))
            label = f"{name} → {output}"
            if name in TOOL_DESCRIPTIONS:
                label += f" · {TOOL_DESCRIPTIONS[name]}"
            self.tool.addItem(label, name)
        existing = self.node.get("tool")
        if existing and existing not in self.tools:
            self.tool.addItem(f"{existing}（当前版本不可新建）", existing)
        pick(self.tool, existing)
        self.form.addRow("工具", self.tool)
        self.arity = QSpinBox()
        self.arity.setRange(1, max(64, len(self.node.get("args") or [])))
        self.arity.setValue(max(1, len(self.node.get("args") or [])))
        self.form.addRow("参数项数", self.arity)
        self.args_panel = QFormLayout()
        self.form.addRow(self.args_panel)
        self.tool.currentIndexChanged.connect(lambda: self._arg_rows([]))
        self.arity.valueChanged.connect(lambda: self._arg_rows(
            [box.currentData() for box in self.args]))
        self._arg_rows(self.node.get("args") or [])

    def _arg_rows(self, old_args):
        while self.args_panel.rowCount():
            self.args_panel.removeRow(0)
        self.args = []
        name = self.tool.currentData()
        spec = self.tools.get(name, {})
        variadic = bool(spec.get("variadic"))
        self.arity.setEnabled(variadic)
        if name == "present":
            self._presence_row()
            return
        params = list(spec.get("params", ()))
        if variadic:
            params *= self.arity.value()
        for index, param in enumerate(params):
            existing = old_args[index] if index < len(old_args) else None
            box = QComboBox()
            box.setObjectName(f"argument{index}")
            box.addItem("请选择前序节点", None)
            for node in te.argument_nodes(self.prior, name, param, variadic=variadic, arity=len(params)):
                arg = {"param": param, "from": node["id"]}
                if existing and existing.get("from") == node["id"]:
                    arg = existing
                decl = node["type"]
                box.addItem(f"{node['id']} · {_type_description(decl)}", arg)
            if existing is not None and box.findData(existing) < 0:
                if "literal" in existing:
                    label = f"已有内联值 {existing['literal'].get('value')!r}"
                else:
                    label = f"已有来源 {existing.get('from')}（请核对类型）"
                box.addItem(label, existing)
            pick(box, existing)
            self.args_panel.addRow(f"{index + 1}. {param}", box)
            self.args.append(box)

    def _presence_row(self):
        self.presence_pick = QComboBox()
        self.presence_pick.setObjectName("presenceField")
        if self.presence_locked:
            label = "请选择参与者的输入字段" if self.presence_choices else "没有可绑定的锁定输入字段"
        else:
            label = ("请选择公开对象字段" if self.presence_choices
                     else "此读取阶段没有可选的公开字段")
        self.presence_pick.addItem(label, None)
        for choice in self.presence_choices:
            self.presence_pick.addItem(choice.label, choice)
        if self.previous_presence in self.presence_choices:
            pick(self.presence_pick, self.previous_presence)
        self.presence_pick.setEnabled(bool(self.presence_choices))
        field_label = "参与者与字段" if self.presence_locked else "本局对象与字段"
        self.args_panel.addRow(field_label, self.presence_pick)
        if self.presence_locked:
            self.presence_hint = QLabel(self._locked_presence_hint())
            self.presence_hint.setObjectName("lockedPresenceHint")
            self.presence_hint.setWordWrap(True)
            self.args_panel.addRow(self.presence_hint)

    def _locked_presence_hint(self):
        if not self.presence_scopes:
            return "请先为此图添加出口，再检查出口所在状态的输入轮。"
        if not self.presence_choices:
            return "请在流程页核对各出口或事件所在状态的输入轮，以及共同参与者已声明的字段。"
        scopes = "、".join(f"{flow} / {state}" for flow, state in sorted(self.presence_scopes))
        return f"适用状态为 {scopes}。对局输入封口后才读取这里绑定的字段。"

    def _presence_args(self):
        choice = self.presence_pick.currentData()
        if choice is None:
            self.presence_pick.setFocus()
            message = (self._locked_presence_hint() if self.presence_locked and not self.presence_choices
                       else "请选择当前读取阶段允许的字段。")
            raise ValueError(message)
        if choice == self.previous_presence:
            return self.node["args"]
        return choice.arguments()

    def _save(self):
        node_id = self.node_id.text().strip()
        if not node_id:
            raise ValueError("请填写节点 ID。")
        node = {**self.node, "id": node_id, "kind": self.kind}
        if self.kind == "constant":
            node["type"], node["literal"] = self._constant()
        elif self.kind == "read":
            choice = self.read_source.currentData()
            kind = self.read_type.currentData()
            if choice is None or not kind:
                raise ValueError("请选择来源、字段和值类型。")
            old_type = self.node.get("type") or {}
            decl = choice.declaration or old_type
            if kind != decl.get("type") and kind not in {"integer", "text", "bool"}:
                raise ValueError("此类型需要从已声明字段或已有节点继承完整类型。")
            node.update(readFrom=choice.source, readField=choice.field,
                        type=dict(decl) if decl.get("type") == kind else {"type": kind})
        else:
            tool = self.tool.currentData()
            spec = self.tools.get(tool)
            if spec is None:
                raise ValueError("请选择当前版本可用的工具。")
            args = (self._presence_args() if tool == "present"
                    else [box.currentData() for box in self.args])
            for index, arg in enumerate(args):
                if arg is None:
                    self.args[index].setFocus()
                    raise ValueError(f"请选择第 {index + 1} 个参数的来源。")
            decl = te.tool_result_type(self.prior, tool, args, spec=spec,
                                       previous=node.get("type") or {})
            node.update(tool=tool, args=args, type=decl)
        self.apply(node)

