import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from PySide6.QtWidgets import QApplication
from python.native_author.rules_window import RulesWindow
from python.native_author.author_agent_dialog import AuthorDialog
from python.native_author.rules_document import read_rules_project
from python.author_agent.validation import playtest
from .test_tools import sample
from .test_validation import SETUP, GOAL


class Window(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.w = RulesWindow()
        self.w.applied = sample()
        self.w.debug_setup_edit.setText("table=token")
        self.d = AuthorDialog(self.w)
        self.d.show()
        self.d.preview.click()
        self.assertTrue(self.d.adopt.isEnabled(), self.d.details.toPlainText())

    def tearDown(self):
        self.d.reject()
        self.w.deleteLater()

    def test_save(self):
        with tempfile.TemporaryDirectory() as folder:
            self.w.path = Path(folder)/"a.json"
            self.d.adopt.click()
            self.assertTrue(self.w._unsaved_changes)
            self.d.save.click()
            q = read_rules_project(self.w.path.read_text(encoding="utf8")).package
            self.assertTrue(playtest(q, SETUP, GOAL)["ok"])
            self.d.undo.click()
            self.assertEqual(self.w.applied, sample())
            self.assertNotEqual(q, self.w.applied)

    def test_swap(self):
        self.w.applied = deepcopy(self.w.applied)
        self.d.adopt.click()
        self.assertEqual(self.w.applied, sample())
        self.assertIn("替换", self.d.message.text())

    def test_manual_change(self):
        self.d.adopt.click()
        self.w.applied["document"]["revision"] += 1
        self.d.undo.click()
        self.assertEqual(self.w.applied["document"]["revision"], 2)

    def test_offline_model_roundtrip(self):
        from PySide6.QtCore import QEventLoop, QTimer
        from .test_provider import ScriptedProvider, edit
        self.d.reject()
        self.d = AuthorDialog(self.w, ScriptedProvider([edit()], []))
        self.d.show()
        self.d.instruction.setText("把桌上 token 翻到正面")
        self.d.ask.click()
        loop = QEventLoop()
        timer = QTimer()
        timer.timeout.connect(lambda: loop.quit() if self.d.pending is None else None)
        timer.start(10)
        QTimer.singleShot(5000, loop.quit)
        loop.exec()
        self.assertTrue(self.d.adopt.isEnabled(), self.d.details.toPlainText())
        self.assertIn("result_committed", self.d.details.toPlainText())
        self.assertEqual(self.w.applied, sample())
        self.d.adopt.click()
        self.assertNotEqual(self.w.applied, sample())
