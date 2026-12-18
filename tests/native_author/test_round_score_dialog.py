"""E08a Qt author transactions and inspection of real committed round scores."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PySide6.QtCore import QTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog

from native_author.round_score_dialog import (
    RoundScoreEditorDialog, RoundScoreInspectorDialog, ScoreRuleForm,
    show_round_score_editor, show_round_score_inspector,
)
from native_author.round_score_rules import ScoreRuleEdit, apply_score_rule, score_rules
from native_author.rules_window import RulesWindow


_SCORING = Path(__file__).resolve().parents[2] / "reports/codex/initial-demo/lg1/scoring"


def _project():
    return json.loads((_SCORING / "两轮积分.json").read_bytes())


class RoundScoreRuleTests(unittest.TestCase):
    def test_rejects_wrong_stage_duplicate_terms_incompatible_unit_and_foreign_id(self):
        project = _project()
        before = deepcopy(project)
        rule = score_rules(before)[0]
        for changes in (
            {"placement": dict(rule["placement"], segment="payment")},
            {"terms": [rule["terms"][0], rule["terms"][0]]},
            {"unit": "coin"},
        ):
            with self.subTest(changes=changes):
                self.assertFalse(apply_score_rule(project, ScoreRuleEdit(rule["id"], {**rule, **changes})).ok)
        field_id = "p1.points"
        self.assertFalse(apply_score_rule(project, ScoreRuleEdit(field_id, None)).ok)
        self.assertEqual(project, before)


class QtRoundScoreTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def click(self, button):
        self.assertTrue(button.isEnabled(), button.text())
        QTest.mouseClick(button, Qt.MouseButton.LeftButton)
        self.app.processEvents()

    def select(self, combo, value):
        index = next((i for i in range(combo.count()) if combo.itemData(i) == value), -1)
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

    def window(self, path=None):
        window = RulesWindow(path) if path else RulesWindow()
        window.show()
        self.app.processEvents()
        self.addCleanup(window.close)
        self.addCleanup(window._mark_clean)
        return window

    def test_create_repair_undo_save_reopen_and_read_two_real_rounds(self):
        project = _project()
        rule = project["document"]["queries"].pop()
        window = self.window()
        window._adopt_agent(project)
        window._mark_clean()

        def configure(editor):
            def create(form):
                form.resize(450, 400)
                self.app.processEvents()
                self.assertLessEqual(form.width(), 450)
                form.identifier.setText("tablePoints")
                self.select(form.flow, "settlement")
                self.select(form.event, "postPoints")
                self.select(form.field, ("points", "point"))
                form.minimum.setText("-20")
                form.maximum.setText("20")
                first = form.terms[0]
                first.identifier.setText("game")
                self.select(first.source, ("frozenScoring", "gamePoints"))
                self.click(form.add_term_button)
                second = form.terms[1]
                second.identifier.setText("penalty")
                self.select(second.source, ("frozenScoring", "penalties"))
                second.weight.setText("0.5")
                self.click(form.confirm)
                self.assertIn("整数", form.status.text())
                self.assertTrue(form.isVisible())
                self.assertEqual(form.project, project)
                self.assertEqual(second.identifier.text(), "penalty")
                second.weight.setText("-1")
                self.select(second.audience, "self")
                for picker in form.metrics.values():
                    self.select(picker, "public")
                self.click(form.confirm)
                self.assertEqual(form.result(), QDialog.DialogCode.Accepted, form.status.text())

            self.modal(editor.add.click, ScoreRuleForm, create)
            self.click(editor.confirm)

        self.assertTrue(self.modal(lambda: show_round_score_editor(window), RoundScoreEditorDialog, configure))
        self.assertEqual(score_rules(window.applied), (rule,))
        self.assertEqual(window.applied["document"]["invocations"], project["document"]["invocations"])
        window.undo_button.click()
        self.assertEqual(window.applied, project)
        window.redo_button.click()
        self.assertEqual(score_rules(window.applied), (rule,))

        with TemporaryDirectory() as folder:
            path = Path(folder) / "两轮积分.json"
            self.assertTrue(window._save_to(path))
            reopened = self.window(str(path))
            self.assertEqual(score_rules(reopened.applied), (rule,))
            self.assertFalse(show_round_score_inspector(reopened))
            reopened.debug_flow_box.setCurrentText("settlement")
            reopened.debug_event_box.setCurrentText("postPoints")
            # Queue the same saved event twice in the real compiler and scheduler.
            with patch.object(reopened, "_selected_entries", return_value=[{"eventId": "postPoints"}] * 2):
                self.assertTrue(reopened.run_debug_start(), reopened.status_label.text())
            control = reopened._debug_session

            def inspect(dialog):
                self.assertIn("还没有", dialog.status.text())
                result = control.manager.schedule_command(control.session_id, control.next_command_id(), "run")
                self.assertTrue(result["ok"], result)
                dialog.refresh()
                self.assertEqual(dialog.record_picker.count(), 2)
                self.assertIn("第 2 轮", dialog.record_picker.currentText())
                self.assertEqual([dialog.scores.item(i, 3).text() for i in range(4)], ["3"] * 4)
                dialog.record_picker.setCurrentIndex(1)
                self.assertEqual([dialog.scores.item(i, 4).text() for i in range(4)], ["1", "1", "3", "4"])
                dialog.scores.setCurrentCell(3, 0)
                self.assertIn("frozenScoring → penalties", dialog.sources.item(1, 0).text())
                self.assertEqual(dialog.sources.item(1, 2).text(), "-1")
                basis = dialog.sources.item(1, 3)
                self.assertEqual(len(basis.text()), 11)
                self.assertEqual(len(basis.toolTip()), 64)

            self.assertTrue(self.modal(lambda: show_round_score_inspector(reopened), RoundScoreInspectorDialog, inspect))

