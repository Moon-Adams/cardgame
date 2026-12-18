"""Native comparison forms and the real Qt debug path across a saved match."""

from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from PySide6.QtCore import QTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QDialogButtonBox

from native_author.compare_rule_dialog import CompareEditorDialog, CompareRuleForm
from native_author.compare_rules import CompareRuleEdit, apply_compare_rule
from native_author.event_debug_dialog import EventDebugDialog
from native_author.input_dialog import InputInspectorDialog
from native_author.round_score_dialog import RoundScoreInspectorDialog
from native_author.rules_window import RulesWindow
from tests.rules_v1.runtime.test_compare_rules import FIXTURE


class CompareEditTest(TestCase):
    def test_rejects_wrong_event_tie_and_score_binding_without_touching_original(self):
        project = json.loads(FIXTURE.read_bytes())
        original = deepcopy(project)
        bid, lead, *_others, award = original["document"]["initialSetup"]["compareRules"]
        for row, patch in (
            (bid, {"eventId": "leadResult"}), (bid, {"tie": []}), (bid, {"maxBid": False}),
            (lead, {"multipliers": {"unknown": 2}}), (lead, {"discardRegion": "table"}),
            (award, {"group": "unassigned"}), (award, {"scoreField": "total"}),
        ):
            with self.subTest(patch=patch):
                result = apply_compare_rule(project, CompareRuleEdit(row["id"], {**row, **patch}))
                self.assertFalse(result.ok, result)
                self.assertEqual(project, original)


class QtCompareRulesTest(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def modal(self, button, kind, interact):
        failures = []

        def use_dialog():
            dialog = self.app.activeModalWidget()
            try:
                self.assertIsInstance(dialog, kind)
                interact(dialog)
            except Exception as error:
                failures.append(error)
            finally:
                if isinstance(dialog, QDialog) and dialog.isVisible():
                    dialog.reject()

        QTimer.singleShot(0, use_dialog)
        self.click(button)
        if failures:
            raise failures[0]

    def click(self, button):
        self.assertTrue(button.isEnabled(), button.text())
        self.assertTrue(button.isVisible(), button.text())
        QTest.mouseClick(button, Qt.MouseButton.LeftButton)
        self.app.processEvents()

    def choose(self, box, key):
        index = box.findData(key)
        self.assertGreaterEqual(index, 0, key)
        box.setCurrentIndex(index)
        self.app.processEvents()

    def win(self, path):
        window = RulesWindow(str(path))
        window.show()
        self.app.processEvents()
        self.addCleanup(window.close)
        self.addCleanup(window._mark_clean)
        return window

    def test_edit_undo_save_reopen_and_drive_compare_via_native_widgets(self):
        window = self.win(FIXTURE)

        def edit_rules(dialog):
            def edit_award(form):
                form.resize(440, 380)
                self.app.processEvents()
                self.assertLessEqual(form.width(), 440)
                confirm = form.buttons.button(QDialogButtonBox.StandardButton.Ok)
                form.team_weight.setText("0")
                self.click(confirm)
                self.assertIn("teamWeight", form.notice.text())
                form.team_weight.setText("2")
                self.click(confirm)

            dialog.rows.list.setCurrentRow(dialog.rows.list.count() - 1)
            self.modal(dialog.rows.change, CompareRuleForm, edit_award)
            self.click(dialog.buttons.button(QDialogButtonBox.StandardButton.Ok))

        self.modal(window.compare_award_button, CompareEditorDialog, edit_rules)
        self.assertEqual(window.applied["document"]["initialSetup"]["compareRules"][-1]["teamWeight"], 2)
        window.undo_button.click()
        self.assertEqual(window.applied["document"]["initialSetup"]["compareRules"][-1]["teamWeight"], 1)
        window.redo_button.click()
        with TemporaryDirectory() as directory:
            path = Path(directory) / "原生比牌另存.json"
            self.assertTrue(window._save_to(path), window.status_label.text())
            reopened = self.win(path)
            self.assertEqual(reopened.applied["document"]["initialSetup"]["compareRules"][-1]["teamWeight"], 2)
            reopened.debug_flow_box.setCurrentText("game")
            reopened.debug_event_box.setCurrentText("bidResult")
            self.assertTrue(reopened.run_debug_start(), reopened.status_label.text())
            control = reopened._debug_session
            session = control.manager.sessions[control.session_id]

            def bid():
                dialog = InputInspectorDialog(reopened, control)
                dialog.show()
                self.app.processEvents()
                try:
                    self.click(dialog.open_button)
                    for player, value in (("p1", 2), ("p2", 1), ("p3", 0)):
                        self.choose(dialog.player, player)
                        dialog.integer.setText(str(value))
                        self.click(dialog.submit_button)
                    self.click(dialog.lock_button)
                    self.assertTrue(dialog.snapshot["locked"], dialog.status.text())
                finally:
                    dialog.close()
                    dialog.deleteLater()

            def play(player, members, pattern, count):
                dialog = InputInspectorDialog(reopened, control)
                dialog.show()
                self.app.processEvents()
                try:
                    self.click(dialog.open_button)
                    self.choose(dialog.player, player)
                    for i in range(dialog.candidates.count()):
                        item = dialog.candidates.item(i)
                        if item.text() in members:
                            item.setSelected(True)
                    self.click(dialog.explain_button)
                    self.assertEqual(dialog.explanation.count(), count + 1, dialog.status.text())
                    choice = next(i for i in range(1, dialog.explanation.count())
                                  if dialog.explanation.itemText(i).split(" · ")[0] == pattern)
                    dialog.explanation.setCurrentIndex(choice)
                    self.click(dialog.submit_button)
                    self.click(dialog.lock_button)
                    self.assertTrue(dialog.snapshot["locked"], dialog.status.text())
                finally:
                    dialog.close()
                    dialog.deleteLater()

            def step():
                dialog = EventDebugDialog(reopened)
                dialog.show()
                self.app.processEvents()
                try:
                    self.click(dialog.step_button)
                    self.assertEqual(session.port.trace[-1].segment_status, "segments_completed", dialog.status.text())
                finally:
                    dialog.close()
                    dialog.deleteLater()

            bid()
            step()
            play("p1", {"a8", "a9", "a10"}, "straight", 2)
            step()
            play("p2", {"b9", "b10", "b11"}, "straight", 1)
            step()
            play("p1", {"c12a", "c12b", "c12c", "c12d"}, "bomb", 1)
            step()
            play("p2", {"d13", "d14"}, "rocket", 1)
            step()
            step()
            scores = RoundScoreInspectorDialog(reopened, control)
            try:
                self.assertEqual([scores.scores.item(i, 3).text() for i in range(3)], ["-24", "24", "24"])
            finally:
                scores.deleteLater()

