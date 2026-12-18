"""Native E10f editor interactions, saved package and real session entry."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialogButtonBox, QScrollArea

from native_author.input_dialog import InputInspectorDialog
from native_author.observer_dialog import ObserverInspectorDialog
from native_author.rules_document import empty_rules_project, save_rules_project
from native_author.rules_window import RulesWindow
from native_author.secret_role_dialog import RoleDialog, RolePhaseDialog, SecretRoleDialog
from tests.rules_v1.runtime.test_role_rules import SEATS, identity, project, records


class RoleEditorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def click(self, button):
        self.assertTrue(button.isEnabled(), button.text())
        QTest.mouseClick(button, Qt.MouseButton.LeftButton)
        self.app.processEvents()

    def choose(self, combo, item):
        index = combo.findData(item)
        self.assertGreaterEqual(index, 0, item)
        combo.setCurrentIndex(index)

    def modal(self, cls, button, edit):
        errors = []

        def work():
            form = self.app.activeModalWidget()
            try:
                self.assertIsInstance(form, cls)
                edit(form)
                self.click(form.buttons.button(QDialogButtonBox.StandardButton.Ok))
                if form.isVisible():
                    self.fail(form.notice.text())
            except BaseException as error:
                errors.append(error)
                if form is not None:
                    form.reject()

        QTimer.singleShot(0, work)
        self.click(button)
        if errors:
            raise errors[0]

    def configure_role(self, form, data):
        form.identifier.setText(data["id"])
        form.count.setValue(data["count"])
        self.choose(form.faction, data["faction"])
        self.choose(form.audience, data["audience"])

    def configure_phase(self, form, data):
        for key, combo in (("kind", form.kind), ("inputId", form.source), ("eventId", form.event),
                           ("tie", form.tie)):
            self.choose(combo, data[key])
        if data["kind"] != "vote":
            for key, combo in (("roleId", form.role), ("effect", form.effect), ("markerDef", form.marker)):
                self.choose(combo, data[key])

    def evidence(self, widget, filename):
        if directory := os.environ.get("CARDGAME_ROLE_EVIDENCE"):
            self.app.processEvents()
            self.assertTrue(widget.grab().save(str(Path(directory) / filename)))

    def test_add_roles_and_phases_at_narrow_size_then_save_reopen(self):
        doc = project()
        expected = doc["initialSetup"].pop("roleRules")
        window = RulesWindow()
        window.resize(720, 650)
        window.show()
        self.addCleanup(window.close)
        self.addCleanup(window._mark_clean)
        with TemporaryDirectory() as directory:
            path = Path(directory) / "secret.json"
            saved = save_rules_project(empty_rules_project(doc), path)
            self.assertTrue(saved.ok, saved.diagnostics)
            self.assertTrue(window.open_project(path))

            def create(form):
                form.resize(465, 530)
                self.choose(form.mode, "legacy")
                self.choose(form.flow, expected["flowId"])
                self.choose(form.assign, expected["assignEventId"])
                form.majority.setText("village")
                form.opposition.setText("shade")
                self.assertFalse(form.buttons.button(QDialogButtonBox.StandardButton.Ok).isEnabled())
                self.assertIn("人数", form.notice.text())
                self.assertNotIn("roleRules", window.applied["document"]["initialSetup"])
                for row in expected["roles"]:
                    self.modal(RoleDialog, form.roles.add, lambda child: self.configure_role(child, row))
                scroll = form.findChild(QScrollArea)
                scroll.ensureWidgetVisible(form.role_count)
                self.evidence(form, "role-editor.png")

            self.modal(SecretRoleDialog, window.secret_role_editor_button, create)
            self.assertEqual(window.applied["document"]["initialSetup"]["roleRules"]["version"], "assignment/1")

            def phases(form):
                for row in expected["phases"]:
                    self.modal(RolePhaseDialog, form.phases.add, lambda child: self.configure_phase(child, row))
                form.phases.list.setCurrentRow(1)
                self.click(form.phases.up)
                self.click(form.phases.down)
                self.assertEqual(form.notice.text(), "")

            self.modal(SecretRoleDialog, window.role_phases_button, phases)
            self.assertEqual(window.applied["document"]["initialSetup"]["roleRules"], expected)
            self.assertTrue(window.save_project())
            reopened = RulesWindow()
            reopened.show()
            self.addCleanup(reopened.close)
            self.assertTrue(reopened.open_project(path))
            self.assertEqual(reopened.applied["document"]["initialSetup"]["roleRules"], expected)
            reopened.debug_flow_box.setCurrentText("game")
            reopened.debug_event_box.setCurrentText("assign")
            self.assertTrue(reopened.run_debug_start())
            control = reopened._debug_session
            manager = control.manager
            session = manager.sessions[control.session_id]
            self.assertEqual(session.runtime.flow_states["game"], "setup")
            assigned = manager.schedule_command(session.session_id, control.next_command_id(), "run")
            self.assertTrue(assigned["ok"], assigned)
            self.assertEqual(session.runtime.flow_states["game"], "night")
            roles = identity(session.runtime)
            seer, shade = roles["seer"][0], roles["shade"][0]

            inspector = InputInspectorDialog(reopened, control)
            inspector.show()
            self.addCleanup(inspector.close)
            self.click(inspector.open_button)
            self.choose(inspector.player, seer)
            self.assertEqual(inspector.role_choice.count(), 4)
            self.assertEqual(inspector.role_choice.findData(SEATS.index(seer) + 1), -1)
            self.choose(inspector.role_choice, SEATS.index(shade) + 1)
            self.evidence(inspector, "night-picker.png")
            inspector.close()

            observer = ObserverInspectorDialog(reopened, control)
            observer.show()
            self.addCleanup(observer.close)
            self.choose(observer.seats, seer)
            self.click(observer.take_button)
            self.assertEqual(records(observer.view), [dict(playerId=seer, role="seer", faction="village")])
            index = next(index for index, entry in enumerate(observer.candidates)
                         if entry[3]["value"] == SEATS.index(shade) + 1)
            self.choose(observer.choices, index)
            self.click(observer.submit_button)
            self.choose(observer.receipts, 0)
            self.click(observer.lock_button)
            self.assertTrue(session.runtime.input_sealed)
            self.click(observer.handoff_button)
            self.choose(observer.seats, None)
            self.click(observer.take_button)
            self.assertEqual(records(observer.view), [])
            self.assertEqual(observer.candidates, [])
            settled = manager.schedule_command(session.session_id, control.next_command_id(), "run")
            self.assertTrue(settled["ok"], settled)
            self.assertEqual(session.runtime.flow_states["game"], "day")
            self.click(observer.refresh_button)
            self.assertEqual(records(observer.view), [])
            observer.tabs.setCurrentWidget(observer.trees["records"])
            self.evidence(observer, "public-after-night.png")
            self.click(observer.handoff_button)
            self.click(observer.leave_button)


if __name__ == "__main__":
    unittest.main()
