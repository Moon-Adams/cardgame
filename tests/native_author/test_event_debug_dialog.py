"""E09a event debugger through the native Qt editor and the published L1 sample."""
from copy import deepcopy
from pathlib import Path
import os
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "python"), str(ROOT / "tools")]
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from native_author.event_debug_dialog import EventDebugDialog
from native_author.facility_rules import FacilityCall, FacilityOrDiceEdit, apply_facility_or_dice
from native_author.first_use_die import create_opening_die
from native_author.movement_rules import MoveRuleEdit, MovementCall, apply_movement_rules
from native_author.play_action_dialog import PlayActionDialog
from native_author.receipt_source import ReceiptSourceDialog
from native_author.rules_window import RulesWindow
from rules_v1.runtime.host_fields import read_field

from .test_movement_dialog import movement_project, route


SAMPLES = ROOT / "reports" / "codex" / "initial-demo" / "lg1" / "l1" / "samples"


class EventDebugDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _window(self, sample=None):
        window = RulesWindow()
        self.addCleanup(window.close)
        if sample:
            self.assertTrue(window.open_project(SAMPLES / f"L1{sample}.json"))
            self.assertTrue(window.run_debug_start(), window.status_label.text())
        return window

    def _dialog(self, window):
        dialog = EventDebugDialog(window)
        self.addCleanup(dialog.close)
        dialog.show()
        return dialog

    def _click(self, button):
        self.assertTrue(button.isEnabled(), button.text())
        QTest.mouseClick(button, Qt.MouseButton.LeftButton)

    def _queue_player(self, dialog):
        handled = []

        def submit():
            child = QApplication.activeModalWidget()
            if isinstance(child, PlayActionDialog):
                child.players.setCurrentText("甲")
                self._click(child.submit)
                handled.append(child.last_receipt)
                if child.isVisible():
                    child.reject()

        QTimer.singleShot(0, submit)
        self._click(dialog.input_button)
        self.assertEqual(len(handled), 1)
        self.assertIsNotNone(handled[0])
        self.assertEqual(handled[0].status, "accepted", handled[0])
        self.assertTrue(dialog.snapshot["pending"][0]["itemId"].startswith("submit-"))

    def _wait_for_pause(self, dialog):
        for _ in range(20):
            if not dialog.timer.isActive():
                break
            QTest.qWait(35)
        self.assertFalse(dialog.timer.isActive())

    def test_shared_action_opens_empty_dialog_and_escape_returns(self):
        window = self._window()
        seen = []

        def examine():
            dialog = QApplication.activeModalWidget()
            if isinstance(dialog, EventDebugDialog):
                seen.append((dialog.step_button.isEnabled(), dialog.status.text()))
                QTest.keyClick(dialog, Qt.Key.Key_Escape)

        QTimer.singleShot(0, examine)
        window.event_debug_button.click()
        self.assertEqual(seen, [(False, "请先按当前配置开局。")])
        self.assertIsNone(window._debug_session)

    def test_l1_event_breakpoint_stops_before_payment_and_step_commits_both_segments(self):
        dialog = self._dialog(self._window("正常"))
        self._queue_player(dialog)
        runtime = dialog._live().runtime
        self.assertEqual(runtime.state.region("wallet").balances["coin"], 5)
        self.assertEqual(read_field(runtime, "life"), 13)
        dialog.event_breakpoints.item(0).setCheckState(Qt.CheckState.Checked)
        self._click(dialog.apply_button)
        self._click(dialog.run_button)
        self._wait_for_pause(dialog)
        self.assertEqual(dialog.schedule["phase"], "breakpoint")
        self.assertEqual(runtime.state.region("wallet").balances["coin"], 5)
        self.assertEqual([item["eventId"] for item in dialog.snapshot["pending"]], ["play"])
        self._click(dialog.step_button)
        self.assertEqual(runtime.state.region("wallet").balances["coin"], 3)
        self.assertEqual(read_field(runtime, "life"), 8)
        self.assertEqual(runtime.flow_states["S"], "S_done")
        self.assertEqual(len(dialog.snapshot["traceAll"]), 1)
        self.assertTrue(dialog.source_button.isEnabled())
        self.assertIn("支付已提交", dialog.changes.toPlainText())
        self.assertIn("结果已提交", dialog.changes.toPlainText())
        self.assertIn("F.TRANSITION", dialog.changes.toPlainText())
        self.assertIn("宿主属性 · life\n  13\n  → 8", dialog.changes.toPlainText())

    def test_l1_state_breakpoint_and_result_failure_then_current_project_restart(self):
        window = self._window("弃牌容量零")
        dialog = self._dialog(window)
        self._queue_player(dialog)
        dialog.state_breakpoints.item(0).setCheckState(Qt.CheckState.Checked)
        self._click(dialog.apply_button)
        self._click(dialog.run_button)
        self._wait_for_pause(dialog)
        self.assertEqual(dialog.schedule["phase"], "breakpoint")
        self._click(dialog.run_button)
        self.assertFalse(dialog.timer.isActive())
        self.assertEqual(dialog.snapshot["traceAll"][-1]["segmentStatus"], "result_error")
        runtime = dialog._live().runtime
        self.assertEqual(runtime.state.region("wallet").balances["coin"], 3)
        self.assertEqual(runtime.state.region("bank").balances["coin"], 2)
        self.assertEqual(read_field(runtime, "life"), 13)
        self.assertEqual(runtime.flow_states["S"], "S_wait")
        self.assertIn("capacity exceeded for D", dialog.changes.toPlainText())
        self.assertIn("支付已提交", dialog.changes.toPlainText())
        self.assertIn("区域及余额 · wallet", dialog.changes.toPlainText())
        locations = []

        def inspect():
            sources = QApplication.activeModalWidget()
            if isinstance(sources, ReceiptSourceDialog):
                for row in range(sources.records.count()):
                    if sources.records.itemText(row).startswith("玩家执行 · play"):
                        sources.records.setCurrentIndex(row)
                        locations.extend(sources.source_paths.itemText(i)
                                         for i in range(sources.source_paths.count()))
                        break
                sources.reject()

        QTimer.singleShot(0, inspect)
        self._click(dialog.source_button)
        self.assertIn("events[0].segments.paymentInvocationIds", locations)
        self.assertIn("events[0].segments.resultInvocationIds", locations)
        self.assertTrue(any(path.startswith("actionExpansion.definitions[") for path in locations))
        old_session = dialog.session_id
        old_match = dialog.snapshot["matchId"]
        definitions = window.applied["document"]["definitions"]
        discard = next(item for item in definitions if item["id"] == "D")
        discard["body"]["capacities"]["members"] = 1
        dialog._render()
        self.assertFalse(dialog.step_button.isEnabled())
        self._click(dialog.reopen_button)
        self.assertNotEqual(dialog.session_id, old_session)
        self.assertNotEqual(dialog.snapshot["matchId"], old_match)
        self.assertNotIn(old_session, dialog.control.manager.sessions)
        self.assertEqual(dialog.snapshot["traceAll"], [])
        self.assertEqual(dialog.changes.toPlainText(), "")
        self._click(dialog.stop_button)
        self.assertFalse(dialog.run_button.isEnabled())
        self.assertTrue(dialog.reopen_button.isEnabled())

    def test_l1_step_leaves_derived_event_for_the_next_step(self):
        window = self._window()
        self.assertTrue(window.open_project(SAMPLES / "L1正常.json"))
        doc = window.applied["document"]
        call = deepcopy(next(item for item in doc["invocations"] if item["id"] == "hit"))
        call.update(id="afterHit", eventId="afterPlay")
        doc["invocations"].append(call)
        doc["events"].append({
            "id": "afterPlay", "flowId": "S", "priority": 1,
            "binding": {"state": "S_done"}, "subscriptionScope": "match",
            "trigger": {"kind": "region_segment_committed", "eventId": "play", "segment": "result"},
            "segments": {"paymentInvocationIds": [], "resultInvocationIds": ["afterHit"]},
        })
        self.assertTrue(window.run_debug_start(), window.status_label.text())
        dialog = self._dialog(window)
        self._queue_player(dialog)
        self._click(dialog.step_button)
        self.assertEqual([item["eventId"] for item in dialog.snapshot["traceAll"]], ["play"])
        self.assertEqual(read_field(dialog._live().runtime, "life"), 8)
        self.assertEqual(dialog.schedule["nextPosition"]["kind"], "freeze")
        self._click(dialog.step_button)
        self.assertEqual([item["eventId"] for item in dialog.snapshot["traceAll"]], ["play", "afterPlay"], dialog.status.text())
        self.assertEqual(read_field(dialog._live().runtime, "life"), 3)

    def _dice_movement_dialog(self, *, off_route=False, walk_all=False):
        project = movement_project()
        for name, value in (("回合骰", 2), ("加成骰", 1)):
            configured = create_opening_die(project, name, [value, value])
            self.assertTrue(configured.ok, configured.diagnostics)
            project = configured.package
        if off_route:
            placement = next(row for row in project["document"]["initialSetup"]["placements"]
                             if row["member"] == "blue")
            placement["region"] = "D"
        roll = FacilityCall("move", "result", "T.ROLL", "回合骰", {}, ("回合骰", "加成骰"), position=1)
        rolled = apply_facility_or_dice(project, FacilityOrDiceEdit("calls", "turn-roll", roll, create=True))
        self.assertTrue(rolled.ok, rolled.diagnostics)
        result = apply_movement_rules(rolled.package, [
            MoveRuleEdit("routes", "board", route(), create=True),
            MoveRuleEdit("calls", "walk", MovementCall("move", "result", "T.MOVE", "blue", {"steps": 1},
                                                      {"rollId": "turn-roll"}, walk_all=walk_all), create=True),
        ])
        self.assertTrue(result.ok, result.diagnostics)
        window = self._window()
        window._adopt_agent(result.package)
        window._mark_clean()
        self.assertTrue(window.run_debug_start(), window.status_label.text())
        return self._dialog(window)

    def test_recent_changes_starts_with_committed_dice_total_and_actual_movement(self):
        dialog = self._dice_movement_dialog()
        self._click(dialog.step_button)
        runtime = dialog._live().runtime
        self.assertEqual(runtime.state.placements["blue"].region_id, "R_one")
        text = dialog.changes.toPlainText()
        self.assertIn("回合骰：2", text.splitlines()[0])
        self.assertIn("加成骰：1", text.splitlines()[0])
        self.assertIn("投掷总点数 3", text.splitlines()[0])
        self.assertIn("blue 从 H 移到 R_one", text.splitlines()[1])
        self.assertIn("本次已走 1/3 步，余 2 步", text.splitlines()[1])
        self.assertIn("流程已切换，余步不能继续", text.splitlines()[1])
        self.assertIn("原始提交记录", text)
        self.assertIn('"invocationId": "turn-roll"', text)
        self.assertIn("结果已提交", text)

    def test_whole_walk_does_not_warn_about_already_completed_steps(self):
        dialog = self._dice_movement_dialog(walk_all=True)
        self._click(dialog.step_button)
        runtime = dialog._live().runtime
        self.assertEqual(runtime.state.movement_data["active"]["blue"]["phase"], "complete")
        text = dialog.changes.toPlainText()
        self.assertIn("blue 从 H 移到 H（本次已走 3/3 步）", text.splitlines()[1])
        self.assertNotIn("余步不能继续", text)
        self.assertIn("R_two", text)

    def test_failed_result_does_not_display_rolled_back_dice_or_moves(self):
        dialog = self._dice_movement_dialog(off_route=True)
        self._click(dialog.step_button)
        runtime = dialog._live().runtime
        self.assertFalse(runtime.state.facility_dice.get("records"))
        self.assertFalse(runtime.state.movement_data.get("records"))
        text = dialog.changes.toPlainText()
        self.assertIn("result_error", text)
        self.assertNotIn("投掷总点数", text)
        self.assertNotIn("blue 从", text)

    def test_small_dialog_keeps_actions_reachable_and_keyboard_can_cancel_input(self):
        dialog = self._dialog(self._window("正常"))
        dialog.resize(560, 420)
        self.app.processEvents()
        self.assertLessEqual(dialog.width(), 560)
        self.assertLessEqual(dialog.height(), 420)
        for button in (dialog.step_button, dialog.run_button, dialog.stop_button,
                       dialog.input_button, dialog.reopen_button, dialog.source_button):
            self.assertTrue(dialog.rect().contains(button.geometry()), button.text())
        pending = list(dialog.snapshot["pending"])
        revision = dialog.snapshot["revision"]

        def cancel():
            child = QApplication.activeModalWidget()
            if isinstance(child, PlayActionDialog):
                QTest.keyClick(child, Qt.Key.Key_Escape)

        dialog.input_button.setFocus()
        self.assertEqual(self.app.focusWidget(), dialog.input_button)
        QTimer.singleShot(0, cancel)
        QTest.keyClick(dialog.input_button, Qt.Key.Key_Space)
        self.assertEqual(dialog.snapshot["pending"], pending)
        self.assertEqual(dialog.snapshot["revision"], revision)

    def test_user_pause_keeps_l1_item_pending(self):
        dialog = self._dialog(self._window("正常"))
        self._queue_player(dialog)
        pending = list(dialog.snapshot["pending"])
        self._click(dialog.run_button)
        self._click(dialog.pause_button)
        self.assertFalse(dialog.timer.isActive())
        self.assertEqual(dialog.snapshot["pending"], pending)
        self.assertEqual(dialog._live().runtime.state.region("wallet").balances["coin"], 5)


if __name__ == "__main__":
    unittest.main()
