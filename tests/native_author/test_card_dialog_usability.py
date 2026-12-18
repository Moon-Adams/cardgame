"""Focused interaction checks for the four card-editor dialogs."""

import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QInputDialog, QMessageBox

from python.native_author import card_table as ct
from python.native_author import material_document as md
from python.native_author.asset_library_dialog import AssetLibraryDialog
from python.native_author.card_table_dialog import CardTableDialog
from python.native_author.material_reference_dialog import MaterialReferenceDialog
from python.native_author.typed_field_dialog import TypedFieldDialog


class CardDialogUsabilityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def show(self, dialog, width=520, height=430):
        self.addCleanup(dialog.done, QDialog.DialogCode.Rejected)
        dialog.resize(width, height)
        dialog.show()
        dialog.activateWindow()
        self.app.processEvents()
        self.assertLessEqual(dialog.width(), width + 20)
        return dialog

    def test_table_focus_and_f2_edit_existing_integer(self):
        package = md.empty_material_package("keyboard")
        dialog = self.show(CardTableDialog(package))
        self.assertFalse(dialog.remove_row_button.isEnabled())
        self.assertTrue(dialog.add_row(ct.DraftRow(row_id="card", kind=ct.ROW_NEW)))
        self.assertTrue(dialog.remove_row_button.isEnabled())
        self.assertIn("card", dialog.selection_label.text())
        with patch.object(QInputDialog, "getText", side_effect=[("rank", True), ("2", True)]):
            dialog.add_field_button.click()
        dialog.table.setCurrentCell(0, 1)
        dialog.table.setFocus()
        self.app.processEvents()
        with patch.object(QInputDialog, "getText", return_value=("7", True)):
            QTest.keyClick(dialog.table, Qt.Key.Key_F2)
        self.assertEqual(dialog.table.item(0, 1).text(), "7")
        self.assertTrue(dialog.apply_button.isVisible())
        self.assertTrue(dialog.has_draft())

    def test_typed_collection_keyboard_and_located_error(self):
        dialog = self.show(TypedFieldDialog(), width=400, height=395)
        dialog.name_edit.setText("ranks")
        dialog.type_combo.setCurrentIndex(dialog.type_combo.findData("bounded_set"))
        dialog.max_edit.setText("-1")
        dialog.ok_button.click()
        self.app.processEvents()
        self.assertIs(self.app.focusWidget(), dialog.max_edit)
        self.assertIn("不能为负", dialog.hint_label.text())
        dialog.max_edit.setText("3")
        dialog.member_edit.setText("2")
        dialog.member_edit.setFocus()
        self.app.processEvents()
        QTest.keyClick(dialog.member_edit, Qt.Key.Key_Return)
        self.assertEqual(dialog.members.count(), 1)
        self.assertIsNone(dialog.result_change)
        dialog.ok_button.click()
        self.assertEqual(dialog.result_change.typed_value, [2])

    def test_reference_enter_and_unsaved_field_switch(self):
        root = Path(__file__).resolve().parents[2]
        sample = root / "packages/contracts/schema/native-author/1.1.0/examples/material.json"
        package = json.loads(sample.read_text(encoding="utf-8"))
        location = {"mapId": "boardA", "locationId": "port"}
        dialog = self.show(MaterialReferenceDialog(
            package, "lighthouse_card", {"location": [location]}
        ), width=450)
        dialog.kind_box.setCurrentIndex(dialog.kind_box.findData("location"))
        dialog.candidate_list.setFocus()
        self.app.processEvents()
        QTest.keyClick(dialog.candidate_list, Qt.Key.Key_Return)
        self.assertEqual(dialog.chosen_values(), [location])
        self.assertIn("1", dialog.chosen_label.text())
        draft = dialog.field_box.currentText()
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No):
            dialog.field_box.setCurrentText("home")
        self.assertEqual(dialog.field_box.currentText(), draft)
        self.assertEqual(dialog.chosen_values(), [location])
        self.assertIsNone(dialog.result_package)

    def test_asset_import_stays_in_copy_and_escape_preserves_work_on_no(self):
        package = md.empty_material_package("assets")
        dialog = self.show(AssetLibraryDialog(package), width=460)
        self.assertIn("还没有图片", dialog.selection_label.text())
        with tempfile.TemporaryDirectory() as folder:
            file = str(Path(folder) / "art.png")
            image = QImage(3, 3, QImage.Format.Format_RGB32)
            image.fill(Qt.GlobalColor.blue)
            self.assertTrue(image.save(file))
            with patch.object(QFileDialog, "getOpenFileName", return_value=(file, "")):
                dialog.import_button.click()
        self.assertEqual(dialog.selected_asset_id(), "asset-1")
        self.assertEqual(package["assets"], [])
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No) as ask:
            QTest.keyClick(dialog, Qt.Key.Key_Escape)
        ask.assert_called_once()
        self.assertTrue(dialog.isVisible())
        self.assertEqual(dialog.table.rowCount(), 1)
