"""Create a limited-use marker for a role without changing imported materials."""
from copy import deepcopy

from PySide6.QtWidgets import QLineEdit, QSpinBox

from .host_lifecycle_dialog import _read_id
from .marker_rules import MarkerEdit, apply_marker_rule
from .match_options import match_option_definitions
from .material_document import Diagnostic, EditResult, empty_material_package, find_material
from .material_families import edit_family
from .pattern_dialog import _FormDialog, _read_dialog


def _check_name(project, name, reserved=()):
    identifier = _read_id(name, "次数标记名称")
    if identifier in reserved or any(row["id"] == identifier for row in match_option_definitions(project)):
        raise ValueError(f"「{identifier}」已用作定义。可在次数标记列表选用已有标记，或另取名称。")
    return identifier


def create_use_marker(project, name, uses):
    try:
        identifier = _check_name(project, name)
        if type(uses) is not int or uses < 1:
            raise ValueError("使用次数至少为 1。")
    except ValueError as error:
        return EditResult(None, [Diagnostic("$.definitions", str(error))])

    package = empty_material_package("stage-markers", None)
    marker = edit_family(package, identifier, "marker",
                         {"name": identifier, "attachmentKinds": ["player"], "defaultUses": uses},
                         operation="create")
    if not marker.ok:
        return marker
    definition = find_material(marker.package, identifier)
    candidate = deepcopy(project)
    candidate["document"]["definitions"].append(
        {"kind": "material", "id": identifier, "body": definition["body"]})
    return apply_marker_rule(candidate, MarkerEdit(
        "rules", identifier, {"definitionId": identifier, "repeat": "keep", "defaults": {},
                              "endOnExhaustion": True}, create=True,
    ))


class UseMarkerDialog(_FormDialog):
    def __init__(self, project, parent=None, *, saved=None, reserved=()):
        super().__init__("限制使用次数", "为每位具备此角色的玩家设置可用次数。"
                         "应用阶段后，标记会跟随角色在开局发放。",
                         parent, width=465, height=270, accept="用于本阶段")
        self.project = project
        self.reserved = reserved
        name, count = saved or ("", 1)
        self.name = QLineEdit(name)
        self.name.setAccessibleName("新次数标记名称")
        self.count = QSpinBox()
        self.count.setAccessibleName("每位玩家可用次数")
        self.count.setRange(1, 2**31 - 1)
        self.count.setValue(count)
        self.form.addRow("新次数标记名称", self.name)
        self.form.addRow("每位玩家可用次数", self.count)
        self.name.setFocus()

    def accept(self):
        try:
            name = _check_name(self.project, self.name.text(), self.reserved)
        except ValueError as error:
            self.notice.setText(str(error))
            return
        self.value = name, self.count.value()
        super().accept()


def choose_use_marker(project, parent, *, saved=None, reserved=()):
    return _read_dialog(UseMarkerDialog(project, parent, saved=saved, reserved=reserved))
