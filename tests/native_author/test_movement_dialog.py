"""Qt author movement, persistence and live step paths for R4 0.2.12."""

from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog

from native_author.debug_session import DebugSession
from native_author.movement_dialog import (
    MovementCallForm, MovementDialog, MovementInspector, MovementQueryDialog, MovementRouteForm, show_movement_editor,
)
from native_author.movement_rules import MoveRuleEdit, MovementCall, apply_movement_rules
from native_author.rules_document import empty_rules_project, read_rules_project, save_rules_project
from native_author.rules_window import RulesWindow
from region_event_session import RegionEventSessionManager
from tests.native_author.test_play_action_dialog import e02c_document


def movement_project():
    doc = e02c_document(2)
    doc.update(schemaVersion="0.2.12", semanticVersion="0.2.12")
    doc["definitions"] += [
        {"id": "R_one", "kind": "region"},
        {"id": "R_two", "kind": "region"},
        {"id": "map-template", "kind": "material", "body": {
            "materialKind": "map", "map": {"locations": ["start", "one", "two"]},
        }},
        {"id": "pawn-template", "kind": "material", "body": {"materialKind": "pawn"}},
    ]
    doc["initialSetup"]["materials"] = [
        {"id": identifier, "definitionId": definition}
        for identifier, definition in (("board", "map-template"), ("red", "pawn-template"), ("blue", "pawn-template"))
    ]
    doc["initialSetup"]["placements"] += [{"member": pawn, "region": "H"} for pawn in ("red", "blue")]
    return empty_rules_project(doc)


def route():
    return {"mapId": "board", "ring": True, "pieces": ["red", "blue"], "stops": [
        {"locationId": location, "regionId": region} for location, region in
        (("start", "H"), ("one", "R_one"), ("two", "R_two"))
    ]}


class MovementModelTests(unittest.TestCase):
    def test_failed_route_keeps_original_and_event_action_precedes_transition(self):
        original = movement_project()
        baseline = deepcopy(original)
        invalid = route()
        invalid["stops"][-1]["regionId"] = "H"
        outcome = apply_movement_rules(original, MoveRuleEdit("routes", "board", invalid, create=True))
        self.assertFalse(outcome.ok)
        self.assertIn("H", outcome.diagnostics[0].message)
        self.assertEqual(original, baseline)

        add_route = MoveRuleEdit("routes", "board", route(), create=True)
        start = MovementCall("move", "result", "T.MOVE", "blue", {"steps": 2})
        add_call = MoveRuleEdit("calls", "walk-blue", start, create=True)
        outcome = apply_movement_rules(original, [add_route, add_call])
        self.assertTrue(outcome.ok, outcome.diagnostics)
        compiled_candidate = outcome.package
        self.assertEqual(original, baseline)
        self.assertEqual(compiled_candidate["document"]["events"][0]["segments"]["resultInvocationIds"],
                         ["play", "walk-blue", "advance"])
        removed = apply_movement_rules(compiled_candidate, MoveRuleEdit("calls", "walk-blue", None))
        self.assertTrue(removed.ok, removed.diagnostics)
        self.assertEqual(removed.package["document"]["events"], original["document"]["events"])


    def test_complete_move_registry_keeps_other_actions_and_returns_to_legacy(self):
        base = movement_project()
        first = MoveRuleEdit("calls", "move-blue",
                             MovementCall("move", "result", "T.MOVE", "blue", {"steps": 2}, walk_all=True),
                             create=True)
        second = MoveRuleEdit("calls", "move-red",
                              MovementCall("move", "payment", "T.MOVE", "red", {"steps": 2}, walk_all=True),
                              create=True)
        result = apply_movement_rules(base, [MoveRuleEdit("routes", "board", route(), create=True), first, second])
        self.assertTrue(result.ok, result.diagnostics)
        original = result.package

        def rules(package):
            return package["document"]["initialSetup"]["movementRules"]

        self.assertEqual(rules(original)["version"], "movement/2")
        self.assertEqual(rules(original)["walkAll"], ["move-blue", "move-red"])
        update = MoveRuleEdit("calls", "move-blue",
                              MovementCall("move", "result", "T.MOVE", "blue", {"steps": 3}, walk_all=True))
        still_enabled = apply_movement_rules(original, update)
        self.assertTrue(still_enabled.ok, still_enabled.diagnostics)
        self.assertEqual(rules(still_enabled.package)["walkAll"], ["move-blue", "move-red"])
        turn_off = MoveRuleEdit("calls", "move-blue",
                                MovementCall("move", "result", "T.RELOCATE", "blue", {"target": {"region": "H"}}))
        updated = apply_movement_rules(still_enabled.package, turn_off)
        self.assertTrue(updated.ok, updated.diagnostics)
        self.assertEqual(rules(updated.package)["walkAll"], ["move-red"])
        removed = apply_movement_rules(updated.package, MoveRuleEdit("calls", "move-red", None))
        self.assertTrue(removed.ok, removed.diagnostics)
        self.assertEqual(rules(removed.package)["version"], "movement/1")
        self.assertNotIn("walkAll", rules(removed.package))
        self.assertEqual(rules(original)["walkAll"], ["move-blue", "move-red"])

    def test_rejects_adding_a_location_event_to_an_enabled_route(self):
        project = movement_project()
        prepared = apply_movement_rules(project, [
            MoveRuleEdit("routes", "board", route(), create=True),
            MoveRuleEdit("calls", "walk", MovementCall("move", "result", "T.MOVE", "blue", {"steps": 2},
                                                      walk_all=True), create=True),
        ])
        self.assertTrue(prepared.ok, prepared.diagnostics)
        baseline = deepcopy(prepared.package)
        with_event = route()
        with_event["stops"][1]["eventId"] = "move"
        refused = apply_movement_rules(prepared.package, MoveRuleEdit("routes", "board", with_event))
        self.assertFalse(refused.ok)
        self.assertIn("地点「one」有到达事件", str(refused.diagnostics[0]))
        self.assertEqual(prepared.package, baseline)


class MovementQtTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def show(self, dialog):
        dialog.resize(430, 390)
        dialog.show()
        self.app.processEvents()
        self.addCleanup(dialog.close)
        return dialog

    def select(self, widget, data):
        index = widget.findData(data)
        self.assertGreaterEqual(index, 0, data)
        widget.setCurrentIndex(index)

    def confirm(self, dialog):
        self.assertTrue(dialog.confirm.isEnabled(), dialog.status.text())
        QTest.mouseClick(dialog.confirm, Qt.MouseButton.LeftButton)
        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted, dialog.status.text())

    def test_roll_choices_follow_selected_event_flow_and_describe_the_moving_piece(self):
        project = movement_project()
        doc = project["document"]
        doc["events"].append({"id": "other-action", "flowId": "other", "segments": {}})
        doc["invocations"].extend([
            {"id": marker, "eventId": event, "flowId": flow, "methodBinding": {"methodId": "T.ROLL"}}
            for marker, event, flow in (("roll-here", "move", "game"), ("roll-away", "other-action", "other"))
        ])
        form = self.show(MovementCallForm(project))
        self.select(form.method, "T.MOVE")
        self.assertEqual(form.form.labelForField(form.receiver).text(), "哪枚棋子移动")
        self.select(form.event, "move")
        self.assertEqual(form.roll_source.findData("roll-away"), -1)
        self.select(form.roll_source, "roll-here")
        self.assertTrue(form.steps.isHidden())
        self.select(form.event, "other-action")
        self.assertEqual(form.roll_source.currentData(), "")
        self.assertEqual(form.roll_source.findData("roll-here"), -1)
        self.assertGreaterEqual(form.roll_source.findData("roll-away"), 0)

        doc["events"].clear()
        dialog = self.show(MovementDialog(project))
        self.assertIn("事件与流程 → 事件", dialog.empty["calls"].text())
        self.assertFalse(dialog.actions["calls"][0].isEnabled())

    def test_entire_path_is_opt_in_and_cancel_does_not_change_existing_rules(self):
        prior = apply_movement_rules(movement_project(), [
            MoveRuleEdit("routes", "board", route(), create=True),
            MoveRuleEdit("calls", "walk", MovementCall("move", "result", "T.MOVE", "blue", {"steps": 2}),
                         create=True),
        ])
        self.assertTrue(prior.ok, prior.diagnostics)
        project = prior.package
        window = RulesWindow()
        self.addCleanup(window.close)
        self.addCleanup(window._mark_clean)
        window._adopt_agent(project)

        def edit_move(editor, *, cancel):
            def prepare(form):
                self.assertFalse(form.walk_all.isChecked())
                self.assertIn("同一个流程状态", form.walk_hint.text())
                form.walk_all.click()
                self.assertTrue(form.walk_all.isChecked())
                self.assertIn("到达事件", form.walk_hint.text())
                form.accept()
                self.assertEqual(form.result(), QDialog.DialogCode.Accepted, form.status.text())
                return form.result()

            editor.lists["calls"].setCurrentRow(0)
            with patch.object(MovementCallForm, "exec", new=prepare):
                editor.actions["calls"][1].click()
            self.assertIn("一次走完", editor.lists["calls"].item(0).text())
            self.assertIs(window.applied, project)
            if cancel:
                editor.reject()
            else:
                editor.accept()
                self.assertTrue(editor.changed, editor.status.text())
            return editor.result()

        with patch.object(MovementDialog, "exec", new=lambda dialog: edit_move(dialog, cancel=True)):
            self.assertFalse(show_movement_editor(window))
        self.assertEqual(project["document"]["initialSetup"]["movementRules"]["version"], "movement/1")
        self.assertNotIn("walkAll", project["document"]["initialSetup"]["movementRules"])
        with patch.object(MovementDialog, "exec", new=lambda dialog: edit_move(dialog, cancel=False)):
            self.assertTrue(show_movement_editor(window))
        candidate = window.applied
        self.assertEqual(candidate["document"]["initialSetup"]["movementRules"]["walkAll"], ["walk"])

        with TemporaryDirectory() as directory:
            file = Path(directory) / "whole-path.json"
            self.assertTrue(window._save_to(file))
            self.assertTrue(window.open_project(file))
            document = window.applied["document"]
            row = next(item for item in document["invocations"] if item["id"] == "walk")
            form = self.show(MovementCallForm(window.applied, row))
            self.assertTrue(form.walk_all.isChecked())
            self.assertEqual(document["initialSetup"]["movementRules"]["version"], "movement/2")

    def test_complete_move_rejects_a_route_with_an_arrival_event(self):
        with_event = route()
        with_event["stops"][1]["eventId"] = "move"
        project = apply_movement_rules(movement_project(),
                                       MoveRuleEdit("routes", "board", with_event, create=True)).package
        form = self.show(MovementCallForm(project))
        form.identifier.setText("walk")
        self.select(form.event, "move")
        self.select(form.receiver, "blue")
        form.walk_all.setChecked(True)
        form.accept()
        self.assertNotEqual(form.result(), QDialog.DialogCode.Accepted)
        self.assertIn("地点「one」有到达事件", form.status.text())
        self.assertTrue(form.walk_all.isChecked())
        form.walk_all.setChecked(False)
        self.confirm(form)
        self.assertFalse(form.edit.value.walk_all)

    def test_route_actions_save_reopen_and_history(self):
        original = movement_project()
        dialog = self.show(MovementDialog(original))
        form = self.show(MovementRouteForm(dialog.draft))
        self.assertEqual(tuple(form.stops), ("start", "one", "two"))
        self.select(form.shape, True)
        for stop in route()["stops"]:
            region, _ = form.stops[stop["locationId"]]
            self.select(region, stop["regionId"])
        self.select(form.stops["two"][1], "move")
        for index in range(form.pieces.count()):
            form.pieces.item(index).setCheckState(Qt.CheckState.Checked)
        self.confirm(form)
        self.assertTrue(dialog.stage(form.edit), dialog.status.text())
        for name, method, receiver in (("walk", "T.MOVE", "blue"), ("relocate", "T.RELOCATE", "blue"),
                                       ("place", "T.PLACE", "red"), ("step", "F.STEP", None),
                                       ("map-field", "T.MAP_FIELD", "board"), ("mapping", "Z.SPATIAL", "R_one")):
            form = self.show(MovementCallForm(dialog.draft))
            form.identifier.setText(name)
            self.select(form.event, "move")
            self.select(form.method, method)
            if receiver:
                self.select(form.receiver, receiver)
            if method == "T.MOVE":
                form.steps.setText("2")
            elif method in ("T.RELOCATE", "T.PLACE"):
                self.select(form.region, "R_one")
            elif method == "F.STEP":
                self.select(form.piece, "red")
            elif method == "T.MAP_FIELD":
                self.select(form.location, "one")
                form.field.setText("price")
                form.value.setText("12")
            elif method == "Z.SPATIAL":
                self.select(form.space_map, "board")
                self.select(form.location, "one")
            self.confirm(form)
            self.assertTrue(dialog.stage(form.edit), dialog.status.text())
        self.confirm(dialog)
        window = RulesWindow()
        self.addCleanup(window.deleteLater)
        window._adopt_agent(original)
        window._mark_clean()
        with patch("native_author.movement_dialog.MovementDialog", return_value=dialog), patch.object(
            dialog, "exec", return_value=QDialog.DialogCode.Accepted,
        ):
            self.assertTrue(show_movement_editor(window))
        candidate = window.applied
        window.undo_button.click()
        self.assertEqual(window.applied, original)
        window.redo_button.click()
        self.assertEqual(window.applied, candidate)

        with TemporaryDirectory() as workspace:
            path = Path(workspace) / "棋子路线.json"
            saved = save_rules_project(candidate, path)
            self.assertTrue(saved.ok, saved.diagnostics)
            reopened = read_rules_project(path.read_text(encoding="utf-8"))
        self.assertTrue(reopened.ok, reopened.diagnostics)
        doc = reopened.package["document"]
        self.assertEqual(doc["initialSetup"]["movementRules"]["routes"][0]["stops"][-1]["eventId"], "move")
        self.assertEqual(doc["initialSetup"]["movementRules"]["routes"][0]["pieces"], ["red", "blue"])
        authored = {row["id"]: row for row in doc["invocations"]}
        self.assertEqual(authored["step"]["receiverBinding"], {"kind": "flow", "instanceId": "game"})
        self.assertEqual(authored["step"]["parameters"], {"stepKey": "red"})
        self.assertEqual(authored["map-field"]["parameters"], {"locationId": "one", "fieldPath": "price", "value": 12})
        self.assertEqual(authored["mapping"]["parameters"], {"spaceRef": {"mapId": "board", "locationId": "one"}})

    def test_invalid_form_preserves_draft_and_can_be_corrected(self):
        original = movement_project()
        before = deepcopy(original)
        dialog = self.show(MovementDialog(original))
        form = self.show(MovementRouteForm(dialog.draft))
        for region, _ in form.stops.values():
            self.select(region, "H")
        QTest.mouseClick(form.confirm, Qt.MouseButton.LeftButton)
        self.assertTrue(form.isVisible())
        self.assertIn("尚未用于其他地点", form.status.text())
        for stop in route()["stops"]:
            self.select(form.stops[stop["locationId"]][0], stop["regionId"])
        form.pieces.item(1).setCheckState(Qt.CheckState.Checked)
        self.confirm(form)
        self.assertTrue(dialog.stage(form.edit), dialog.status.text())

        call = self.show(MovementCallForm(dialog.draft))
        call.identifier.setText("play")
        self.select(call.event, "move")
        self.select(call.receiver, "blue")
        QTest.mouseClick(call.confirm, Qt.MouseButton.LeftButton)
        self.assertTrue(call.isVisible())
        self.assertIn("编号已占用", call.status.text())
        QTest.keyClick(call, Qt.Key.Key_Escape)
        QTest.keyClick(dialog, Qt.Key.Key_Escape)
        self.assertIs(dialog.project, original)
        self.assertEqual(original, before)

    def test_live_query_and_retry_keeps_request_identity(self):
        project = movement_project()
        doc = project["document"]
        # Keep the movement in the starting state so subsequent steps can use that same flow instance.
        doc["events"][0]["segments"]["resultInvocationIds"].remove("advance")
        doc["invocations"] = [row for row in doc["invocations"] if row["id"] != "advance"]
        result = apply_movement_rules(project, [
            MoveRuleEdit("routes", "board", route(), create=True),
            MoveRuleEdit("calls", "walk", MovementCall("move", "result", "T.MOVE", "blue", {"steps": 2}), create=True),
        ])
        self.assertTrue(result.ok, result.diagnostics)
        manager = RegionEventSessionManager()
        opened = manager.open({"package": result.package["document"], "planSource": "author",
                               "entries": [{"eventId": "move"}]})
        self.assertTrue(opened["ok"], opened)
        control = DebugSession(manager, opened["sessionId"])
        window = RulesWindow()
        self.addCleanup(window.deleteLater)
        window._debug_session = control
        session = manager.sessions[control.session_id]
        runtime = session.runtime
        inspector = self.show(MovementInspector(window, control))
        self.assertFalse(inspector.advance_button.isEnabled())
        trace = session.port.step()
        self.assertFalse(trace.diagnostic, trace.diagnostic)
        inspector.refresh()
        self.assertTrue(inspector.advance_button.isEnabled(), inspector.summary.text())
        self.assertEqual(runtime.state.placements["blue"].region_id, "R_one")
        self.assertEqual(runtime.state.placements["red"].region_id, "H")

        query = self.show(MovementQueryDialog(runtime))
        self.select(query.query, "contents")
        self.select(query.location, "one")
        QTest.mouseClick(query.run_button, Qt.MouseButton.LeftButton)
        self.assertIn('"blue"', query.output.toPlainText())
        self.assertNotIn('"red"', query.output.toPlainText())
        revision = runtime.revision
        for mode, expected in (("neighbor", '"two"'), ("distance", "1"), ("path", '"two"')):
            self.select(query.query, mode)
            self.select(query.destination, "two")
            QTest.mouseClick(query.run_button, Qt.MouseButton.LeftButton)
            self.assertIn(expected, query.output.toPlainText())
        self.assertEqual(runtime.revision, revision)

        real_advance = manager.advance_movement

        def interrupt_response(*args):
            real_reply = real_advance(*args)
            self.assertTrue(real_reply["ok"], real_reply)
            raise OSError("response missing")

        with patch.object(manager, "advance_movement", side_effect=interrupt_response) as send:
            QTest.mouseClick(inspector.advance_button, Qt.MouseButton.LeftButton)
            original_call = send.call_args.args
        self.assertIn("结果未明", inspector.status.text())
        self.assertEqual(runtime.state.placements["blue"].region_id, "R_two")
        revision = runtime.revision
        with patch.object(manager, "advance_movement", wraps=real_advance) as replay:
            QTest.mouseClick(inspector.advance_button, Qt.MouseButton.LeftButton)
            self.assertEqual(replay.call_args.args, original_call)
        self.assertEqual(runtime.revision, revision)
        self.assertIn("已完成", inspector.outputs["active"].toPlainText())
        self.assertFalse(inspector.advance_button.isEnabled())


if __name__ == "__main__":
    unittest.main()