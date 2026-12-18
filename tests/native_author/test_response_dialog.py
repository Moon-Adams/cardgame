"""E07c author transactions and Qt actions on the real response session."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PySide6.QtCore import QTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog

from native_author.response_dialog import ResponseEditorDialog, ResponseInspectorDialog, ResponseRuleForm
from native_author.response_rules import ResponseEdit, apply_response_rule, response_rules
from native_author.rules_window import RulesWindow


_SAMPLE = Path(__file__).resolve().parents[2] / "reports/codex/initial-demo/lg1/l1/samples/L1正常.json"
_RULE = {"id": "pausePlay", "eventId": "play", "childFlowId": "counter", "players": ["乙", "甲"],
         "options": [{"eventId": "stop", "priority": -3, "outcome": "cancel"}], "onExit": "global"}


def _project(*, broken_result=False, without_transition=False, with_deadline=False):
    project = json.loads(_SAMPLE.read_bytes())
    doc = project["document"]
    doc["flows"].append({"id": "counter", "states": ["respond", "later"]})
    doc["events"].append({"id": "stop", "flowId": "counter", "priority": 3, "binding": {"state": "respond"},
                          "segments": {"paymentInvocationIds": ["payResponse"] if broken_result else [],
                                       "resultInvocationIds": ["rejectResponse" if broken_result else "payResponse"]}})
    doc["events"].append({"id": "late", "flowId": "counter", "priority": 0, "binding": {"state": "later"}})
    doc["invocations"].append({
        "id": "payResponse", "eventId": "stop", "flowId": "counter",
        "receiverBinding": {"kind": "region", "instanceId": "bank"},
        "methodBinding": {"methodId": "Z.ADJUST"},
        "parameters": {"kind": "balance", "key": "blocks", "delta": 1},
    })
    if broken_result:
        doc["invocations"].append({
            **deepcopy(doc["invocations"][-1]), "id": "rejectResponse",
            "receiverBinding": {"kind": "region", "instanceId": "wallet"},
            "parameters": {"kind": "balance", "key": "coin", "delta": -99},
        })
    if without_transition:
        doc["events"][0]["segments"]["resultInvocationIds"].remove("advance")
        doc["invocations"] = [row for row in doc["invocations"] if row["id"] != "advance"]
    if with_deadline:
        timer = {"target": {"kind": "flow", "instanceId": "counter", "stateId": "respond"},
                 "timerId": "counterLimit", "unit": "tick", "duration": 3, "start": "automatic",
                 "suspension": "continue", "service": {"kind": "clock"}, "allowed": ["cancel"],
                 "output": "empty", "delivery": "global", "while": "always"}
        later = dict(timer, timerId="laterLimit", target=dict(timer["target"], stateId="later"))
        doc["initialSetup"]["hostLifecycle"] = {"version": "host-lifecycle/1", "timers": [timer, later], "registers": []}
    return project


class ResponseRuleTests(unittest.TestCase):
    def test_invalid_references_bools_and_duplicate_sources_keep_original(self):
        before = _project()
        original = deepcopy(before)
        for wrong in (
            {"eventId": "stop"}, {"childFlowId": "S"}, {"players": ["甲", "甲"]},
            {"options": [{"eventId": "late", "priority": 4, "outcome": "resume"}]},
            {"options": [{"eventId": "stop", "priority": True, "outcome": "resume"}]},
        ):
            self.assertFalse(apply_response_rule(before, ResponseEdit("pausePlay", {**_RULE, **wrong}, True)).ok)
        self.assertEqual(before, original)
        result = apply_response_rule(before, ResponseEdit("pausePlay", _RULE, True))
        self.assertTrue(result.ok, result.diagnostics)
        self.assertFalse(apply_response_rule(result.package, ResponseEdit("other", dict(_RULE, id="other"), True)).ok)
        removed = apply_response_rule(result.package, ResponseEdit("pausePlay", None))
        self.assertTrue(removed.ok, removed.diagnostics)
        self.assertEqual(removed.package, original)


class QtResponseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def click(self, button):
        self.assertTrue(button.isEnabled(), button.text())
        QTest.mouseClick(button, Qt.MouseButton.LeftButton)
        self.app.processEvents()

    def show(self, widget):
        widget.resize(450, 400)
        widget.show()
        self.app.processEvents()
        self.addCleanup(widget.close)
        return widget

    def select(self, combo, value):
        index = combo.findData(value)
        self.assertGreaterEqual(index, 0, value)
        combo.setCurrentIndex(index)

    def modal(self, opener, dialog_type, interact):
        errors = []

        def run():
            dialog = self.app.activeModalWidget()
            try:
                self.assertIsInstance(dialog, dialog_type)
                interact(dialog)
            except Exception as error:
                errors.append(error)
            finally:
                if isinstance(dialog, QDialog) and dialog.isVisible():
                    dialog.reject()

        QTimer.singleShot(0, run)
        opener()
        if errors:
            raise errors[0]

    def open_game(self, window):
        window.debug_flow_box.setCurrentText("S")
        window.debug_event_box.setCurrentText("play")
        self.assertTrue(window.run_debug_start(), window.status_label.text())
        control = window._debug_session
        manager = control.manager
        pause = manager.schedule_command(control.session_id, control.next_command_id(), "run")
        self.assertEqual(pause["schedule"]["phase"], "response", pause)
        return control, manager.sessions[control.session_id].runtime

    def adopt(self, window, project):
        window._adopt_agent(project)
        window._mark_clean()

    def test_native_edit_history_reopen_and_live_tiebreak(self):
        before = _project()
        window = self.show(RulesWindow())
        self.adopt(window, before)

        def fill_editor(editor):
            def fill_form(form):
                form.resize(450, 400)
                self.app.processEvents()
                self.assertLessEqual(form.width(), 450)
                form.identifier.setText("pausePlay")
                self.select(form.source, "play")
                self.select(form.child, "counter")
                self.select(form.on_exit, "global")
                for i in range(form.players.count()):
                    form.players.item(i).setCheckState(Qt.CheckState.Checked)
                form.players.setCurrentRow(1)
                self.click(form.up)
                self.click(form.add_option)
                option = form.option_rows[0]
                self.assertEqual(option.event_choice.findData("late"), -1)
                self.select(option.event_choice, "stop")
                option.priority.setText("-3")
                self.select(option.outcome, "cancel")
                self.click(form.confirm)
                self.assertEqual(form.result(), QDialog.DialogCode.Accepted, form.status.text())

            self.modal(editor.add.click, ResponseRuleForm, fill_form)
            self.click(editor.confirm)

        self.modal(window.response_editor_button.click, ResponseEditorDialog, fill_editor)
        self.assertEqual(response_rules(window.applied), (_RULE,))
        window.undo_button.click()
        self.assertEqual(window.applied, before)
        window.redo_button.click()
        self.assertEqual(response_rules(window.applied), (_RULE,))
        with TemporaryDirectory() as folder:
            path = Path(folder) / "响应.json"
            self.assertTrue(window._save_to(path))
            reopened = self.show(RulesWindow(str(path)))
            self.assertEqual(response_rules(reopened.applied), (_RULE,))
            control, runtime = self.open_game(reopened)

            def two_players(dialog):
                self.assertFalse(dialog.resolve_button.isEnabled())
                self.assertIn("待提交", dialog.answers.text())
                for player in ("甲", "乙"):
                    self.select(dialog.player, player)
                    self.select(dialog.event_choice, "stop")
                    self.click(dialog.submit_button)
                    self.assertFalse(dialog.submit_button.isEnabled())
                self.click(dialog.resolve_button)
                self.assertIsNone(dialog.current)
                record = json.loads(dialog.history.toPlainText())[-1]
                self.assertEqual(record["winner"], "乙")
                self.assertEqual(record["outcome"], "cancel")

            self.modal(reopened.response_inspector_button.click, ResponseInspectorDialog, two_players)
            manager = control.manager
            self.assertTrue(manager.schedule_command(control.session_id, control.next_command_id(), "run")["ok"])
            self.assertEqual(runtime.state.region("bank").balances["blocks"], 1)
            self.assertEqual(runtime.state.region("wallet").balances["coin"], 5)
            self.assertEqual(runtime.state.placements["C9"].region_id, "H")

    def edit_rule_form(self, project):
        candidate = apply_response_rule(project, ResponseEdit("pausePlay", _RULE, True))
        self.assertTrue(candidate.ok, candidate.diagnostics)
        return self.show(ResponseRuleForm(candidate.package, response_rules(candidate.package)[0]))

    def test_after_timing_rejects_transition_and_first_response_closes_submission(self):
        form = self.edit_rule_form(_project())
        self.select(form.timing, "after")
        option = form.option_rows[0]
        self.assertEqual(option.outcome.currentData(), "resume")
        self.assertFalse(option.outcome.isEnabled())
        self.select(form.timing, "before")
        self.assertEqual(option.outcome.currentData(), "cancel")
        self.assertTrue(option.outcome.isEnabled())
        self.select(form.timing, "after")
        original = form.project
        self.click(form.confirm)
        self.assertIn("跳转或结束", form.status.text())
        self.assertIs(form.project, original)

        form = self.edit_rule_form(_project(without_transition=True))
        self.select(form.timing, "after")
        self.select(form.mode, "first")
        self.assertFalse(form.required.isEnabled())
        self.click(form.confirm)
        self.assertEqual(form.result(), QDialog.DialogCode.Accepted, form.status.text())
        saved = response_rules(form.project)[0]
        self.assertEqual(saved, {**_RULE, "timing": "after", "mode": "first",
                                 "options": [dict(_RULE["options"][0], outcome="resume")]})

        with TemporaryDirectory() as folder:
            path = Path(folder) / "完成后响应.json"
            window = self.show(RulesWindow())
            self.adopt(window, form.project)
            self.assertTrue(window._save_to(path))
            reopened = self.show(RulesWindow(str(path)))
            self.assertEqual(response_rules(reopened.applied)[0], saved)
            control, runtime = self.open_game(reopened)
            self.assertEqual(runtime.state.region("wallet").balances["coin"], 3)
            self.assertEqual(runtime.state.placements["C9"].region_id, "D")
            inspector = self.show(ResponseInspectorDialog(reopened, control))
            self.assertIn("原事件完成后", inspector.summary.text())
            self.assertFalse(inspector.resolve_button.isEnabled())
            self.select(inspector.player, "甲")
            self.select(inspector.event_choice, "stop")
            self.assertIn("继续流程", inspector.event_choice.currentText())
            self.click(inspector.submit_button)
            self.assertEqual(inspector.current["answers"], {"甲": "stop"})
            self.assertIn("已收齐", inspector.summary.text())
            self.assertIn("乙 · 未提交", inspector.answers.text())
            self.assertFalse(inspector.submit_button.isEnabled())
            self.assertFalse(inspector.pass_button.isEnabled())
            self.assertFalse(inspector.player.isEnabled())
            self.click(inspector.resolve_button)
            self.assertIsNone(inspector.current)
            self.assertEqual(runtime.state.region("bank").balances["blocks"], 1)
            manager = control.manager
            self.assertTrue(manager.schedule_command(control.session_id, control.next_command_id(), "run")["ok"])
            self.assertEqual(runtime.state.region("wallet").balances["coin"], 3)

    def test_fixed_count_and_deadline_accept_missing_seat_as_pass(self):
        form = self.edit_rule_form(_project(with_deadline=True))
        self.assertEqual(form.deadline.findData("laterLimit"), -1)
        self.select(form.mode, "fixed-count")
        self.assertTrue(form.required.isEnabled())
        form.required.setText("3")
        self.click(form.confirm)
        self.assertIn("所选响应玩家人数", form.status.text())
        form.required.setText("2")
        self.select(form.deadline, "counterLimit")
        self.click(form.confirm)
        self.assertEqual(form.result(), QDialog.DialogCode.Accepted, form.status.text())
        saved = response_rules(form.project)[0]
        self.assertEqual(saved, dict(_RULE, mode="fixed-count", required=2, deadlineTimerId="counterLimit"))

        window = self.show(RulesWindow())
        self.adopt(window, form.project)
        control, runtime = self.open_game(window)
        inspector = self.show(ResponseInspectorDialog(window, control))
        self.assertIn("收集 2 份", inspector.summary.text())
        self.assertIn("counterLimit", inspector.summary.text())
        self.select(inspector.player, "甲")
        self.click(inspector.pass_button)
        self.assertFalse(inspector.resolve_button.isEnabled())
        self.select(inspector.player, "乙")
        self.assertTrue(inspector.pass_button.isEnabled())
        manager = control.manager
        self.assertTrue(manager.advance_clock(control.session_id, control.next_command_id(), 3)["ok"])
        self.click(inspector.refresh_button)
        self.assertIsNone(inspector.current)
        self.assertIn("到时", inspector.summary.text())
        self.assertFalse(inspector.pass_button.isEnabled())
        self.assertFalse(inspector.resolve_button.isEnabled())
        record = json.loads(inspector.history.toPlainText())[-1]
        self.assertEqual(record["timeout"], ["乙"])
        self.assertEqual(record["answers"], {"甲": "", "乙": ""})
        self.assertTrue(manager.schedule_command(control.session_id, control.next_command_id(), "run")["ok"])
        self.assertEqual(runtime.state.region("wallet").balances["coin"], 3)

    def test_unknown_ack_retries_same_command_after_reopen_and_stale_window_refreshes(self):
        window = self.show(RulesWindow())
        candidate = apply_response_rule(_project(), ResponseEdit("pausePlay", _RULE, True))
        self.assertTrue(candidate.ok, candidate.diagnostics)
        self.adopt(window, candidate.package)
        control, runtime = self.open_game(window)
        for field in ("timing", "mode", "required"):
            runtime.responses["current"].pop(field, None)
        inspector = self.show(ResponseInspectorDialog(window, control))
        self.assertIn("收齐全员", inspector.summary.text())
        self.select(inspector.player, "甲")
        sent = []
        command = control.manager.response_command

        def lose_ack(session_id, command_id, op, args):
            reply = command(session_id, command_id, op, args)
            if op == "submit":
                sent.append((command_id, args.copy()))
                if len(sent) == 1:
                    raise OSError("lost acknowledgement")
            return reply

        with patch.object(control.manager, "response_command", side_effect=lose_ack):
            self.click(inspector.pass_button)
            self.assertIn("结果未明", inspector.summary.text())
            self.assertFalse(inspector.refresh_button.isEnabled())
            inspector.close()
            inspector = self.show(ResponseInspectorDialog(window, control))
            self.click(inspector.retry_button)
        self.assertEqual(sent, [sent[0], sent[0]])
        self.assertEqual(inspector.current["answers"], {"甲": ""})
        self.assertFalse(inspector.retry_button.isVisible())

        ref = {"windowId": inspector.current["windowId"]}
        self.assertTrue(command(control.session_id, "outsideSubmit", "submit",
                                dict(ref, player="乙", eventId=""))["ok"])
        self.assertTrue(command(control.session_id, "outsideResolve", "resolve", ref)["ok"])
        self.select(inspector.player, "乙")
        self.click(inspector.pass_button)
        self.assertIn("请刷新", inspector.status.text())
        self.assertIsNone(inspector.current)
        self.assertFalse(inspector.pass_button.isEnabled())
        self.assertEqual(len(runtime.responses["history"]), 1)

    def test_parent_instance_replaced_and_exit_delivery_appears_in_history(self):
        for destination, label in (("global", "转为全局投递"), ("discard", "丢弃")):
            with self.subTest(destination=destination):
                window = self.show(RulesWindow())
                candidate = apply_response_rule(_project(), ResponseEdit("pausePlay", dict(_RULE, onExit=destination), True))
                self.assertTrue(candidate.ok, candidate.diagnostics)
                self.adopt(window, candidate.package)
                _, runtime = self.open_game(window)
                inspector = self.show(ResponseInspectorDialog(window, window._debug_session))
                self.select(inspector.player, "甲")
                source = inspector.current["sourceInstance"]
                self.assertNotEqual(runtime.enter_state("S", runtime.flow_states["S"]), source)
                self.click(inspector.pass_button)
                self.assertIsNone(inspector.current)
                self.assertIn(label, inspector.status.text())
                record = json.loads(inspector.history.toPlainText())[-1]
                self.assertEqual(record["sourceInstance"], source)
                self.assertEqual(record["exitDelivery"], destination)
                self.assertEqual(record["answers"], {})
                self.assertEqual(runtime.state.region("wallet").balances["coin"], 5)

    def test_failed_response_keeps_payment_and_recovers_original(self):
        window = self.show(RulesWindow())
        candidate = apply_response_rule(_project(broken_result=True), ResponseEdit("pausePlay", _RULE, True))
        self.assertTrue(candidate.ok, candidate.diagnostics)
        self.adopt(window, candidate.package)
        control, runtime = self.open_game(window)
        inspector = self.show(ResponseInspectorDialog(window, control))
        source = inspector.current["sourceInstance"]
        self.select(inspector.player, "乙")
        self.click(inspector.pass_button)
        self.select(inspector.player, "甲")
        self.select(inspector.event_choice, "stop")
        self.click(inspector.submit_button)
        self.click(inspector.resolve_button)
        self.assertIn("响应执行失败", inspector.status.text())
        self.assertFalse(inspector.resolve_button.isEnabled())
        self.assertEqual(runtime.state.region("bank").balances.get("blocks"), 1, inspector.status.text())
        self.assertEqual(runtime.state.region("wallet").balances["coin"], 5)
        inspector.close()
        inspector = self.show(ResponseInspectorDialog(window, control))
        self.assertLessEqual(inspector.width(), 450)
        self.assertIn("响应执行失败", inspector.status.text())
        self.click(inspector.recover_button)
        self.assertIsNone(inspector.current)
        self.assertFalse(inspector.recover_button.isEnabled())
        self.assertEqual(runtime.flow_instance("S"), source)
        manager = control.manager
        self.assertTrue(manager.schedule_command(control.session_id, control.next_command_id(), "run")["ok"])
        self.assertEqual(runtime.state.region("bank").balances["blocks"], 1)
        self.assertEqual(runtime.state.region("wallet").balances["coin"], 3)
        self.assertEqual(runtime.state.placements["C9"].region_id, "D")
