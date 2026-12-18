"""Host interactions across the gallery, themes and rule pages."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from python.native_author import material_document as md
from python.native_author.card_ui import choose_theme, theme_name
from python.native_author.material_window import MaterialWindow
from python.native_author.rules_window import RulesWindow
from .test_card_gallery import _package


class EditorWorkspace(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def display(self, w):
        self.addCleanup(w.deleteLater)
        self.addCleanup(w.hide)
        w.resize(900, 600)
        w.show()
        self.app.processEvents()
        return w

    def cards(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "deck.json"
        self.assertTrue(md.save_material_package(_package(), self.path).ok)
        return self.display(MaterialWindow(str(self.path)))

    def test_invalid_draft_can_still_zoom_and_browse(self):
        w = self.cards()
        w.integer_edits["cost"].setText("七")
        checks = []

        def view():
            g = self.app.activeModalWidget()
            checks.append((g.read_only, g.preview.isVisible(), g.edit_button.isEnabled()))
            g.next_button.click()
            checks.append((g.grid.currentRow(), g.copy_button.isEnabled()))
            g.reject()

        QTimer.singleShot(0, view)
        QTest.mouseDClick(w.face_preview, Qt.MouseButton.LeftButton)
        self.assertEqual(checks, [(True, True, False), (1, False)])
        self.assertEqual(w.integer_edits["cost"].text(), "七")
        self.assertEqual(w.current_material_id, "星港")

    def test_copy_valid_draft_then_save_and_reload(self):
        w = self.cards()
        w.integer_edits["cost"].setText("9")
        before = self.path.read_bytes()

        def copy():
            dialog = self.app.activeModalWidget()
            dialog.names_edit.setPlainText("雪山\n山谷")
            dialog.create_button.click()

        def browse():
            gallery = self.app.activeModalWidget()
            QTimer.singleShot(0, copy)
            gallery.copy_button.click()

        QTimer.singleShot(0, browse)
        w.gallery_button.click()
        self.assertEqual(w.current_material_id, "雪山")
        self.assertEqual(self.path.read_bytes(), before)
        self.assertTrue(w.save_project())
        self.assertTrue(w.open_project(self.path))
        for name in ("雪山", "山谷", "星港"):
            w._select_template(name)
            self.assertEqual(w.integer_edits["cost"].text(), "9")

    def test_shared_theme_keeps_editor_input(self):
        w = self.cards()
        r = self.display(RulesWindow())
        self.addCleanup(choose_theme, theme_name())
        w.integer_edits["cost"].setText("5")
        for index, action in enumerate(r.surface.appearance.menu().actions()):
            action.trigger()
            self.app.processEvents()
            self.assertEqual(action.data(), theme_name())
            self.assertTrue(w.surface.appearance.menu().actions()[index].isChecked())
            self.assertEqual(w.integer_edits["cost"].text(), "5")
            self.assertEqual((w.width(), w.height()), (900, 600))

    def test_rule_navigation_and_sample_execution(self):
        w = self.display(RulesWindow())
        remaining = {name for name in vars(w) if name.endswith("_button")}
        for index, button in enumerate(w.navigation.values()):
            button.click()
            self.app.processEvents()
            self.assertEqual(w.pages.currentIndex(), index)
            remaining = {name for name in remaining if not getattr(w, name).isVisible()}
        self.assertEqual(remaining, {"assembly_check_button", "export_button", "playtest_button"})
        w.try_current_button.click()
        self.assertTrue(w.navigation["运行调试"].isChecked())
        w.navigation["规则编辑"].click()
        w.new_assembly_button.click()
        for title in ("检查与导出", "试玩"):
            w.navigation[title].click()
            remaining = {name for name in remaining if not getattr(w, name).isVisible()}
        self.assertFalse(remaining)
        w.navigation["检查与导出"].click()
        w.assembly_check_button.click()
        self.assertTrue(w.playtest_button.isEnabled(), w.assembly_label.text())
        w.navigation["运行调试"].click()
        w.debug_button.click()
        self.assertIsNotNone(w._debug_last_success, w.debug_label.text())
