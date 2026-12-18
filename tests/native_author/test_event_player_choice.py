"""Reach multiplayer selection from the live Qt event debugger."""
from pathlib import Path
import unittest

from PySide6.QtCore import QTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from native_author.event_debug_dialog import EventDebugDialog
from native_author.input_dialog import InputInspectorDialog
from native_author.rules_window import RulesWindow
from tests.rules_v1.runtime.test_role_rules import identity


ROOT = Path(__file__).resolve().parents[2]
LG1 = ROOT / "reports" / "codex" / "initial-demo" / "lg1"


class EventPlayerChoiceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def debugger(self, sample, *, start_event=None):
        window = RulesWindow()
        self.addCleanup(window.close)
        self.assertTrue(window.open_project(sample), window.status_label.text())
        if start_event:
            window.debug_event_box.setCurrentText(start_event)
        self.assertTrue(window.run_debug_start(), window.status_label.text())
        dialog = EventDebugDialog(window)
        self.addCleanup(dialog.close)
        dialog.resize(560, 420)
        dialog.show()
        self.app.processEvents()
        return dialog

    def click(self, button):
        self.assertTrue(button.isEnabled(), button.text())
        QTest.mouseClick(button, Qt.MouseButton.LeftButton)
        self.app.processEvents()

    def test_choice_window_uses_live_match_and_refreshes_author_step_on_return(self):
        debug = self.debugger(LG1 / "roles" / "role-example.json", start_event="assign")
        live = debug._live()
        self.assertIn("game / setup", debug.summary.text())
        self.assertIn("点「继续」", debug.status.text())
        self.assertFalse(debug.player_choice_button.isEnabled())
        self.click(debug.step_button)
        self.assertIn("game / night", debug.summary.text())
        self.assertIn("模拟玩家选择", debug.status.text())
        self.assertFalse(debug.input_button.isEnabled())
        self.assertLessEqual(debug.width(), 560)
        for button in (debug.input_button, debug.player_choice_button):
            self.assertTrue(debug.rect().contains(button.geometry()), button.text())
        original_match = debug.snapshot["matchId"]
        errors = []
        seen = []

        def play_round():
            child = self.app.activeModalWidget()
            try:
                self.assertIsInstance(child, InputInspectorDialog)
                self.assertIs(child.control, debug.control)
                self.assertEqual(child.control.session_id, live.session_id)
                self.click(child.open_button)
                seer = identity(live.runtime)["seer"][0]
                child.player.setCurrentIndex(child.player.findData(seer))
                self.assertEqual(child.player.currentData(), seer)
                child.role_choice.setCurrentIndex(child.role_choice.findData(0))
                self.click(child.submit_button)
                self.click(child.lock_button)
                self.click(child.continue_button)
                seen.append(live.runtime.flow_states["game"])
            except Exception as error:
                errors.append(error)
            finally:
                if child is not None:
                    child.reject()

        QTimer.singleShot(0, play_round)
        self.click(debug.player_choice_button)
        if errors:
            raise errors[0]
        self.assertEqual(seen, ["day"])
        self.assertEqual(debug.snapshot["matchId"], original_match)
        self.assertEqual(debug.snapshot["flowStates"]["game"], "day")
        self.assertIn("game / day", debug.summary.text())
        self.assertIn("事件 inspect", debug.changes.toPlainText())
        self.assertIn("模拟玩家选择", debug.status.text())
        self.assertTrue(debug.isVisible())

    def test_rules_with_only_object_actions_keep_the_action_entry(self):
        debug = self.debugger(LG1 / "l1" / "samples" / "L1正常.json")
        self.assertTrue(debug.input_button.isEnabled())
        self.assertEqual(debug.input_button.text(), "玩家动作…")
        self.assertFalse(debug.player_choice_button.isEnabled())
        self.assertIn("S / S_wait", debug.summary.text())
        self.assertIn("点「玩家动作」", debug.status.text())
