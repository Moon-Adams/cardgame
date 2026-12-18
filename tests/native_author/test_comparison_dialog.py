from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

from PySide6.QtCore import QTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "python"), str(ROOT / "tools")]
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from native_author import rules_assembly as ra, rules_document as rd, rules_placement as rp
from native_author.comparison_dialog import ComparisonDialog


def project_with_second_flow() -> dict:
    project = ra.load_sample_project()
    project["document"]["flows"].append({
        "id": "comparison", "states": ["ready", "compare", "leftWins", "other"]})
    return project


class ComparisonDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.application = QApplication.instance() or QApplication([])

    def test_configures_two_paths_from_the_selected_flow(self) -> None:
        original = project_with_second_flow()
        dlg = ComparisonDialog(original)
        self.addCleanup(dlg.close)
        dlg.show()
        self.application.processEvents()
        dlg.query_id.setText("rank-test")
        dlg.flow.setCurrentText("comparison")
        dlg.state.setCurrentText("compare")
        dlg.target.setCurrentText("leftWins")
        dlg.else_target.setCurrentIndex(dlg.else_target.findData("other"))
        QTest.mouseClick(dlg.submit_button, Qt.MouseButton.LeftButton)
        self.assertEqual(dlg.result(), QDialog.DialogCode.Accepted, dlg.status.text())
        self.assertNotIn("queries", original["document"])

        expression = dlg.edit_result.package["document"]["queries"][0]["expression"]
        self.assertEqual(
            [(item["flow"], item["state"], item["target"], item.get("isElse"))
             for item in expression["exits"]],
            [("comparison", "compare", "leftWins", None),
             ("comparison", "compare", "other", True)])

    def test_rules_window_adopts_then_saves_the_selected_paths(self) -> None:
        from native_author.rules_window import RulesWindow

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "作者工程.json"
            saved = rd.save_rules_project(project_with_second_flow(), path)
            self.assertTrue(saved.ok, saved.diagnostics)
            before = path.read_bytes()
            window = RulesWindow()
            reopened = RulesWindow()
            try:
                self.assertTrue(window.open_project(path))
                window.show()
                self.application.processEvents()
                picker_seen = []

                def choose_paths():
                    picker = self.application.activeModalWidget()
                    if not isinstance(picker, ComparisonDialog):
                        if picker is not None:
                            picker.reject()
                        return
                    picker_seen.append(True)
                    picker.query_id.setText("window-query")
                    picker.flow.setCurrentText("comparison")
                    picker.state.setCurrentText("compare")
                    picker.target.setCurrentText("leftWins")
                    picker.else_target.setCurrentIndex(picker.else_target.findData("other"))
                    QTest.mouseClick(picker.submit_button, Qt.MouseButton.LeftButton)

                QTimer.singleShot(0, choose_paths)
                QTest.mouseClick(window.compare_button, Qt.MouseButton.LeftButton)
                self.assertEqual(picker_seen, [True])
                self.assertEqual(path.read_bytes(), before)
                self.assertTrue(window.save_project())
                self.assertTrue(reopened.open_project(path))
                query = reopened.applied["document"]["queries"][0]
                self.assertEqual(query["id"], "window-query")
                self.assertEqual(
                    [entry["target"] for entry in query["expression"]["exits"]],
                    ["leftWins", "other"])
            finally:
                window._mark_clean()
                window.close()
                reopened.close()

    def test_duplicate_keeps_draft_and_invalid_target_is_rejected(self) -> None:
        project = project_with_second_flow()
        invalid = rp.apply_compare_sample(
            project, "left", "right", "cost", flow_id="comparison",
            state="compare", target="tie")
        self.assertFalse(invalid.ok)
        self.assertEqual(invalid.diagnostics[0]["path"], "queries.target")
        self.assertNotIn("queries", project["document"])
        existing = rp.apply_compare_sample(project, "left", "right", "cost",
                                           query_id="taken")
        dlg = ComparisonDialog(existing.package)
        self.addCleanup(dlg.close)
        dlg.show()
        self.application.processEvents()
        dlg.query_id.setText("taken")
        dlg.flow.setCurrentText("comparison")
        dlg.state.setCurrentText("compare")
        dlg.target.setCurrentText("other")
        dlg.else_target.setCurrentIndex(dlg.else_target.findData("other"))
        QTest.mouseClick(dlg.submit_button, Qt.MouseButton.LeftButton)
        self.assertTrue(dlg.isVisible())
        self.assertIn("taken", dlg.status.text())
        self.assertEqual(dlg.query_id.text(), "taken")
        self.assertEqual(dlg.target.currentText(), "other")
        self.assertEqual(dlg.else_target.currentData(), "other")
        self.assertIsNone(dlg.edit_result)

        dlg.query_id.setText("same-target")
        QTest.mouseClick(dlg.submit_button, Qt.MouseButton.LeftButton)
        self.assertEqual(dlg.result(), QDialog.DialogCode.Accepted, dlg.status.text())
        exits = dlg.edit_result.package["document"]["queries"][-1]["expression"]["exits"]
        self.assertEqual([item["target"] for item in exits], ["other", "other"])
