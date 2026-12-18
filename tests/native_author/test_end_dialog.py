"""E08b native authoring, real terminal failure and same-command replay."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PySide6.QtCore import QTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog

from native_author.end_dialog import (
    EndEditorDialog, EndInspectorDialog, EndRuleForm, show_end_editor, show_end_inspector,
)
from native_author.end_rules import EndRuleEdit, apply_end_rule, end_rules
from native_author.rules_window import RulesWindow
from tests.rules_v1.runtime.test_match_end_work import project


def _draft():
    draft = project()
    rule = draft["document"]["initialSetup"].pop("endRules")[0]
    return draft, rule


class EndRuleTests(unittest.TestCase):
    def test_invalid_bindings_leave_original_and_valid_delete_restores_draft(self):
        draft, rule = _draft()
        before = deepcopy(draft)
        invalid = (
            {"endInvocationId": "pay"},
            {"steps": [dict(rule["steps"][0], alternativeEventId="transfer")]},
            {"steps": [dict(rule["steps"][0], eventId="close")]},
            {"steps": [rule["steps"][0], rule["steps"][0]]},
            {"resultFields": [rule["resultFields"][0]] * 2},
        )
        for changes in invalid:
            with self.subTest(changes=changes):
                result = apply_end_rule(draft, EndRuleEdit(rule["id"], dict(rule, **changes), create=True))
                self.assertFalse(result.ok)
                self.assertEqual(draft, before)
        saved = apply_end_rule(draft, EndRuleEdit(rule["id"], rule, create=True))
        self.assertTrue(saved.ok, saved.diagnostics)
        duplicate = dict(rule, id="alsoEnd")
        self.assertFalse(apply_end_rule(saved.package, EndRuleEdit("alsoEnd", duplicate, create=True)).ok)
        removed = apply_end_rule(saved.package, EndRuleEdit(rule["id"], None))
        self.assertTrue(removed.ok, removed.diagnostics)
        self.assertEqual(removed.package, before)


class QtEndTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def window(self, path=None):
        window = RulesWindow(str(path)) if path else RulesWindow()
        window.show()
        self.app.processEvents()
        self.addCleanup(window.close)
        self.addCleanup(window._mark_clean)
        return window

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
        accepted = opener()
        if errors:
            raise errors[0]
        return accepted

    def test_author_create_undo_save_reopen_and_recover_real_end_work(self):
        draft, rule = _draft()
        window = self.window()
        window._adopt_agent(draft)
        window._mark_clean()

        def configure(editor):
            def fill(form):
                form.resize(450, 400)
                self.app.processEvents()
                self.assertLessEqual(form.width(), 450)
                form.identifier.setText(rule["id"])
                form.reason.setText(rule["reason"])
                self.select(form.invocation, rule["endInvocationId"])
                self.click(form.confirm)
                self.assertIn("步骤", form.status.text())
                self.assertIs(form.project, draft)
                field_ids = {(value["playerId"], value["field"]) for value in rule["resultFields"]}
                for i in range(form.fields.count()):
                    item = form.fields.item(i)
                    if tuple(item.data(Qt.ItemDataRole.UserRole)) in field_ids:
                        item.setCheckState(Qt.CheckState.Checked)
                for value in reversed(rule["steps"]):
                    self.click(form.add_step_button)
                    step = form.steps[-1]
                    step.identifier.setText(value["id"])
                    self.assertEqual(step.event.findData("close"), -1)
                    self.select(step.event, value["eventId"])
                    step.required.setChecked(value["required"])
                    self.select(step.policy, value["onFailure"])
                    if value.get("alternativeEventId"):
                        self.select(step.alternative, value["alternativeEventId"])
                self.click(form.steps[1].up)
                self.click(form.confirm)
                self.assertEqual(form.result(), QDialog.DialogCode.Accepted, form.status.text())

            self.modal(editor.add.click, EndRuleForm, fill)
            self.click(editor.confirm)

        self.assertTrue(self.modal(lambda: show_end_editor(window), EndEditorDialog, configure))
        self.assertEqual(end_rules(window.applied), (rule,))
        window.undo_button.click()
        self.assertEqual(window.applied, draft)
        window.redo_button.click()
        self.assertEqual(end_rules(window.applied), (rule,))

        with TemporaryDirectory() as folder:
            path = Path(folder) / "终局.json"
            self.assertTrue(window._save_to(path))
            reopened = self.window(path)
            self.assertEqual(end_rules(reopened.applied), (rule,))
            self.assertFalse(show_end_inspector(reopened))
            reopened.debug_flow_box.setCurrentText("settlement")
            reopened.debug_event_box.setCurrentText("close")
            with patch.object(reopened, "_selected_entries", return_value=[{"eventId": "close"}] * 2):
                self.assertTrue(reopened.run_debug_start(), reopened.status_label.text())
            control = reopened._debug_session
            manager = control.manager
            live = manager.sessions[control.session_id]

            def fail_and_lose_reply(dialog):
                self.assertIn("没有终局", dialog.summary.text())
                self.assertFalse(dialog.advance.isEnabled())
                result = manager.schedule_command(control.session_id, control.next_command_id(), "run")
                self.assertTrue(result["ok"], result)
                self.assertEqual(live.runtime.state.member_index()["C9"], "D")
                self.assertFalse(live.port.queue.pending)
                dialog.refresh()
                self.assertFalse(dialog.seal.isEnabled())
                actual = manager.end_command

                def lose(session, command, op, args):
                    reply = actual(session, command, op, args)
                    self.assertTrue(reply["ok"], reply)
                    raise OSError("已提交但未收到回执")

                with patch.object(manager, "end_command", side_effect=lose):
                    self.click(dialog.advance)
                self.assertIn("结果未明", dialog.status.text())
                self.assertFalse(dialog.recover.isEnabled())
                self.assertFalse(dialog.refresh_button.isEnabled())
                self.assertEqual(live.runtime.state.ending["steps"][0]["attempts"], 1)
                dialog.accept()

            self.assertTrue(self.modal(lambda: show_end_inspector(reopened), EndInspectorDialog, fail_and_lose_reply))

            def recover_and_seal(dialog):
                dialog.resize(455, 430)
                self.app.processEvents()
                self.assertLessEqual(dialog.width(), 455)
                self.assertIn("结果未明", dialog.status.text())
                with patch.object(manager, "end_command", wraps=manager.end_command) as commands:
                    pending = control._pending_end_command
                    self.click(dialog.retry)
                    commands.assert_any_call(control.session_id, pending.command_id, "advance", {"stepId": "total"})
                self.assertFalse(dialog.advance.isEnabled())
                self.assertIn("失败", dialog.steps.item(0, 3).text())
                self.assertEqual(dialog.steps.item(0, 4).text(), "1")
                self.assertEqual(dialog.recover.text(), "执行替代事件")
                self.assertIn("未完成", dialog.status.text())
                self.assertIn("执行替代事件", dialog.status.text())
                self.assertFalse(dialog.seal.isEnabled())
                self.click(dialog.recover)
                self.assertEqual(dialog.steps.item(0, 3).text(), "已完成")
                self.assertEqual(dialog.steps.item(0, 4).text(), "2")
                self.click(dialog.advance)
                self.assertEqual(dialog.steps.item(1, 3).text(), "已跳过")
                self.assertIn("已跳过", dialog.status.text())
                self.assertEqual(dialog.results.rowCount(), 0)
                self.click(dialog.seal)
                self.assertIn("已封存", dialog.summary.text())
                self.assertEqual([dialog.results.item(i, 2).text() for i in range(4)], ["3", "3", "0", "-6"])
                self.assertFalse(dialog.seal.isEnabled())
                self.assertFalse(dialog.recover.isEnabled())
                self.assertEqual(len(live.runtime.state.score_history), 1)
                self.assertEqual(len(live.runtime.state.host_slots["releases"]), 1)
                self.assertEqual(live.runtime.state.member_index()["C9"], "D")
                dialog.accept()

            self.assertTrue(self.modal(lambda: show_end_inspector(reopened), EndInspectorDialog, recover_and_seal))
