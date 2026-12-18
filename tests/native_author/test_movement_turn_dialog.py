"""Shared dice authoring with real dedicated actions and compiler validation."""

from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PySide6.QtWidgets import QApplication, QDialog

from native_author.first_use_die import create_opening_die
from native_author.movement_dialog import MovementDialog
from native_author.movement_rules import MoveRuleEdit, apply_movement_rules, movement_turn, movement_turn_actions
from native_author.movement_turn_dialog import MovementTurnDialog, TurnSeatDialog
from native_author.rules_window import RulesWindow
from tests.native_author.test_branch_dialog import branch_project


def turn_project():
    starting = create_opening_die(branch_project(), "shared-die", [1, 2, 3, 4, 5, 6])
    if not starting.ok:
        raise AssertionError(starting.diagnostics)
    project = starting.package
    doc = project["document"]
    setup = doc["initialSetup"]
    doc["events"], doc["invocations"] = [], []
    setup["flowStart"]["states"][0]["actors"] = ["p1", "p2"]
    doc["definitions"].extend({"id": name, "kind": "region"} for name in ("red-base", "blue-base"))
    placement = {"red": "red-base", "blue": "blue-base", "shared-die": "D"}
    setup["placements"] = [row for row in setup["placements"] if row["member"] not in placement]
    setup["placements"].extend({"member": piece, "region": region} for piece, region in placement.items())
    setup["tableSetup"] = {
        "version": "table-setup/1", "seats": {"p1": "a", "p2": "b"},
        "relations": [{"kind": "material", "id": piece, "owner": player, "controllers": [player]}
                      for player, piece in (("p1", "red"), ("p2", "blue"))],
    }

    def event(identifier, method, receiver, params):
        name = identifier + "-event"
        doc["events"].append({
            "id": name, "flowId": "game", "priority": len(doc["events"]) + 1, "binding": {"state": "S_wait"},
            "segments": {"paymentInvocationIds": [], "resultInvocationIds": [identifier]},
        })
        doc["invocations"].append({
            "id": identifier, "eventId": name, "flowId": "game",
            "receiverBinding": {"kind": "material", "instanceId": receiver},
            "methodBinding": {"methodId": method}, "parameters": params,
        })

    event("roll", "T.ROLL", "shared-die", {})
    setup["movementRules"].update(version="movement/2", walkAll=["red-move", "blue-move"])
    setup["branchRules"] = []
    for color, start, target, finish in (("red", "one", "R_one", "two"), ("blue", "extra", "R_extra", "start")):
        event(f"{color}-enter", "T.RELOCATE", color, {"target": {"region": target}})
        event(f"{color}-move", "T.MOVE", color, {"steps": 1})
        setup["branchRules"].append({
            "id": f"{color}-route", "invocationId": f"{color}-move", "routeOptionsVersion": 3,
            "mode": "fixed", "pathId": "route", "paths": [{"id": "route", "locations": [start, "three", finish]}],
            "finish": finish, "overshoot": "bounce", "limit": 8,
        })
    return project


DATA = {
    "version": "movement-turn/1", "flowId": "game", "stateId": "S_wait", "mapId": "board",
    "rollId": "roll", "entryValues": [6], "repeatValues": [6], "streakLimit": 3,
    "players": [
        {"playerId": "p1", "homeRegion": "red-base", "entryLocation": "one",
         "pieces": [{"id": "red", "moveId": "red-move", "enterId": "red-enter"}]},
        {"playerId": "p2", "homeRegion": "blue-base", "entryLocation": "extra",
         "pieces": [{"id": "blue", "moveId": "blue-move", "enterId": "blue-enter"}]},
    ],
}


class MovementTurnDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_candidate_filters_and_compile_reject_wrong_receivers(self):
        project = turn_project()
        actions = movement_turn_actions(project, "game", "S_wait")
        self.assertEqual(set(actions), {"roll", "red-enter", "red-move", "blue-enter", "blue-move"})
        edited = deepcopy(project)
        edited["document"]["events"][1]["quota"] = {"key": "something"}
        self.assertNotIn("red-enter", movement_turn_actions(edited, "game", "S_wait"))
        bad = deepcopy(DATA)
        bad["players"][0]["pieces"][0]["moveId"] = "blue-move"
        refused = apply_movement_rules(project, MoveRuleEdit("turn", "board", bad, create=True))
        self.assertFalse(refused.ok)
        self.assertIn("moveId", refused.diagnostics[0].path)
        self.assertIsNone(movement_turn(project))

    def test_entry_suggestion_uses_fixed_path_start_even_with_another_relocation(self):
        project = turn_project()
        doc = project["document"]
        action = next(action for action in doc["invocations"] if action["id"] == "red-enter")
        event = next(event for event in doc["events"] if event["id"] == action["eventId"])
        doc["events"].append({**event, "id": "alternate", "priority": 80,
                              "segments": {"resultInvocationIds": ["alt-red-entry"]}})
        doc["invocations"].append({**action, "id": "alt-red-entry", "eventId": "alternate",
                                   "parameters": {"target": {"region": "R_extra"}}})
        form = MovementTurnDialog(project)
        self.addCleanup(form.close)
        form.auto.click()
        self.assertEqual(form.turn_seats, DATA["players"])

    def test_owner_matching_window_reopen_review_and_cancel(self):
        project = turn_project()
        window = RulesWindow()
        self.addCleanup(window.close)
        self.addCleanup(window._mark_clean)
        window._adopt_agent(project)

        def seat_review(seat):
            self.assertEqual(seat.home.currentData(), "red-base")
            self.assertEqual(seat.entry.currentData(), "one")
            self.assertEqual(set(seat.bindings), {"red"})
            self.assertIn("red-move", [seat.bindings["red"][-2].itemData(i)
                                      for i in range(seat.bindings["red"][-2].count())])
            include, move, enter = seat.bindings["red"]
            include.click()
            self.assertFalse(move.isEnabled())
            self.assertFalse(enter.isEnabled())
            include.click()
            self.assertTrue(move.isEnabled())
            seat.accept()
            return seat.result()

        def fill(form):
            form.resize(435, 390)
            form.show()
            self.app.processEvents()
            self.assertLessEqual(form.width(), 435)
            self.assertLessEqual(form.height(), 390)
            self.assertEqual(form.roll.currentData(), "roll")
            form.confirm.click()
            self.assertNotEqual(form.result(), QDialog.DialogCode.Accepted)
            form.auto.click()
            self.assertEqual(form.turn_seats, DATA["players"])
            with patch.object(TurnSeatDialog, "exec", new=seat_review):
                form.edit_seat.click()
            form.confirm.click()
            self.assertEqual(form.result(), QDialog.DialogCode.Accepted, form.notice.text())
            return form.result()

        def author(editor, *, cancel=False):
            self.assertEqual(editor.tabs.tabText(editor.tabs.currentIndex()), "轮流掷骰选棋")
            with patch.object(MovementTurnDialog, "exec", new=fill):
                editor.actions["turn"][0].click()
            self.assertEqual(movement_turn(editor.draft), DATA)
            self.assertIsNone(movement_turn(window.applied))
            if cancel:
                editor.reject()
            else:
                editor.confirm.click()
                self.assertTrue(editor.changed, editor.status.text())
            return editor.result()

        with patch.object(MovementDialog, "exec", new=lambda editor: author(editor, cancel=True)):
            window.movement_turn_editor_button.click()
        self.assertIsNone(movement_turn(window.applied))
        with patch.object(MovementDialog, "exec", new=author):
            window.movement_turn_editor_button.click()
        self.assertEqual(movement_turn(window.applied), DATA)
        window.undo_button.click()
        self.assertIsNone(movement_turn(window.applied))
        window.redo_button.click()

        with TemporaryDirectory() as folder:
            path = Path(folder) / "轮流掷骰.json"
            self.assertTrue(window._save_to(path))
            self.assertTrue(window.open_project(path))
            before = movement_turn(window.applied)
            form = MovementTurnDialog(window.applied, before)
            self.addCleanup(form.close)
            self.assertEqual(form.turn_seats, DATA["players"])
            form.seats.setCurrentRow(1)
            form.up_button.click()
            form.repeat_values.clear()
            form.confirm.click()
            self.assertEqual(form.result(), QDialog.DialogCode.Accepted, form.notice.text())
            changed = apply_movement_rules(window.applied, form.edit)
            self.assertTrue(changed.ok, changed.diagnostics)
            self.assertEqual(movement_turn(changed.package), {
                **DATA, "repeatValues": [], "players": list(reversed(DATA["players"])),
            })
            self.assertEqual(before, DATA)
