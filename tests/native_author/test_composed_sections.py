"""Qt routes, cross-page composition, and preservation of unrelated edits."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QFileDialog, QInputDialog
from native_author.feature_directory import SECTIONS, RULE_ACTIONS, go_to
from native_author.hand_score_dialog import HandScoreRuleForm
from native_author.hand_score_rules import hand_score_rules
from native_author.penalty_dialog import PenaltyRuleDialog
from native_author.rule_sections import SECTIONS as ROUTES
from native_author.rules_document import empty_rules_project, save_rules_project
from native_author.rules_window import RulesWindow
from tests.rules_v1.runtime.test_composed_options import simple_play
from tests.rules_v1.runtime.test_penalty_rules import choose, round_identity, open_game


class EditorCompositionTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_use_feature_directory_save_then_open_from_turn_order(self):
        doc = simple_play()
        doc["initialSetup"]["penaltyRules"] = []
        with TemporaryDirectory() as d:
            path = Path(d) / "单项比较.json"
            self.assertTrue(save_rules_project(empty_rules_project(doc), path).ok)
            window = RulesWindow(path)
            self.addCleanup(window.close)
            self.addCleanup(window._mark_clean)
            window.show()
            self.app.processEvents()
            titles = {title for _, routes, _ in SECTIONS for title in routes}
            self.assertNotIn("常用玩法", [category for category, _, _ in SECTIONS])
            for name, (title, _, _) in ROUTES.items():
                self.assertIn(title, titles)
                self.assertEqual(RULE_ACTIONS[title], name)
                button = getattr(window, name + "_button")
                self.assertTrue(button.isVisibleTo(window.pages.widget(0)), title)
            errors = []

            def edit():
                form = self.app.activeModalWidget()
                try:
                    self.assertIsInstance(form, PenaltyRuleDialog)
                    self.assertEqual(form.section.currentData(), "match")
                    form.identifier.setText("oneField")
                    form.event.setCurrentIndex(form.event.findData("playA"))
                    form.discard.setCurrentIndex(form.discard.findData("discard"))
                    field = form.fields["rankField"]
                    field.setCurrentIndex(field.findData("pip"))
                    form.confirm.click()
                    self.assertTrue(form.result(), form.notice.text())
                except Exception as exc:
                    errors.append(exc)
                    form.reject()

            QTimer.singleShot(0, edit)
            go_to(window, "出牌条件")
            if errors:
                raise errors[0]
            rule = window.applied["document"]["initialSetup"]["penaltyRules"][0]
            self.assertEqual((rule["rankField"], rule["deck"], rule["penaltyField"]), ("pip", None, None))
            self.assertTrue(window.save_project())
            self.assertTrue(window.open_project(path))
            before = window.applied

            def verify():
                form = self.app.activeModalWidget()
                try:
                    self.assertEqual(form.section.currentData(), "order")
                    self.assertEqual(form.fields["rankField"].currentData(), "pip")
                    self.assertEqual(len(form.seats.rows), 3)
                except Exception as exc:
                    errors.append(exc)
                finally:
                    form.reject()

            with patch.object(QInputDialog, "getItem", return_value=("编辑 oneField", True)):
                QTimer.singleShot(0, verify)
                window.penalty_order_button.click()
            if errors:
                raise errors[0]
            self.assertIs(window.applied, before)
            manager, session = open_game(before["document"])
            res = choose(manager, session, round_identity(manager, session), "try", "redTwo")
            self.assertEqual(res["inputReceipt"]["status"], "rejected")

    def test_draw_source_does_not_change_explicit_turn_order(self):
        from tests.rules_v1.runtime.test_penalty_rules import project
        form = PenaltyRuleDialog(empty_rules_project(project()), section="draw")
        self.addCleanup(form.close)
        self.assertEqual(form.skip.currentData(), "never")
        form.skip.setCurrentIndex(form.skip.findData("always"))
        field = form.fields["penaltyField"]
        field.setCurrentIndex(field.findData("drawCount"))
        self.assertEqual(form.skip.currentData(), "always")
        form.skip.setCurrentIndex(form.skip.findData("never"))
        field.setCurrentIndex(0)
        field.setCurrentIndex(field.findData("drawCount"))
        self.assertEqual(form.skip.currentData(), "never")

    def test_copy_grouping_without_copying_points(self):
        root = Path(__file__).resolve().parents[2]
        project = json.loads((root / "reports/codex/initial-demo/lg1/hand-score/六张牌.json").read_bytes())
        source = hand_score_rules(project)[0]
        form = HandScoreRuleForm(project, section="group")
        self.addCleanup(form.close)
        with patch.object(QInputDialog, "getItem", return_value=(source["id"], True)):
            form.copy_page(form.tabs.currentIndex())
            self.assertEqual(form.roles.rows, source["roles"])
            self.assertEqual(form.layouts.rows, source["layouts"])
            self.assertEqual(form.terms.rows, [])
            form.roles.rows[0]["id"] = "changed"
            form.copy_page(form.tabs.currentIndex())
            self.assertEqual(form.roles.rows[0]["id"], "changed")
            self.assertNotEqual(source["roles"][0]["id"], "changed")

    def test_score_parts_roundtrip_and_wrong_page_rejection(self):
        root = Path(__file__).resolve().parents[2]
        project = json.loads((root / "reports/codex/initial-demo/lg1/hand-score/六张牌.json").read_bytes())
        source = hand_score_rules(project)[0]
        with TemporaryDirectory() as tmp:
            for section in ("group", "terms", "formula"):
                src = HandScoreRuleForm(project, source, section=section)
                dest = HandScoreRuleForm(project, section=section)
                self.addCleanup(src.close)
                self.addCleanup(dest.close)
                path = Path(tmp) / (section + ".json")
                index = src.tabs.currentIndex()
                with patch.object(QFileDialog, "getSaveFileName", return_value=(str(path), "")):
                    src.save_part(index)
                self.assertTrue(path.exists(), src.status.text())
                self.assertNotIn("document", json.loads(path.read_bytes()))
                wrong = next(tab for tab in dest.copy_sets if tab != index)
                with patch.object(QFileDialog, "getOpenFileName", return_value=(str(path), "")):
                    dest.open_part(wrong)
                    self.assertTrue(dest.status.text().startswith("打开失败"))
                    self.assertFalse(any(w.rows for w in dest.copy_sets[wrong]))
                    dest.open_part(index)
                    self.assertEqual([w.rows for w in dest.copy_sets[index]],
                                     [w.rows for w in src.copy_sets[index]])
                    dest.open_part(index)
                    self.assertIn("空白页", dest.status.text())
