"""Focused author transaction and Qt paths for the 0.2.12 lifecycle editor."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog

from native_author.debug_session import DebugSession
from native_author.host_lifecycle_dialog import (
    HostLifecycleDialog, HostLifecycleInspector, LifecycleCallForm, LifecycleSlotForm,
    _LiveOperationDialog, show_lifecycle_editor,
)
from native_author.lifecycle_rules import (
    LifecycleCall, LifecycleEdit, apply_host_lifecycle, call_parameters, slot_key,
)
from native_author.rules_document import empty_rules_project, read_rules_project, save_rules_project
from native_author.rules_window import RulesWindow
from tests.native_author.test_event_scope_lg1 import subscription_document
from tests.rules_v1.runtime.test_host_fields import open_match


MATCH = {"kind": "match", "instanceId": "$match"}


def timer(identifier="a", **kwargs):
    return {
        "target": MATCH, "timerId": identifier, "unit": "tick", "duration": 4,
        "start": "automatic", "while": "always", "suspension": "continue",
        "service": {"kind": "clock"}, "allowed": ["start", "pause", "resume", "adjust", "cancel"],
        "output": "empty", "delivery": "global", **kwargs,
    }


def register(identifier="votes", **kwargs):
    return {
        "target": MATCH, "registerId": identifier, "type": "string", "capacity": 2,
        "write": "replaceOwn", "release": "manual", "view": "rule",
        "allowed": ["write", "seal", "release"], **kwargs,
    }


def add(collection, row):
    return LifecycleEdit(collection, slot_key(collection, row), row, create=True)


class LifecycleModelTests(unittest.TestCase):
    def test_action_position_update_and_remove_preserve_existing_project(self):
        project = empty_rules_project(subscription_document())
        before = deepcopy(project)
        target = {"kind": "flow", "instanceId": "game", "stateId": "S_wait"}
        call = LifecycleCall("move", "result", "timers", target, call_parameters("timers", "a", "pause"))
        result = apply_host_lifecycle(project, [
            add("timers", timer(target=target)),
            LifecycleEdit("calls", "stop-clock", call, create=True),
        ])
        self.assertTrue(result.ok, result.diagnostics)
        doc = result.package["document"]
        self.assertEqual(doc["events"][0]["segments"]["resultInvocationIds"], ["play", "stop-clock", "advance"])
        self.assertEqual(doc["invocations"][-1]["receiverBinding"], target)
        self.assertEqual(project, before)
        moved = apply_host_lifecycle(result.package, LifecycleEdit(
            "calls", "stop-clock", LifecycleCall("move", "payment", "timers", target, call.parameters)))
        self.assertTrue(moved.ok, moved.diagnostics)
        self.assertEqual(moved.package["document"]["events"][0]["segments"]["paymentInvocationIds"], ["stop-clock"])
        cleared = apply_host_lifecycle(moved.package, LifecycleEdit("calls", "stop-clock", None))
        self.assertTrue(cleared.ok, cleared.diagnostics)
        self.assertEqual(cleared.package["document"]["events"], project["document"]["events"])

    def test_bad_reference_or_call_returns_diagnostic_without_mutation(self):
        project = empty_rules_project(subscription_document())
        before = deepcopy(project)
        invalid = [
            [add("timers", timer()), add("timers", timer())],
            [add("registers", register(type="integer", default=False))],
            [add("registers", register(release="deadline"))],
            [add("timers", timer(allowed=[])),
             LifecycleEdit("calls", "stop-clock",
                           LifecycleCall("move", "result", "timers", MATCH,
                                         call_parameters("timers", "a", "cancel")), create=True)],
        ]
        for edits in invalid:
            with self.subTest(edits=edits):
                result = apply_host_lifecycle(project, edits)
                self.assertFalse(result.ok)
                self.assertTrue(result.diagnostics[0].path)
                self.assertEqual(project, before)


class LifecycleQtTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def show(self, dialog):
        dialog.resize(430, 390)
        dialog.show()
        self.app.processEvents()
        self.addCleanup(dialog.close)
        return dialog

    def select(self, combo, value):
        index = next((i for i in range(combo.count()) if combo.itemData(i) == value), -1)
        self.assertGreaterEqual(index, 0, value)
        combo.setCurrentIndex(index)

    def accept(self, dialog):
        self.assertTrue(dialog.confirm.isEnabled(), dialog.status.text())
        QTest.mouseClick(dialog.confirm, Qt.MouseButton.LeftButton)
        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted, dialog.status.text())

    def test_fill_forms_staging_save_reopen_undo_and_redo(self):
        before = empty_rules_project(subscription_document())
        editor = self.show(HostLifecycleDialog(before))
        doc = editor._draft["document"]
        for identifier in ("a", "b"):
            form = self.show(LifecycleSlotForm(doc, "timers"))
            form.identifier.setText(identifier)
            form.duration.setText("4")
            self.accept(form)
            self.assertTrue(editor.stage(form.edit))
        self.assertEqual(editor.lists["timers"].count(), 2)
        self.assertEqual(editor._selected("timers"), slot_key("timers", timer("b")))

        form = self.show(LifecycleSlotForm(doc, "registers"))
        form.identifier.setText("votes")
        self.select(form.value_type, "enum")
        form.enum_values.setText("同意、反对")
        form.capacity.setValue(2)
        form.has_default.setChecked(True)
        self.select(form.value.dropdown, "反对")
        self.accept(form)
        self.assertTrue(editor.stage(form.edit))
        call = self.show(LifecycleCallForm(doc))
        call.identifier.setText("vote")
        self.select(call.event, "move")
        self.select(call.collection, "registers")
        self.select(call.operation_fields.operation, "write")
        self.select(call.operation_fields.value.dropdown, "同意")
        self.accept(call)
        self.assertTrue(editor.stage(call.edit))
        self.assertIs(editor.project, before)
        self.accept(editor)
        with TemporaryDirectory() as folder:
            path = Path(folder) / "计时寄存.json"
            saved = save_rules_project(editor.project, path)
            self.assertTrue(saved.ok, saved.diagnostics)
            restored = read_rules_project(path.read_text(encoding="utf-8"))
        self.assertTrue(restored.ok, restored.diagnostics)
        config = restored.package["document"]["initialSetup"]["hostLifecycle"]
        self.assertEqual([row["timerId"] for row in config["timers"]], ["a", "b"])
        self.assertEqual(config["registers"][0]["default"], "反对")
        self.assertEqual(restored.package["document"]["invocations"][-1]["parameters"],
                         {"slotRef": {"registerId": "votes", "operation": "write"}, "value": "同意"})

        _, session = open_match(restored.package["document"])
        trace = session.port.step()
        self.assertFalse(trace.diagnostic, trace.diagnostic)
        self.assertEqual(session.runtime.state.host_slots["registers"][0]["entries"][0]["value"], "同意")

        window = RulesWindow()
        self.addCleanup(window.deleteLater)
        window._adopt_agent(before)
        window._mark_clean()
        with patch("native_author.host_lifecycle_dialog.HostLifecycleDialog", return_value=editor):
            editor.exec = editor.result
            self.assertTrue(show_lifecycle_editor(window))
        self.assertEqual(window.applied, restored.package)
        window.undo_button.click()
        self.assertEqual(window.applied, before)
        window.redo_button.click()
        self.assertEqual(window.applied, restored.package)

    def test_invalid_draft_stays_open_and_escape_keeps_original(self):
        project = empty_rules_project(subscription_document())
        dialog = self.show(HostLifecycleDialog(project))
        dialog.stage(add("registers", register(release="deadline")))
        QTest.mouseClick(dialog.confirm, Qt.MouseButton.LeftButton)
        self.assertTrue(dialog.isVisible())
        self.assertIn("到期释放", dialog.status.text())
        QTest.keyClick(dialog, Qt.Key.Key_Escape)
        self.assertIs(dialog.project, project)
        self.assertFalse(dialog.changed)

    def test_actual_session_clock_and_register_operation(self):
        result = apply_host_lifecycle(empty_rules_project(subscription_document()), [
            add("timers", timer()), add("timers", timer("b")), add("registers", register()),
        ])
        self.assertTrue(result.ok, result.diagnostics)
        manager, session = open_match(result.package["document"])
        window = RulesWindow()
        self.addCleanup(window.deleteLater)
        control = DebugSession(manager, session.session_id)
        window._debug_session = control
        inspector = self.show(HostLifecycleInspector(window, control))
        self.assertIn("当前逻辑刻 0", inspector.clock.text())
        inspector.now.setText("4")
        QTest.mouseClick(inspector.advance_button, Qt.MouseButton.LeftButton)
        self.assertIn("操作已执行", inspector.status.text())
        self.assertIn("当前逻辑刻 4", inspector.clock.text())
        slots = session.runtime.state.host_slots
        self.assertEqual(len(slots["rounds"]), 1)
        self.assertEqual({row["timerId"] for row in slots["rounds"][0]["items"]}, {"a", "b"})
        self.assertIn("2 项到期", inspector.outputs["rounds"].toPlainText())

        for operation, value in (("write", "同意"), ("seal", None), ("write", "拒绝"), ("release", None)):
            self.run_live_operation(inspector, "registers", register(), operation, value)
            if value == "拒绝":
                self.assertIn("已封存", inspector.status.text())
            else:
                self.assertIn("操作已执行", inspector.status.text())
        releases = session.runtime.state.host_slots["releases"]
        self.assertEqual(len(releases), 1)
        self.assertEqual(releases[0]["entries"][0]["value"], "同意")
        self.assertIn("同意", inspector.outputs["releases"].toPlainText())

    def run_live_operation(self, inspector, collection, row, operation, value=None):
        index = next((index for index in range(inspector.slot.count())
                      if inspector.slot.itemData(index)[:2] == (collection, slot_key(collection, row))), -1)
        self.assertGreaterEqual(index, 0)
        inspector.slot.setCurrentIndex(index)

        def interact(form):
            self.show(form)
            self.select(form.fields.operation, operation)
            if isinstance(value, dict):
                self.select(form.fields.value.dropdown, value)
            elif value is not None:
                form.fields.value.text.setText(value)
            self.accept(form)
            return form.result()

        with patch.object(_LiveOperationDialog, "exec", new=interact):
            QTest.mouseClick(inspector.operate_button, Qt.MouseButton.LeftButton)

    def test_reference_picker_and_timer_default_preserve_canonical_values(self):
        before = empty_rules_project(subscription_document())
        editor = self.show(HostLifecycleDialog(before))
        document = editor._draft["document"]
        form = self.show(LifecycleSlotForm(document, "registers"))
        form.identifier.setText("object")
        self.select(form.value_type, "reference")
        form.has_default.setChecked(True)
        reference = {"matchId": "$match", "kind": "material", "instanceId": "C9"}
        self.select(form.value.dropdown, reference)
        self.accept(form)
        self.assertTrue(editor.stage(form.edit))
        clock = self.show(LifecycleSlotForm(document, "timers"))
        clock.identifier.setText("default-out")
        self.select(clock.output, "default")
        clock.value.text.setText('"超时"')
        self.accept(clock)
        self.assertTrue(editor.stage(clock.edit))
        self.accept(editor)
        config = editor.project["document"]["initialSetup"]["hostLifecycle"]
        self.assertEqual(config["registers"][0]["default"], reference)
        self.assertEqual(config["timers"][0]["value"], "超时")
