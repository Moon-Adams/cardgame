"""Qt author controls save the same configuration consumed by the match runtime."""
from __future__ import annotations

from copy import deepcopy
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "python"), str(ROOT / "tests/rules_v1/runtime")]

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog

from native_author import rules_assembly, rules_document
from native_author.flow_rules_dialog import FlowRulesDialog
from test_flow_start import opening_document, runtime_for


class TestFlowRulesDialog(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def project(self, *, configured=False):
        project = rules_assembly.load_sample_project()
        project["document"] = opening_document()
        if not configured:
            project["document"]["initialSetup"].pop("flowStart")
        return project

    def launch(self, project):
        dialog = FlowRulesDialog(project)
        self.addCleanup(dialog.close)
        dialog.resize(415, 400)
        dialog.show()
        self.app.processEvents()
        return dialog

    def test_fill_save_reopen_and_play(self):
        project = self.project()
        before = deepcopy(project)
        dialog = self.launch(project)
        self.assertFalse(dialog.tabs.isEnabled())
        dialog.enabled.click()
        dialog.entry.setCurrentText("wait")
        dialog.global_events.options.setCurrentText("global")
        QTest.mouseClick(dialog.global_events.add_button, Qt.MouseButton.LeftButton)

        dialog.tabs.setCurrentIndex(1)
        dialog.leaf.setCurrentText("wait")
        QTest.keyClicks(dialog.group, "Opening")
        dialog.actors.setCurrentRow(0)
        dialog.actors.setFocus()
        QTest.keyClick(dialog.actors, Qt.Key.Key_Space)
        dialog.enter_events.options.setCurrentText("enter")
        QTest.mouseClick(dialog.enter_events.add_button, Qt.MouseButton.LeftButton)
        dialog.leaf.setCurrentText("done")
        QTest.keyClicks(dialog.group, "Opening")
        dialog.input.setCurrentIndex(dialog.input.findData("locked"))
        dialog.leaf.setCurrentText("wait")
        self.assertEqual(dialog.enter_events.values(), ["enter"])

        QTest.mouseClick(dialog.submit_button, Qt.MouseButton.LeftButton)
        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted, dialog.status.text())
        self.assertEqual(project, before)
        with TemporaryDirectory() as temp:
            path = Path(temp) / "start.json"
            saved = rules_document.save_rules_project(dialog.candidate, path)
            self.assertTrue(saved.ok, saved.diagnostics)
            reopened = rules_document.read_rules_project(path.read_text(encoding="utf-8"))
            self.assertTrue(reopened.ok, reopened.diagnostics)
            document = reopened.package["document"]
            self.assertEqual(document["initialSetup"]["flowStart"]["groups"],
                             [{"id": "Opening", "states": ["done", "wait"]}])
            runtime = runtime_for(document)
            status = runtime.start_flow("open")
            self.assertEqual(status.phase, "ready", status)
            self.assertEqual(runtime.state.cardValues["tokenA"]["y"], 1)
            self.assertTrue(runtime.can_accept_flow_input("game", "p1"))
            self.assertFalse(runtime.can_accept_flow_input("game", "p2"))

    def test_invalid_group_displays_field_and_keeps_draft(self):
        project = self.project(configured=True)
        original = deepcopy(project)
        dialog = self.launch(project)
        dialog.tabs.setCurrentIndex(1)
        dialog.group.setText("wait")
        QTest.mouseClick(dialog.submit_button, Qt.MouseButton.LeftButton)
        self.assertTrue(dialog.status.isVisible())
        self.assertIn("flowStart.groups[", dialog.status.text())
        self.assertIsNone(dialog.candidate)
        self.assertEqual(dialog.group.text(), "wait")
        self.assertEqual(project, original)

    def test_old_semantic_version_disables_configuration(self):
        project = self.project()
        project["document"]["semanticVersion"] = "0.2.10"
        dialog = self.launch(project)
        self.assertFalse(dialog.submit_button.isEnabled())
        self.assertIn("0.2.11", dialog.status.text())
        self.assertIsNone(dialog.candidate)
