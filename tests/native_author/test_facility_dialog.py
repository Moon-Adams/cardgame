"""E06c native author transactions and real event execution from Qt configuration."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog

from native_author.debug_session import DebugSession
from native_author.facility_dialog import (
    FacilityCallForm, FacilityEditor, FacilityInspector, FacilityProfileForm,
)
from native_author.facility_rules import FacilityCall, FacilityOrDiceEdit, apply_facility_or_dice
from native_author.first_use_die import create_opening_die
from native_author.rules_document import empty_rules_project, read_rules_project, save_rules_project
from native_author.rules_window import RulesWindow
from tests.rules_v1.runtime.test_facility_dice import _open, facility_dice_document


def unconfigured():
    doc = facility_dice_document()
    doc["initialSetup"].pop("facilityDice")
    return empty_rules_project(doc)


class FacilityModelTests(unittest.TestCase):
    def test_unconfigured_receiver_and_bad_reroll_preserve_source(self):
        project = unconfigured()
        before = deepcopy(project)
        bad = FacilityOrDiceEdit("calls", "roll", FacilityCall("ev", "result", "T.ROLL", "dieA", {}), True)
        result = apply_facility_or_dice(project, bad)
        self.assertFalse(result.ok)
        self.assertEqual(project, before)
        self.assertIn("先配置", str(result.diagnostics[0]))

        prepared = empty_rules_project(facility_dice_document())
        before = deepcopy(prepared)
        result = apply_facility_or_dice(prepared, [
            bad,
            FacilityOrDiceEdit("calls", "reroll", FacilityCall(
                "ev", "result", "T.ROLL", "dieB", {}, ("dieB",), "roll"), True),
        ])
        self.assertFalse(result.ok)
        self.assertIn("重掷只能选取", str(result.diagnostics[0]))
        self.assertEqual(prepared, before)


class FacilityQtTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def show(self, dialog):
        dialog.resize(440, 390)
        dialog.show()
        self.app.processEvents()
        self.addCleanup(dialog.close)
        return dialog

    def click(self, button):
        self.assertTrue(button.isEnabled(), button.text())
        QTest.mouseClick(button, Qt.MouseButton.LeftButton)

    def choose(self, combo, value):
        index = combo.findData(value)
        self.assertGreaterEqual(index, 0, value)
        combo.setCurrentIndex(index)

    def accept(self, dialog):
        self.click(dialog.confirm)
        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted, dialog.status.text())

    def _configure_facility(self, form):
        self.choose(form.member, "innA")
        for key, zone in (("supplyRegion", "supply"), ("siteRegion", "site"), ("recycleRegion", "salvage")):
            self.choose(form.zone_fields[key], zone)
        self.click(form.add_row)
        for index, (_, cost) in enumerate(form.rows, 2):
            self.choose(cost.kind, "balance")
            self.choose(cost.region, "R")
            self.choose(cost.key, "coin")
            cost.amount.setText(str(index))

    def _configure_die(self, form, die):
        self.choose(form.member, die)
        self.click(form.add_row)
        _, second = form.rows[1]
        second.value.setText("1")
        second.weight.setText("2")
        _, third = form.rows[2]
        third.identifier.setText("star")
        self.choose(third.value_type, "symbol")
        third.value.setText("★")

    def _configure_call(self, form, identifier, method, receiver, *, source=None, extra=None, face=None):
        form.identifier.setText(identifier)
        self.choose(form.event, "ev")
        self.choose(form.method, method)
        if source is not None:
            self.choose(form.reroll_of, source)
        self.choose(form.receiver, receiver)
        if extra is not None:
            item = next(form.extras.item(i) for i in range(form.extras.count())
                        if form.extras.item(i).data(Qt.ItemDataRole.UserRole) == extra)
            item.setCheckState(Qt.CheckState.Checked)
        if face is not None:
            self.choose(form.face, face)

    def _interact(self, editor, sheet, collection, configure, *, existing=False):
        def execute(form):
            self.show(form)
            configure(form)
            self.accept(form)
            return form.result()

        editor.tabs.setCurrentIndex(list(editor.lists).index(collection))
        with patch.object(sheet, "exec", new=execute):
            self.click(editor.actions[collection][1 if existing else 0])

    def _adopt(self, window, editor):
        def execute(dialog):
            self.accept(dialog)
            return dialog.result()

        with patch("native_author.facility_dialog.FacilityEditor", return_value=editor):
            with patch.object(FacilityEditor, "exec", new=execute):
                self.click(window.facility_editor_button)

    def _save_reopen(self, project, path):
        saved = save_rules_project(project, path)
        self.assertTrue(saved.ok, saved.diagnostics)
        restored = read_rules_project(path.read_text(encoding="utf-8"))
        self.assertTrue(restored.ok, restored.diagnostics)
        return restored.package

    def _run(self, project):
        manager, session = _open(project["document"])
        trace = session.port.step()
        self.assertFalse(trace.diagnostic, trace.diagnostic)
        return manager, session

    def test_first_roll_names_the_action_and_the_only_configured_die(self):
        prepared = create_opening_die(unconfigured(), "回合骰", [1, 2, 3, 4, 5, 6])
        self.assertTrue(prepared.ok, prepared.diagnostics)
        form = self.show(FacilityCallForm(prepared.package))
        self.assertEqual(form.method.currentData(), "T.ROLL")
        self.assertEqual(form.method.currentText(), "掷骰")
        self.assertEqual(form.form.labelForField(form.reroll_of).text(), "掷骰方式")
        self.assertEqual(form.reroll_of.currentText(), "首次投掷")
        self.assertIsNone(form.reroll_of.currentData())
        self.assertEqual(form.form.labelForField(form.receiver).text(), "使用的骰子")
        self.assertEqual(form.receiver.currentData(), "回合骰")

        no_event = deepcopy(prepared.package)
        no_event["document"]["events"] = []
        editor = self.show(FacilityEditor(no_event))
        self.assertFalse(editor.actions["calls"][0].isEnabled())
        self.assertIn("事件与流程 → 事件", editor.empty["calls"].text())

    def test_qt_adoption_save_reopen_and_changed_upgrade_debit(self):
        project = unconfigured()
        window = RulesWindow()
        self.addCleanup(window.deleteLater)
        window._adopt_agent(project)
        window._mark_clean()
        editor = self.show(FacilityEditor(project))
        self.assertFalse(editor.actions["calls"][0].isEnabled())
        self._interact(editor, FacilityProfileForm, "facilities", self._configure_facility)
        for name in ("buy", "upgrade"):
            self._interact(editor, FacilityCallForm, "calls", lambda form, name=name:
                           self._configure_call(form, name, "T.PLACE", "innA"))
        self.assertIs(editor.project, project)
        self._adopt(window, editor)
        adopted = window.applied
        window.undo_button.click()
        self.assertEqual(window.applied, project)
        window.redo_button.click()
        self.assertEqual(window.applied, adopted)

        with TemporaryDirectory() as folder:
            path = Path(folder) / "设施骰子.json"
            restored = self._save_reopen(adopted, path)
            manager, session = self._run(restored)
            self.assertEqual(session.runtime.state.region("R").balances["coin"], 5)
            window._debug_session = DebugSession(manager, session.session_id, generation=window._debug_generation())
            seen = []

            def inspect(dialog):
                self.show(dialog)
                seen.append((dialog.current.toPlainText(), dialog.history.toPlainText()))
                return QDialog.DialogCode.Rejected

            with patch.object(FacilityInspector, "exec", new=inspect):
                self.click(window.facility_inspector_button)
                self.assertEqual(len(seen), 1)
                window._debug_session.generation = "stale"
                self.click(window.facility_inspector_button)
                self.assertEqual(len(seen), 1)
            self.assertIn("innA · 2 / 2 级 · site", seen[0][0])
            self.assertIn("coin −3", seen[0][1])

            edit = self.show(FacilityEditor(restored))
            self._interact(edit, FacilityProfileForm, "facilities", lambda form:
                           form.rows[1][1].amount.setText("7"), existing=True)
            self.accept(edit)
            revised = self._save_reopen(edit.project, path)
            state = self._run(revised)[1].runtime.state
            self.assertEqual(state.region("R").balances["coin"], 1)
            self.assertEqual(state.region("site").members, ("innA",))

    def test_qt_reroll_one_after_batch_and_show_prior_record(self):
        project = unconfigured()
        editor = self.show(FacilityEditor(project))
        for die in ("dieA", "dieB"):
            self._interact(editor, FacilityProfileForm, "dice", lambda form, die=die: self._configure_die(form, die))
        self._interact(editor, FacilityCallForm, "calls", lambda form:
                       self._configure_call(form, "roll", "T.ROLL", "dieA", extra="dieB"))
        self._interact(editor, FacilityCallForm, "calls", lambda form:
                       self._configure_call(form, "again", "T.ROLL", "dieB", source="roll"))
        self._interact(editor, FacilityCallForm, "calls", lambda form:
                       self._configure_call(form, "fixed", "T.SET_FACE", "dieB", face="star"))
        self.accept(editor)
        with TemporaryDirectory() as folder:
            restored = self._save_reopen(editor.project, Path(folder) / "骰子.json")
        rolls = restored["document"]["initialSetup"]["facilityDice"]["rolls"]
        self.assertEqual(rolls, [
            {"invocationId": "roll", "dice": ["dieA", "dieB"]},
            {"invocationId": "again", "dice": ["dieB"], "rerollOf": "roll"},
        ])
        _, session = self._run(restored)
        state = session.runtime.state.facility_dice
        original, reroll, fixed = state["records"]
        self.assertEqual([entry["instanceId"] for entry in original["results"]], ["dieA", "dieB"])
        self.assertEqual(reroll["sourceRollId"], original["id"])
        self.assertEqual([entry["instanceId"] for entry in reroll["results"]], ["dieB"])
        self.assertEqual(reroll["results"][0]["before"], original["results"][1]["face"])
        self.assertEqual(fixed["results"][0]["before"], reroll["results"][0]["face"])
        self.assertEqual(state["current"], {"dieA": original["results"][0]["face"], "dieB": "star"})
        inspector = self.show(FacilityInspector(session))
        self.assertIn("dieB · star（★）", inspector.current.toPlainText())
        self.assertIn(f"原投掷 · {original['id']}", inspector.history.toPlainText())

    def test_invalid_draft_remains_open_and_escape_preserves_project(self):
        project = empty_rules_project(facility_dice_document())
        editor = self.show(FacilityEditor(project))
        self.assertTrue(editor.stage(FacilityOrDiceEdit("calls", "again", FacilityCall(
            "ev", "result", "T.ROLL", "dieB", {}, ("dieB",), "missing"), True)))
        self.click(editor.confirm)
        self.assertTrue(editor.isVisible())
        self.assertIn("同一流程", editor.status.text())
        QTest.keyClick(editor, Qt.Key.Key_Escape)
        self.assertEqual(editor.result(), QDialog.DialogCode.Rejected)
        self.assertIs(editor.project, project)



    def test_editing_existing_roll_keeps_explicit_member_order(self):
        doc = facility_dice_document()
        doc["initialSetup"]["materials"].append({"id": "dieC", "definitionId": "dice"})
        doc["initialSetup"]["placements"].append({"member": "dieC", "region": "supply"})
        config = doc["initialSetup"]["facilityDice"]
        config["dice"].append({**config["dice"][0], "instanceId": "dieC"})
        project = empty_rules_project(doc)
        result = apply_facility_or_dice(project, FacilityOrDiceEdit(
            "calls", "roll", FacilityCall("ev", "result", "T.ROLL", "dieA", {}, ("dieA", "dieC", "dieB")),
            create=True,
        ))
        self.assertTrue(result.ok, result.diagnostics)
        candidate = result.package
        call = candidate["document"]["invocations"][-1]
        form = self.show(FacilityCallForm(candidate, call))
        self.choose(form.segment, "payment")
        self.accept(form)
        moved = apply_facility_or_dice(candidate, form.edit)
        self.assertTrue(moved.ok, moved.diagnostics)
        setup = moved.package["document"]["initialSetup"]
        self.assertEqual(setup["facilityDice"]["rolls"][0]["dice"], ["dieA", "dieC", "dieB"])
        self.assertEqual(moved.package["document"]["events"][0]["segments"]["paymentInvocationIds"], ["roll"])

