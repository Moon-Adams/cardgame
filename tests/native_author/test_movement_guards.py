"""Opt-in result-action guards through the native movement editor."""

from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog

from native_author.facility_rules import FacilityCall, FacilityOrDiceEdit, apply_facility_or_dice
from native_author.first_use_die import create_opening_die
from native_author.movement_dialog import MovementCallForm, MovementDialog, show_movement_editor
from native_author.movement_rules import MovementCall, MoveRuleEdit, apply_movement_rules, guard_rolls
from native_author.rules_window import RulesWindow
from tests.native_author.test_movement_dialog import movement_project, route


GUARD = {"rollId": "first-roll", "total": 6, "fromRegion": "H"}
RELOCATE = MovementCall("move", "result", "T.RELOCATE", "blue", {"target": {"region": "R_one"}})


def config(package):
    return package["document"]["initialSetup"]["movementRules"]


class MovementGuardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def package(self, result):
        self.assertTrue(result.ok, result.diagnostics)
        return result.package

    def roll(self, project, name, segment, *, event="move"):
        edit = FacilityOrDiceEdit("calls", name, FacilityCall(event, segment, "T.ROLL", "round-die", {}),
                                 create=True)
        return self.package(apply_facility_or_dice(project, edit))

    def prepare(self, *, walk_all=False):
        project = self.package(create_opening_die(movement_project(), "round-die", [1, 6]))
        project = self.roll(project, "payment-roll", "payment")
        project = self.roll(project, "first-roll", "result")
        edits = [MoveRuleEdit("routes", "board", route(), create=True),
                 MoveRuleEdit("calls", "relocate", RELOCATE, create=True)]
        if walk_all:
            walk = MovementCall("move", "result", "T.MOVE", "red", {"steps": 1},
                                binding={"rollId": "first-roll"}, walk_all=True)
            edits.append(MoveRuleEdit("calls", "walk", walk, create=True))
        project = self.package(apply_movement_rules(project, edits))
        return self.roll(project, "later-roll", "result")

    def test_only_earlier_result_rolls_in_this_event_can_guard_a_relocation(self):
        project = self.prepare()
        project["document"]["events"].append({
            "id": "other-event", "flowId": "game", "priority": 4, "binding": {"state": "S_wait"},
            "segments": {"paymentInvocationIds": [], "resultInvocationIds": []},
        })
        project = self.roll(project, "other-event-roll", "result", event="other-event")
        baseline = deepcopy(project)
        self.assertEqual(guard_rolls(project, "move", "relocate"), ["first-roll"])
        self.assertEqual(guard_rolls(project, "move", "new-relocation"), ["first-roll", "later-roll"])
        cases = (
            (replace(RELOCATE, guard={**GUARD, "rollId": "payment-roll"}), "结果段"),
            (replace(RELOCATE, guard={**GUARD, "rollId": "later-roll"}), "结果段"),
            (replace(RELOCATE, guard={**GUARD, "rollId": "other-event-roll"}), "结果段"),
            (replace(RELOCATE, segment="payment", guard=GUARD), "结果段"),
            (replace(RELOCATE, guard={**GUARD, "fromRegion": "unknown"}), "所在的区域"),
            (replace(RELOCATE, guard={**GUARD, "total": "6"}), "有效整数"),
        )
        for call, message in cases:
            with self.subTest(call=call):
                refused = apply_movement_rules(project, MoveRuleEdit("calls", "relocate", call))
                self.assertFalse(refused.ok)
                self.assertIn(message, refused.diagnostics[0].message)
                self.assertEqual(project, baseline)

    def test_versions_keep_routes_walk_all_and_bindings_when_editing_guards(self):
        project = self.prepare(walk_all=True)
        original = deepcopy(config(project))
        self.assertEqual(original["version"], "movement/2")
        guarded = self.package(apply_movement_rules(
            project, MoveRuleEdit("calls", "relocate", replace(RELOCATE, guard=GUARD))))
        self.assertEqual(config(guarded), {
            **original, "version": "movement/3", "guards": [{"invocationId": "relocate", **GUARD}],
        })
        call = replace(RELOCATE, receiver="red")
        changed = self.package(apply_movement_rules(
            guarded, MoveRuleEdit("calls", "unconditional", call, create=True)))
        self.assertEqual(config(changed), config(guarded))

        removed = self.package(apply_movement_rules(changed, MoveRuleEdit("calls", "relocate", RELOCATE)))
        self.assertEqual(config(removed), original)

        without_walk = self.package(apply_movement_rules(guarded, MoveRuleEdit("calls", "walk", None)))
        self.assertEqual(config(without_walk)["version"], "movement/3")
        self.assertNotIn("walkAll", config(without_walk))
        self.assertNotIn("bindings", config(without_walk))
        unguarded = self.package(apply_movement_rules(without_walk, MoveRuleEdit("calls", "relocate", None)))
        self.assertEqual(config(unguarded), {"version": "movement/1", "routes": original["routes"]})

    def pick(self, widget, data):
        index = widget.findData(data)
        self.assertGreaterEqual(index, 0, data)
        widget.setCurrentIndex(index)

    def test_native_draft_cancel_apply_and_save_reopen(self):
        project = self.prepare()
        window = RulesWindow()
        self.addCleanup(window.close)
        self.addCleanup(window._mark_clean)
        window._adopt_agent(project)

        def change_guard(form):
            self.assertFalse(form.guard_enabled.isChecked())
            self.assertTrue(form.guard_roll.isHidden())
            form.guard_enabled.click()
            self.assertFalse(form.guard_roll.isHidden())
            self.assertEqual(form.guard_roll.count(), 2)
            self.pick(form.guard_roll, "first-roll")
            self.assertEqual(form.guard_roll.findData("payment-roll"), -1)
            self.assertEqual(form.guard_roll.findData("later-roll"), -1)
            self.pick(form.guard_region, "H")
            form.guard_total.setText("六")
            form.accept()
            self.assertNotEqual(form.result(), QDialog.DialogCode.Accepted)
            self.assertIn("整数", form.status.text())
            self.assertEqual(form.guard_region.currentData(), "H")
            form.guard_total.setText("6")
            self.assertEqual(form.guard_hint.text(),
                             "只有「first-roll」掷出的总点数等于 6，且「blue」还在「H」，才会移到「R_one」。")
            QTest.mouseClick(form.confirm, Qt.MouseButton.LeftButton)
            self.assertEqual(form.result(), QDialog.DialogCode.Accepted, form.status.text())
            return form.result()

        def edit(editor, *, cancel):
            editor.resize(430, 390)
            editor.lists["calls"].setCurrentRow(0)
            with patch.object(MovementCallForm, "exec", new=change_guard):
                editor.actions["calls"][1].click()
            self.assertIn("first-roll = 6", editor.lists["calls"].item(0).text())
            self.assertIs(window.applied, project)
            if cancel:
                editor.reject()
            else:
                editor.accept()
                self.assertTrue(editor.changed, editor.status.text())
            return editor.result()

        with patch.object(MovementDialog, "exec", new=lambda editor: edit(editor, cancel=True)):
            self.assertFalse(show_movement_editor(window))
        self.assertEqual(config(window.applied)["version"], "movement/1")
        self.assertNotIn("guards", config(window.applied))
        with patch.object(MovementDialog, "exec", new=lambda editor: edit(editor, cancel=False)):
            self.assertTrue(show_movement_editor(window))
        self.assertEqual(config(window.applied)["guards"], [{"invocationId": "relocate", **GUARD}])

        with TemporaryDirectory() as directory:
            file = Path(directory) / "guarded.json"
            self.assertTrue(window._save_to(file))
            self.assertTrue(window.open_project(file))
            row = next(row for row in window.applied["document"]["invocations"] if row["id"] == "relocate")
            form = MovementCallForm(window.applied, row)
            self.addCleanup(form.close)
            self.assertTrue(form.guard_enabled.isChecked())
            self.assertEqual(form.guard_roll.currentData(), "first-roll")
            self.assertEqual(form.guard_total.text(), "6")
            self.assertEqual(form.guard_region.currentData(), "H")
            form.guard_enabled.click()
            self.assertTrue(form.guard_roll.isHidden())
            form.accept()
            self.assertEqual(form.result(), QDialog.DialogCode.Accepted, form.status.text())
            self.assertIsNone(form.edit.value.guard)
            self.assertEqual(config(self.package(apply_movement_rules(window.applied, form.edit)))["version"],
                             "movement/1")
