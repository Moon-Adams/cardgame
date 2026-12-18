"""Qt regressions for the focused comparison and hand-score entry points."""

from copy import deepcopy
import json
from unittest import TestCase

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QDialog, QDialogButtonBox, QWidget

from native_author.compare_rule_dialog import CompareEditorDialog, CompareRuleForm, show_compare_editor
from native_author.compare_rules import compare_rules
from native_author.hand_score_dialog import HandScoreEditorDialog, HandScoreRuleForm, show_hand_score_editor
from native_author.hand_score_rules import HandScoreEdit, apply_hand_score_rule, hand_score_rules
from tests.native_author.test_hand_score_dialog import _project, _vectors
from tests.rules_v1.runtime.test_compare_rules import FIXTURE


class ScoreWindow(QWidget):
    def __init__(self, project):
        super().__init__()
        self.applied = project
        self.status = ""

    def _adopt_agent(self, project):
        self.applied = project

    def _set_status(self, message, *, error=False):
        self.status = message
        self.error = error


class ScorePartsTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def modal(self, action, expected_dialog, interact):
        failures = []

        def run():
            dialog = self.app.activeModalWidget()
            try:
                self.assertIsInstance(dialog, expected_dialog)
                interact(dialog)
            except Exception as error:
                failures.append(error)
            finally:
                if isinstance(dialog, QDialog) and dialog.isVisible():
                    dialog.reject()

        QTimer.singleShot(0, run)
        result = action()
        if failures:
            raise failures[0]
        return result

    def select(self, combo, value):
        index = combo.findData(value)
        self.assertGreaterEqual(index, 0, value)
        combo.setCurrentIndex(index)

    def confirm(self, dialog):
        dialog.buttons.button(QDialogButtonBox.StandardButton.Ok).click()
        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted, dialog.notice.text())

    def test_compare_routes_to_matching_operations_and_adds_pass_without_replacing_siblings(self):
        project = json.loads(FIXTURE.read_bytes())
        window = ScoreWindow(project)
        expected = {"bid": ("bid",), "play": ("lead", "respond", "bomb", "rocket"),
                    "pass": (), "award": ("settle",)}
        for section, ids in expected.items():
            with self.subTest(section=section):
                def check(dialog):
                    self.assertEqual(tuple(row["id"] for row in dialog.rows.rows), ids)
                    self.assertFalse(dialog.rows.add.isEnabled())
                self.assertFalse(self.modal(
                    lambda: show_compare_editor(window, section), CompareEditorDialog, check,
                ))
        self.assertIs(window.applied, project)

        # Make one result event available while leaving its flow and sibling rules intact.
        project["document"]["initialSetup"]["compareRules"].pop(1)
        siblings = deepcopy(compare_rules(project))

        def add(dialog):
            def configure(form):
                self.assertEqual(form.operation.currentData(), "pass")
                self.assertEqual(form.operation.count(), 1)
                form.identifier.setText("skip")
                form.group.setText("matchRound")
                self.select(form.event, "leadResult")
                self.confirm(form)

            self.assertTrue(dialog.rows.add.isEnabled())
            self.modal(dialog.rows.add.click, CompareRuleForm, configure)
            self.confirm(dialog)

        self.assertTrue(self.modal(lambda: show_compare_editor(window, "pass"), CompareEditorDialog, add))
        self.assertEqual(compare_rules(window.applied)[:-1], siblings)
        self.assertEqual(compare_rules(window.applied)[-1],
                         dict(id="skip", eventId="leadResult", group="matchRound", operation="pass"))
        self.assertEqual(compare_rules(project), siblings)

    def test_winner_award_can_be_added_without_bid(self):
        project = json.loads(FIXTURE.read_bytes())
        rules = project["document"]["initialSetup"]["compareRules"]
        award = rules.pop()
        rules.pop(0)
        siblings = deepcopy(compare_rules(project))
        window = ScoreWindow(project)

        def add(dialog):
            def configure(form):
                self.assertEqual(form.operation.currentData(), "award")
                self.assertIsNone(form.award_mode.currentData())
                self.assertTrue(form.form.isRowVisible(form.team_weight))
                form.identifier.setText(award["id"])
                form.group.setText(award["group"])
                self.select(form.event, award["eventId"])
                self.select(form.score, award["scoreField"])
                self.select(form.winner, "actor")
                form.base_points.setText("2")
                self.select(form.award_mode, "winner/1")
                self.assertFalse(form.form.isRowVisible(form.team_weight))
                self.confirm(form)

            self.modal(dialog.rows.add.click, CompareRuleForm, configure)
            self.confirm(dialog)

        self.assertTrue(self.modal(lambda: show_compare_editor(window, "award"), CompareEditorDialog, add))
        self.assertEqual(compare_rules(window.applied)[:-1], siblings)
        self.assertEqual(compare_rules(window.applied)[-1],
                         {**award, "awardMode": "winner/1", "winner": "actor", "basePoints": 2,
                          "soloWeight": 1, "teamWeight": 1})

    def test_switching_award_mode_keeps_existing_team_weights(self):
        project = json.loads(FIXTURE.read_bytes())
        window = ScoreWindow(project)
        award = deepcopy(compare_rules(project)[-1])
        self.assertGreater(award["soloWeight"], 1)

        def switch_mode(mode):
            def edit(dialog):
                def configure(form):
                    self.select(form.award_mode, mode)
                    self.assertEqual(form.solo_weight.text(), str(award["soloWeight"]))
                    self.assertEqual(form.team_weight.text(), str(award["teamWeight"]))
                    self.assertEqual(form.form.isRowVisible(form.solo_weight), mode is None)
                    self.confirm(form)

                dialog.rows.list.setCurrentRow(0)
                self.modal(dialog.rows.change.click, CompareRuleForm, configure)
                self.confirm(dialog)

            self.assertTrue(self.modal(lambda: show_compare_editor(window, "award"), CompareEditorDialog, edit))

        switch_mode("winner/1")
        self.assertEqual(compare_rules(window.applied)[-1], {**award, "awardMode": "winner/1"})
        switch_mode(None)
        self.assertEqual(compare_rules(window.applied), compare_rules(project))

    def test_hand_score_new_and_edit_start_on_requested_tab_and_edit_retains_other_parts(self):
        project = _project()
        rule = _vectors()["author"]
        result = apply_hand_score_rule(project, HandScoreEdit(rule["id"], rule, create=True))
        self.assertTrue(result.ok, result.diagnostics)
        window = ScoreWindow(result.package)
        for index, section in enumerate(("source", "group", "terms", "formula")):
            with self.subTest(section=section):
                def open_forms(dialog):
                    for button, editing in ((dialog.add, False), (dialog.edit, True)):
                        def check(form):
                            self.assertEqual(form.tabs.currentIndex(), index)
                            self.assertEqual(form.identifier.isReadOnly(), editing)
                        self.modal(button.click, HandScoreRuleForm, check)
                self.assertFalse(self.modal(
                    lambda: show_hand_score_editor(window, section), HandScoreEditorDialog, open_forms,
                ))
        self.assertIs(window.applied, result.package)

        def edit(dialog):
            def change(form):
                self.assertEqual(form.tabs.currentIndex(), 0)
                form.enumeration.setValue(800)
                form.confirm.click()
                self.assertEqual(form.result(), QDialog.DialogCode.Accepted, form.status.text())

            self.modal(dialog.edit.click, HandScoreRuleForm, change)
            dialog.confirm.click()

        self.assertTrue(self.modal(lambda: show_hand_score_editor(window, "source"), HandScoreEditorDialog, edit))
        self.assertEqual(hand_score_rules(result.package), (rule,))
        self.assertEqual(
            hand_score_rules(window.applied),
            ({**rule, "maxWork": {**rule["maxWork"], "enumeration": 800}},),
        )
