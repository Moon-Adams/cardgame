"""Free factions and hidden generic writes through the native editor and scheduler."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialogButtonBox

from native_author.role_effects_dialog import RoleEffectDialog
from native_author.rules_document import empty_rules_project, save_rules_project
from native_author.rules_window import RulesWindow
from native_author.secret_role_dialog import FactionDialog, RolePhaseDialog, SecretRoleDialog
from region_event_session import RegionEventSessionManager
from rules_v1.application.observer_service import ObserverService
from rules_v1.compiler.host_fields import FieldError
from rules_v1.compiler.role_rules import FREE_KIND, KIND, compile_roles
from rules_v1.runtime.host_fields import read_field
from tests.rules_v1.runtime import test_role_rules as legacy


def free_project(*, amount=1, winners=("none", "none", "none")):
    doc = legacy.project()
    doc["queries"] = [
        dict(id=f"{seat}.charge", kind="host-field/1", field="charge",
             target=dict(kind="player", instanceId=seat), type="integer", source="instance",
             default=2, min=0, max=4, view="rule", writes=["add", "subtract"])
        for seat in legacy.SEATS
    ]
    profile = doc["initialSetup"]["roleRules"]
    profile["version"] = FREE_KIND
    profile.pop("oppositionWin")
    profile["factions"] = [dict(name=name, win=win) for name, win in
                          zip(("village", "wanderer", "shade"), winners, strict=True)]
    profile["roles"][1]["faction"] = "wanderer"
    profile["phases"].pop()
    profile["phases"][0].update(effect="actions", effects=[
        dict(target="selected", field="charge", operation="add", value=2),
        dict(target="selected", field="charge", operation="subtract", value=1),
        dict(target="actor", field="charge", operation="subtract", value=amount),
    ])
    return doc


class FreeRoleRuntimeTests(unittest.TestCase):
    def setup_game(self, doc):
        self.case = legacy.RoleRulesTests()
        self.case.setUp()
        manager, session = legacy.open_match(doc)
        roles = self.case.assign(manager, session)
        service = ObserverService(session.runtime)
        principals = {seat: service.grant(seat) for seat in legacy.SEATS}
        return manager, session, roles, service, principals

    def test_ordered_private_writes_save_and_resume(self):
        doc = free_project()
        self.assertEqual([row["kind"] for row in compile_roles(doc)], [KIND] * 3)
        manager, session, roles, service, principals = self.setup_game(doc)
        actor, target = roles["seer"][0], roles["hunter"][0]
        self.case.bind(manager, session)
        self.case.submit(service, principals[actor], target)
        self.case.lock(manager, session)
        self.case.run_event(manager, session, "inspect", "day")
        runtime = session.runtime
        self.assertEqual(read_field(runtime, f"{actor}.charge", internal=True), 1)
        self.assertEqual(read_field(runtime, f"{target}.charge", internal=True), 3)
        self.assertEqual([(row["host"], row["before"], row["after"]) for row in runtime.state.host_history],
                         [(target, 2, 4), (target, 4, 3), (actor, 2, 1)])
        self.assertEqual(legacy.records(service.project(service.grant(None))), [])
        for seat, claim in principals.items():
            projected = service.project(claim)
            self.assertNotIn("charge", str(projected))
            self.assertTrue(all("inspected" not in row for row in legacy.records(projected)))
        self.assertIsNone(runtime.state.role_data["winner"])
        with TemporaryDirectory() as directory:
            path = Path(directory) / "free-roles.sqlite"
            manager.save_match(session.session_id, path)
            _, restored = legacy.open_match(doc, path)
            self.assertEqual(restored.runtime.state.host_history, runtime.state.host_history)
            self.assertEqual(restored.runtime.state.role_data, runtime.state.role_data)

    def test_out_of_range_rolls_back_entire_result(self):
        manager, session, roles, service, principals = self.setup_game(free_project(amount=3))
        self.case.bind(manager, session)
        self.case.submit(service, principals[roles["seer"][0]], roles["hunter"][0])
        self.case.lock(manager, session)
        runtime = session.runtime
        state = runtime.state
        reply = manager.schedule_command(session.session_id, self.case.token(), "run")
        self.assertTrue(any(row.get("segmentStatus") == "result_error" for row in reply["traceAll"]), reply)
        self.assertEqual(runtime.state.host_values, state.host_values)
        self.assertEqual(runtime.state.host_history, state.host_history)
        self.assertEqual(runtime.state.marker_data, state.marker_data)
        self.assertEqual(runtime.state.role_data, state.role_data)
        self.assertEqual(runtime.flow_states["game"], "night")

    def test_three_factions_keep_independent_wins(self):
        manager, session, roles, service, principals = self.setup_game(
            free_project(winners=("parity", "parity", "none")))
        runtime = session.runtime
        for index, victim in enumerate(roles["shade"]):
            self.case.bind(manager, session)
            self.case.submit(service, principals[roles["seer"][0]], None)
            self.case.lock(manager, session)
            self.case.run_event(manager, session, "inspect", "day")
            self.case.bind(manager, session)
            for seat, principal in principals.items():
                if seat not in runtime.state.role_data["dead"]:
                    self.case.submit(service, principal, victim if seat != victim else None)
            self.case.lock(manager, session)
            self.case.run_event(manager, session, "eliminate", "night" if index == 0 else "day")
            if index == 0:
                self.assertIsNone(runtime.state.role_data["winner"])
        self.assertEqual(runtime.state.role_data["winner"], ["village", "wanderer"])
        self.assertEqual(runtime.host.lifecycle.lifecycle, "ended")
        self.assertEqual(legacy.records(service.project(service.grant(None)))[-1],
                         dict(winner="village、wanderer"))

    def test_identity_can_leave_victory_to_an_ordinary_end_event(self):
        doc = free_project()
        profile = doc["initialSetup"]["roleRules"]
        profile.update(phases=[], nextState=None)
        doc["events"].append(dict(id="close", flowId="game", binding=dict(state="setup"), priority=1,
                                  segments=dict(paymentInvocationIds=[], resultInvocationIds=["finish"])))
        doc["invocations"].append(dict(id="finish", flowId="game", eventId="close",
                                       methodBinding=dict(methodId="M.END"),
                                       receiverBinding=dict(kind="match", instanceId="$match"),
                                       parameters=dict(reason="normal", source="close")))
        manager = RegionEventSessionManager()
        opened = manager.open(dict(package=doc, entries=[dict(eventId="assign"), dict(eventId="close")],
                                   planSource="author"))
        self.assertTrue(opened["ok"], opened)
        session = manager.sessions[opened["sessionId"]]
        result = manager.schedule_command(session.session_id, "ordinary-end", "run")
        self.assertTrue(result["ok"], result)
        self.assertEqual(session.runtime.host.lifecycle.lifecycle, "ended")
        self.assertTrue(session.runtime.state.role_data["roles"])
        self.assertIsNone(session.runtime.state.role_data["winner"])
        service = ObserverService(session.runtime)
        self.assertEqual(legacy.records(service.project(service.grant(None))), [])

    def test_incomplete_or_public_attributes_are_rejected(self):
        for missing in ("scope", "seat", "operation"):
            with self.subTest(missing=missing):
                doc = free_project()
                if missing == "scope":
                    doc["queries"][0]["view"] = "public"
                elif missing == "seat":
                    doc["queries"].pop()
                else:
                    doc["queries"][0]["writes"] = ["add"]
                with self.assertRaisesRegex(FieldError, "/phases/0/effects/"):
                    compile_roles(doc)


class FreeRoleEditorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def click(self, widget):
        self.assertTrue(widget.isEnabled(), widget.text())
        QTest.mouseClick(widget, Qt.MouseButton.LeftButton)

    def modal(self, cls, button, action):
        errors = []

        def work():
            dialog = self.app.activeModalWidget()
            try:
                self.assertIsInstance(dialog, cls)
                action(dialog)
                self.click(dialog.buttons.button(QDialogButtonBox.StandardButton.Ok))
                self.assertFalse(dialog.isVisible(), dialog.notice.text())
            except BaseException as error:
                errors.append(error)
                if dialog:
                    dialog.reject()

        QTimer.singleShot(0, work)
        self.click(button)
        if errors:
            raise errors[0]

    def test_edit_faction_and_actions_then_save_reopen(self):
        doc = free_project()
        expected = deepcopy(doc["initialSetup"]["roleRules"])
        with TemporaryDirectory() as directory:
            path = Path(directory) / "roles.json"
            saved = save_rules_project(empty_rules_project(doc), path)
            self.assertTrue(saved.ok, saved.diagnostics)
            window = RulesWindow()
            window.resize(720, 650)
            window.show()
            self.addCleanup(window.close)
            self.addCleanup(window._mark_clean)
            self.assertTrue(window.open_project(path))

            def rename(dialog):
                dialog.resize(470, 530)
                dialog.factions.list.setCurrentRow(1)
                self.modal(FactionDialog, dialog.factions.change, lambda row: row.name.setText("ranger"))
                self.modal(FactionDialog, dialog.factions.add, lambda row: row.name.setText("temporary"))
                self.click(dialog.factions.remove)

            self.modal(SecretRoleDialog, window.secret_role_editor_button, rename)
            expected["factions"][1]["name"] = "ranger"
            expected["roles"][1]["faction"] = "ranger"

            def phases(dialog):
                dialog.phases.list.setCurrentRow(0)

                def skills(phase):
                    phase.actions.list.setCurrentRow(2)
                    self.modal(RoleEffectDialog, phase.actions.change, lambda row: row.amount.setText("2"))
                    self.click(phase.actions.up)

                self.modal(RolePhaseDialog, dialog.phases.change, skills)

            self.modal(SecretRoleDialog, window.role_phases_button, phases)
            actions = expected["phases"][0]["effects"]
            actions[2]["value"] = 2
            actions[1], actions[2] = actions[2], actions[1]
            self.assertTrue(window.save_project())
            self.assertTrue(window.open_project(path))
            self.assertEqual(window.applied["document"]["initialSetup"]["roleRules"], expected)


if __name__ == "__main__":
    unittest.main()
