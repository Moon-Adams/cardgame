"""E10b Qt branch routes and author history against the compiler contract."""

from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PySide6.QtCore import QTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog

from native_author.branch_dialog import BranchPathDialog, BranchRuleDialog, show_branch_editor
from native_author.branch_rules import BranchEdit, apply_branch_rules, branch_rules, move_options
from native_author.movement_rules import MoveRuleEdit, MovementCall, apply_movement_rules
from native_author.rules_document import read_rules_project, save_rules_project
from native_author.rules_window import RulesWindow
from tests.native_author.test_movement_dialog import movement_project, route


def branch_project():
    project = movement_project()
    doc = project["document"]
    board = next(row for row in doc["definitions"] if row["id"] == "map-template")
    board["body"]["map"]["locations"][2:2] = ["three", "extra"]
    doc["definitions"].extend({"id": name, "kind": "region"} for name in ("R_three", "R_extra"))
    doc["queries"] = [
        {"id": f"{player}.finished", "kind": "host-field/1", "target": {"kind": "player", "instanceId": player},
         "field": "finished", "type": "integer", "source": "instance", "default": 0,
         "writes": ["add"], "view": "public"}
        for player in ("p1", "p2")
    ]
    board_route = route()
    board_route["stops"][2:2] = [
        {"locationId": location, "regionId": f"R_{location}"} for location in ("three", "extra")
    ]
    result = apply_movement_rules(project, [
        MoveRuleEdit("routes", "board", board_route, create=True),
        MoveRuleEdit("calls", "walk", MovementCall("move", "result", "T.MOVE", "blue", {"steps": 2}), create=True),
    ])
    if not result.ok:
        raise AssertionError(result.diagnostics)
    return result.package


def branch_row():
    return {
        "id": "race", "invocationId": "walk",
        "paths": [{"id": "short", "locations": ["start", "one", "two"]},
                  {"id": "long", "locations": ["start", "three", "extra", "two"]}],
        "pathId": "long", "finish": "two", "overshoot": "bounce", "limit": 9, "finishField": "finished",
    }


class BranchModelTests(unittest.TestCase):
    def test_refuses_bad_map_path_finish_field_and_duplicate_invocation_transactionally(self):
        project = branch_project()
        baseline = deepcopy(project)
        good = branch_row()
        for changes in (
            {"invocationId": "play"},
            {"limit": False},
            {"finishField": "missing"},
            {"pathId": "unknown"},
            {"paths": [good["paths"][0], {"id": "b", "locations": ["start", "H", "two"]}]},
            {"paths": [good["paths"][0], {"id": "b", "locations": ["one", "three", "two"]}]},
            {"paths": [good["paths"][0], {"id": "b", "locations": ["start", "one", "two"]}]},
        ):
            with self.subTest(changes=changes):
                result = apply_branch_rules(project, BranchEdit("race", {**good, **changes}, create=True))
                self.assertFalse(result.ok)
                self.assertIsNone(result.package)
        self.assertEqual(project, baseline)
        outcome = apply_branch_rules(project, BranchEdit("race", good, create=True))
        self.assertTrue(outcome.ok, outcome.diagnostics)
        self.assertEqual(move_options(outcome.package), [])
        duplicated = apply_branch_rules(outcome.package, BranchEdit("duplicate", {**good, "id": "duplicate"},
                                                                    create=True))
        self.assertFalse(duplicated.ok)
        removed = apply_branch_rules(outcome.package, BranchEdit("race", None))
        self.assertTrue(removed.ok, removed.diagnostics)
        self.assertEqual(removed.package, project)


class BranchQtTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def click(self, button):
        self.assertTrue(button.isEnabled(), button.text())
        QTest.mouseClick(button, Qt.MouseButton.LeftButton)
        self.app.processEvents()

    def select(self, combo, value):
        index = combo.findData(value)
        self.assertGreaterEqual(index, 0, value)
        combo.setCurrentIndex(index)

    def modal(self, opener, kind, interact):
        errors = []

        def run():
            dialog = self.app.activeModalWidget()
            try:
                self.assertIsInstance(dialog, kind)
                interact(dialog)
            except Exception as error:
                errors.append(error)
            finally:
                if isinstance(dialog, QDialog) and dialog.isVisible():
                    dialog.reject()

        QTimer.singleShot(0, run)
        result = opener()
        if errors:
            raise errors[0]
        return result

    def test_no_code_authoring_at_small_size_save_undo_reopen_and_change_choice(self):
        project = branch_project()
        window = RulesWindow()
        self.addCleanup(window.deleteLater)
        window._adopt_agent(project)
        window._mark_clean()

        def configure(editor):
            editor.resize(430, 390)
            self.app.processEvents()
            self.assertLessEqual(editor.width(), 430)
            self.assertLessEqual(editor.height(), 390)
            self.assertFalse(editor.confirm.isEnabled())
            editor.identifier.setText("race")
            self.select(editor.action, "walk")
            self.select(editor.start, "start")
            self.select(editor.finish, "two")
            self.click(editor.confirm)
            self.assertIn("至少添加两条", editor.notice.text())

            def add(identifier, locations):
                def fill(form):
                    form.identifier.setText(identifier)
                    for name in locations:
                        with patch("native_author.branch_dialog.QInputDialog.getItem", return_value=(name, True)):
                            self.click(form.locations_list.add)
                    if len(locations) > 1:
                        self.click(form.locations_list.up)
                    QTest.keyClick(form.buttons.button(form.buttons.StandardButton.Ok), Qt.Key.Key_Space)
                    self.assertEqual(form.result(), QDialog.DialogCode.Accepted, form.notice.text())

                self.modal(lambda: self.click(editor.paths.add), BranchPathDialog, fill)

            add("short", ["one"])
            add("long", ["extra", "three"])
            self.select(editor.selected, "long")
            self.select(editor.overshoot, "bounce")
            self.select(editor.field, "finished")
            editor.limit.setValue(9)
            self.click(editor.confirm)
            self.assertEqual(editor.result(), QDialog.DialogCode.Accepted, editor.notice.text())

        self.assertTrue(self.modal(lambda: show_branch_editor(window), BranchRuleDialog, configure))
        applied = window.applied
        self.assertEqual(branch_rules(applied), (branch_row(),))
        window.undo_button.click()
        self.assertEqual(window.applied, project)
        window.redo_button.click()
        self.assertEqual(window.applied, applied)
        with TemporaryDirectory() as workspace:
            path = Path(workspace) / "分支.json"
            saved = save_rules_project(applied, path)
            self.assertTrue(saved.ok, saved.diagnostics)
            reopened = read_rules_project(path.read_text(encoding="utf-8"))
        self.assertTrue(reopened.ok, reopened.diagnostics)
        self.assertEqual(branch_rules(reopened.package), (branch_row(),))
        window._adopt_agent(reopened.package)
        window._mark_clean()

        def edit(form):
            self.assertEqual(form.selected.currentData(), "long")
            self.assertEqual(form.limit.value(), 9)
            self.select(form.selected, "short")
            self.select(form.overshoot, "stay")
            self.click(form.confirm)
            self.assertEqual(form.result(), QDialog.DialogCode.Accepted, form.notice.text())

        with patch("native_author.branch_dialog.QInputDialog.getItem",
                   return_value=("编辑 race · walk", True)):
            self.assertTrue(self.modal(lambda: show_branch_editor(window), BranchRuleDialog, edit))
        self.assertEqual(branch_rules(window.applied), ({**branch_row(), "pathId": "short", "overshoot": "stay"},))

        staged = deepcopy(window.applied)
        with patch("native_author.branch_dialog.QInputDialog.getItem", return_value=("编辑 race · walk", True)):
            self.assertFalse(self.modal(lambda: show_branch_editor(window), BranchRuleDialog,
                                        lambda form: QTest.keyClick(form, Qt.Key.Key_Escape)))
        self.assertEqual(window.applied, staged)
