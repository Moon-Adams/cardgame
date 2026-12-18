"""Native Qt forms for finite collection queries and their event bindings."""
from copy import deepcopy
import json
from pathlib import Path
import re

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout,
    QInputDialog, QLabel, QLineEdit, QListWidget, QMessageBox, QPushButton, QScrollArea,
    QSplitter, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from .action_groups import preview_upgrade, save_upgrade_copy
from .card_ui import style_dialog
from .collection_pipeline import (
    KIND, VERSION, PipelineEdit, apply_pipeline, draft_pipeline, pipeline_rows,
    pipeline_validator, read_pipeline, resolve_shape, supports_pipeline, variant_score,
)
from .rules_assembly import catalog_for_version


_PATH = Qt.ItemDataRole.UserRole
_PLAIN = Qt.TextFormat.PlainText
_FIELDS = {
    "id": "编号", "kind": "类别", "version": "契约版本", "basis": "读取时点",
    "parameters": "输入参数", "limits": "预算", "nodes": "节点", "outputs": "输出端口",
    "batches": "批量动作", "disclosures": "披露", "sourceRows": "总读取行数",
    "intermediateRows": "中间行数", "groups": "分组数", "batchRows": "批量行数",
    "operations": "计算次数", "source": "来源", "itemType": "每行类型", "limit": "行数上限",
    "totalLimit": "共享来源行数上限", "type": "类型", "refKind": "实例类别",
    "definitionKind": "定义类别", "enumValues": "枚举值（按顺序）",
    "candidates": "允许的字段", "fields": "字段", "item": "元素类型",
    "integerMin": "整数下限", "integerMax": "整数上限", "unit": "单位", "scale": "小数位数",
    "roundId": "输入轮编号", "selection": "冻结快照", "record": "记录", "side": "读取侧",
    "segment": "事件段", "at": "段内位置", "invocationId": "静态动作编号",
    "region": "区域", "memberKind": "成员类别", "host": "宿主", "anchor": "记录锚点",
    "direction": "方向", "maximum": "最多记录数", "input": "输入连接",
    "condition": "筛选条件", "value": "值", "subgraph": "逐行子图", "key": "键表达式",
    "domain": "分组键域（按顺序）", "resultType": "结果类型", "valueType": "值类型",
    "literal": "常量", "param": "输入参数引用", "row": "当前行引用", "outerRow": "外层行字段",
    "local": "子图端口引用", "node": "节点引用", "get": "取记录字段", "from": "源记录",
    "field": "字段", "read": "读宿主属性", "receiver": "接收者", "op": "运算", "args": "操作数",
    "placement": "挂载位置", "eventId": "事件编号", "bind": "冻结参数", "guardOutput": "守卫端口",
    "methodId": "对象方法", "arguments": "方法参数", "output": "输出端口", "queryId": "查询编号",
    "rowIndex": "行号（从 0 起）", "batchId": "批量动作编号", "when": "披露条件端口",
    "audience": "受众", "declarationId": "受众声明编号", "name": "名称",
}
_VALUES = {
    KIND: "集合流水线", "source": "读取集合", "filter": "筛选", "map": "逐行转换",
    "group": "分组", "count": "计数", "sum": "求和", "order": "排序", "distinct": "去重",
    "scalar": "单值", "committed_state": "已提交状态", "locked_input": "已锁定输入",
    "competition_snapshot": "竞争冻结快照", "history": "历史记录", "plan_state": "事件段内状态",
    "currentOccurrence": "当前竞争项", "regionMembers": "区域直接成员", "participants": "本局参与者",
    "attachedMarkers": "宿主附着标记", "historyRecords": "读取历史记录列表",
    "payment": "支付段", "result": "结果段", "start": "段开始", "end": "段末尾",
    "afterInvocation": "静态动作之后", "before": "之前", "after": "之后",
    "asc": "升序", "desc": "降序", "bool": "布尔", "integer": "整数", "fixed": "定点数",
    "text": "文字", "string": "文字", "boolean": "布尔", "fieldRef": "字段引用",
    "enum": "枚举", "ref": "实例引用", "definitionRef": "定义引用", "record": "记录",
    "list": "列表", "array": "列表", "object": "记录", "actor": "发起玩家",
    "lockedInput": "锁定输入", "literal": "常量", "row": "当前行字段", "query": "查询端口",
    "batchResult": "前序批量输出", "receiver": "实际接收者", "methodOutput": "方法输出",
    "declared": "已声明受众", "parameter": "输入参数", "queryOutput": "查询输出",
    "true": "是", "false": "否", "match": "对局", "player": "玩家", "region": "区域",
    "flow": "流程", "real_state": "流程状态", "card": "卡牌",
    "pawn": "棋子", "site_piece": "地点组件", "die": "骰子", "marker": "标记", "resource": "资源",
    "first": "首项", "last": "末项", "length": "长度", "not": "取反", "eq": "等于",
    "ne": "不等于", "lt": "小于", "le": "小于等于", "gt": "大于", "ge": "大于等于",
    "add": "加", "subtract": "减", "multiply": "乘", "floor_div": "向下取整除法",
    "and": "并且", "or": "或者", "if": "条件分支",
}
_HELP = {
    "basis": "一次求值中的所有读取使用同一时点。",
    "limits": "超出任一预算时查询失败。请按规则可到达的最大规模填写。",
    "nodes": "先添加节点，再选择节点的输入连接。连接使用当前图中的编号。",
    "parameters": "为调用者提供具名的有类型输入。批量动作通过冻结参数逐项绑定。",
    "outputs": "以自定的端口名称连接到节点。批量动作和披露使用端口名称。",
    "subgraph": "每行在同一快照上求值。用外层行字段取当前外层行，主图表达式可取子图端口。",
    "totalLimit": "所有相关子图调用共享这个来源行数上限。",
    "batches": "按输入端口的有序列表逐行调用。挂载指定事件段内的执行位置。",
    "disclosures": "从已执行批量动作的同一次查询取数据，并按工程受众声明投影。",
    "domain": "显式列出分组键可以生成零成员组。省略时按键首次出现的顺序分组。",
    "condition": "每行的条件必须产生布尔值。",
    "placement": "选择事件、支付或结果段。选择静态动作之后时还要指定该段动作。",
    "arguments": "参数名称由所选对象方法的目录声明。",
}


def _value_label(value):
    return _VALUES.get(value, value) if isinstance(value, str) else str(value)


def _slot_label(path):
    if not path:
        return "流水线"
    field = path[-1]
    if isinstance(field, int):
        if len(path) >= 2 and path[-2] == "args":
            return f"操作数 {field + 1}"
        return f"第 {field + 1} 项"
    return _FIELDS.get(field, field)


def _at(root, path):
    for part in path:
        root = root[part]
    return root


class _IncompleteInteger(int):
    """Keep unfinished numeric text distinct from a text literal in the form."""

    def __new__(cls, raw):
        value = super().__new__(cls, 0)
        value.raw = raw
        return value


def _incomplete_path(value, path=()):
    if isinstance(value, _IncompleteInteger):
        return path
    children = value.items() if isinstance(value, dict) else enumerate(value) if isinstance(value, list) else ()
    for key, child in children:
        found = _incomplete_path(child, path + (key,))
        if found is not None:
            return found
    return None


def _variants(shape, definitions):
    shape = resolve_shape(shape, definitions)
    if "oneOf" not in shape:
        return [shape]
    return [option for branch in shape["oneOf"] for option in _variants(branch, definitions)]


def _active_shape(shape, value, definitions):
    if isinstance(value, _IncompleteInteger):
        value = int(value)
    shapes = _variants(shape, definitions)
    return max(shapes, key=lambda branch: variant_score(value, branch, definitions))


def _discriminator(shape):
    properties = shape.get("properties", {})
    for name in ("kind", "type", "source", "op", "at"):
        field = properties.get(name, {})
        if "const" in field or "enum" in field:
            return name, field.get("const", (field.get("enum") or [None])[0])
    if len(properties) == 1:
        return next(iter(properties)), None
    return None, None


def _variant_label(shape, path):
    name, value = _discriminator(shape)
    if name == "kind" and value == "plan_state":
        return "事件段开始状态" if shape["properties"]["at"].get("const") == "start" else "静态动作后状态"
    if name == "op" and "enum" in shape["properties"]["op"]:
        return {"first": "单项运算", "eq": "双项运算", "and": "多项逻辑"}[value]
    if value is not None:
        return _value_label(value)
    if name is not None:
        return _FIELDS.get(name, name)
    if "const" in shape:
        return "整行" if shape["const"] == [] else _value_label(shape["const"])
    return _value_label(shape.get("type", "自定义值"))


def _new_value(shape, definitions):
    shape = _variants(shape, definitions)[0]
    if "const" in shape:
        return deepcopy(shape["const"])
    if "enum" in shape:
        return shape["enum"][0]
    kind = shape.get("type")
    if kind == "object":
        properties = shape.get("properties", {})
        return {key: _new_value(properties[key], definitions) for key in shape.get("required", ())}
    if kind == "array":
        return [_new_value(shape["items"], definitions) for _ in range(shape.get("minItems", 0))]
    if kind == "integer":
        minimum, maximum = shape.get("minimum", 0), shape.get("maximum", 1)
        return minimum if minimum > 0 else min(0, maximum)
    if kind == "boolean":
        return False
    return ""


def _primitive_matches(shape, value):
    if isinstance(value, _IncompleteInteger):
        return shape.get("type") == "integer"
    types = {"object": dict, "array": list, "string": str, "integer": int, "boolean": bool}
    expected = types.get(shape.get("type"))
    return expected is None or type(value) is expected


def _notice():
    label = QLabel()
    label.setTextFormat(_PLAIN)
    label.setWordWrap(True)
    return label


def _push(layout, text, action):
    button = QPushButton(text)
    button.clicked.connect(action)
    layout.addWidget(button)
    return button


def _buttons(dialog, layout, ok):
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    confirm = buttons.button(QDialogButtonBox.StandardButton.Ok)
    confirm.setText(ok)
    confirm.setProperty("accent", True)
    buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)


def _confirm_discard(dialog):
    return QMessageBox.question(
        dialog, "放弃草稿", "要放弃这个窗口中尚未采用的流水线配置吗？",
        QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel,
        QMessageBox.StandardButton.Cancel,
    ) == QMessageBox.StandardButton.Discard


def _ids(rows):
    return [row["id"] for row in rows if isinstance(row, dict) and isinstance(row.get("id"), str)]


class PipelineForm(QDialog):
    """Edit the schema tree using one focused, typed field or collection at a time."""

    def __init__(self, project, row=None, parent=None, *, create=False):
        super().__init__(parent)
        self.project = project
        self.create = create or row is None
        self.draft = deepcopy(row) if row is not None else draft_pipeline()
        self.initial = deepcopy(self.draft)
        self.result = None
        schema = pipeline_validator().schema
        self.definitions = schema["$defs"]
        self.schema = self.definitions["AuthorPipeline"]
        self.doc = project["document"]
        self.methods = catalog_for_version(self.doc["schemaVersion"])[0]["methods"]
        self.items = {}
        self.shapes = {}
        self.path = ()
        self.setWindowTitle("配置集合流水线")
        self.resize(940, 670)
        layout = QVBoxLayout(self)
        style_dialog(self, "配置集合流水线", "在左侧选中一项，在右侧填写。先选「检查配置」可定位格式错误，正式编译会再检查连接、类型和权限。")

        splitter = QSplitter()
        layout.addWidget(splitter, 1)
        self.tree = QTreeWidget()
        self.tree.setAccessibleName("流水线结构")
        self.tree.setHeaderLabels(["配置项", "当前值"])
        self.tree.setColumnWidth(0, 228)
        splitter.addWidget(self.tree)
        self.tree.currentItemChanged.connect(self._select_item)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        splitter.addWidget(scroll)
        self.inspector = QWidget()
        scroll.setWidget(self.inspector)
        self.form = QFormLayout(self.inspector)
        self.form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        splitter.setChildrenCollapsible(False)
        splitter.setSizes([490, 360])

        footer = QHBoxLayout()
        _push(footer, "检查配置", self.check)
        self.status = _notice()
        self.status.setAccessibleName("配置检查结果")
        footer.addWidget(self.status, 1)
        layout.addLayout(footer)
        _buttons(self, layout, "暂存此流水线")
        self._refresh(("id",))

    def _row_summary(self, path, value, shape):
        if isinstance(value, _IncompleteInteger):
            return value.raw or "待填"
        if isinstance(value, dict):
            parts = [value[key] for key in ("id",) if isinstance(value.get(key), str) and value[key]]
            if "oneOf" in resolve_shape(shape, self.definitions):
                label = _variant_label(_active_shape(shape, value, self.definitions), path)
                parts.append(label)
            if isinstance(value.get("input"), str) and value["input"]:
                parts.append("输入 " + value["input"])
            return " · ".join(parts) if parts else f"{len(value)} 项"
        if isinstance(value, list):
            return f"{len(value)} 项" if value or path[-1:] != ("row",) else "整行"
        if type(value) is bool:
            return "是" if value else "否"
        if isinstance(value, str):
            return value if value else "待填"
        return str(value)

    def _label(self, path):
        if path and isinstance(path[-1], str):
            parent_path = path[:-1]
            if parent_path in self.shapes:
                parent_value = _at(self.draft, parent_path)
                shape = self._active(parent_path, parent_value)
                if isinstance(shape.get("additionalProperties"), dict):
                    return path[-1]
        return _slot_label(path)

    def _active(self, path, value):
        return _active_shape(self.shapes[path], value, self.definitions)

    def _append(self, parent, path, value, shape, expanded):
        self.shapes[path] = shape
        node = QTreeWidgetItem(parent, [self._label(path), self._row_summary(path, value, shape)])
        node.setData(0, _PATH, path)
        node.setToolTip(0, node.text(0))
        node.setToolTip(1, node.text(1))
        self.items[path] = node
        active = self._active(path, value)
        if isinstance(value, dict):
            properties = active.get("properties", {})
            extra = active.get("additionalProperties")
            if not isinstance(extra, dict):
                extra = {}
            keys = [key for key in properties if key in value]
            keys.extend(key for key in value if key not in properties)
            for key in keys:
                self._append(node, path + (key,), value[key], properties.get(key, extra), expanded)
        elif isinstance(value, list):
            for index, item in enumerate(value):
                self._append(node, path + (index,), item, active.get("items", {}), expanded)
        node.setExpanded(path in expanded or len(path) <= 1)

    def _refresh(self, select):
        expanded = {path for path, item in self.items.items() if item.isExpanded()}
        previous = self.tree.blockSignals(True)
        self.tree.clear()
        self.items.clear()
        self.shapes.clear()
        self._append(self.tree, (), self.draft, self.schema, expanded)
        self.tree.blockSignals(previous)
        self._show_path(select)

    def _show_path(self, path):
        while path not in self.items:
            path = path[:-1]
        item = self.items[path]
        parent = item.parent()
        while parent is not None:
            parent.setExpanded(True)
            parent = parent.parent()
        if self.tree.currentItem() is item:
            self._select_item(item)
        else:
            self.tree.setCurrentItem(item)
        self.tree.scrollToItem(item)

    def _select_item(self, item, _previous=None):
        if item is None:
            return
        self.path = tuple(item.data(0, _PATH))
        self._inspect(self.path)

    def _edit_value(self, path, value, *, structural=False):
        _at(self.draft, path[:-1])[path[-1]] = value
        self.status.clear()
        if structural:
            self._refresh(path)
            return
        for end in range(len(path) + 1):
            parent = path[:end]
            text = self._row_summary(parent, _at(self.draft, parent), self.shapes[parent])
            self.items[parent].setText(1, text)
            self.items[parent].setToolTip(1, text)

    def _inspect(self, path):
        while self.form.rowCount():
            self.form.removeRow(0)
        value = _at(self.draft, path)
        shape = self._active(path, value)
        caption = _notice()
        caption.setText(self._label(path))
        caption.setProperty("role", "section")
        self.form.addRow(caption)
        if path and path[-1] in _HELP:
            hint = _notice()
            hint.setText(_HELP[path[-1]])
            self.form.addRow(hint)

        variants = _variants(self.shapes[path], self.definitions)
        if len(variants) > 1:
            kind = QComboBox()
            kind.setAccessibleName("配置类型")
            for option in variants:
                kind.addItem(_variant_label(option, path))
            kind.setCurrentIndex(variants.index(shape))
            kind.activated.connect(lambda index: self._change_variant(path, shape, variants[index]))
            self.form.addRow("配置类型", kind)

        if not _primitive_matches(shape, value):
            self._message("当前值的类型不符合契约。")
            self._form_button("恢复为此类型的初值",
                              lambda: self._edit_value(path, _new_value(shape, self.definitions),
                                                       structural=True))
        elif "const" in shape or (path == ("id",) and not self.create):
            self._message(self._row_summary(path, value, shape))
        elif isinstance(value, dict):
            self._object_controls(path, value, shape)
        elif isinstance(value, list):
            self._array_controls(path, value, shape)
        else:
            self._scalar_control(path, value, shape)

        if path:
            self._row_controls(path)

    def _change_variant(self, path, old, new):
        if old is new:
            return
        value = _at(self.draft, path)
        default = _new_value(new, self.definitions)
        if isinstance(default, dict) and isinstance(value, dict):
            for key, field in new.get("properties", {}).items():
                if key in value and variant_score(value[key], field, self.definitions) > 0:
                    default[key] = value[key]
        self._edit_value(path, default, structural=True)

    def _message(self, message):
        text = _notice()
        text.setText(message)
        self.form.addRow(text)

    def _form_button(self, text, action):
        button = QPushButton(text)
        button.clicked.connect(action)
        self.form.addRow(button)
        return button

    def _object_controls(self, path, value, shape):
        fields = shape.get("properties", {})
        missing = [key for key in fields if key not in value]
        if missing:
            choice = QComboBox()
            for key in missing:
                suffix = "（必填）" if key in shape.get("required", ()) else ""
                choice.addItem(_FIELDS.get(key, key) + suffix, key)
            self.form.addRow("可添加字段", choice)
            self._form_button("添加字段", lambda: self._add_field(path, choice.currentData(), fields))
        if isinstance(shape.get("additionalProperties"), dict):
            options = self._suggest_names(path)
            if options:
                combo = self._editable_combo("", options, "新项名称")
                name = combo.lineEdit()
                self.form.addRow("新项名称", combo)
            else:
                name = self._line("", "新项名称")
                self.form.addRow("新项名称", name)
            add = self._form_button("添加具名项", lambda: self._insert_name(
                path, name.text(), shape["additionalProperties"]))
            name.returnPressed.connect(add.click)
            add.setEnabled(len(value) < shape.get("maxProperties", float("inf")))
        elif path == ():
            self._message("在左侧选择要编辑的部分。批量动作和披露按需添加。")
        elif not missing:
            self._message("展开此项并选择要编辑的字段。")

    def _add_field(self, path, key, fields):
        value = _at(self.draft, path)
        value[key] = _new_value(fields[key], self.definitions)
        self.status.clear()
        self._refresh(path + (key,))

    def _insert_name(self, path, raw, shape):
        name = raw.strip()
        if not re.fullmatch(r"[A-Za-z0-9_$.-]{1,80}", name):
            self.status.setText("请输入 1–80 个英文字母、数字或 _ $ . - 字符作为名称。")
            return
        parent = _at(self.draft, path)
        if name in parent:
            self.status.setText("当前列表中已经有这个名称。")
            return
        self._add_field(path, name, {name: shape})

    def _array_controls(self, path, value, shape):
        item_shape = shape.get("items")
        if item_shape is None:
            self._message("展开此项可查看已有值。")
            return
        variants = _variants(item_shape, self.definitions)
        if len(variants) > 1:
            choice = QComboBox()
            for option in variants:
                choice.addItem(_variant_label(option, path))
            self.form.addRow("新增项类型", choice)
            selected = lambda: variants[choice.currentIndex()]
        else:
            selected = lambda: variants[0]
        button = self._form_button("添加节点" if path[-1:] == ("nodes",) else "添加一项",
                                   lambda: self._append_row(path, selected()))
        button.setEnabled(len(value) < shape.get("maxItems", float("inf")))
        if button.isEnabled() is False:
            self._message("已达到允许的行数上限。")
        elif path[-1:] == ("args",):
            self._message("操作数按列表顺序读取。选中已有操作数可调整位置。")

    def _append_row(self, path, shape):
        parent = _at(self.draft, path)
        value = _new_value(shape, self.definitions)
        if isinstance(value, dict) and value.get("id") == "":
            stem = value.get("kind", {"batches": "batch", "disclosures": "disclosure"}.get(path[-1], "item"))
            occupied = set(_ids(parent))
            suffix = len(parent) + 1
            while f"{stem}{suffix}" in occupied:
                suffix += 1
            value["id"] = f"{stem}{suffix}"
        parent.append(value)
        self.status.clear()
        self._refresh(path + (len(parent) - 1,))

    @staticmethod
    def _line(value, name):
        field = QLineEdit(value)
        field.setAccessibleName(name)
        return field

    @staticmethod
    def _editable_combo(value, options, name):
        control = QComboBox()
        control.setAccessibleName(name)
        control.setEditable(True)
        control.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        for option in dict.fromkeys(options):
            control.addItem(option)
        control.setEditText(value)
        control.lineEdit().setAccessibleName(name)
        return control

    def _scalar_control(self, path, value, shape):
        options = shape.get("enum")
        if options or type(value) is bool:
            combo = QComboBox()
            combo.setAccessibleName("当前值")
            for option in options or [True, False]:
                label = _value_label(option) if type(option) is not bool else ("是" if option else "否")
                if path[-1:] == ("refKind",) and option == "map":
                    label = "地图"
                combo.addItem(label, option)
            selected = combo.findData(value)
            if selected < 0:
                combo.insertItem(0, f"{value}（待修正）", value)
                selected = 0
            combo.setCurrentIndex(selected)
            combo.activated.connect(lambda index: self._edit_value(path, combo.itemData(index)))
            self.form.addRow("当前值", combo)
            return
        suggestions = self._suggest_values(path, shape)
        raw = value.raw if isinstance(value, _IncompleteInteger) else str(value)
        label = "当前值"
        if suggestions:
            combo = self._editable_combo(raw, suggestions, label)
            combo.currentTextChanged.connect(lambda text: self._edit_value(path, text))
            self.form.addRow(label, combo)
        else:
            entry = self._line(raw, label)
            if shape.get("type") == "integer":
                entry.textChanged.connect(lambda text: self._edit_number(path, text))
            else:
                entry.textChanged.connect(lambda text: self._edit_value(path, text))
            self.form.addRow(label, entry)
        if shape.get("type") == "integer":
            low, high = shape.get("minimum"), shape.get("maximum")
            if low is not None and high is not None:
                self._message(f"允许范围 {low} 至 {high}。")

    def _edit_number(self, path, raw):
        number = int(raw) if re.fullmatch(r"[+-]?[0-9]{1,17}", raw) else _IncompleteInteger(raw)
        self._edit_value(path, number)
        if isinstance(number, _IncompleteInteger):
            self.status.setText("请输入有效整数。")

    def _row_controls(self, path):
        parent = _at(self.draft, path[:-1])
        shape = self._active(path[:-1], parent)
        key = path[-1]
        if isinstance(parent, list):
            for delta, label in ((-1, "上移一项"), (1, "下移一项")):
                button = self._form_button(label, lambda move=delta: self._move(path, move))
                button.setEnabled(0 <= key + delta < len(parent))
        extra = shape.get("additionalProperties")
        if isinstance(extra, dict) and isinstance(parent, dict):
            self._form_button("重命名此项", lambda: self._rename(path))
        locked = isinstance(parent, dict) and key in shape.get("required", ())
        if not locked:
            self._form_button("移除此项", lambda: self._remove(path))

    def _move(self, path, delta):
        parent = _at(self.draft, path[:-1])
        old, new = path[-1], path[-1] + delta
        parent[old], parent[new] = parent[new], parent[old]
        self.status.clear()
        self._refresh(path[:-1] + (new,))

    def _rename(self, path):
        old = path[-1]
        name, accepted = QInputDialog.getText(self, "重命名", "名称", text=old)
        if not accepted or name.strip() == old:
            return
        parent = _at(self.draft, path[:-1])
        name = name.strip()
        if not re.fullmatch(r"[A-Za-z0-9_$.-]{1,80}", name) or name in parent:
            self.status.setText("名称须为未占用的编号，可用英文字母、数字或 _ $ . -。")
            return
        updated = {(name if key == old else key): value for key, value in parent.items()}
        self._edit_value(path[:-1], updated, structural=True)
        self._show_path(path[:-1] + (name,))

    def _remove(self, path):
        parent = _at(self.draft, path[:-1])
        value = parent[path[-1]]
        if isinstance(value, (dict, list)) and value and QMessageBox.question(
            self, "移除配置", f"要移除「{self._label(path)}」及下面的配置吗？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        ) != QMessageBox.StandardButton.Yes:
            return
        del parent[path[-1]]
        self.status.clear()
        self._refresh(path[:-1])

    def _graph(self, path):
        if "subgraph" in path:
            index = path.index("subgraph")
            return _at(self.draft, path[:index + 1])
        return self.draft

    def _suggest_names(self, path):
        if path[-1:] == ("bind",):
            return list(self.draft.get("parameters", {}))
        if path[-1:] == ("arguments",):
            method_id = _at(self.draft, path[:-1]).get("methodId")
            return [parameter["name"] for method in self.methods if method["methodId"] == method_id
                    for parameter in method.get("parameters", ())]
        return []

    def _suggest_values(self, path, shape):
        if shape.get("type") != "string":
            return []
        key = path[-1]
        parent = _at(self.draft, path[:-1])
        if not isinstance(parent, dict):
            return []
        if key == "param" or (key == "name" and parent.get("source") == "parameter"):
            return list(self.draft.get("parameters", {}))
        if key == "node" or (key == "input" and "batches" not in path) or (
            path[-2:-1] == ("outputs",) and "batches" not in path
        ):
            return _ids(self._graph(path).get("nodes", []))
        if key == "local":
            for end in range(len(path) - 1, 0, -1):
                ancestor = _at(self.draft, path[:end])
                if isinstance(ancestor, dict) and isinstance(ancestor.get("subgraph"), dict):
                    return list(ancestor["subgraph"].get("outputs", {}))
            return []
        if key in ("when", "guardOutput") or (key == "input" and "batches" in path):
            return list(self.draft.get("outputs", {}))
        if key == "output" and parent.get("source") in ("query", "queryOutput"):
            query = parent.get("queryId", self.draft.get("id"))
            if query == self.draft.get("id"):
                return list(self.draft.get("outputs", {}))
            for row in pipeline_rows(self.project):
                if row.get("id") == query:
                    return list(row.get("outputs", {}))
        if key == "batchId":
            return _ids(self.draft.get("batches", []))
        if key == "queryId":
            return [self.draft["id"], *_ids(pipeline_rows(self.project))]
        if key == "eventId":
            return _ids(self.doc.get("events", []))
        if key == "invocationId":
            events = self.doc.get("events", [])
            event = next((event for event in events if event.get("id") == parent.get("eventId")), None)
            if event is not None and isinstance(event.get("segments"), dict):
                return [call for call in event["segments"].get(parent.get("segment", "") + "InvocationIds", ())
                        if isinstance(call, str)]
            return _ids(self.doc.get("invocations", []))
        if key == "roundId":
            return [identifier for flow in self.doc.get("flows", ())
                    for identifier in _ids(flow.get("inputRounds", ()))]
        if key == "declarationId":
            return _ids(row for row in (self.doc.get("initialSetup") or {}).get("observerRules", ())
                        if row.get("kind") == "group")
        if key == "methodId":
            from rules_v1.compiler.collection_batch import BATCH_METHODS

            segment = parent.get("placement", {}).get("segment")
            return sorted({method["methodId"] for method in self.methods
                           if method["methodId"] in BATCH_METHODS
                           and segment in method.get("allowedSegments", ())})
        return []

    def _candidate(self):
        path = _incomplete_path(self.draft)
        if path is not None:
            self._show_path(path)
            self.status.setText("请输入有效整数。")
            return None
        result = apply_pipeline(
            self.project, PipelineEdit(self.draft.get("id"), self.draft, self.create))
        if result.ok:
            return result
        paths = result.detail.get("paths", ())
        if paths:
            self._show_path(paths[0])
        elif self.create:
            self._show_path(("id",))
        self.status.setText(str(result.diagnostics[0]))
        return None

    def check(self):
        if self._candidate() is not None:
            self.status.setText("配置格式通过。保存后可正式编译检查规则。")

    def accept(self):
        result = self._candidate()
        if result is not None:
            self.result = result
            super().accept()

    def reject(self):
        if (self.draft == self.initial and _incomplete_path(self.draft) is None) or _confirm_discard(self):
            super().reject()



class PipelineEditorDialog(QDialog):
    def __init__(self, project, parent=None, *, upgrade=None):
        super().__init__(parent)
        self.original = project
        self.project = project
        self.upgrade = upgrade
        self.copy_target = None
        self.setWindowTitle("集合流水线")
        self.resize(670, 475)
        layout = QVBoxLayout(self)
        hint = ("当前工程为 0.2.11。编辑完成后可另存为独立的 0.2.12 工程。"
                if upgrade else "先选出一组牌或玩家，再设置要比较、统计或逐个执行的动作。")
        style_dialog(self, "集合与批量操作", hint)
        self.rows = QListWidget()
        self.rows.setAccessibleName("集合流水线列表")
        layout.addWidget(self.rows, 1)
        self.rows.currentItemChanged.connect(self._selection)
        self.rows.itemDoubleClicked.connect(self._edit)

        actions = QHBoxLayout()
        _push(actions, "新建", self._create)
        self.edit_button = _push(actions, "编辑", self._edit)
        self.delete_button = _push(actions, "删除", self._delete)
        actions.addStretch()
        _push(actions, "导入一条配置…", self._import)
        self.export_button = _push(actions, "导出所选配置…", self._export)
        layout.addLayout(actions)
        self.status = _notice()
        layout.addWidget(self.status)
        _buttons(self, layout, "采用并另存新版本…" if upgrade else "采用到工程草稿")
        self._restore_rows()

    @property
    def changed(self):
        return self.project != self.original

    def _restore_rows(self, select=None):
        self.rows.clear()
        for row in pipeline_rows(self.project):
            identifier = row.get("id")
            if isinstance(identifier, str):
                names = "、".join(dict.fromkeys(b.get("placement", {}).get("eventId","") for b in row.get("batches", ())))
                detail = f"事件　{names}" if names else "供其他规则读取"
                self.rows.addItem(f"{identifier}　·　{detail}\n{len(row.get('nodes', ()))} 个步骤　　{len(row.get('outputs', ()))} 项结果")
                self.rows.item(self.rows.count()-1).setData(Qt.ItemDataRole.UserRole, identifier)
                if identifier == select:
                    self.rows.setCurrentRow(self.rows.count() - 1)
        if self.rows.count():
            if self.rows.currentRow() == -1:
                self.rows.setCurrentRow(0)
        else:
            self.status.setText("工程还没有集合流水线。可新建空白配置或导入一条已有配置。")
        self._selection()

    def _selection(self, *_items):
        selected = self.rows.currentItem() is not None
        for button in (self.edit_button, self.delete_button, self.export_button):
            button.setEnabled(selected)

    def _selected(self):
        item = self.rows.currentItem()
        if item is None:
            return None
        return next((row for row in pipeline_rows(self.project) if row.get("id") == item.data(Qt.ItemDataRole.UserRole)),
                    None)

    def _open_form(self, row=None, *, create=False):
        form = PipelineForm(self.project, row, self, create=create)
        try:
            if form.exec() != QDialog.DialogCode.Accepted or form.result is None:
                return
            self.project = form.result.package
            self._restore_rows(form.draft["id"])
            if form.result.detail.get("changed"):
                self.status.setText("配置已暂存。采用后写入工程草稿。")
        finally:
            form.deleteLater()

    def _create(self):
        self._open_form()

    def _edit(self, *_item):
        row = self._selected()
        if row is not None:
            self._open_form(row)

    def _delete(self):
        row = self._selected()
        if row is None or QMessageBox.question(
            self, "删除流水线", f"要删除「{row['id']}」及它的批量动作和披露配置吗？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        ) != QMessageBox.StandardButton.Yes:
            return
        result = apply_pipeline(self.project, PipelineEdit(row["id"], None))
        if not result.ok:
            self.status.setText(str(result.diagnostics[0]))
            return
        self.project = result.package
        self._restore_rows()
        self.status.setText("删除已暂存。采用后可通过工程撤销恢复。")

    def _import(self):
        file, _ = QFileDialog.getOpenFileName(self, "导入一条流水线配置", "", "流水线配置 (*.json)")
        if not file:
            return
        try:
            data = Path(file).read_text(encoding="utf-8-sig")
            row = read_pipeline(data)
        except (OSError, ValueError, RecursionError) as error:
            self.status.setText(f"读取配置失败：{error}")
            return
        self._open_form(row, create=True)

    def _export(self):
        from .material_document import _qsavefile_write

        row = self._selected()
        if row is None:
            return
        name, _ = QFileDialog.getSaveFileName(
            self, "导出所选流水线配置", f"{row['id']}.pipeline.json", "流水线配置 (*.json)")
        if name:
            payload = json.dumps(row, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
            ok, error = _qsavefile_write(Path(name), payload)
            self.status.setText("已导出该流水线配置。" if ok else f"导出失败：{error}")

    def accept(self):
        if self.upgrade is not None and self.changed:
            self.copy_target, error = self.upgrade(self)
            if self.copy_target is None:
                self.status.setText(error)
                return
        super().accept()

    def reject(self):
        if not self.changed or _confirm_discard(self):
            super().reject()


def _save_upgraded(window, original, dialog):
    filename, _ = QFileDialog.getSaveFileName(
        dialog, "另存 0.2.12 集合流水线工程", "集合流水线-0.2.12.json", "规则工程 (*.json)")
    if not filename:
        return None, "配置仍保留在此处。可继续编辑或重新另存。"
    if window.applied is not original:
        return None, "工程已经变化，请重新打开集合流水线配置。"
    target = Path(filename)
    result = save_upgrade_copy(dialog.project, window.path or window._legacy_source, target)
    if not result.ok:
        return None, str(result.diagnostics[0])
    if window._read_candidate(target) != dialog.project:
        return None, "另存后的版本重读不一致，当前草稿仍保留。"
    return target, ""


def show_pipeline_editor(window) -> bool:
    original = window.applied
    document = original["document"] if original else {}
    upgrade = document.get("schemaVersion") == document.get("semanticVersion") == "0.2.11"
    project = original
    save_copy = None
    if upgrade:
        candidate = preview_upgrade(original)
        if not candidate.ok:
            window._set_status(str(candidate.diagnostics[0]), error=True)
            return False
        project = candidate.package
        save_copy = lambda dialog: _save_upgraded(window, original, dialog)
    elif not supports_pipeline(original):
        window._set_status("请先新建或打开 0.2.11 或 0.2.12 规则工程。", error=True)
        return False
    dialog = PipelineEditorDialog(project, window, upgrade=save_copy)
    try:
        if dialog.exec() != QDialog.DialogCode.Accepted or not dialog.changed:
            return False
        if window.applied is not original:
            window._set_status("工程已经变化，请重新打开集合流水线配置。", error=True)
            return False
        if dialog.copy_target is not None:
            window.assistant.new_document()
            window.history.reset()
            window.path, window._legacy_source = dialog.copy_target, None
            window._adopt_agent(dialog.project)
            window._mark_clean()
            window._set_status(f"已打开 0.2.12 集合流水线工程 · {dialog.copy_target.name}")
        else:
            window._adopt_agent(dialog.project)
            window._set_status("集合流水线已写入工程草稿。保存后可重新编译。")
        return True
    finally:
        dialog.deleteLater()

