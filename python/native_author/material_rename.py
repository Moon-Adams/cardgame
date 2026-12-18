"""Prepare and validate material renames without changing the open package."""
from __future__ import annotations

from copy import deepcopy
import re
from typing import Any, Mapping

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QLabel,
                               QLineEdit, QSizePolicy, QVBoxLayout)

from . import material_document as md
from .card_ui import style_dialog
from .material_form_write import is_card_template


class MaterialRenameError(ValueError):
    """The rename cannot safely produce a candidate material package."""


def _target(package: Mapping[str, Any], material_id: str) -> tuple[int, dict]:
    if (package.get("format") != md.MATERIAL_PACKAGE_FORMAT
            or package.get("formatVersion") not in
            (md.MATERIAL_PACKAGE_VERSION, md.NEW_FORMAT_VERSION)):
        raise MaterialRenameError("仅支持原始物料包 1.0.0 和 1.1.0。")
    materials = package.get("materials")
    if not isinstance(materials, list) or any(not isinstance(item, dict) for item in materials):
        raise MaterialRenameError("$.materials 必须是物料对象的列表。")
    matches = [(index, item) for index, item in enumerate(materials)
               if item.get("id") == material_id]
    if len(matches) != 1:
        raise MaterialRenameError(f"$.materials 中无法唯一定位物料 {material_id!r}。")
    index, material = matches[0]
    if material.get("kind") != "material" or not isinstance(material.get("body"), dict):
        raise MaterialRenameError(f"$.materials[{index}] 必须是带 body 的物料。")
    return index, material


def _new_name(raw: str, before: str, *, field: bool) -> str:
    name = raw.strip() if isinstance(raw, str) else ""
    if not name:
        raise MaterialRenameError("请填写新名称。")
    if name == before:
        raise MaterialRenameError("新名称与原名称相同。")
    if field and not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
        raise MaterialRenameError("属性标识只能用英文字母、数字和下划线，且不能以数字开头。")
    if not field and any(character.isspace() for character in name):
        raise MaterialRenameError("物料标识中不能含空白。")
    return name


def _validated(candidate: dict[str, Any]) -> dict[str, Any]:
    # The 1.0.0 semantic checker expects the envelope to have been checked.
    problems = []
    if candidate["formatVersion"] == md.MATERIAL_PACKAGE_VERSION:
        problems = md.validate_against_schema(candidate)
    if not problems:
        problems = md.validate_material_package(candidate)
    if problems:
        raise MaterialRenameError(str(problems[0]))
    return candidate


def rename_material(package: Mapping[str, Any], material_id: str,
                    new_id: str) -> dict[str, Any]:
    """Rename a material and its package dependency entries in a validated copy."""
    index, material = _target(package, material_id)
    wanted = _new_name(new_id, material_id, field=False)
    if md.find_material(package, wanted) is not None:
        raise MaterialRenameError(f"物料标识 {wanted!r} 已存在。")
    candidate = deepcopy(dict(package))
    dependencies = candidate.get("dependencies")
    if not isinstance(dependencies, dict):
        raise MaterialRenameError("$.dependencies 必须是对象。")
    for kind in ("definitions", "markers"):
        path = f"$.dependencies.{kind}"
        identifiers = dependencies.get(kind)
        if not isinstance(identifiers, list):
            raise MaterialRenameError(f"{path} 必须是列表。")
        if wanted in identifiers:
            raise MaterialRenameError(f"{path} 已引用 {wanted!r}，改名会改变该依赖的归属。")
        if material_id not in identifiers:
            continue
        if kind == "markers" and material["body"].get("materialKind") != "marker":
            raise MaterialRenameError(f"{path} 引用了 {material_id!r}，但该物料未声明为标记。")
        dependencies[kind] = [wanted if identifier == material_id else identifier
                              for identifier in identifiers]

    # Reference defaults (including locations) name runtime instances and
    # locations. Those identifiers belong to the rule project.
    candidate["materials"][index]["id"] = wanted
    return _validated(candidate)


def _renamed_keys(values: dict, old: str, new: str, path: str) -> dict:
    if new in values:
        raise MaterialRenameError(f"{path} 已有 {new!r}，改名会覆盖或接管已有字段。")
    return {new if key == old else key: value for key, value in values.items()}


def _rename_transition_fields(body: dict, old: str, new: str, path: str) -> None:
    forms = body.get("cardForms")
    if forms is None:
        return
    transitions = forms.get("transitions") if isinstance(forms, dict) else None
    if not isinstance(transitions, list):
        raise MaterialRenameError(f"{path}.cardForms.transitions 必须是列表，无法确认写入引用。")
    for index, transition in enumerate(transitions):
        entry_path = f"{path}.cardForms.transitions[{index}]"
        if not isinstance(transition, dict):
            raise MaterialRenameError(f"{entry_path} 必须是对象，无法确认写入引用。")
        writes = transition.get("set")
        if writes is None:
            continue
        if not isinstance(writes, dict):
            raise MaterialRenameError(f"{entry_path}.set 必须是对象，无法确认写入引用。")
        if old in writes or new in writes:
            transition["set"] = _renamed_keys(writes, old, new, f"{entry_path}.set")


def _rename_derived_reads(attributes: dict, old: str, new: str, path: str) -> None:
    for name, declaration in attributes.items():
        if not isinstance(declaration, dict):
            continue
        if declaration.get("source") != "derived" and declaration.get("type") != "derived":
            continue
        derive = declaration.get("derive")
        nodes = derive.get("nodes") if isinstance(derive, dict) else None
        graph_path = f"{path}.{name}.derive.nodes"
        if not isinstance(nodes, list):
            raise MaterialRenameError(f"{graph_path} 必须是列表，无法确认派生读取。")
        for index, node in enumerate(nodes):
            node_path = f"{graph_path}[{index}]"
            if not isinstance(node, dict):
                raise MaterialRenameError(f"{node_path} 必须是对象，无法确认派生读取。")
            if node.get("readField") not in (old, new):
                continue
            if node.get("kind") != "read" and node.get("readFrom") != "self":
                continue
            if node.get("readFrom") != "self" or node.get("kind") != "read":
                raise MaterialRenameError(f"{node_path} 的字段读取归属不明确，无法同步改名。")
            if node["readField"] == new:
                raise MaterialRenameError(f"{node_path} 已读取 {new!r}，改名会改变该读取的归属。")
            node["readField"] = new


def rename_card_field(package: Mapping[str, Any], material_id: str, field_id: str,
                      new_id: str) -> dict[str, Any]:
    """Rename a card attribute and its proven references on the same template."""
    index, material = _target(package, material_id)
    if not is_card_template(material["body"]):
        raise MaterialRenameError(f"物料 {material_id!r} 没有可选的卡牌属性。")
    wanted = _new_name(new_id, field_id, field=True)
    candidate = deepcopy(dict(package))
    body = candidate["materials"][index]["body"]
    path = f"$.materials[{index}].body"
    attributes = body["cardAttributes"]
    if not isinstance(attributes.get(field_id), dict):
        raise MaterialRenameError(f"{path}.cardAttributes 中没有可改名的属性 {field_id!r}。")
    attributes_path = f"{path}.cardAttributes"
    renamed = _renamed_keys(attributes, field_id, wanted, attributes_path)
    _rename_transition_fields(body, field_id, wanted, path)
    _rename_derived_reads(attributes, field_id, wanted, attributes_path)
    body["cardAttributes"] = renamed
    return _validated(candidate)


class MaterialRenameDialog(QDialog):
    """Collect a name and hand the validated candidate to the material window."""

    def __init__(self, package: Mapping[str, Any], material_id: str,
                 parent=None, *, field: bool = False) -> None:
        super().__init__(parent)
        self._package = package
        self._material_id = material_id
        self._field = field
        self.result_package: dict[str, Any] | None = None
        self.selected_id = material_id

        title = "重命名卡牌属性" if field else "重命名物料标识"
        self.setWindowTitle(title)
        self.resize(400, 300)
        layout = QVBoxLayout(self)
        style_dialog(self, title)
        material_label = self._text(f"当前物料 · {material_id}")
        material_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(material_label)

        self.field_box = None
        if field:
            self.field_box = QComboBox()
            self.field_box.setObjectName("materialRenameField")
            self.field_box.setSizeAdjustPolicy(
                QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            self.field_box.setMinimumContentsLength(12)
            material = md.find_material(package, material_id)
            body = material["body"] if material else None
            if is_card_template(body):
                for name in body["cardAttributes"]:
                    self.field_box.addItem(name, name)
            self._add_input(layout, "选择属性", self.field_box)

        self.name_edit = QLineEdit()
        self.name_edit.setObjectName("materialRenameName")
        self._add_input(layout, "新属性标识" if field else "新物料标识", self.name_edit)
        scope = ("同步本卡的形态写入和可确认的派生读取。保存后，请在相关规则工程中"
                 "复核已导入的快照、实例值与规则引用。" if field else
                 "同步本包中引用此物料的定义和标记依赖。保存后，请在相关规则工程中复核"
                 "已导入的快照、实例模板与布局引用。")
        layout.addWidget(self._text(scope))
        self.error_label = self._text("")
        self.error_label.setObjectName("materialRenameError")
        self.error_label.setProperty("tone", "error")
        self.error_label.hide()
        layout.addWidget(self.error_label)
        layout.addStretch(1)

        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                        | QDialogButtonBox.StandardButton.Cancel)
        self.ok_button = self.buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.ok_button.setText("确认改名")
        self.ok_button.setDefault(True)
        self.buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        self.buttons.accepted.connect(self._submit)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self.name_edit.textChanged.connect(self.error_label.hide)
        self.name_edit.returnPressed.connect(self.ok_button.click)
        if self.field_box is not None:
            self.field_box.currentIndexChanged.connect(self.error_label.hide)
            if self.field_box.count() == 0:
                self.name_edit.setEnabled(False)
                self.ok_button.setEnabled(False)
                self._show_error("这张牌没有可改名的属性。")
        self.name_edit.setFocus()

    @staticmethod
    def _text(text: str) -> QLabel:
        label = QLabel(text)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setWordWrap(True)
        label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        return label

    @staticmethod
    def _add_input(layout: QVBoxLayout, text: str, control) -> None:
        label = QLabel(text)
        label.setBuddy(control)
        layout.addWidget(label)
        layout.addWidget(control)

    def _show_error(self, text: str) -> None:
        self.error_label.setText(text)
        self.error_label.show()

    def _submit(self) -> None:
        if not self.ok_button.isEnabled():
            return
        new_id = self.name_edit.text()
        try:
            if self._field:
                field_id = self.field_box.currentData()
                result = rename_card_field(self._package, self._material_id, field_id, new_id)
            else:
                result = rename_material(self._package, self._material_id, new_id)
        except MaterialRenameError as error:
            self._show_error(str(error))
            self.name_edit.setFocus()
            return
        self.result_package = result
        if not self._field:
            self.selected_id = new_id.strip()
        self.accept()

