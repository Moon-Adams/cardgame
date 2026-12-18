"""E10e author edits, reopened Qt configuration and projected real-match commands."""
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
import runpy
from tempfile import TemporaryDirectory
import unittest

from PySide6.QtCore import QTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QPushButton

from native_author.play_action_dialog import PlayActionDialog
from native_author.response_dialog import ResponseInspectorDialog
from native_author.rules_window import RulesWindow
from native_author.wall_dialog import WallEditorDialog, WallRuleForm
from native_author.wall_rules import (
    DrawResponseEdit, apply_draw_response_rule, read_draw_response_rule, wall_rule_ids,
)

_SAMPLES = Path(__file__).resolve().parents[2] / "reports/codex/initial-demo/lg1/wall"
_FIXTURE = runpy.run_path(str(_SAMPLES / "generate.py"))
_RULE = _FIXTURE["RULE"]
_base_project = _FIXTURE["base_project"]
_edit_for = _FIXTURE["edit_for"]


class WallRuleTests(unittest.TestCase):
    def test_invalid_actions_preserve_original(self):
        project = _base_project()
        original = deepcopy(project)
        edit = _edit_for()
        rule = edit.value
        for wrong in (
            replace(rule, draw=replace(rule.draw, source="hand")),
            replace(rule, discard_member="missing"),
            replace(rule, response=dict(rule.response, nextState="nowhere")),
            replace(rule, response=dict(rule.response, childFlowId="main")),
            replace(rule, replacement=replace(rule.replacement, event_id="discardOne")),
        ):
            with self.subTest(wrong=wrong):
                candidate = apply_draw_response_rule(project, replace(edit, value=wrong))
                self.assertFalse(candidate.ok)
                self.assertEqual(project, original)

    def test_generated_calls_reopen_edit_remove_and_preserve_other_calls(self):
        before = _base_project()
        edit = _edit_for()
        result = apply_draw_response_rule(before, edit)
        self.assertTrue(result.ok, result.diagnostics)
        candidate = result.package
        self.assertEqual(wall_rule_ids(candidate), (_RULE,))
        self.assertEqual(read_draw_response_rule(candidate, _RULE), edit.value)
        self.assertFalse(apply_draw_response_rule(candidate, edit).ok)
        altered = apply_draw_response_rule(candidate, replace(_edit_for(True), create=False))
        self.assertTrue(altered.ok, altered.diagnostics)
        self.assertEqual(read_draw_response_rule(altered.package, _RULE), _edit_for(True).value)
        removed = apply_draw_response_rule(altered.package, DrawResponseEdit(_RULE, None))
        self.assertTrue(removed.ok, removed.diagnostics)
        self.assertEqual(removed.package, before)


class WallQtTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def show(self, widget):
        widget.show()
        self.app.processEvents()
        self.addCleanup(widget.close)
        return widget

    def select(self, combo, value):
        index = combo.findData(value)
        self.assertGreaterEqual(index, 0, value)
        combo.setCurrentIndex(index)

    def click(self, button):
        self.assertTrue(button.isEnabled(), button.text())
        QTest.mouseClick(button, Qt.MouseButton.LeftButton)
        self.app.processEvents()

    def modal(self, open_dialog, expected, interact):
        errors = []

        def visit():
            dialog = self.app.activeModalWidget()
            try:
                self.assertIsInstance(dialog, expected)
                interact(dialog)
            except Exception as error:
                errors.append(error)
            finally:
                if isinstance(dialog, QDialog) and dialog.isVisible():
                    dialog.reject()

        QTimer.singleShot(0, visit)
        open_dialog()
        if errors:
            raise errors[0]

    def test_edit_native_restore_saved_and_undo(self):
        window = self.show(RulesWindow())
        project = _base_project()
        window._adopt_agent(project)
        window._mark_clean()

        def author(editor):
            self.assertFalse(editor.confirm.isEnabled())
            add = next(button for button in editor.findChildren(QPushButton) if button.text() == "新增配置")

            def fill(form):
                form.resize(450, 430)
                self.app.processEvents()
                self.assertLessEqual(form.width(), 450)
                form.identifier.setText(_RULE)
                self.select(form.draw_event, "drawOne")
                self.select(form.draw_source, "wall")
                self.select(form.hand, "hand")
                self.select(form.discard_event, "discardOne")
                self.select(form.discard_region, "discard")
                self.select(form.discard_member, "C9")
                self.select(form.child, "responses")
                self.select(form.default_state, "other")
                for i in range(form.players.count()):
                    form.players.item(i).setCheckState(Qt.CheckState.Checked)
                form.players.setCurrentRow(1)
                self.click(form.up)
                for value in _edit_for().value.response["options"]:
                    form.add_option.click()
                    option = form.options[-1]
                    self.select(option.event_choice, value["eventId"])
                    option.priority.setText(str(value["priority"]))
                    self.select(option.next_state, value["nextState"])
                form.use_replacement.click()
                self.select(form.replacement_event, "takeReplacement")
                self.select(form.replacement_source, "reserve")
                self.click(form.confirm)
                self.assertEqual(form.result(), QDialog.DialogCode.Accepted, form.status.text())

            self.modal(add.click, WallRuleForm, fill)
            self.click(editor.confirm)

        self.modal(window.wall_editor_button.click, WallEditorDialog, author)
        self.assertEqual(read_draw_response_rule(window.applied, _RULE), _edit_for().value)
        window.undo_button.click()
        self.assertEqual(window.applied, project)
        window.redo_button.click()
        with TemporaryDirectory() as folder:
            path = Path(folder) / "重新打开.json"
            self.assertTrue(window._save_to(path))
            reopened = self.show(RulesWindow(str(path)))
            self.assertEqual(read_draw_response_rule(reopened.applied, _RULE), _edit_for().value)
            self.exercise_match(reopened, "乙", "replenished")

    def exercise_match(self, window, winner, state, *, passes=False):
        window.debug_flow_box.setCurrentText("main")
        window.debug_event_box.setCurrentText("drawOne")
        self.assertTrue(window.run_debug_start(), window.status_label.text())
        control = window._debug_session
        session = control.manager.sessions[control.session_id]
        runtime = session.runtime
        action = self.show(PlayActionDialog(session, window))

        def submit(key):
            self.assertEqual(action.actions.currentText(), key, action.details.text())
            self.click(action.submit)
            self.assertEqual(action.last_receipt.status, "accepted", action.receipt.toPlainText())

        self.assertEqual(runtime.state.region("wall").members, ("C9", "W2"))
        self.assertNotIn("C9", action.projection.toPlainText())
        self.assertNotIn("W2", action.details.text())
        submit(_RULE + ".wall.draw")
        self.assertEqual(runtime.state.region("wall").members, ("W2",))
        self.assertEqual(runtime.state.region("hand").members, ("C9",))
        submit(_RULE + ".wall.discard")
        self.assertEqual(runtime.state.region("discard").members, ("C9",))
        self.assertIn("C9", action.projection.toPlainText())
        self.assertNotIn("R2", action.projection.toPlainText())
        inspector = self.show(ResponseInspectorDialog(window, control))
        self.assertFalse(inspector.resolve_button.isEnabled())
        for player, event in (("乙", "takeReplacement"), ("甲", "addMark")):
            self.select(inspector.player, player)
            if passes:
                self.click(inspector.pass_button)
            else:
                self.select(inspector.event_choice, event)
                self.click(inspector.submit_button)
        self.click(inspector.resolve_button)
        self.assertIsNone(inspector.current, inspector.status.text())
        self.assertEqual(runtime.responses["history"][-1]["winner"], winner)
        self.assertEqual(runtime.flow_states["main"], state)
        self.assertEqual(runtime.state.region("marks").balances.get("wins", 0), int(winner == "甲"))
        self.assertEqual(runtime.state.region("reserve").members, ("R1",) if winner == "乙" else ("R1", "R2"))
        self.assertEqual(runtime.state.region("hand").members, ("R2",) if winner == "乙" else ())
        action.refresh()
        self.assertNotIn("W2", action.projection.toPlainText())
        submit({"replenished": "continueReplacement", "marked": "continueMark", "other": "continueOther"}[state])
        self.assertEqual(runtime.state.region("marks").balances["continues"], 1)
        self.assertEqual(runtime.flow_states["main"], "draw")

    def test_priority_and_default_with_two_reopened_samples(self):
        for name, winner, state, passes in (
            ("补牌优先", "乙", "replenished", False), ("记号优先", "甲", "other", False),
            ("补牌优先", None, "other", True), ("记号优先", None, "marked", True),
        ):
            with self.subTest(name=name, passes=passes):
                window = self.show(RulesWindow(str(_SAMPLES / f"{name}.json")))
                self.exercise_match(window, winner, state, passes=passes)

    def test_empty_draw_is_hidden_and_late_failure_rolls_back_positions_and_random(self):
        for empty in (True, False):
            with self.subTest(empty=empty):
                project = _base_project()
                document = project["document"]
                setup = document["initialSetup"]
                if empty:
                    for placement in setup["placements"]:
                        if placement["region"] == "wall":
                            placement["region"] = "discard"
                else:
                    setup["cards"].append({"id": "W3", "definitionId": "nine"})
                    setup["placements"].append({"member": "W3", "region": "wall", "facing": "face_up"})
                    next(row for row in document["definitions"] if row["id"] == "discard")[
                        "body"]["capacities"]["members"] = 0
                    document["events"][0]["segments"]["resultInvocationIds"][:0] = ["mix", "rejectTransfer"]
                    for identifier, method, parameters in (
                        ("mix", "Z.SHUFFLE", {"members": ["W2", "W3"]}),
                        ("rejectTransfer", "Z.TRANSFER",
                         {"sourceEnd": "front", "count": 1, "target": {"region": "discard"}}),
                    ):
                        document["invocations"].append({
                            "id": identifier, "eventId": "drawOne", "flowId": "main",
                            "receiverBinding": {"kind": "region", "instanceId": "wall"},
                            "methodBinding": {"methodId": method}, "parameters": parameters,
                        })
                result = apply_draw_response_rule(project, _edit_for())
                self.assertTrue(result.ok, result.diagnostics)
                window = self.show(RulesWindow())
                window._adopt_agent(result.package)
                window._mark_clean()
                window.debug_flow_box.setCurrentText('main')
                window.debug_event_box.setCurrentText('drawOne')
                self.assertTrue(window.run_debug_start(), window.status_label.text())
                control = window._debug_session
                session = control.manager.sessions[control.session_id]
                runtime = session.runtime
                action = self.show(PlayActionDialog(session, window))
                if empty:
                    self.assertFalse(action.submit.isEnabled(), action.details.text())
                    self.assertEqual(runtime.state.region("hand").members, ())
                    continue
                before = runtime.state, runtime.rng.getstate(), deepcopy(runtime.draw_records)
                self.click(action.submit)
                self.assertEqual(action.last_receipt.status, "rejected", action.receipt.toPlainText())
                self.assertEqual((runtime.state, runtime.rng.getstate(), runtime.draw_records), before)
                self.assertEqual(runtime.flow_states["main"], "draw")
                self.assertIsNone(runtime.responses.get("current"))
