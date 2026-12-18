"""Exercise the material dialog and compile a saved transition from it."""

from __future__ import annotations

import copy
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "python"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QDialog, QDialogButtonBox  # noqa: E402

from native_author import material_document as md  # noqa: E402
from native_author.card_transitions import CardTransitionsDialog  # noqa: E402
from rules_v1.compiler.compile import compile_package  # noqa: E402
from tests.native_author.test_material_form_write import example_package  # noqa: E402
from tests.rules_v1.runtime.test_published_example_r268 import EXAMPLE, _catalog, _package  # noqa: E402


def card_body(package):
    return package["materials"][0]["body"]


def choose(box, value):
    index = box.findData(value)
    if index < 0:
        raise AssertionError(f"{value!r} unavailable in {box.objectName()!r}")
    box.setCurrentIndex(index)


class CardTransitionsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def open_dialog(self, package, material_id="playingCard"):
        dialog = CardTransitionsDialog(package, material_id)
        dialog.resize(360, 330)
        dialog.show()
        self.app.processEvents()
        self.addCleanup(dialog.close)
        return dialog

    def test_create_save_reopen_and_compile_r268_transition(self):
        package = example_package()
        card_body(package).pop("cardForms")
        before = copy.deepcopy(package)
        dialog = self.open_dialog(package)
        dialog.active.click()
        choose(dialog.initial, "plain")
        dialog.add.click()
        row = dialog.transitions[0]
        self.assertEqual(row.source.currentData(), "plain")
        choose(row.target, "strong")
        choose(row.field_picker, "rank")
        row.add_field.click()
        self.assertEqual(row.values["rank"].text(), "3")
        row.values["rank"].setText("8")
        dialog.confirm.click()
        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)
        self.assertEqual(package, before)

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "牌.json"
            saved = md.save_material_package(dialog.result_package, path)
            self.assertTrue(saved.ok, saved.diagnostics)
            loaded = md.read_material_package(path.read_text(encoding="utf-8"))
            self.assertTrue(loaded.ok, loaded.diagnostics)
        reopened = self.open_dialog(loaded.package)
        self.assertEqual(reopened.initial.currentData(), "plain")
        self.assertEqual(reopened.transitions[0].values["rank"].text(), "8")

        source = copy.deepcopy(EXAMPLE)
        source["definitions"][0]["body"] = card_body(loaded.package)
        compiled, problems = compile_package(_package(source), _catalog(), {})
        self.assertIsNotNone(compiled, problems)
        self.assertEqual(compiled.cardIndex["formRules"]["playingCard"], {
            "initial": "plain",
            "transitions": [{"from": "plain", "to": "strong", "set": {"rank": 8}}],
        })

    def test_failure_keeps_draft_and_scrolls_to_invalid_value(self):
        package = example_package()
        before = copy.deepcopy(package)
        dialog = self.open_dialog(package)
        row = dialog.transitions[0]
        row.values["rank"].setText("99")
        dialog.confirm.click()
        self.assertIsNone(dialog.result_package)
        self.assertTrue(dialog.isVisible())
        self.assertIn("上限", dialog.error.text())
        self.assertIn("rank", dialog.error.text())
        self.assertEqual(row.values["rank"].text(), "99")
        self.assertIs(dialog.focusWidget(), row.values["rank"])
        self.assertEqual(package, before)
        row.values["rank"].setText("0")
        dialog.confirm.click()
        saved = card_body(dialog.result_package)["cardForms"]
        self.assertEqual(saved["transitions"][0]["set"], {"rank": 0})

    def test_duplicate_pair_rejected_then_remove_transition(self):
        dialog = self.open_dialog(example_package())
        dialog.add.click()
        extra = dialog.transitions[1]
        choose(extra.target, "strong")
        dialog.confirm.click()
        self.assertIsNone(dialog.result_package)
        self.assertIn("已添加", dialog.error.text())
        extra.remove.click()
        dialog.confirm.click()
        self.assertEqual(len(card_body(dialog.result_package)["cardForms"]["transitions"]), 1)

    def test_choices_check_current_permission_and_allow_repair(self):
        package = example_package()
        body = card_body(package)
        body["cardAttributes"]["rank"].pop("writes")
        body["cardAttributes"]["trade"] = {
            "type": "bool", "default": True, "writes": {"T.FORM": ["set"]},
        }
        body["cardAttributes"]["suit"] = {
            "type": "enum", "default": "a|b", "enumValues": ["a|b", "0"],
            "writes": {"T.FORM": ["set"]},
        }
        dialog = self.open_dialog(package)
        row = dialog.transitions[0]
        self.assertEqual(row.field_picker.findData("rank"), -1)
        dialog.confirm.click()
        self.assertIn("写权限", dialog.error.text())
        rank_remove = next(button for button in row.findChildren(type(row.remove))
                           if button.accessibleName().startswith("移除属性") and "rank" in button.accessibleName())
        rank_remove.click()
        for field, value in (("trade", False), ("suit", "0")):
            choose(row.field_picker, field)
            row.add_field.click()
            choose(row.values[field], value)
        dialog.confirm.click()
        saved = card_body(dialog.result_package)["cardForms"]
        self.assertEqual(saved["transitions"][0]["set"], {"trade": False, "suit": "0"})

    def test_retains_extensions_in_each_material_package_version(self):
        for version in ("1.0.0", "1.1.0"):
            with self.subTest(version=version):
                package = example_package()
                package["formatVersion"] = version
                body = card_body(package)
                body["extension"] = {"keep": [1, 2]}
                rules = body["cardForms"]
                rules["extension"] = {"reviewed": True}
                rules["transitions"][0]["extension"] = False
                dialog = self.open_dialog(package)
                choose(dialog.initial, "strong")
                dialog.confirm.click()
                expected = copy.deepcopy(package)
                card_body(expected)["cardForms"]["initial"] = "strong"
                self.assertEqual(dialog.result_package, expected, dialog.error.text())

    def test_escape_cancels_and_clear_is_confirmed(self):
        package = example_package()
        before = copy.deepcopy(package)
        dialog = self.open_dialog(package)
        dialog.active.click()
        self.assertIn("清除", dialog.note.text())
        QTest.keyClick(dialog, Qt.Key.Key_Escape)
        self.assertEqual(dialog.result(), QDialog.DialogCode.Rejected)
        self.assertIsNone(dialog.result_package)
        self.assertEqual(package, before)

        dialog = self.open_dialog(package)
        dialog.active.click()
        dialog.confirm.click()
        expected = copy.deepcopy(package)
        card_body(expected).pop("cardForms")
        self.assertEqual(dialog.result_package, expected)

    def test_no_appearance_and_non_card(self):
        package = example_package()
        body = card_body(package)
        body.pop("appearance")
        body.pop("cardForms")
        dialog = self.open_dialog(package)
        self.assertFalse(dialog.active.isEnabled())
        self.assertIn("牌面外观", dialog.note.text())
        dialog.buttons.button(QDialogButtonBox.StandardButton.Cancel).click()
        self.assertIsNone(dialog.result_package)
        non_card = self.open_dialog(package, "table")
        self.assertFalse(non_card.confirm.isEnabled())

    def test_malformed_transition_data_can_be_deliberately_cleared(self):
        package = example_package()
        card_body(package)["cardForms"]["transitions"] = 42
        dialog = self.open_dialog(package)
        self.assertFalse(dialog.confirm.isEnabled())
        self.assertIn("格式有误", dialog.note.text())
        dialog.active.click()
        dialog.confirm.click()
        self.assertNotIn("cardForms", card_body(dialog.result_package))

