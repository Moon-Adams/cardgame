"""Qt authoring and live inspection of real host values and commits."""
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog

from native_author.host_fields_dialog import HostFieldForm, HostFieldsDialog, HostInspectorDialog, HostWriteForm
from native_author.host_fields_dialog import show_host_editor
from native_author.host_rules import HostFieldEdit, HostWrite, apply_host_fields
from native_author.rules_document import empty_rules_project, read_rules_project, save_rules_project
from native_author.rules_window import RulesWindow
from rules_v1.runtime.match_runtime import InvocationRequest
from tests.native_author.test_event_scope_lg1 import subscription_document
from tests.native_author.test_play_action_dialog import e02c_document
from tests.rules_v1.runtime.test_host_fields import game, health, open_match


def attack(session):
    runtime = session.runtime
    identifier = runtime.compiled.eventIndex["move"]["segments"]["resultInvocationIds"][0]
    return runtime.submit_invocation(InvocationRequest(
        requestId="attack-1", matchId=session.match_id, stateInstance=runtime.state_instance,
        invocationSpecId=identifier, playerId="p1", inputVersion=runtime.revision,
        viewGeneration=runtime.revision))


class HostEditModelTests(unittest.TestCase):
    def test_write_position_move_and_remove_preserve_other_calls(self):
        project = empty_rules_project(subscription_document())
        before = deepcopy(project)
        edits = [HostFieldEdit("field", "a", health("a"), create=True),
                 HostFieldEdit("write", "damage", HostWrite("move", "result", "a", "subtract", 2), create=True)]
        result = apply_host_fields(project, edits)
        self.assertTrue(result.ok, result.diagnostics)
        doc = result.package["document"]
        self.assertEqual(doc["events"][0]["segments"]["resultInvocationIds"], ["play", "damage", "advance"])
        self.assertEqual(doc["invocations"][:-1], before["document"]["invocations"])
        self.assertEqual(project, before)

        reset = HostFieldEdit("write", "damage", HostWrite("move", "payment", "a", "reset"))
        moved = apply_host_fields(result.package, reset)
        self.assertTrue(moved.ok, moved.diagnostics)
        doc = moved.package["document"]
        self.assertEqual(doc["events"][0]["segments"], {
            "paymentInvocationIds": ["damage"], "resultInvocationIds": ["play", "advance"]})
        self.assertEqual(doc["invocations"][-1]["parameters"], {"fieldPath": "生命", "operation": "reset"})
        removed = apply_host_fields(moved.package, HostFieldEdit("write", "damage", None))
        self.assertTrue(removed.ok, removed.diagnostics)
        self.assertEqual(removed.package["document"]["events"], before["document"]["events"])

    def test_reject_duplicate_invalid_values_cycle_and_referenced_remove(self):
        project = empty_rules_project(game())
        unchanged = deepcopy(project)
        changes = [
            HostFieldEdit("field", "duplicate", health("duplicate"), create=True),
            HostFieldEdit("field", "a", health("a", min=11)),
            HostFieldEdit("field", "delta", dict(project["document"]["queries"][-1], left="delta")),
            HostFieldEdit("field", "a", None),
        ]
        for edit in changes:
            with self.subTest(edit=edit):
                result = apply_host_fields(project, edit)
                self.assertFalse(result.ok)
                self.assertTrue(result.diagnostics)
                self.assertEqual(project, unchanged)

    def test_round_trip_real_state_target_and_explicit_null(self):
        project = empty_rules_project(subscription_document())
        target = {"kind": "flow", "instanceId": "game", "stateId": "S_wait"}
        field = {"kind": "host-field/1", "id": "state", "field": "备注", "target": target, "type": "string",
                 "source": "instance", "default": "", "initial": None, "nullable": True, "reset": "",
                 "writes": ["set", "reset"], "view": "rule"}
        result = apply_host_fields(project, [
            HostFieldEdit("field", "state", field, create=True),
            HostFieldEdit("write", "stateReset", HostWrite("move", "payment", "state", "reset"), create=True),
        ])
        self.assertTrue(result.ok, result.diagnostics)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "实状态.json"
            saved = save_rules_project(result.package, path)
            self.assertTrue(saved.ok, saved.diagnostics)
            opened = read_rules_project(path.read_text(encoding="utf-8"))
        self.assertTrue(opened.ok, opened.diagnostics)
        doc = opened.package["document"]
        self.assertEqual(doc["queries"][0], field)
        self.assertEqual(doc["invocations"][-1]["receiverBinding"], target)
        _, live = open_match(doc)
        view = HostInspectorDialog(live.runtime)
        self.addCleanup(view.close)
        self.assertIn("空值", view.current.toPlainText())
        self.assertEqual(attack(live).status, "accepted")
        view.refresh()
        self.assertIn("当前不存在", view.current.toPlainText())
        self.assertIn("空值 → 空文字", view.records.toPlainText())

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])


class HostDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def show(self, dialog):
        dialog.resize(410, 385)
        dialog.show()
        self.app.processEvents()
        self.addCleanup(dialog.close)
        return dialog

    def select(self, combo, value):
        index = next((i for i in range(combo.count()) if combo.itemData(i) == value), -1)
        self.assertGreaterEqual(index, 0, value)
        combo.setCurrentIndex(index)

    def accept(self, dialog):
        self.assertTrue(dialog.confirm.isEnabled())
        QTest.mouseClick(dialog.confirm, Qt.MouseButton.LeftButton)
        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted, dialog.status.text())

    def test_qt_create_same_name_fields_then_bind_save_and_inspect_actual_result(self):
        before = empty_rules_project(subscription_document())
        editor = self.show(HostFieldsDialog(before))
        for field_id, player in (("a", "p1"), ("b", "p2")):
            form = self.show(HostFieldForm(editor._draft["document"]))
            form.identifier.setText(field_id)
            form.name.setText("生命")
            self.select(form.target, {"kind": "player", "instanceId": player})
            form.values["default"].text.setText("10")
            form.unit.setText("点")
            form.minimum.setText("0")
            form.maximum.setText("20")
            form.writes["subtract"].setChecked(True)
            self.accept(form)
            self.assertTrue(editor.stage(form.edit))
        doc = editor._draft["document"]
        difference = self.show(HostFieldForm(doc))
        difference.identifier.setText("lead")
        difference.name.setText("生命差")
        self.select(difference.source, "difference")
        difference.unit.setText("点")
        self.select(difference.left, "b")
        self.select(difference.right, "a")
        self.accept(difference)
        self.assertTrue(editor.stage(difference.edit))
        write = self.show(HostWriteForm(doc))
        write.identifier.setText("damage")
        self.select(write.event, "move")
        self.select(write.segment, "result")
        self.select(write.field, "a")
        self.select(write.operation, "subtract")
        write.value.text.setText("2")
        self.accept(write)
        self.assertTrue(editor.stage(write.edit))
        self.assertIs(editor.project, before)
        self.accept(editor)

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "生命.json"
            result = save_rules_project(editor.project, path)
            self.assertTrue(result.ok, result.diagnostics)
            restored = read_rules_project(path.read_text(encoding="utf-8"))
        _, session = open_match(restored.package["document"])
        inspect = self.show(HostInspectorDialog(session.runtime))
        self.assertIn("生命差（lead）　0 点", inspect.current.toPlainText())
        self.assertEqual(attack(session).status, "accepted")
        inspect.refresh()
        current = inspect.current.toPlainText()
        self.assertIn("生命（a）　8 点", current)
        self.assertIn("生命（b）　10 点", current)
        self.assertIn("生命差（lead）　2 点", current)
        self.assertIn("结果段 · damage · 请求 attack-1", inspect.records.toPlainText())
        inspect.host.setText("p2")
        inspect.refresh()
        self.assertIn("没有符合", inspect.records.toPlainText())
        inspect.host.setText("p1")
        inspect.request.setText("other")
        inspect.refresh()
        self.assertIn("没有符合", inspect.records.toPlainText())
        inspect.request.setText("attack-1")
        self.select(inspect.kind, "player")
        self.select(inspect.operation, "subtract")
        self.select(inspect.order, False)
        inspect.limit.setValue(1)
        inspect.refresh()
        self.assertIn("10 → 8", inspect.records.toPlainText())

    def test_observer_does_not_reveal_hidden_field_or_history(self):
        doc = game()
        doc["queries"][0]["view"] = "owner"
        doc["queries"] = doc["queries"][:-1]
        _, session = open_match(doc)
        self.assertEqual(attack(session).status, "accepted")
        dialog = self.show(HostInspectorDialog(session.runtime))
        self.assertIn("阵营（team）　蓝", dialog.current.toPlainText())
        self.select(dialog.viewer, ("viewer", "p2"))
        self.assertIn("阵营（team）　蓝", dialog.current.toPlainText())
        self.assertNotIn("生命（a）", dialog.current.toPlainText())
        self.assertNotIn("10 → 8", dialog.records.toPlainText())
        self.select(dialog.viewer, ("viewer", "p1"))
        self.assertNotIn("阵营", dialog.current.toPlainText())
        self.assertIn("10 → 8", dialog.records.toPlainText())
        self.assertNotIn("attack-1", dialog.records.toPlainText())

    def test_existing_card_write_is_separate_from_same_named_player_field(self):
        doc = game()
        card = next(row for row in doc["definitions"] if row["id"] == "card")
        card["body"]["cardAttributes"]["生命"] = {
            "type": "integer", "default": 12, "writes": {"H.WRITE": ["set"]},
        }
        card_write = {
            "id": "cardLife", "eventId": "move", "flowId": "game",
            "receiverBinding": {"kind": "material", "instanceId": "C9"},
            "methodBinding": {"methodId": "H.WRITE"},
            "parameters": {"fieldPath": "生命", "operation": "set", "value": 9},
        }
        doc["invocations"].append(card_write)
        doc["events"][0]["segments"]["resultInvocationIds"].insert(1, "cardLife")
        project = empty_rules_project(doc)
        dialog = self.show(HostFieldsDialog(project))
        self.assertEqual(dialog.lists["write"].count(), 1)
        self.assertIn("damage", dialog.lists["write"].item(0).text())
        self.assertTrue(dialog.stage(HostFieldEdit("write", "damage", HostWrite("move", "result", "a", "set", 8))))
        self.accept(dialog)
        self.assertEqual(dialog.project["document"]["invocations"][-1], card_write)
        result = apply_host_fields(project, HostFieldEdit("write", "cardLife", None))
        self.assertFalse(result.ok)

    def test_cycle_keeps_editor_open_and_escape_preserves_project(self):
        project = empty_rules_project(game())
        dialog = self.show(HostFieldsDialog(project))
        copied = dict(project["document"]["queries"][-1], left="delta")
        self.assertTrue(dialog.stage(HostFieldEdit("field", "delta", copied)))
        QTest.mouseClick(dialog.confirm, Qt.MouseButton.LeftButton)
        self.assertTrue(dialog.isVisible())
        self.assertIn("成环", dialog.status.text())
        QTest.keyClick(dialog, Qt.Key.Key_Escape)
        self.assertIs(dialog.project, project)
        self.assertFalse(dialog.changed)
        self.assertEqual(project["document"]["queries"][-1]["left"], "b")

    def test_old_format_disabled_and_window_uses_undo_history(self):
        project = empty_rules_project(subscription_document())
        old = deepcopy(project)
        old["document"].update(schemaVersion="0.2.11", semanticVersion="0.2.11")
        dialog = self.show(HostFieldsDialog(old))
        self.assertFalse(dialog.actions["field"][0].isEnabled())
        self.assertIn("另存升级", dialog.status.text())

        window = RulesWindow()
        self.addCleanup(window.deleteLater)
        window._adopt_agent(project)
        window._mark_clean()
        result = apply_host_fields(project, HostFieldEdit("field", "a", health("a"), create=True))
        self.assertTrue(result.ok, result.diagnostics)
        with patch("native_author.host_fields_dialog.HostFieldsDialog") as form:
            form.return_value.exec.return_value = QDialog.DialogCode.Accepted
            form.return_value.changed = True
            form.return_value.project = result.package
            self.assertTrue(show_host_editor(window))
        self.assertEqual(window.applied, result.package)
        self.assertTrue(window.undo_button.isEnabled())
        window.undo_button.click()
        self.assertEqual(window.applied, project)
        window.redo_button.click()
        self.assertEqual(window.applied, result.package)


    def test_old_project_uses_existing_upgrade_copy_and_preserves_source(self):
        project = empty_rules_project(e02c_document(2))
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "旧工程.json"
            target = Path(folder) / "宿主属性.json"
            self.assertTrue(save_rules_project(project, source).ok)
            saved_bytes = source.read_bytes()
            window = RulesWindow(str(source))
            self.addCleanup(window.deleteLater)
            self.assertEqual(window.applied["document"]["schemaVersion"], "0.2.11")

            def dialog_for(upgraded, parent, *, upgrade):
                self.assertTrue(upgrade)
                self.assertEqual(upgraded["document"]["schemaVersion"], "0.2.12")
                dialog = HostFieldsDialog(upgraded, parent)
                dialog.stage(HostFieldEdit("field", "a", health("a"), create=True))
                dialog.accept()
                dialog.exec = dialog.result
                return dialog

            with patch("native_author.host_fields_dialog.HostFieldsDialog", side_effect=dialog_for), patch(
                "native_author.host_fields_dialog.QFileDialog.getSaveFileName", side_effect=[
                    ("", ""), (str(source), ""), (str(target), ""),
                ]
            ):
                self.assertFalse(show_host_editor(window))
                self.assertFalse(show_host_editor(window))
                self.assertEqual(window.path, source)
                self.assertTrue(show_host_editor(window))
            self.assertEqual(source.read_bytes(), saved_bytes)
            self.assertEqual(window.path, target)
            self.assertFalse(window._unsaved_changes)
            self.assertFalse(window.undo_button.isEnabled())
            restored = read_rules_project(target.read_text(encoding="utf-8"))
            self.assertEqual(restored.package["document"]["queries"][0]["id"], "a")


if __name__ == "__main__":
    unittest.main()
