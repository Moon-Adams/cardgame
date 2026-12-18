"""Multiplayer input configuration and live Qt interactions on a compiled flow."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PySide6.QtCore import QTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog

from native_author.debug_session import DebugSession
from native_author.input_dialog import InputEditorDialog, InputInspectorDialog, InputRuleForm, show_input_editor
from native_author.input_rules import InputRuleEdit, apply_input_rule
from native_author.rules_document import empty_rules_project
from native_author.rules_window import RulesWindow
from tests.rules_v1.runtime.test_input_collection import open_round, project


class InputRuleTests(unittest.TestCase):
    def test_edit_validation_and_legacy_row_are_transactional(self):
        doc = project()
        flow = doc["flows"][0]
        flow["inputRounds"].append({"id": "old", "stateId": "finish",
                                    "mode": "all", "participantRefs": ["p1"]})
        before = empty_rules_project(doc)
        original = deepcopy(before)
        row = flow["inputRounds"][0]
        for invalid in (dict(row, stateId="finish"), dict(row, participantRefs=["p1", "secret"]),
                        dict(row, collection={**row["collection"], "required": 4})):
            self.assertFalse(apply_input_rule(before, InputRuleEdit("turn", "vote", invalid)).ok)
        result = apply_input_rule(before, InputRuleEdit("turn", "vote", None))
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(result.package["document"]["flows"][0]["inputRounds"], [flow["inputRounds"][1]])
        self.assertEqual(before, original)


class QtInputTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def click(self, button):
        self.assertTrue(button.isEnabled(), button.text())
        QTest.mouseClick(button, Qt.MouseButton.LeftButton)
        self.app.processEvents()

    def show(self, dialog):
        dialog.resize(440, 390)
        dialog.show()
        self.app.processEvents()
        self.addCleanup(dialog.close)
        return dialog

    def select(self, combo, value):
        index = combo.findData(value)
        self.assertGreaterEqual(index, 0, value)
        combo.setCurrentIndex(index)
        self.app.processEvents()

    def test_author_form_and_window_history_save_reopen(self):
        doc = project()
        doc["flows"][0].pop("inputRounds")
        before = empty_rules_project(doc)
        window = self.show(RulesWindow())
        window._adopt_agent(before)
        window._mark_clean()
        errors = []

        def fill():
            dialog = self.app.activeModalWidget()
            try:
                self.assertIsInstance(dialog, InputEditorDialog)
                form = self.show(InputRuleForm(dialog.project, parent=dialog))
                self.select(form.flow, "turn")
                self.select(form.state, "choose")
                form.identifier.setText("vote")
                form.field.setText("choice")
                for i in range(form.players.count()):
                    form.players.item(i).setCheckState(Qt.CheckState.Checked)
                self.select(form.mode, "fixed-count")
                form.required.setText("2")
                self.select(form.kind, "allocation")
                self.select(form.region, "board")
                form.total.setText("6")
                self.select(form.default_type, "empty")
                self.select(form.exits["onMissing"], "finish")
                form.replace.setChecked(True)
                form.withdraw.setChecked(True)
                self.click(form.confirm)
                self.assertEqual(form.result(), QDialog.DialogCode.Accepted, form.status.text())
                dialog.project = form.project
                dialog.refresh()
                self.click(dialog.confirm)
            except Exception as error:
                errors.append(error)
                dialog.reject()

        QTimer.singleShot(0, fill)
        applied = show_input_editor(window)
        if errors:
            raise errors[0]
        self.assertTrue(applied)
        authored = deepcopy(window.applied)
        row = authored["document"]["flows"][0]["inputRounds"][0]
        self.assertEqual(row["participantRefs"], ["p1", "p2", "p3"])
        self.assertEqual(row["collection"], {
            "version": "input-collection/1", "kind": "allocation", "field": "choice",
            "allowReplace": True, "allowWithdraw": True, "regionId": "board",
            "total": 6, "required": 2, "default": None, "onMissing": "finish",
        })
        window.undo_button.click()
        self.assertEqual(window.applied, before)
        window.redo_button.click()
        self.assertEqual(window.applied, authored)
        with TemporaryDirectory() as folder:
            path = Path(folder) / "轮次.json"
            self.assertTrue(window._save_to(path))
            reopened = RulesWindow(str(path))
            self.addCleanup(reopened.deleteLater)
            self.assertEqual(reopened.applied["document"]["flows"][0]["inputRounds"], [row])

    def open_inspector(self, doc):
        runtime, _, manager, live = open_round(doc)
        window = RulesWindow()
        self.addCleanup(window.deleteLater)
        control = DebugSession(manager, live.session_id, generation=window._debug_generation())
        window._debug_session = control
        return self.show(InputInspectorDialog(window, control)), runtime, manager

    def test_lock_record_and_retry_after_lost_submit_acknowledgement(self):
        dialog, runtime, manager = self.open_inspector(project(default=7))
        self.assertFalse(dialog.submit_button.isEnabled())
        self.select(dialog.player, "p1")
        native_command = manager.input_command
        sent = []

        def lose_reply(session_id, command_id, op, args):
            result = native_command(session_id, command_id, op, args)
            if op == "submit":
                sent.append(command_id)
                if len(sent) == 1:
                    raise OSError("test lost acknowledgement")
            return result

        dialog.integer.setText("1")
        with patch.object(manager, "input_command", side_effect=lose_reply):
            self.click(dialog.submit_button)
            self.assertTrue(dialog.retry_button.isVisible())
            self.assertFalse(dialog.submit_button.isEnabled())
            self.click(dialog.retry_button)
        self.assertEqual(sent, [sent[0], sent[0]])
        self.assertEqual(dialog.snapshot["order"], ["p1"])
        dialog.integer.setText("2")
        self.click(dialog.submit_button)
        self.assertEqual(dialog.snapshot["order"], ["p1"])
        self.select(dialog.player, "p2")
        self.assertEqual(dialog.integer.text(), "")
        dialog.integer.setText("3")
        self.click(dialog.submit_button)
        self.select(dialog.player, "p1")
        self.click(dialog.withdraw_button)
        dialog.integer.setText("4")
        self.click(dialog.submit_button)
        self.click(dialog.lock_button)
        self.assertFalse(dialog.submit_button.isEnabled())
        self.assertFalse(dialog.withdraw_button.isEnabled())
        record = json.loads(dialog.history.toPlainText())[-1]
        self.assertEqual(record["order"], ["p2", "p1"])
        self.assertEqual(runtime.locked_snapshot("turn"),
                         {"p1": {"choice": 4}, "p2": {"choice": 3}, "p3": {"choice": 7}})

    def test_pattern_options_come_from_selected_seat_and_main_explanation_is_locked(self):
        doc = project("pattern", "first", dictionary={"id": "ladder", "version": "4"})
        dialog, runtime, _ = self.open_inspector(doc)
        runtime.visibility = lambda player, ref: (player != "p2" or ref != "high")
        self.assertEqual(dialog.candidates.count(), 0)
        self.select(dialog.player, "p2")
        self.assertNotIn("high", [dialog.candidates.item(i).text() for i in range(dialog.candidates.count())])
        self.select(dialog.player, "p1")
        for i in range(dialog.candidates.count()):
            item = dialog.candidates.item(i)
            item.setSelected(item.text() in ("high", "low", "next"))
        self.click(dialog.explain_button)
        self.assertEqual(dialog.explanation.count(), 3, dialog.status.text())
        self.assertFalse(dialog.submit_button.isEnabled())
        dialog.explanation.setCurrentIndex(2)
        explanation_id = dialog.explanation.currentData()
        self.click(dialog.submit_button)
        self.click(dialog.lock_button)
        self.assertEqual(runtime.input_history[-1]["values"]["p1"]["choice"]["explanationId"], explanation_id)


    def test_allocation_uses_each_current_candidate_and_zero_fills_blank_choices(self):
        dialog, runtime, _ = self.open_inspector(project("allocation", "first", total=6))
        self.select(dialog.player, "p1")
        self.assertEqual(set(dialog.amounts), set(dialog.snapshot["choices"]))
        dialog.amounts["high"].setText("5")
        self.click(dialog.submit_button)
        self.assertIn("须为 6", dialog.status.text())
        self.assertEqual(dialog.snapshot["order"], [])
        dialog.amounts["high"].setText("6")
        self.click(dialog.submit_button)
        self.click(dialog.lock_button)
        self.assertEqual(runtime.locked_snapshot("turn")["p1"]["choice"]["high"], 6)
        self.assertEqual(runtime.locked_snapshot("turn")["p1"]["choice"]["low"], 0)

    def test_permutation_submits_displayed_order_and_rejects_stale_seat_snapshot(self):
        dialog, runtime, manager = self.open_inspector(project("permutation", "all"))
        self.select(dialog.player, "p1")
        original = dialog.snapshot["choices"]
        dialog.candidates.setCurrentRow(1)
        dialog.move_choice(-1)
        other = manager.input_command(dialog.control.session_id, "other-seat", "submit",
                                      {"player": "p2", "roundId": dialog.snapshot["roundId"],
                                       "generation": dialog.snapshot["generation"], "value": original})
        self.assertTrue(other["ok"], other)
        self.click(dialog.submit_button)
        self.assertIn("请刷新", dialog.status.text())
        self.assertEqual(dialog.snapshot["order"], ["p2"])
        self.click(dialog.submit_button)
        self.assertEqual(runtime.input_round.responses["p1"]["choice"], [original[1], original[0], *original[2:]])


    def test_pattern_form_requires_a_separate_comparison_region(self):
        doc = project("pattern", "first", dictionary={"id": "ladder", "version": "4"})
        initial_region = next(row for row in doc["definitions"] if row["id"] == "board")
        doc["definitions"].append({**deepcopy(initial_region), "id": "table"})
        original = doc["flows"][0]["inputRounds"][0]
        form = self.show(InputRuleForm(empty_rules_project(doc), "turn", original))
        self.select(form.table_region, "board")
        self.click(form.confirm)
        self.assertTrue(form.isVisible())
        self.assertIn("须与候选区域不同", form.status.text())
        self.select(form.table_region, "table")
        self.click(form.confirm)
        self.assertEqual(form.result(), QDialog.DialogCode.Accepted, form.status.text())
        row = form.project["document"]["flows"][0]["inputRounds"][0]
        self.assertEqual(row["collection"]["tableRegionId"], "table")
        self.assertEqual(row["collection"]["dictionary"], {"id": "ladder", "version": "4"})

