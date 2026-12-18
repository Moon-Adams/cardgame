"""Fixed routes for different actions on one board through the Qt authoring path."""

from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog

from native_author.branch_dialog import BranchPathDialog, BranchRuleDialog, show_branch_editor
from native_author.branch_rules import branch_rules
from native_author.movement_rules import MoveRuleEdit, MovementCall, apply_movement_rules
from native_author.rules_window import RulesWindow
from tests.native_author.test_branch_dialog import branch_project


class FixedRouteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def make_project(self):
        edit = MoveRuleEdit("calls", "red-walk", MovementCall("move", "result", "T.MOVE", "red", {"steps": 2}),
                            create=True)
        result = apply_movement_rules(branch_project(), edit)
        self.assertTrue(result.ok, result.diagnostics)
        return result.package

    def select(self, combo, value):
        index = combo.findData(value)
        self.assertGreaterEqual(index, 0, value)
        combo.setCurrentIndex(index)

    def click(self, button):
        self.assertTrue(button.isEnabled(), button.text())
        QTest.mouseClick(button, Qt.MouseButton.LeftButton)

    def add_path(self, form, name, stop):
        def configure(path):
            path.identifier.setText(name)
            with patch("native_author.branch_dialog.QInputDialog.getItem", return_value=(stop, True)):
                self.click(path.locations_list.add)
            self.click(path.buttons.button(path.buttons.StandardButton.Ok))
            self.assertEqual(path.result(), QDialog.DialogCode.Accepted, path.notice.text())
            return path.result()

        with patch.object(BranchPathDialog, "exec", new=configure):
            self.click(form.paths.add)

    def fill(self, form, rule, action, start, finish):
        form.resize(430, 390)
        form.show()
        self.app.processEvents()
        self.assertLessEqual(form.width(), 430)
        self.assertLessEqual(form.height(), 390)
        form.identifier.setText(rule)
        self.select(form.action, action)
        self.assertEqual(form.map_label.text(), "board")
        self.select(form.start, start)
        self.select(form.finish, finish)
        self.add_path(form, "via-one", "one")
        self.assertEqual(form.selected.currentData(), "via-one")
        self.assertTrue(form.selected.isHidden())
        self.assertIn("自动采用", form.path_hint.text())

    def accept(self, form):
        self.click(form.confirm)
        self.assertEqual(form.result(), QDialog.DialogCode.Accepted, form.notice.text())
        return form.result()

    def test_two_actions_share_a_location_with_distinct_endpoints_after_save_reopen(self):
        initial = self.make_project()
        window = RulesWindow()
        self.addCleanup(window.close)
        self.addCleanup(window._mark_clean)
        window._adopt_agent(initial)

        def configure_blue(form, *, cancel=False):
            self.fill(form, "blue-route", "walk", "start", "two")
            if cancel:
                form.reject()
                return form.result()
            return self.accept(form)

        with patch.object(BranchRuleDialog, "exec", new=lambda form: configure_blue(form, cancel=True)):
            self.assertFalse(show_branch_editor(window, section="path"))
        self.assertEqual(window.applied, initial)
        self.assertFalse(branch_rules(window.applied))

        with patch.object(BranchRuleDialog, "exec", new=configure_blue):
            self.assertTrue(show_branch_editor(window, section="path"))

        def configure_red(form):
            self.assertEqual(form.action.findData("walk"), -1)
            self.fill(form, "red-route", "red-walk", "three", "extra")
            return self.accept(form)

        with patch("native_author.branch_dialog.QInputDialog.getItem", return_value=("新增路线规则", True)):
            with patch.object(BranchRuleDialog, "exec", new=configure_red):
                self.assertTrue(show_branch_editor(window, section="path"))

        expected = [
            ("walk", ["start", "one", "two"]),
            ("red-walk", ["three", "one", "extra"]),
        ]
        with TemporaryDirectory() as workspace:
            path = Path(workspace) / "两条固定路线.json"
            self.assertTrue(window._save_to(path))
            self.assertTrue(window.open_project(path))
            rows = branch_rules(window.applied)
            self.assertEqual(len(rows), 2)
            for row, (invocation, locations) in zip(rows, expected):
                self.assertEqual((row["routeOptionsVersion"], row["mode"]), (3, "fixed"))
                self.assertEqual(row["invocationId"], invocation)
                self.assertEqual(row["pathId"], "via-one")
                self.assertEqual(row["paths"], [{"id": "via-one", "locations": locations}])
            reopened = BranchRuleDialog(window.applied, rows[1], section="path")
            self.addCleanup(reopened.close)
            self.assertEqual(reopened.start.currentData(), "three")
            self.assertEqual(reopened.finish.currentData(), "extra")
            self.assertEqual(reopened.paths.rows, [{"id": "via-one", "locations": ["one"]}])
            self.assertTrue(reopened.selected.isHidden())

    def test_optional_finish_delta_and_adding_or_removing_a_branch(self):
        project = self.make_project()
        form = BranchRuleDialog(project, section="path")
        self.addCleanup(form.close)
        self.fill(form, "blue-route", "walk", "start", "two")
        self.accept(form)
        fixed = form.value.package
        base = branch_rules(fixed)[0]
        self.assertNotIn("finishField", base)
        self.assertNotIn("finishDelta", base)

        def arrival(project, field, delta):
            editor = BranchRuleDialog(project, branch_rules(project)[0], section="arrival")
            self.addCleanup(editor.close)
            self.select(editor.field, field)
            editor.delta.setText(str(delta))
            self.accept(editor)
            return editor.value.package

        scored = arrival(fixed, "finished", -2)
        self.assertEqual(branch_rules(scored)[0], {**base, "finishField": "finished", "finishDelta": -2})
        self.assertEqual(arrival(scored, None, 1), fixed)

        editor = BranchRuleDialog(scored, branch_rules(scored)[0], section="path")
        self.addCleanup(editor.close)
        original = deepcopy(scored)
        self.add_path(editor, "alternate", "extra")
        self.assertFalse(editor.selected.isHidden())
        self.select(editor.selected, "alternate")
        self.accept(editor)
        branched = editor.value.package
        rule = branch_rules(branched)[0]
        self.assertEqual(rule["routeOptionsVersion"], 2)
        self.assertNotIn("mode", rule)
        self.assertEqual((rule["pathId"], rule["finishDelta"]), ("alternate", -2))
        self.assertEqual(scored, original)

        review = BranchRuleDialog(branched, rule, section="path")
        self.addCleanup(review.close)
        review.paths.list.setCurrentRow(1)
        self.click(review.paths.remove)
        self.assertTrue(review.selected.isHidden())
        self.assertEqual(review.selected.currentData(), "via-one")
        self.accept(review)
        self.assertEqual(review.value.package, scored)
