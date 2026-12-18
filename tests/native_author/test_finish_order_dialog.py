"""Workspace entry points and independent movement ranking authoring."""

from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PySide6.QtWidgets import QApplication, QDialog

from native_author.feature_directory import go_to
from native_author.finish_order_dialog import FinishGroupDialog, FinishOrderDialog
from native_author.movement_dialog import MovementCallForm, MovementDialog
from native_author.movement_rules import MoveRuleEdit, apply_movement_rules, finish_orders, landing_rules
from native_author.rules_window import RulesWindow
from tests.native_author.test_landing_dialog import GOOD, landing_project


SHARED_FINISH = {
    "version": "finish-order/1", "mapId": "board", "rankLast": False,
    "groups": [
        {"id": "red", "pieces": ["red"], "locationId": "one"},
        {"id": "blue", "pieces": ["blue"], "locationId": "one"},
    ],
}


class FinishOrderDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def applied(self, result):
        self.assertTrue(result.ok, result.diagnostics)
        return result.package

    def test_shared_finish_and_invalid_group_configurations(self):
        project = landing_project()
        baseline = deepcopy(project)
        groups = SHARED_FINISH["groups"]
        for value in (
            {**SHARED_FINISH, "rankLast": "yes"},
            {**SHARED_FINISH, "groups": groups[:1]},
            {**SHARED_FINISH, "groups": [groups[0], {**groups[1], "id": "red"}]},
            {**SHARED_FINISH, "groups": [groups[0], {**groups[1], "pieces": ["red"]}]},
            {**SHARED_FINISH, "groups": [groups[0], {**groups[1], "pieces": ["unknown"]}]},
            {**SHARED_FINISH, "groups": [groups[0], {**groups[1], "locationId": "missing"}]},
        ):
            with self.subTest(value=value):
                self.assertFalse(apply_movement_rules(
                    project, MoveRuleEdit("finish", "board", value, create=True)).ok)
        self.assertEqual(project, baseline)
        ranking = self.applied(apply_movement_rules(
            project, MoveRuleEdit("finish", "board", SHARED_FINISH, create=True)))
        self.assertEqual(finish_orders(ranking), [SHARED_FINISH])
        self.assertFalse(landing_rules(ranking))
        self.assertFalse(apply_movement_rules(
            ranking, MoveRuleEdit("finish", "board", SHARED_FINISH, create=True)).ok)

    def test_workspace_shortcuts_and_ranking_survive_save_and_are_undoable(self):
        project = self.applied(apply_movement_rules(
            landing_project(), MoveRuleEdit("landing", "board", GOOD, create=True)))
        window = RulesWindow()
        self.addCleanup(window.close)
        self.addCleanup(window._mark_clean)
        window._adopt_agent(project)
        self.assertEqual(window.landing_editor_button.text(), "落点碰撞…")
        self.assertEqual(window.finish_order_editor_button.text(), "终点与排名…")
        self.assertIs(window.landing_editor_button.parentWidget(), window.movement_editor_button.parentWidget())
        self.assertIs(window.finish_order_editor_button.parentWidget(), window.movement_editor_button.parentWidget())

        def collision(editor):
            self.assertEqual(editor.tabs.tabText(editor.tabs.currentIndex()), "落点处理")
            editor.reject()
            return editor.result()

        with patch.object(MovementDialog, "exec", new=collision):
            window.landing_editor_button.click()

        def set_end(group, endpoint):
            group.finish.setCurrentIndex(group.finish.findData(endpoint))
            group.accept()
            self.assertEqual(group.result(), QDialog.DialogCode.Accepted, group.notice.text())
            return group.result()

        def configure(form, *, cancel=False):
            form.resize(430, 390)
            form.show()
            self.app.processEvents()
            self.assertLessEqual(form.width(), 430)
            self.assertLessEqual(form.height(), 390)
            self.assertTrue(form.copy_groups.isEnabled())
            form.copy_groups.click()
            self.assertIn("待选终点", form.groups.list.item(0).text())
            form.confirm.click()
            self.assertNotEqual(form.result(), QDialog.DialogCode.Accepted)
            self.assertIn("选择这张地图上的终点", form.notice.text())
            for index, endpoint in enumerate(("two", "start")):
                form.groups.list.setCurrentRow(index)
                with patch.object(FinishGroupDialog, "exec", new=lambda group: set_end(group, endpoint)):
                    form.groups.change.click()
            form.rank_last.click()
            if cancel:
                form.reject()
            else:
                form.confirm.click()
                self.assertEqual(form.result(), QDialog.DialogCode.Accepted, form.notice.text())
            return form.result()

        def ranking(editor, *, cancel=False):
            self.assertEqual(editor.tabs.tabText(editor.tabs.currentIndex()), "终点与排名")
            with patch.object(FinishOrderDialog, "exec", new=lambda form: configure(form, cancel=cancel)):
                editor.actions["finish"][0].click()
            if cancel:
                self.assertFalse(finish_orders(editor.draft))
                editor.reject()
            else:
                self.assertIn("自动登记末名", editor.lists["finish"].item(0).text())
                self.assertIs(window.applied, project)
                editor.confirm.click()
                self.assertTrue(editor.changed, editor.status.text())
            return editor.result()

        with patch.object(MovementDialog, "exec", new=lambda editor: ranking(editor, cancel=True)):
            window.finish_order_editor_button.click()
        self.assertEqual(window.applied, project)
        with patch.object(MovementDialog, "exec", new=ranking):
            go_to(window, "终点与排名")

        expected = {**SHARED_FINISH, "rankLast": True, "groups": [
            {**SHARED_FINISH["groups"][0], "locationId": "two"},
            {**SHARED_FINISH["groups"][1], "locationId": "start"},
        ]}
        self.assertEqual(finish_orders(window.applied), [expected])
        self.assertEqual(landing_rules(window.applied), [GOOD])
        window.undo_button.click()
        self.assertEqual(window.applied, project)
        window.redo_button.click()
        with TemporaryDirectory() as directory:
            path = Path(directory) / "排名.json"
            self.assertTrue(window._save_to(path))
            self.assertTrue(window.open_project(path))
            self.assertEqual(finish_orders(window.applied), [expected])
            reopened = FinishOrderDialog(window.applied, expected)
            self.addCleanup(reopened.close)
            self.assertTrue(reopened.rank_last.isChecked())
            self.assertEqual(reopened.groups.rows, expected["groups"])

        editor = MovementDialog(window.applied, section="finish")
        self.addCleanup(editor.close)
        editor.actions["finish"][2].click()
        editor.accept()
        self.assertTrue(editor.changed, editor.status.text())
        self.assertFalse(finish_orders(editor.project))
        self.assertEqual(landing_rules(editor.project), [GOOD])

    def test_start_placements_can_supply_ranking_groups_without_collision_rules(self):
        form = FinishOrderDialog(landing_project())
        self.addCleanup(form.close)
        self.assertFalse(form.copy_groups.isEnabled())
        form.start_groups.click()
        self.assertEqual(form.groups.rows, [
            {"id": "R_two", "pieces": ["red"], "locationId": None},
            {"id": "H", "pieces": ["blue", "spare"], "locationId": None},
        ])
        form.start_groups.click()
        self.assertEqual(len(form.groups.rows), 2)
        movement = MovementCallForm(landing_project())
        self.addCleanup(movement.close)
        self.assertIn("落点碰撞", movement.task_help.text())
        self.assertIn("终点与排名", movement.task_help.text())
