"""Focused keyboard, preview identity, narrow window and validation regression."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from unittest.mock import patch
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialogButtonBox, QFileDialog, QInputDialog
from python.native_author import material_document as md
from python.native_author.material_window import MaterialWindow


class Workspace(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        # The offscreen plugin otherwise uses a fallback of empty squares for CJK.
        font = Path("C:/Windows/Fonts/msyh.ttc")
        if font.exists():
            old = cls.app.font()
            idx = QFontDatabase.addApplicationFont(str(font))
            cls.addClassCleanup(QFontDatabase.removeApplicationFont, idx)
            cls.addClassCleanup(cls.app.setFont, old)
            cls.app.setFont(QFont("Microsoft YaHei UI", 10))

    def setUp(self):
        self.folder = TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        p = md.empty_material_package("workspace")
        for key in ("first", "other"):
            p = md.add_card_material(p, key).package
        p = md.add_integer_field(p, "first", "rank", "3").package
        p = md.add_form(p, "first", "art").package
        p = md.add_face(p, "first", "art", "front").package
        self.file = Path(self.folder.name)/"deck.json"
        self.assertTrue(md.save_material_package(p, self.file).ok)
        self.w = MaterialWindow()
        self.assertTrue(self.w.open_project(self.file))
        self.w.resize(900, 600)
        self.w.show()
        self.w.activateWindow()
        self.app.processEvents()

    def tearDown(self):
        self.w.hide()
        self.w.deleteLater()
        self.app.processEvents()

    def test_filter_rebinds_preview_and_preserves_selection(self):
        w = self.w
        self.assertLessEqual(w.width(), 900)
        self.assertTrue(w.face_preview.isVisible())
        self.assertEqual(w.current_material_id, "first")
        QTest.keyClick(w, Qt.Key.Key_F, Qt.KeyboardModifier.ControlModifier)
        self.assertTrue(w.find_card.hasFocus())
        QTest.keyClicks(w.find_card, "oth")
        self.assertEqual(w.current_material_id, "first")
        QTest.keyClick(w.find_card, Qt.Key.Key_Return)
        self.assertEqual(w.current_material_id, "other")
        self.assertFalse(w.face_preview.isVisible())
        self.assertIsNone(w._bound_face_target())
        w.template_list.setCurrentRow(0)
        self.assertEqual(w._bound_face_target(), ("first", "art", "front"))
        w.resize(1240, 740)
        self.app.processEvents()
        self.assertTrue(w.face_preview.isVisible())
        self.assertEqual(w.panes.count(), 3)

    def test_keyboard_and_invalid_field(self):
        w = self.w
        before = self.file.read_bytes()
        w.integer_edits["rank"].setText("oops")
        self.assertIn("待应用", w.draft_badge.text())
        w.design_button.click()
        self.assertEqual(w.sections.currentIndex(), 1)
        QTest.keyClick(w, Qt.Key.Key_S, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(self.file.read_bytes(), before)
        self.assertEqual(w.sections.currentIndex(), 0)
        self.assertEqual(w.integer_edits["rank"].selectedText(), "oops")
        w.integer_edits["rank"].setText("9")
        QTest.keyClick(w, Qt.Key.Key_S, Qt.KeyboardModifier.ControlModifier)
        self.assertNotEqual(self.file.read_bytes(), before)
        self.assertEqual(w.draft_badge.text(), "已保存")

    def test_first_card_chinese_name_image_and_direct_save(self):
        from PySide6.QtGui import QImage
        window = MaterialWindow()
        self.addCleanup(window.hide)
        window.resize(900, 600)
        window.show()
        self.app.processEvents()
        self.assertTrue(window.first_card_button.isVisible())
        self.assertFalse(window.panes.isVisible())

        def create():
            dialog = self.app.activeModalWidget()
            dialog.name.setText("红桃三")
            dialog.rank.setText("3")
            dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok).click()

        QTimer.singleShot(0, create)
        window.first_card_button.click()
        self.app.processEvents()
        self.assertEqual(window.height(), 600)
        self.assertEqual(window.current_material_id, "红桃三")
        self.assertEqual(window.integer_edits["rank"].text(), "3")
        self.assertTrue(window.face_preview.isVisible())
        self.assertIn("正面", window.preview_hint.text())
        with patch.object(QInputDialog, "getText", side_effect=[("费用", True), ("2", True)]):
            window.add_integer_field_button.click()
        window.design_button.click()
        photo = self.file.with_suffix(".png")
        image = QImage(24, 24, QImage.Format.Format_RGB32)
        image.fill(Qt.GlobalColor.green)
        self.assertTrue(image.save(str(photo)))
        with patch.object(QFileDialog, "getOpenFileName", return_value=(str(photo), "")), \
                patch.object(QInputDialog, "getText", side_effect=lambda *a, **k: (k["text"], True)):
            window.import_image_button.click()
        target = self.file.with_name("新牌.json")
        with patch.object(QFileDialog, "getSaveFileName", return_value=(str(target), "")):
            window.save_button.click()
        self.assertTrue(target.exists(), window.status_label.text())
        self.assertTrue(self.w.open_project(target))
        self.assertEqual(self.w.integer_edits["cost"].text(), "2")
        self.assertEqual(self.w.integer_edits["rank"].text(), "3")
        style, errors = md.read_face_style(self.w.applied, "红桃三", "standard", "front")
        self.assertFalse(errors)
        self.assertEqual(style["text"], "红桃三")
        self.assertEqual(md.image_bytes_of(self.w.applied, style["imageAssetId"]), photo.read_bytes())

    def test_quick_card_optional_rank_invalid_and_cancel(self):
        from python.native_author.first_card import FirstCardDialog
        from copy import deepcopy
        source = deepcopy(self.w.applied)
        dialog = FirstCardDialog(self.w, self.w.applied)
        dialog.name.setText("first")
        dialog.accept()
        self.assertIn("用过", dialog.error.text())
        dialog.name.setText("王牌")
        dialog.rank.setText("三")
        dialog.accept()
        self.assertIn("点数", dialog.error.text())
        self.assertEqual(dialog.name.text(), "王牌")
        self.assertIsNone(dialog.package)
        dialog.rank.clear()
        dialog.accept()
        self.assertFalse(md.integer_fields(dialog.package, "王牌"))
        self.assertEqual(self.w.applied, source)
        QTimer.singleShot(0, lambda: self.app.activeModalWidget().reject())
        self.w.quick_card_button.click()
        self.assertEqual(self.w.applied, source)
        self.assertEqual(self.w.current_material_id, "first")

    def test_start_and_editor_share_material_entries(self):
        from python.native_author.material_roadmap import add_material_roadmap
        w = MaterialWindow()
        self.addCleanup(w.hide)
        add_material_roadmap(w)
        w.resize(900, 600)
        w.show()
        self.app.processEvents()
        buttons = (w.map_editor_button, w.pawn_editor_button, w.site_editor_button, w.family_editor_button)
        self.assertTrue(all(b.isVisible() and b.isEnabled() for b in buttons))
        with patch.object(QInputDialog, "getText", return_value=("", False)), patch.object(w, "open_map_editor") as entry:
            w.map_editor_button.click()
            w.material_menu.actions()[0].trigger()
            entry.assert_not_called()
            self.assertIsNone(w.applied)
            self.assertTrue(w.welcome.isVisible())
        with patch.object(QInputDialog, "getText", return_value=("群岛", True)), patch.object(w, "open_map_editor") as entry:
            w.map_editor_button.click()
            entry.assert_called_once_with()
        self.assertEqual(w.applied["packageId"], "群岛")
        w.sections.setCurrentIndex(2)
        self.app.processEvents()
        self.assertTrue(all(b.isVisible() and b.isEnabled() for b in buttons))
        for button, name in w.material_actions:
            with patch.object(w, name) as entry:
                button.click()
                entry.assert_called_once_with()

    def test_workspace_actions_and_pending_entries_reachable(self):
        w = self.w
        for button in (w.new_button, w.open_button, w.save_button, w.export_button,
                       w.card_table_button, w.asset_library_button, w.rules_window_button,
                       w.quick_card_button, w.add_template_button):
            self.assertTrue(button.isVisible() and button.isEnabled(), button.text())
        for page, controls in enumerate((
            [w.add_integer_field_button, w.typed_field_button, w.reference_source_button,
             w.reference_editor_button],
            [w.add_form_button, w.add_face_button, w.import_image_button, w.face_apply_button,
             w.face_revert_button, w.face_rename_button, w.face_copy_button, w.face_remove_button,
             w.layout_position_button, *w.face_management_buttons, *w.face_pending_buttons],
            [w.next_revision_button, w.new_version_button, w.form_write_button,
             *w.attribute_pending_buttons, *w.capability_pending_buttons],
        )):
            w.sections.setCurrentIndex(page)
            area = w.sections.currentWidget()
            for button in controls:
                area.ensureWidgetVisible(button)
                self.app.processEvents()
                self.assertTrue(button.isVisible(), button.text())
                self.assertTrue(area.viewport().rect().contains(
                    button.mapTo(area.viewport(), button.rect().center())), button.text())
                self.assertEqual(button.isEnabled(), not button.objectName().startswith("pending__"), button.text())
        self.assertEqual((w.width(), w.height()), (900, 600))
