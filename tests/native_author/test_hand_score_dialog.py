"""Native author hand-score forms, draft transactions and debug command handling."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PySide6.QtCore import QTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog

from native_author import rules_document as rd
from native_author.hand_score_dialog import HandScoreInspectorDialog, HandScoreRuleForm
from native_author.hand_score_rules import HandScoreEdit, apply_hand_score_rule, hand_score_rules
from native_author.pattern_rules import DictionaryEdit, apply_dictionary
from rules_v1.compiler.hand_score import compile_hand_score
from rules_v1.compiler.pattern_config import compile_dictionaries
from rules_v1.query.pattern_score import evaluate_frozen, rule_ref


_EXAMPLES = Path(__file__).resolve().parents[2] / "reports/codex/initial-demo/lg1/hand-score/examples.json"


def _vectors():
    return json.loads(_EXAMPLES.read_bytes())


def _definition():
    return {"kind": "material", "id": "demo.tile",
            "body": {"cardAttributes": {
                "rank": {"type": "integer", "default": 1},
                "suit": {"type": "enum", "default": "blue", "enumValues": ["blue", "green"]},
            }}}


def _project():
    project = rd.empty_rules_project({
        "schemaVersion": "0.2.12", "semanticVersion": "0.2.12",
        "packageId": "hand-score-ui", "revision": 0,
        "flows": [{"id": "turn", "states": ["play"]}],
        "events": [{"id": "lockedWin", "flowId": "turn", "binding": {"state": "play"}, "priority": 0,
                    "segments": {"paymentInvocationIds": [], "resultInvocationIds": []}}],
    })
    material = {
        "format": "cardgame-material-package", "formatVersion": "1.0.0",
        "packageId": "tiles", "revision": 0, "assets": [], "files": [], "materials": [_definition()],
        "dependencies": {"methods": [], "markers": [], "events": [], "definitions": []},
    }
    imported = rd.import_material_snapshot(project, json.dumps(material))
    if not imported.ok:
        raise AssertionError(imported.diagnostics)
    result = apply_dictionary(imported.project, DictionaryEdit(_vectors()["dictionary"]))
    if not result.ok:
        raise AssertionError(result.diagnostics)
    return result.package


class HandScoreRuleTests(unittest.TestCase):
    def test_shared_id_and_forward_reference_reject_without_changes(self):
        project = _project()
        rule = _vectors()["author"]
        rule["factBindings"] = {}
        result = apply_hand_score_rule(project, HandScoreEdit(rule["id"], rule, create=True))
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(hand_score_rules(project), ())
        before = deepcopy(result.package)
        self.assertFalse(apply_hand_score_rule(before, HandScoreEdit(rule["id"], rule, create=True)).ok)
        bad = deepcopy(rule)
        bad["formulas"][1]["input"] = "points"
        invalid = apply_hand_score_rule(before, HandScoreEdit(rule["id"], bad))
        self.assertFalse(invalid.ok)
        self.assertEqual(invalid.diagnostics[0].path, "/queries/0/formulas/1/input")
        self.assertEqual(before, result.package)


class QtHandScoreTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def show(self, dialog):
        dialog.show()
        self.addCleanup(dialog.reject)
        self.app.processEvents()
        return dialog

    def click(self, button):
        self.assertTrue(button.isEnabled(), button.text())
        QTest.mouseClick(button, Qt.MouseButton.LeftButton)
        self.app.processEvents()

    def modal(self, button, interact):
        errors = []

        def run():
            dialog = self.app.activeModalWidget()
            try:
                interact(dialog)
                self.click(dialog.confirm)
                self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted, dialog.status.text())
            except Exception as error:
                errors.append(error)
            finally:
                if isinstance(dialog, QDialog) and dialog.isVisible():
                    dialog.reject()

        QTimer.singleShot(0, run)
        self.click(button)
        if errors:
            raise errors[0]

    @staticmethod
    def field(dialog, label):
        form = dialog.form
        for row in range(form.rowCount()):
            item = form.itemAt(row, form.ItemRole.FieldRole)
            if item is not None and form.labelForField(item.widget()).text() == label:
                return item.widget()
        raise AssertionError(label)

    def select(self, picker, value):
        index = picker.findData(value)
        self.assertGreaterEqual(index, 0, (value, picker.currentText()))
        picker.setCurrentIndex(index)

    def test_create_without_code_save_reopen_edit_integer_step(self):
        project = _project()
        form = self.show(HandScoreRuleForm(project))
        form.resize(440, 510)
        self.app.processEvents()
        self.assertLessEqual(form.width(), 440)
        form.identifier.setText("newScore")
        self.select(form.winning_fact, "lockedWin")
        form.tabs.setCurrentIndex(1)

        def role(dialog):
            self.field(dialog, "角色编号").setText("run")
            self.field(dialog, "每组张数").setText("3")
            self.select(self.field(dialog, "连续序位字段"), "rank")
            suits = self.field(dialog, "组内同值字段")
            suits.item(1).setCheckState(Qt.CheckState.Checked)

        self.modal(form.roles.add, role)

        def layout(dialog):
            self.field(dialog, "布局编号").setText("twoRuns")
            slots = self.field(dialog, "角色槽顺序")
            self.modal(slots.add, lambda sub: self.select(self.field(sub, "角色槽"), "run"))
            self.modal(slots.add, lambda sub: self.select(self.field(sub, "角色槽"), "run"))

        self.modal(form.layouts.add, layout)
        form.tabs.setCurrentIndex(2)

        def term(dialog):
            for label, value in (("计分项编号", "baseTerm"), ("规则标签", "valid"), ("单位", "base"), ("整数值", "27")):
                self.field(dialog, label).setText(value)
            filters = self.field(dialog, "全部满足")
            self.modal(filters.add, lambda sub: self.select(self.field(sub, "组合方式"), "twoRuns"))

        self.modal(form.terms.add, term)
        self.select(form.eligibility, "any_tag")
        self.modal(form.tags.add, lambda dialog: self.select(self.field(dialog, "任一标签"), "valid"))
        form.tabs.setCurrentIndex(3)

        def base(dialog):
            self.field(dialog, "节点编号").setText("base")
            self.select(self.field(dialog, "运算"), "term")
            self.select(self.field(dialog, "计分项"), "baseTerm")

        def rounding(dialog):
            self.field(dialog, "节点编号").setText("rounded")
            self.select(self.field(dialog, "运算"), "round")
            self.select(self.field(dialog, "输入节点"), "base")
            self.select(self.field(dialog, "舍入方式"), "nearest_ties_away")
            self.field(dialog, "舍入步幅").setText("10")

        def output(dialog):
            self.field(dialog, "输出编号").setText("final")
            self.select(self.field(dialog, "公式节点"), "rounded")

        self.modal(form.formulas.add, base)
        self.modal(form.formulas.add, rounding)
        self.modal(form.outputs.add, output)
        self.click(form.confirm)
        self.assertIsNotNone(form.result_project, form.status.text())
        self.assertEqual(hand_score_rules(project), ())
        rule = hand_score_rules(form.result_project)[0]
        self.assertEqual(rule["roles"], [{"id": "run", "size": 3, "equalFields": ["suit"],
                                          "sequence": {"field": "rank", "step": 1}}])
        self.assertEqual(rule["layouts"], [{"id": "twoRuns", "groups": ["run", "run"]}])

        with TemporaryDirectory() as folder:
            path = Path(folder) / "hand-score.json"
            saved = rd.save_rules_project(form.result_project, path)
            self.assertTrue(saved.ok, saved.diagnostics)
            reopened = rd.read_rules_project(path.read_text(encoding="utf-8"))
            self.assertTrue(reopened.ok, reopened.diagnostics)
            edit = self.show(HandScoreRuleForm(reopened.package, hand_score_rules(reopened.package)[0]))
            edit.tabs.setCurrentIndex(3)
            edit.formulas.listing.setCurrentRow(1)
            self.modal(edit.formulas.edit, lambda dialog: self.field(dialog, "舍入步幅").setText("0"))
            self.click(edit.confirm)
            self.assertIn("/queries/0/formulas/1", edit.status.text())
            self.assertTrue(edit.isVisible())
            self.assertEqual(edit.formulas.listing.currentRow(), 1)
            self.assertEqual(hand_score_rules(reopened.package)[0], rule)
            self.modal(edit.formulas.edit, lambda dialog: self.field(dialog, "舍入步幅").setText("5"))
            self.click(edit.confirm)
            self.assertEqual(hand_score_rules(edit.result_project)[0]["formulas"][1]["step"], 5)

    def test_inspector_uses_scoped_history_and_retries_same_command(self):
        vectors = _vectors()
        dictionary, = compile_dictionaries([vectors["dictionary"]], [_definition()])
        plan = compile_hand_score(vectors["author"], dictionary, definitions=[_definition()])
        request = {**vectors["input"], "rule": rule_ref(plan), "dictionary": plan["dictionary"]}
        real_result = evaluate_frozen(plan, dictionary, request, record_id="evaluation", scope_id="scope")
        self.assertEqual(real_result["status"], "resolved", real_result)
        snapshot = real_result["record"]["snapshot"]
        cards = [row["card"]["instanceId"] for row in snapshot["cards"]]
        winner = snapshot["winning"]["card"]["instanceId"]
        source = {"id": "source-record", "eventId": plan["winningFactPort"], "actorId": "p1", "cardIds": [winner],
                  "flowId": "turn", "stateId": "drawn"}
        calls = []
        recorded = False

        def command(session_id, command_id, op, args):
            nonlocal recorded
            calls.append((session_id, command_id, op, args))
            if op == "options":
                view = dict(rules=[plan], sources=[source], cards=cards,
                            records=[{"id": "evaluation"}] if recorded else [])
            elif op == "history":
                self.assertEqual(args, {"recordId": "evaluation"})
                view = real_result
            else:
                self.assertEqual(args, {"ruleId": plan["id"], "memberIds": cards, "winningCardId": winner,
                                        "sourceRecordId": source["id"]})
                if not recorded:
                    recorded = True
                    raise OSError("reverse channel unavailable")
                view = real_result
            return {"ok": True, "view": view}

        serial = iter(map(str, range(20)))
        control = SimpleNamespace(session_id="debug", next_command_id=lambda: next(serial),
                                  manager=SimpleNamespace(hand_score_command=command))
        with patch("native_author.hand_score_dialog._live_session", return_value=object()):
            dialog = self.show(HandScoreInspectorDialog(None, control))
            self.assertIn("turn / drawn", dialog.source_status.text())
            self.assertFalse(dialog.evaluate.isEnabled())
            self.assertFalse(dialog.read_history.isEnabled())
            for i in range(dialog.cards.count()):
                dialog.cards.item(i).setCheckState(Qt.CheckState.Checked)
            self.select(dialog.winning_card, winner)
            self.click(dialog.evaluate)
            self.assertIn("未确认", dialog.status.text())
            self.assertFalse(dialog.evaluate.isEnabled())
            self.click(dialog.retry)
            evaluations = [call for call in calls if call[2] == "evaluate"]
            self.assertEqual(evaluations, [evaluations[0]] * 2)
            self.assertEqual(dialog.candidates.count(), 5)
            self.assertEqual(dialog.record_picker.currentData(), "evaluation")
            pair = next(i for i in range(dialog.candidates.count()) if "threePairs" in dialog.candidates.item(i).text())
            dialog.candidates.setCurrentRow(pair)
            self.assertIn("此解释缺少资格标签", dialog.details.toPlainText())
            run = next(i for i in range(dialog.candidates.count()) if "twoRuns" in dialog.candidates.item(i).text())
            dialog.candidates.setCurrentRow(run)
            self.assertIn("roundedBase ← rounded · 30 test-base", dialog.details.toPlainText())
            self.click(dialog.read_history)
            self.assertEqual(dialog.result, real_result)

