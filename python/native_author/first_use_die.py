"""Prepare a die template, an opening instance, and equal-weight faces together."""
from copy import deepcopy

from PySide6.QtWidgets import QLabel, QLineEdit

from .facility_rules import FacilityOrDiceEdit, apply_facility_or_dice
from .host_fields_dialog import _number
from .host_lifecycle_dialog import _read_id
from .match_options import match_option_definitions
from .material_document import Diagnostic, EditResult, empty_material_package
from .material_families import edit_family
from .pattern_dialog import _FormDialog
from .rules_material_instances import edit_instances
from .rules_placement import member_ids


def _problem(message):
    return EditResult(None, [Diagnostic("$.document.initialSetup.facilityDice.dice", message)])


def create_opening_die(project, name, values):
    try:
        name = _read_id(name, "骰子名称")
    except ValueError as error:
        return _problem(str(error))
    values = tuple(values)
    if len(values) < 2:
        return _problem("请填写至少两个骰面值，面值可以重复。")

    identifier = f"{name}-模板"
    occupied = {row["id"] for row in match_option_definitions(project)} | set(member_ids(project))
    if {name, identifier} & occupied:
        return _problem("骰子名称或将创建的模板名已存在，请另取名称。")
    material = edit_family(empty_material_package("die-materials", None), identifier, "die",
                           {"name": name}, operation="create")
    if not material.ok:
        return material

    candidate = deepcopy(project)
    candidate["document"]["definitions"].append(material.package["materials"][0])
    registered = edit_instances(candidate, identifier, [name], operation="append")
    if not registered.ok:
        return registered

    faces = [{"id": f"face{index}", "value": value} for index, value in enumerate(values, 1)]
    profile = FacilityOrDiceEdit("dice", name, {"instanceId": name, "faces": faces}, create=True)
    result = apply_facility_or_dice(registered.package, profile)
    if not result.ok:
        return result
    return EditResult(result.package, detail={"instanceId": name})


class CreateDieDialog(_FormDialog):
    def __init__(self, project, parent):
        super().__init__("创建骰子", "默认有 1 到 6 六个骰面，每面出现的机会相同。可按需要修改面值。",
                         parent, width=475, height=280, accept="暂存骰子")
        self.project = project
        self.name = QLineEdit()
        self.name.setAccessibleName("骰子名称")
        self.name.setPlaceholderText("例如 回合骰")
        self.faces = QLineEdit("1, 2, 3, 4, 5, 6")
        self.faces.setAccessibleName("骰面值")
        self.faces.setToolTip("各骰面用逗号分隔，面值可以重复。采用改动后也可在骰面列表编辑权重。")
        self.preview = QLabel()
        self.preview.setWordWrap(True)
        self.form.addRow("骰子名称", self.name)
        self.form.addRow("骰面值（逗号分隔）", self.faces)
        self.form.addRow(self.preview)
        self.name.textChanged.connect(self._preview_name)
        self.name.setFocus()

    def _preview_name(self, text):
        name = text.strip()
        self.preview.setText(f"在本工程创建「{name}-模板」，开局使用「{name}」。" if name else "")

    def accept(self):
        try:
            values = [_number(value, f"第 {index} 面")
                      for index, value in enumerate(self.faces.text().replace("，", ",").split(","), 1)]
        except ValueError as error:
            self.notice.setText(str(error))
            self.faces.setFocus()
            return
        result = create_opening_die(self.project, self.name.text(), values)
        if not result.ok:
            issue = result.diagnostics[0]
            self.notice.setText(issue.message)
            self.notice.setToolTip(str(issue))
            return
        self.value = result
        super().accept()
