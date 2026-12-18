"""Interactions across the shared Qt sidebar and the human editor."""
import os
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from python.native_author import material_document as md
from python.native_author.material_window import MaterialWindow
from python.native_author.rules_window import RulesWindow
from python.native_author.author_agent_dialog import AuthorDialog
from .test_provider import ScriptedProvider


class Sidebar(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def show(self, w):
        self.addCleanup(w.deleteLater)
        self.addCleanup(w.hide)
        w.resize(1280, 720)
        w.show()
        w.activateWindow()
        self.app.processEvents()
        self.assertTrue(w.surface.button.isVisible())
        self.assertTrue(w.assistant.isHidden())
        w.surface.button.click()
        self.app.processEvents()
        self.assertTrue(w.assistant.isVisible())
        self.assertIsNone(self.app.activeModalWidget())
        return w.assistant

    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.file = Path(folder.name) / "cards.json"
        p = md.empty_material_package("cards")
        for name in ("红桃三", "黑桃四"):
            p = md.add_card_material(p, name).package
        p = md.add_integer_field(p, "红桃三", "rank", "3").package
        p = md.add_form(p, "红桃三", "standard").package
        for face in ("front", "back"):
            p = md.add_face(p, "红桃三", "standard", face).package
        self.assertTrue(md.save_material_package(p, self.file).ok)

    def test_shortcut_keeps_human_input_and_can_move_overlay(self):
        w = MaterialWindow(str(self.file))
        side = self.show(w)
        self.assertEqual(w.surface.editor.width() + 312, w.surface.width())
        before = deepcopy(w.applied)
        w.integer_edits["rank"].setText("9")
        self.assertIn("待应用", side.location.text())
        side.request.setPlainText("把底色改成深蓝色")
        self.assertFalse(side.send.isEnabled())
        side.request.setFocus()
        QTest.keyClick(side.request, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(before, w.applied)
        w.resize(900, 600)
        self.app.processEvents()
        self.assertEqual((w.width(), w.height()), (900, 600))
        self.assertTrue(side.move_side.isVisible())
        self.assertGreater(side.x(), 450)
        side.move_side.click()
        self.assertLess(side.x(), 20)
        side.request.setFocus()
        QTest.keyClick(side.request, Qt.Key.Key_Escape)
        self.assertTrue(side.isHidden())
        QTest.keyClick(w, Qt.Key.Key_J, Qt.KeyboardModifier.ControlModifier |
                       Qt.KeyboardModifier.ShiftModifier)
        self.assertTrue(side.isVisible())
        self.assertIn("深蓝色", side.request.toPlainText())
        self.assertEqual(w.integer_edits["rank"].text(), "9")
        self.assertEqual(before, w.applied)

    def test_scoped_to_card_and_cleared_only_after_successful_open(self):
        w = MaterialWindow()
        side = self.show(w)
        self.assertFalse(side.request.isEnabled())
        self.assertTrue(w.open_project(self.file))
        side.request.setPlainText("request_for_three")
        self.assertFalse(w.pending_state()["any"])
        w.design_button.click()
        self.assertIn("正面", side.selection.text())
        w.select_face("standard", "back")
        self.assertIn("背面", side.selection.text())
        self.assertEqual(side.request.toPlainText(), "")
        side.request.setPlainText("request_for_back")
        w.select_face("standard", "front")
        self.assertEqual(side.request.toPlainText(), "request_for_three")
        w.template_list.setCurrentRow(1)
        self.assertIn("黑桃四", side.selection.text())
        self.assertEqual(side.request.toPlainText(), "")
        side.request.setPlainText("request_for_four")
        side.fold.click()
        w.template_list.setCurrentRow(0)
        w.surface.button.click()
        self.assertEqual(side.request.toPlainText(), "request_for_three")
        self.assertFalse(w.open_project(self.file.with_name("absent.json")))
        self.assertEqual(side.request.toPlainText(), "request_for_three")
        self.assertTrue(w.save_project())
        self.assertNotIn(b"request_for_", self.file.read_bytes())
        self.assertTrue(w.open_project(self.file))
        self.assertEqual(side.request.toPlainText(), "")
        w.template_list.setCurrentRow(1)
        self.assertEqual(side.request.toPlainText(), "")

    def test_rules_manual_preview_without_service(self):
        w = RulesWindow()
        side = self.show(w)
        self.assertTrue(w.new_assembly_sample())
        self.assertTrue(side.preview.isEnabled())
        original = deepcopy(w.applied)
        side.request.setPlainText("翻到正面")
        self.assertFalse(side.send.isEnabled())
        seen = []
        def check():
            dialog = self.app.activeModalWidget()
            if isinstance(dialog, AuthorDialog):
                seen.append(dialog.preview.isEnabled() and not dialog.ask.isEnabled())
                dialog.reject()
        QTimer.singleShot(0, check)
        side.preview.click()
        self.assertEqual(seen, [True])
        self.assertEqual(w.applied, original)
        self.assertTrue(side.isVisible())
        self.assertEqual(side.request.toPlainText(), "翻到正面")

    def test_configured_provider_needs_explicit_confirmation(self):
        w = RulesWindow()
        w.author_provider = ScriptedProvider()
        self.assertTrue(w.new_assembly_sample())
        side = self.show(w)
        side.request.setPlainText("把桌上的棋子翻到正面")
        self.assertTrue(side.send.isEnabled())
        seen = []
        def check():
            dialog = self.app.activeModalWidget()
            if isinstance(dialog, AuthorDialog):
                seen.append(dialog.instruction.text())
                dialog.reject()
        QTimer.singleShot(0, check)
        side.send.click()
        self.assertEqual(seen, ["把桌上的棋子翻到正面"])
        self.assertFalse(w.author_provider.requests)
        with patch.object(w, "_confirm_replace", return_value=True):
            self.assertTrue(w.new_assembly_sample())
        self.assertEqual(side.request.toPlainText(), "")
