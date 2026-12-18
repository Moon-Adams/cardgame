"""E02a 在原生 Qt 表单编辑、应用、保存与重开。"""
from __future__ import annotations

import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "python"), str(ROOT / "tools")]
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from native_author import rules_document as rd
from native_author.match_options_dialog import MatchOptionsDialog
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication


def _project():
    from python.author_agent.creation import edit

    project = edit({}, "new_project", {"package_id": "Options", "name": "Options",
                                     "schema_version": "0.2.11"})
    project["document"]["definitions"].extend([
        {"kind": "player", "id": "p1", "body": {}},
        {"kind": "player", "id": "p2", "body": {}},
        {"kind": "region", "id": "deck", "body": {}},
        {"kind": "region", "id": "hand", "body": {}},
    ])
    return project


class MatchOptionsDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _dialog(self, project):
        dialog = MatchOptionsDialog(project)
        dialog.show()
        self.addCleanup(dialog.close)
        return dialog

    def test_save_reopen_and_reconstruct_two_region_forms(self):
        project = _project()
        dialog = self._dialog(project)
        QTest.keyClicks(dialog.minimum, "2")
        QTest.keyClicks(dialog.maximum, "2")
        dialog._add_parameter("practice", {"type": "boolean", "filledBy": "host", "default": False})
        dialog.tabs.setCurrentIndex(1)
        self.assertEqual(dialog.regions.currentData(), "deck")
        dialog.ordered.setCurrentIndex(dialog.ordered.findData(False))
        QTest.keyClicks(dialog.member_limit, "2")
        dialog.member_filter.setChecked(True)
        dialog.member_types.item(0).setCheckState(Qt.CheckState.Checked)
        dialog.regions.setCurrentIndex(dialog.regions.findData("hand"))
        self.assertEqual(dialog.regions.currentData(), "hand")
        dialog.visibility["identity"].setCurrentIndex(dialog.visibility["identity"].findData("owner"))
        QTest.mouseClick(dialog.submit_button, Qt.MouseButton.LeftButton)
        self.assertIsNotNone(dialog.candidate, dialog.status.text())
        self.assertNotIn("matchOptions", project["document"].get("initialSetup", {}))
        self.assertEqual(dialog.candidate["document"]["definitions"][2]["body"]["capacities"], {"members": 2})
        with TemporaryDirectory() as directory:
            path = Path(directory) / "opening.rules-project.json"
            saved = rd.save_rules_project(dialog.candidate, path)
            self.assertTrue(saved.ok, saved.diagnostics)
            reopened = rd.read_rules_project(path.read_text(encoding="utf-8")).package

        edited = reopened["document"]["initialSetup"]["matchOptions"]
        self.assertEqual(edited["playerCount"], {"min": 2, "max": 2})
        self.assertEqual(edited["parameters"]["practice"],
                         {"type": "boolean", "filledBy": "host", "default": False})
        self.assertEqual(edited["regions"]["deck"], {"ordered": False, "memberKinds": ["card"]})
        self.assertEqual(edited["regions"]["hand"]["visibility"], {"identity": "owner"})
        reopened_dialog = self._dialog(reopened)
        self.assertEqual(reopened_dialog.member_limit.text(), "2")
        self.assertEqual(reopened_dialog.ordered.currentData(), False)
        QTest.mouseClick(reopened_dialog.submit_button, Qt.MouseButton.LeftButton)
        self.assertEqual(reopened_dialog.candidate, reopened, reopened_dialog.status.text())

    def test_player_handoff_does_not_launch_for_restricted_region(self):
        from native_author.player_bridge import open_player

        package = _project()["document"]
        policy = {"visibility": {"identity": "owner"}}
        package.setdefault("initialSetup", {})["matchOptions"] = {
            "version": "match-options/1", "regions": {"deck": policy}}
        starter = Mock()
        result = open_player(package, start_service=starter)
        self.assertFalse(result.ok)
        self.assertIsNone(result.url)
        self.assertIn("区域 deck", result.diagnostics[0])
        starter.assert_not_called()

    def test_inconsistent_form_leaves_candidate_unapplied(self):
        project = _project()
        dialog = self._dialog(project)
        dialog.tabs.setCurrentIndex(1)
        dialog.member_weight.setText("1")
        dialog.regions.setCurrentIndex(dialog.regions.findData("hand"))
        self.assertEqual(dialog.regions.currentData(), "deck")
        self.assertIn("共同容量", dialog.status.text())
        QTest.mouseClick(dialog.submit_button, Qt.MouseButton.LeftButton)
        self.assertIsNone(dialog.candidate)
        self.assertNotIn("matchOptions", project["document"].get("initialSetup", {}))


if __name__ == "__main__":
    unittest.main()
