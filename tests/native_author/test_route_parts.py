"""E10b independent route and arrival authoring in the saved branch sample."""

from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PySide6.QtCore import QTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog

from native_author.branch_dialog import BranchPathDialog, BranchRuleDialog, show_branch_editor
from native_author.branch_rules import BranchEdit, apply_branch_rules, branch_rules
from native_author.rules_document import read_rules_project, save_rules_project
from native_author.rules_window import RulesWindow
from region_event_session import RegionEventSessionManager
from rules_v1.runtime.host_fields import read_field
from rules_v1.runtime.region_commit import ResumeMatch


SAMPLE = Path(__file__).resolve().parents[2] / "reports/codex/initial-demo/lg1/branch/分叉走棋.json"


def sample():
    result = read_rules_project(SAMPLE.read_text(encoding="utf-8"))
    assert result.ok, result.diagnostics
    return result.package


class RoutePartsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def select(self, combo, value):
        index = combo.findData(value)
        self.assertGreaterEqual(index, 0, value)
        combo.setCurrentIndex(index)

    def click(self, button):
        self.assertTrue(button.isEnabled(), button.text())
        QTest.mouseClick(button, Qt.MouseButton.LeftButton)

    def modal(self, opener, kind, interact):
        failures = []

        def run():
            dialog = self.app.activeModalWidget()
            try:
                self.assertIsInstance(dialog, kind)
                interact(dialog)
            except Exception as error:
                failures.append(error)
            finally:
                if isinstance(dialog, QDialog) and dialog.isVisible():
                    dialog.reject()

        QTimer.singleShot(0, run)
        result = opener()
        if failures:
            raise failures[0]
        return result

    def window(self, project):
        window = RulesWindow()
        self.addCleanup(window.deleteLater)
        window._adopt_agent(project)
        window._mark_clean()
        return window

    def reopen(self, project, workspace):
        path = Path(workspace) / "分叉走棋.json"
        saved = save_rules_project(project, path)
        self.assertTrue(saved.ok, saved.diagnostics)
        result = read_rules_project(path.read_text(encoding="utf-8"))
        self.assertTrue(result.ok, result.diagnostics)
        return result.package

    def match(self, project, resume=None):
        manager = RegionEventSessionManager()
        opened = manager.open({"package": project["document"], "planSource": "author",
                               "entries": [{"eventId": "move"}]}, resume_path=resume)
        self.assertTrue(opened["ok"], opened)
        return manager, manager.sessions[opened["sessionId"]]

    def test_path_editor_and_real_finish_without_owner_or_player_fields(self):
        project = sample()
        setup = project["document"]["initialSetup"]
        legacy = setup.pop("branchRules")[0]
        setup.pop("tableSetup")
        project["document"].pop("queries")
        window = self.window(project)
        self.assertFalse(show_branch_editor(window, "arrival"))

        def configure(form):
            self.assertFalse(form.field.isVisible())
            form.identifier.setText("fork")
            self.select(form.action, "roll")
            self.select(form.start, "A")
            self.select(form.finish, "C")

            for path_id, location in (("left", "B"), ("right", "X")):
                def add_path(path):
                    path.identifier.setText(path_id)
                    with patch("native_author.branch_dialog.QInputDialog.getItem", return_value=(location, True)):
                        self.click(path.locations_list.add)
                    self.click(path.buttons.button(path.buttons.StandardButton.Ok))
                    self.assertEqual(path.result(), QDialog.DialogCode.Accepted, path.notice.text())

                self.modal(lambda: self.click(form.paths.add), BranchPathDialog, add_path)
            self.select(form.selected, "right")
            form.limit.setValue(10)
            self.click(form.confirm)
            self.assertEqual(form.result(), QDialog.DialogCode.Accepted, form.notice.text())

        self.assertTrue(self.modal(lambda: show_branch_editor(window, "path"), BranchRuleDialog, configure))
        legacy.pop("finishField")
        expected = {**legacy, "routeOptionsVersion": 2, "pathId": "right"}
        self.assertEqual(branch_rules(window.applied), (expected,))
        self.click(window.undo_button)
        self.assertEqual(window.applied, project)
        self.click(window.redo_button)
        with TemporaryDirectory() as workspace:
            reopened = self.reopen(window.applied, workspace)
            self.assertEqual(branch_rules(reopened), (expected,))
            manager, session = self.match(reopened)
            self.assertTrue(manager.schedule_command(session.session_id, "go", "run")["ok"])
            self.assertEqual(session.runtime.state.placements["blue"].region_id, "alternate")
            receipt = manager.advance_movement(session.session_id, "next", "blue")
            self.assertTrue(receipt["ok"], receipt)
            board = session.runtime.state
            self.assertEqual(board.placements["blue"].region_id, "finish")
            self.assertEqual(board.placements["red"].region_id, "start")
            self.assertFalse(board.host_history)
            self.assertFalse(board.movement_data.get("branchFinishes"))
            self.assertEqual([row["locationId"] for row in board.movement_data["records"]
                              if row["operation"] == "step"], ["X", "C"])
            self.assertEqual(board.movement_data["records"][-1]["operation"], "finish")

    def test_arrival_editor_selected_field_signed_increment_and_resume(self):
        project = sample()
        legacy, = branch_rules(project)
        fields = project["document"]["queries"]
        fields.append({**fields[0], "id": "p1Supply", "field": "supply", "default": 3})
        window = self.window(project)

        def configure(form):
            self.assertFalse(form.paths.isVisible())
            self.assertEqual(form.delta.text(), "1")
            self.select(form.field, "supply")
            form.delta.setText("bad")
            self.click(form.confirm)
            self.assertIn("整数增减值", form.notice.text())
            self.assertEqual(window.applied, project)
            form.delta.setText("-2")
            self.click(form.confirm)
            self.assertEqual(form.result(), QDialog.DialogCode.Accepted, form.notice.text())

        with patch("native_author.branch_dialog.QInputDialog.getItem", return_value=("编辑 fork · roll", True)):
            self.assertTrue(self.modal(lambda: show_branch_editor(window, "arrival"), BranchRuleDialog, configure))
        expected = {**legacy, "routeOptionsVersion": 2, "finishField": "supply", "finishDelta": -2}
        self.assertEqual(branch_rules(window.applied), (expected,))
        with TemporaryDirectory() as workspace:
            reopened = self.reopen(window.applied, workspace)
            self.assertEqual(branch_rules(reopened), (expected,))
            manager, session = self.match(reopened)
            self.assertTrue(manager.schedule_command(session.session_id, "go", "run")["ok"])
            board = session.runtime.state
            self.assertEqual(board.placements["blue"].region_id, "middle")
            self.assertEqual(board.region("middle").balances["credit"], 2)
            self.assertEqual(read_field(session.runtime, "p1Supply"), 3)
            database = Path(workspace) / "route.sqlite"
            manager.save_match(session.session_id, database)
            resumed, session = self.match(reopened, ResumeMatch(database))
            receipt = resumed.advance_movement(session.session_id, "land", "blue")
            self.assertTrue(receipt["ok"], receipt)
            self.assertEqual(resumed.advance_movement(session.session_id, "land", "blue"), receipt)
            _, saved = self.match(reopened, ResumeMatch(database))
            self.assertEqual(saved.runtime.state.placements["blue"].region_id, "finish")
            self.assertEqual(read_field(saved.runtime, "p1Supply"), 1)
            self.assertEqual(read_field(saved.runtime, "p1Finishes"), 0)
            self.assertEqual(read_field(saved.runtime, "p2Finishes"), 0)
            self.assertEqual(len(saved.runtime.state.host_history), 1)

        def disable_arrival(form):
            self.select(form.field, None)
            self.assertFalse(form.delta.isEnabled())
            self.click(form.confirm)
            self.assertEqual(form.result(), QDialog.DialogCode.Accepted, form.notice.text())

        with patch("native_author.branch_dialog.QInputDialog.getItem", return_value=("编辑 fork · roll", True)):
            self.assertTrue(self.modal(lambda: show_branch_editor(window, "arrival"),
                                       BranchRuleDialog, disable_arrival))
        expected.pop("finishDelta")
        expected.pop("finishField")
        self.assertEqual(branch_rules(window.applied), (expected,))

    def test_extension_validates_version_and_requires_field_and_delta_together(self):
        project = sample()
        original = deepcopy(project)
        legacy, = branch_rules(project)
        route = {key: value for key, value in legacy.items() if key != "finishField"}
        for extra, path in (
            ({"routeOptionsVersion": 2.0}, "/routeOptionsVersion"),
            ({"routeOptionsVersion": 3}, "/routeOptionsVersion"),
            ({"routeOptionsVersion": 2, "finishDelta": 2}, "/branchRules/0"),
            ({"routeOptionsVersion": 2, "finishField": "finishes"}, "/branchRules/0"),
            ({"routeOptionsVersion": 2, "finishField": "finishes", "finishDelta": False}, "/finishDelta"),
            ({"routeOptionsVersion": 2, "finishField": "finishes", "finishDelta": 2 ** 53}, "/finishDelta"),
            ({"routeOptionsVersion": 2, "finishField": "outside", "finishDelta": 2}, "/finishField"),
        ):
            with self.subTest(extra=extra):
                result = apply_branch_rules(project, BranchEdit("fork", {**route, **extra}))
                self.assertFalse(result.ok, result.diagnostics)
                self.assertIn(path, str(result.diagnostics[0]))
                self.assertIsNone(result.package)
        self.assertEqual(project, original)
