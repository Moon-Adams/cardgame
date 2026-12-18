"""Expose active author options in the workspace and score navigation."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QDialog, QLabel, QPushButton

from native_author.feature_directory import FeatureDirectory, go_to
from native_author.rules_window import RulesWindow
from native_author.turn_policy_dialog import TurnPolicyDialog


EXAMPLES = Path(__file__).resolve().parents[2] / "examples" / "rules-v1"
WITH_SCORE = EXAMPLES / "color-discard" / "色路接力·全局·工程.json"
WITHOUT_SCORE = EXAMPLES / "color-discard" / "色路接力·工程.json"
ESTATE = EXAMPLES / "estate-trade" / "海湾置业·工程.json"


class CurrentRulesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def window(self):
        window = RulesWindow()
        self.addCleanup(window.close)
        self.addCleanup(window._mark_clean)
        return window

    def current_score(self, window, value):
        self.assertEqual(window.current_rule_buttons["targetScore"].text(), f"获胜分数 {value}…")
        self.assertEqual(window.current_score_button.text(), f"获胜分数 {value}…")
        self.assertFalse(window.current_rules.isHidden())
        self.assertFalse(window.current_score_button.isHidden())

    def edit_focused_score(self, initial, new=None):
        def edit(dialog):
            dialog.resize(490, 420)
            dialog.show()
            self.app.processEvents()
            self.assertIs(dialog.tabs.currentWidget(), dialog.parameters)
            field = dialog.editors["match-discard/1"].parameter_widgets["targetScore"]
            self.assertEqual(field.selectedText(), str(initial))
            self.app.processEvents()
            self.assertTrue(field.visibleRegion().contains(field.rect().center()))
            self.assertIs(dialog.childAt(field.mapTo(dialog, field.rect().center())), field)
            if new is None:
                dialog.reject()
            else:
                field.setText(str(new))
                dialog.confirm.click()
                self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted, dialog.notice.text())
            return dialog.result()

        return edit

    def test_workspace_and_score_card_edit_the_same_live_value(self):
        window = self.window()
        window.resize(980, 620)
        window.show()
        self.app.processEvents()
        self.assertTrue(window.current_rules.isHidden())
        self.assertTrue(window.current_score_button.isHidden())
        self.assertTrue(any(label.text() == "开始创建游戏" for label in window.findChildren(QLabel)))
        self.assertTrue(window.open_project(WITH_SCORE), window.status_label.text())
        self.app.processEvents()
        self.current_score(window, 200)
        self.assertLess(window.current_rules.geometry().top(), 300)
        self.assertLess(window.current_rules.height(), 160)

        with patch.object(TurnPolicyDialog, "exec", new=self.edit_focused_score(200, 230)):
            window.current_rule_buttons["targetScore"].click()
        self.current_score(window, 230)
        with patch.object(TurnPolicyDialog, "exec", new=self.edit_focused_score(230, 240)):
            window.current_score_button.click()
        self.current_score(window, 240)
        window.undo_button.click()
        self.current_score(window, 230)
        window.redo_button.click()
        self.current_score(window, 240)
        with TemporaryDirectory() as directory:
            file = Path(directory) / "计分试改.json"
            self.assertTrue(window._save_to(file))
            self.assertTrue(window.open_project(file))
            self.current_score(window, 240)
        self.assertTrue(window.open_project(WITHOUT_SCORE))
        self.assertIn("handSize", window.current_rule_buttons)
        self.assertNotIn("targetScore", window.current_rule_buttons)
        self.assertTrue(window.current_score_button.isHidden())
        self.assertTrue(window.open_project(ESTATE))
        self.assertIn("initialCash", window.current_rule_buttons)
        self.assertNotIn("handSize", window.current_rule_buttons)

    def directory_page(self, window):
        dialog = FeatureDirectory(window)
        self.addCleanup(dialog.close)
        item = dialog.categories.findItems("计分与结束", Qt.MatchFlag.MatchExactly)[0]
        dialog.categories.setCurrentItem(item)
        return dialog, dialog.pages.currentWidget()

    def test_score_navigation_adds_only_a_current_target_and_keeps_other_tools(self):
        window = self.window()
        self.assertTrue(window.open_project(WITH_SCORE))
        directory, page = self.directory_page(window)
        buttons = {button.text(): button for button in page.findChildren(QPushButton)}
        self.assertIn("终局规则", buttons)
        self.assertIn("每轮积分", buttons)
        buttons["获胜分数 200…"].click()
        self.assertEqual(directory.destination, ("current-rule", "targetScore"))
        with patch.object(TurnPolicyDialog, "exec", new=self.edit_focused_score(200)):
            go_to(window, directory.destination)
        self.current_score(window, 200)

        self.assertTrue(window.open_project(WITHOUT_SCORE))
        _, missing = self.directory_page(window)
        self.assertFalse(any("获胜分数" in button.text() for button in missing.findChildren(QPushButton)))
        self.assertTrue(any("没有可直接修改的计分数值" in label.text() for label in missing.findChildren(QLabel)))
