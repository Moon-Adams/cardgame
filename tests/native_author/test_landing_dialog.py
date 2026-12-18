"""Landing rules in the movement editor, including draft adoption and reopening."""

from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QDialog

from native_author.landing_dialog import LandingGroupDialog, LandingRuleDialog
from native_author.movement_dialog import MovementDialog, show_movement_editor
from native_author.movement_rules import MoveRuleEdit, apply_movement_rules, landing_rules
from native_author.rules_window import RulesWindow
from tests.native_author.test_movement_dialog import movement_project, route


def landing_project():
    project = movement_project()
    setup = project["document"]["initialSetup"]
    setup["placements"] = [
        {**row, "region": "R_two"} if row["member"] == "red" else row for row in setup["placements"]
    ]
    setup["materials"].append({"id": "spare", "definitionId": "pawn-template"})
    setup["placements"].append({"member": "spare", "region": "H"})
    path = route()
    path["pieces"].append("spare")
    result = apply_movement_rules(project, MoveRuleEdit("routes", "board", path, create=True))
    if not result.ok:
        raise AssertionError(result.diagnostics)
    return result.package


def group(name, home, *pieces):
    return {"id": name, "homeRegion": home, "pieces": list(pieces)}


GOOD = {
    "version": "landing/1", "mapId": "board", "locations": ["one"],
    "groups": [group("red", "R_two", "red"), group("blue", "H", "blue")],
}


class LandingDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_rejects_incomplete_groups_wrong_home_and_duplicate_map_or_piece(self):
        project = landing_project()
        original = deepcopy(project)
        for bad in (
            {**GOOD, "locations": []},
            {**GOOD, "locations": ["unknown"]},
            {**GOOD, "groups": GOOD["groups"][:1]},
            {**GOOD, "groups": [GOOD["groups"][0], group("blue", "H")]},
            {**GOOD, "groups": [GOOD["groups"][0], group("blue", "R_one", "blue")]},
            {**GOOD, "groups": [GOOD["groups"][0], group("blue", "H", "red")]},
            {**GOOD, "groups": [GOOD["groups"][0], group("blue", "H", "unknown")]},
        ):
            with self.subTest(value=bad):
                refused = apply_movement_rules(project, MoveRuleEdit("landing", "board", bad, create=True))
                self.assertFalse(refused.ok)
        self.assertEqual(project, original)
        result = apply_movement_rules(project, MoveRuleEdit("landing", "board", GOOD, create=True))
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(landing_rules(result.package), [GOOD])
        self.assertFalse(apply_movement_rules(
            result.package, MoveRuleEdit("landing", "board", GOOD, create=True)).ok)
        self.assertFalse(apply_movement_rules(
            result.package, MoveRuleEdit("routes", "board", None)).ok)

    def test_click_through_suggestions_review_cancel_save_reopen_and_remove(self):
        project = landing_project()
        window = RulesWindow()
        self.addCleanup(window.close)
        self.addCleanup(window._mark_clean)
        window._adopt_agent(project)

        def check(widget, key, enabled=True):
            for index in range(widget.count()):
                item = widget.item(index)
                if item.data(Qt.ItemDataRole.UserRole) == key:
                    item.setCheckState(Qt.CheckState.Checked if enabled else Qt.CheckState.Unchecked)
                    return
            self.fail(f"Missing option: {key}")

        def edit_group(form):
            self.assertEqual(form.name.text(), "H")
            self.assertEqual(form.home.currentData(), "H")
            self.assertEqual(form.home.findData("R_one"), -1)
            check(form.pieces, "spare", enabled=False)
            form.accept()
            self.assertEqual(form.result(), QDialog.DialogCode.Accepted, form.notice.text())
            return form.result()

        def choose_rule(form):
            form.resize(430, 390)
            form.show()
            self.app.processEvents()
            self.assertLessEqual(form.width(), 430)
            self.assertLessEqual(form.height(), 390)
            self.assertEqual(form.map.currentData(), "board")
            check(form.locations, "one")
            form.suggest.click()
            self.assertEqual(form.groups.rows, [group("R_two", "R_two", "red"), group("H", "H", "blue", "spare")])
            form.suggest.click()
            self.assertEqual(len(form.groups.rows), 2)
            form.groups.list.setCurrentRow(1)
            with patch.object(LandingGroupDialog, "exec", new=edit_group):
                form.groups.change.click()
            self.assertEqual(form.groups.rows[1], group("H", "H", "blue"))
            form.confirm.click()
            self.assertEqual(form.result(), QDialog.DialogCode.Accepted, form.notice.text())
            return form.result()

        def configure(editor, *, cancel):
            editor.tabs.setCurrentIndex(2)
            self.assertEqual(editor.tabs.tabText(2), "落点处理")
            self.assertTrue(editor.actions["landing"][0].isEnabled())
            with patch.object(LandingRuleDialog, "exec", new=choose_rule):
                editor.actions["landing"][0].click()
            self.assertIn("board · 1 个普通格 · 2 组棋子", editor.lists["landing"].item(0).text())
            self.assertIs(window.applied, project)
            if cancel:
                editor.reject()
            else:
                editor.confirm.click()
                self.assertTrue(editor.changed, editor.status.text())
            return editor.result()

        with patch.object(MovementDialog, "exec", new=lambda editor: configure(editor, cancel=True)):
            self.assertFalse(show_movement_editor(window))
        self.assertFalse(landing_rules(window.applied))
        with patch.object(MovementDialog, "exec", new=lambda editor: configure(editor, cancel=False)):
            self.assertTrue(show_movement_editor(window))
        applied = window.applied
        expected = {**GOOD, "groups": [group("R_two", "R_two", "red"), group("H", "H", "blue")]}
        self.assertEqual(landing_rules(applied), [expected])
        window.undo_button.click()
        self.assertEqual(window.applied, project)
        window.redo_button.click()
        self.assertEqual(window.applied, applied)
        with TemporaryDirectory() as directory:
            path = Path(directory) / "落点规则.json"
            self.assertTrue(window._save_to(path))
            self.assertTrue(window.open_project(path))
            self.assertEqual(landing_rules(window.applied), [expected])
            reloaded = LandingRuleDialog(window.applied, expected)
            self.addCleanup(reloaded.close)
            self.assertEqual(reloaded.groups.rows, expected["groups"])
            self.assertEqual(reloaded.locations.item(1).checkState(), Qt.CheckState.Checked)

        editor = MovementDialog(window.applied)
        self.addCleanup(editor.close)
        self.assertFalse(editor.actions["landing"][0].isEnabled())
        editor.actions["landing"][2].click()
        self.assertFalse(landing_rules(editor.draft))
        self.assertEqual(landing_rules(window.applied), [expected])
        editor.accept()
        self.assertTrue(editor.changed, editor.status.text())
        self.assertNotIn("landingRules", editor.project["document"]["initialSetup"])
