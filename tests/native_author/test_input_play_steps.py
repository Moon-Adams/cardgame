"""Qt input instructions advance the real role and multiplayer runtimes."""
import json
import unittest

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from native_author.debug_session import DebugSession
from native_author.input_dialog import InputInspectorDialog
from native_author.rules_window import RulesWindow
from tests.rules_v1.runtime.test_input_collection import open_round, project as collection_project
from tests.rules_v1.runtime.test_role_rules import SEATS, identity, open_match, project


class InputPlayStepsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def inspector(self, manager, live):
        window = RulesWindow()
        self.addCleanup(window.deleteLater)
        control = DebugSession(manager, live.session_id, generation=window._debug_generation())
        window._debug_session = control
        dialog = InputInspectorDialog(window, control)
        self.addCleanup(dialog.close)
        dialog.resize(440, 390)
        dialog.show()
        self.app.processEvents()
        return dialog, control

    def click(self, button):
        self.assertTrue(button.isEnabled(), button.text())
        QTest.mouseClick(button, Qt.MouseButton.LeftButton)
        self.app.processEvents()

    def choose(self, combo, value):
        index = combo.findData(value)
        self.assertGreaterEqual(index, 0, value)
        combo.setCurrentIndex(index)
        self.app.processEvents()

    def test_assignment_queued_at_start_can_run_from_player_choices(self):
        manager, live = open_match(project())
        dialog, control = self.inspector(manager, live)
        self.assertFalse(live.runtime.state.role_data)
        self.assertIn("继续结算", dialog.step_hint.text())
        self.click(dialog.continue_button)
        self.assertTrue(live.runtime.state.role_data.get("roles"), (dialog.status.text(), dialog.step_hint.text(),control.last))
        self.assertIn("开放当前输入轮", dialog.step_hint.text())
        self.click(dialog.open_button)
        previous = dialog.snapshot["roundId"]
        self.assertEqual(dialog.open_button.text(), "刷新本轮")
        self.click(dialog.open_button)
        self.assertEqual(previous, dialog.snapshot["roundId"])

    def test_open_private_input_select_lock_and_continue_to_next_input(self):
        manager, live = open_match(project())
        setup = manager.schedule_command(live.session_id, "assign-roles", "run")
        self.assertTrue(setup["ok"], setup)
        runtime = live.runtime
        self.assertEqual(runtime.flow_states["game"], "night")
        roles = identity(runtime)
        seer = roles["seer"][0]
        target = roles["shade"][0]
        dialog, control = self.inspector(manager, live)
        self.assertIn("开放当前输入轮", dialog.step_hint.text())
        self.assertFalse(dialog.continue_button.isEnabled())
        self.click(dialog.open_button)
        self.assertIn("1 个席位", dialog.step_hint.text())
        self.assertNotIn(seer, dialog.step_hint.text())
        self.assertEqual(dialog.role_choice.count(), 0)
        self.assertEqual(dialog.player.findData(target), -1)
        self.choose(dialog.player, seer)
        self.assertEqual(dialog.role_choice.findData(SEATS.index(seer) + 1), -1)
        self.assertFalse(dialog.submit_button.isEnabled())
        self.choose(dialog.role_choice, SEATS.index(target) + 1)
        self.choose(dialog.player, None)
        self.assertEqual(dialog.role_choice.count(), 0)
        self.choose(dialog.player, seer)
        self.assertFalse(dialog.submit_button.isEnabled())
        self.choose(dialog.role_choice, SEATS.index(target) + 1)
        self.click(dialog.submit_button)
        self.assertIn("已收齐", dialog.step_hint.text())
        self.assertEqual(list(runtime.input_round.responses), [seer])
        self.assertFalse(dialog.continue_button.isEnabled())

        self.click(dialog.lock_button)
        self.assertTrue(runtime.input_sealed)
        self.assertIn("继续结算", dialog.step_hint.text())
        self.assertEqual(runtime.flow_states["game"], "night")
        self.assertEqual(dialog.role_choice.count(), 0)
        self.click(dialog.continue_button)
        self.assertEqual(control.last.operation, "run")
        self.assertTrue(any(row["eventId"] == "inspect" and row["segmentStatus"] == "segments_completed"
                            for row in control.last.executed()), control.last.snapshot)
        self.assertEqual(runtime.flow_states["game"], "day")
        self.assertFalse(dialog.continue_button.isEnabled())
        self.assertIn("开放当前输入轮", dialog.step_hint.text())
        self.assertEqual(len(json.loads(dialog.history.toPlainText())), 1)
        self.click(dialog.open_button)
        self.assertEqual(dialog.snapshot["stateId"], "day")
        self.assertEqual(dialog.role_choice.count(), 0)
        self.choose(dialog.player, target)
        self.assertEqual(dialog.role_choice.findData(SEATS.index(target) + 1), -1)
        self.assertGreaterEqual(dialog.role_choice.findData(SEATS.index(seer) + 1), 0)

        self.choose(dialog.player, SEATS[-1])
        self.choose(dialog.role_choice, 1)
        self.click(dialog.submit_button)
        self.assertEqual(dialog.player.currentData(), SEATS[-1])
        self.assertEqual(dialog.player.currentText(), f"{SEATS[-1]} · 已提交")
        self.assertTrue(dialog.withdraw_button.isEnabled())
        self.click(dialog.next_player_button)
        self.assertEqual(dialog.player.currentData(), SEATS[0])
        self.assertEqual(dialog.player.currentText(), SEATS[0])
        self.assertIsNone(dialog.role_choice.currentData())
        self.assertEqual(dialog.role_choice.findData(1), -1)
        self.assertFalse(dialog.submit_button.isEnabled())
        self.assertEqual(list(runtime.input_round.responses), [SEATS[-1]])

    def test_generic_continue_preserves_existing_breakpoint_and_remaining_seats(self):
        runtime, _, manager, live = open_round(collection_project())
        dialog, control = self.inspector(manager, live)
        self.assertIn("p1、p2、p3", dialog.step_hint.text())
        self.assertTrue(control.set_breakpoints(["turnStart"]).ok)
        self.choose(dialog.player, "p1")
        dialog.integer.setText("1")
        self.click(dialog.submit_button)
        self.assertIn("p2、p3", dialog.step_hint.text())
        self.assertNotIn("p1", dialog.step_hint.text())
        self.choose(dialog.player, "p2")
        dialog.integer.setText("2")
        self.click(dialog.submit_button)
        self.assertIn("已收齐", dialog.step_hint.text())
        self.assertFalse(dialog.next_player_button.isEnabled())
        self.click(dialog.lock_button)
        self.assertFalse(dialog.next_player_button.isEnabled())
        self.click(dialog.continue_button)
        self.assertEqual(control.last.status(), "paused-at-breakpoint")
        self.assertIn("事件断点", dialog.status.text())
        self.assertEqual(control.last.pending(), ["turnStart"])
        self.assertEqual(control.last.executed(), [])
        self.assertTrue(runtime.input_sealed)
        self.assertEqual(control.breakpoints, ("turnStart",))
