"""Player-facing prompts authored through the existing multiplayer input editor."""

from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PySide6.QtWidgets import QApplication, QDialog

from native_author.input_dialog import InputEditorDialog, InputRuleForm, show_input_editor
from native_author.input_rules import input_rules
from native_author.rules_document import empty_rules_project
from native_author.rules_window import RulesWindow
from tests.rules_v1.runtime.test_input_collection import project


def integer_input():
    doc = project(default=5, onMissing="finish")
    row = doc["flows"][0]["inputRounds"][0]
    row["collection"]["extraAuthorData"] = {"reviewed": True}
    return empty_rules_project(doc)


def input_row(author_project):
    return next(input_rules(author_project["document"]))[1]


class InputPromptTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def form(self, project):
        widget = InputRuleForm(project, "turn", input_row(project))
        self.addCleanup(widget.close)
        return widget

    def test_prompts_accept_independent_values_and_omit_blank_content(self):
        project = integer_input()
        row = deepcopy(input_row(project))
        cases = (
            ("  选择出价  ", "", {"action": "选择出价"}),
            ("  ", "灯油数量", {"field": "灯油数量"}),
            ("  ", "  ", None),
            ("选" * 80, "灯油数量", {"action": "选" * 80, "field": "灯油数量"}),
        )
        for action, field, prompt in cases:
            with self.subTest(prompt=prompt):
                form = self.form(project)
                form.prompt_action.setText(action)
                form.prompt_field.setText(field)
                self.assertEqual(form.form.labelForField(form.prompt_action).text(), "玩家看到的动作")
                self.assertEqual(form.form.labelForField(form.prompt_field).text(), "选项说明")
                form.accept()
                self.assertEqual(form.result(), QDialog.DialogCode.Accepted, form.status.text())
                actual = input_row(form.project)
                expected = deepcopy(row)
                if prompt is not None:
                    expected["collection"]["prompt"] = prompt
                self.assertEqual(actual, expected)
                self.assertEqual(input_row(project), row)

        form = self.form(project)
        for target in (form.prompt_action, form.prompt_field):
            target.setText("长" * 81)
            form.accept()
            self.assertNotEqual(form.result(), QDialog.DialogCode.Accepted)
            self.assertIn("最多 80 个字符", form.status.text())
            self.assertEqual(target.text(), "长" * 81)
            target.clear()

    def test_cancel_then_apply_save_reopen_and_clear_existing_prompts(self):
        project = integer_input()
        original = deepcopy(project)
        window = RulesWindow()
        self.addCleanup(window.close)
        self.addCleanup(window._mark_clean)
        window._adopt_agent(project)

        def fill(form):
            form.resize(440, 390)
            form.show()
            self.app.processEvents()
            self.assertLessEqual(form.width(), 440)
            self.assertLessEqual(form.height(), 390)
            form.prompt_action.setText("选择出价")
            form.prompt_field.setText("灯油数量")
            form.confirm.click()
            self.assertEqual(form.result(), QDialog.DialogCode.Accepted, form.status.text())
            return form.result()

        def edit(editor, *, cancel):
            with patch.object(InputRuleForm, "exec", new=fill):
                editor.edit_button.click()
            self.assertTrue(editor.changed)
            self.assertEqual(window.applied, original)
            if cancel:
                editor.reject()
            else:
                editor.confirm.click()
            return editor.result()

        with patch.object(InputEditorDialog, "exec", new=lambda dialog: edit(dialog, cancel=True)):
            self.assertFalse(show_input_editor(window))
        self.assertEqual(window.applied, original)
        with patch.object(InputEditorDialog, "exec", new=lambda dialog: edit(dialog, cancel=False)):
            self.assertTrue(show_input_editor(window))

        with TemporaryDirectory() as directory:
            destination = Path(directory) / "提示词.json"
            self.assertTrue(window._save_to(destination))
            self.assertTrue(window.open_project(destination))
            stored = self.form(window.applied)
            self.assertEqual(stored.prompt_action.text(), "选择出价")
            self.assertEqual(stored.prompt_field.text(), "灯油数量")
            self.assertEqual(stored.field.text(), input_row(project)["collection"]["field"])
            stored.prompt_action.clear()
            stored.accept()
            self.assertEqual(stored.result(), QDialog.DialogCode.Accepted, stored.status.text())
            updated = self.form(stored.project)
            self.assertEqual(input_row(updated.project)["collection"]["prompt"], {"field": "灯油数量"})
            updated.prompt_field.clear()
            updated.accept()
            self.assertEqual(updated.result(), QDialog.DialogCode.Accepted, updated.status.text())
            self.assertEqual(input_row(updated.project), input_row(original))
