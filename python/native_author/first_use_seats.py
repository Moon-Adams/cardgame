"""Batch-create numbered player seats through the existing author operations."""
from PySide6.QtWidgets import QSpinBox

from . import match_rules, rules_definitions
from .match_options import match_option_definitions
from .pattern_dialog import _FormDialog, _read_dialog


def player_count(project):
    return len(rules_definitions.read_definitions(project, "player"))


def add_seats(project, total):
    opening = project["document"].get("initialSetup") or {}
    table = opening.get("tableSetup") or {}
    seats = dict(table.get("seats", {}))
    used_names = set(seats.values())
    used_ids = {row["id"] for row in match_option_definitions(project)}
    candidate = project
    number = 0
    for _ in range(total - player_count(project)):
        while True:
            number += 1
            identifier, name = f"玩家{number}", f"{number}号位"
            if identifier not in used_ids and name not in used_names:
                break
        result = rules_definitions.edit_definition(candidate, "player", identifier)
        if not result.ok:
            return result
        candidate = result.package
        seats[identifier] = name
    return match_rules.apply_setup_rules(candidate, {
        "version": "table-setup/1", "seats": seats, "relations": table.get("relations", []),
    })


class BatchSeatsDialog(_FormDialog):
    def __init__(self, project, parent, *, suggested=None):
        self.project = project
        self.current = player_count(project)
        super().__init__("批量创建玩家席位",
                         f"已有 {self.current} 位玩家。填写全桌总人数，只补建缺少的编号席位。",
                         parent, width=450, height=250, accept="创建席位")
        self.total = QSpinBox()
        self.total.setAccessibleName("全桌玩家人数")
        self.total.setRange(self.current + 1, self.current + 999)
        self.total.setValue(suggested if suggested is not None else max(2, self.current + 1))
        self.form.addRow("全桌玩家人数", self.total)
        self.total.selectAll()
        self.total.setFocus()

    def accept(self):
        result = add_seats(self.project, self.total.value())
        if not result.ok:
            issue = result.diagnostics[0]
            self.notice.setText(issue.message)
            self.notice.setToolTip(str(issue))
            return
        self.value = result.package
        super().accept()


def edit_seats(project, parent, *, suggested=None):
    return _read_dialog(BatchSeatsDialog(project, parent, suggested=suggested))
