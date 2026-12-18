from __future__ import annotations

from copy import deepcopy
import os
from pathlib import Path
import sys
import unittest

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QScrollArea

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "python"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from native_author import rules_assembly as ra, rules_document as rd
from native_author.match_setup_dialog import MatchSetupDialog


def opening_project() -> dict:
    project = ra.load_sample_project()
    document = project["document"]
    document["schemaVersion"] = document["semanticVersion"] = "0.2.11"
    document["definitions"].extend(
        {"kind": "player", "id": player} for player in ("甲", "乙"))
    return project


class MatchSetupDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.application = QApplication.instance() or QApplication([])

    def open_dialog(self, project: dict) -> MatchSetupDialog:
        dialog = MatchSetupDialog(project)
        self.addCleanup(dialog.close)
        dialog.show()
        self.application.processEvents()
        return dialog

    def select_target(self, dialog: MatchSetupDialog, kind: str, target_id: str) -> None:
        for index in range(dialog.target.count()):
            if dialog.target.itemData(index) == (kind, target_id):
                dialog.target.setCurrentIndex(index)
                return
        self.fail(f"缺少目标 {kind} {target_id}")

    def test_edit_switch_targets_and_apply_one_complete_candidate(self) -> None:
        project = opening_project()
        before = deepcopy(project)
        dialog = self.open_dialog(project)
        dialog.seat_fields["甲"].setText("东")
        dialog.seat_fields["乙"].setText("  ")
        dialog.tabs.tabBar().setFocus()
        QTest.keyClick(dialog.tabs.tabBar(), Qt.Key.Key_Right)
        self.assertEqual(dialog.tabs.currentIndex(), 1)
        choices = [dialog.target.itemData(index) for index in range(dialog.target.count())]
        self.assertIn(("material", "left"), choices)
        self.assertIn(("material", "pawnA"), choices)
        self.assertNotIn(("material", "token"), choices)

        self.select_target(dialog, "region", "table")
        dialog.owner.setCurrentIndex(dialog.owner.findData("甲"))
        dialog.controllers.setCurrentRow(1)
        dialog.controllers.setFocus()
        QTest.keyClick(dialog.controllers, Qt.Key.Key_Space)

        self.select_target(dialog, "material", "pawnA")
        self.assertIsNone(dialog.owner.currentData())
        for index in range(2):
            item = dialog.controllers.item(index)
            self.assertEqual(item.checkState(), Qt.CheckState.Unchecked)
            item.setCheckState(Qt.CheckState.Checked)

        self.select_target(dialog, "region", "table")
        self.assertEqual(dialog.owner.currentData(), "甲")
        self.assertEqual(dialog.controllers.item(0).checkState(), Qt.CheckState.Unchecked)
        self.assertEqual(dialog.controllers.item(1).checkState(), Qt.CheckState.Checked)
        QTest.mouseClick(dialog.submit_button, Qt.MouseButton.LeftButton)
        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted, dialog.status.text())
        self.assertEqual(project, before)
        self.assertEqual(dialog.candidate["document"]["initialSetup"], {
            **before["document"]["initialSetup"],
            "tableSetup": {
                "version": "table-setup/1",
                "seats": {"甲": "东"},
                "relations": [
                    {"kind": "region", "id": "table", "owner": "甲", "controllers": ["乙"]},
                    {"kind": "material", "id": "pawnA", "owner": None,
                     "controllers": ["甲", "乙"]},
                ],
            },
        })

    def test_existing_values_are_restored_and_can_be_cleared(self) -> None:
        project = opening_project()
        setup = project["document"]["initialSetup"]
        setup["tableSetup"] = {
            "version": "table-setup/1",
            "seats": {"甲": "东", "乙": "西"},
            "relations": [
                {"kind": "material", "id": "left", "owner": "乙", "controllers": ["甲"]},
                {"kind": "region", "id": "discard", "owner": None,
                 "controllers": ["乙", "甲"]},
                {"kind": "material", "id": "pawnA", "owner": None, "controllers": []},
            ],
        }
        before = deepcopy(project)
        dialog = self.open_dialog(project)
        self.assertEqual(dialog.seat_fields["乙"].text(), "西")
        dialog.seat_fields["乙"].clear()
        dialog.tabs.setCurrentIndex(1)
        self.select_target(dialog, "material", "left")
        self.assertEqual(dialog.owner.currentData(), "乙")
        self.assertEqual(dialog.controllers.item(0).checkState(), Qt.CheckState.Checked)
        dialog.owner.setCurrentIndex(0)
        dialog.controllers.item(0).setCheckState(Qt.CheckState.Unchecked)
        self.select_target(dialog, "region", "discard")
        QTest.mouseClick(dialog.submit_button, Qt.MouseButton.LeftButton)
        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted, dialog.status.text())
        self.assertEqual(project, before)
        self.assertEqual(dialog.candidate["document"]["initialSetup"]["tableSetup"], {
            "version": "table-setup/1",
            "seats": {"甲": "东"},
            "relations": before["document"]["initialSetup"]["tableSetup"]["relations"][1:],
        })

    def test_duplicate_seat_retains_draft_can_retry_and_escape_cancels(self) -> None:
        project = opening_project()
        before = deepcopy(project)
        dialog = self.open_dialog(project)
        for field in dialog.seat_fields.values():
            field.setText("东")
        QTest.mouseClick(dialog.submit_button, Qt.MouseButton.LeftButton)
        self.assertTrue(dialog.isVisible())
        self.assertIn("该席位已分配给其他玩家", dialog.status.text())
        self.assertIsNone(dialog.candidate)
        self.assertEqual(dialog.seat_fields["乙"].text(), "东")
        self.assertIs(dialog.focusWidget(), dialog.seat_fields["乙"])
        self.assertEqual(dialog.seat_fields["乙"].selectedText(), "东")
        dialog.seat_fields["乙"].setText("西")
        QTest.mouseClick(dialog.submit_button, Qt.MouseButton.LeftButton)
        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)
        self.assertEqual(dialog.candidate["document"]["initialSetup"]["tableSetup"]["seats"],
                         {"甲": "东", "乙": "西"})

        canceled = self.open_dialog(project)
        canceled.tabs.setCurrentIndex(1)
        canceled.owner.setCurrentIndex(canceled.owner.findData("乙"))
        QTest.keyClick(canceled, Qt.Key.Key_Escape)
        self.assertFalse(canceled.isVisible())
        self.assertEqual(canceled.result(), QDialog.DialogCode.Rejected)
        self.assertIsNone(canceled.candidate)
        self.assertEqual(project, before)

    def test_empty_project_disables_unavailable_fields(self) -> None:
        project = rd.empty_rules_project({
            "schemaVersion": "0.2.11",
            "semanticVersion": "0.2.11",
            "packageId": "empty-table",
            "revision": 0,
            "definitions": [],
        })
        dialog = self.open_dialog(project)
        self.assertEqual(dialog.seat_fields, {})
        self.assertFalse(dialog.target.isEnabled())
        self.assertFalse(dialog.owner.isEnabled())
        self.assertFalse(dialog.controllers.isEnabled())
        QTest.mouseClick(dialog.submit_button, Qt.MouseButton.LeftButton)
        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted, dialog.status.text())
        self.assertEqual(dialog.candidate, project)
        self.assertNotIn("initialSetup", project["document"])

    def test_small_window_scrolls_long_seat_list(self) -> None:
        project = opening_project()
        project["document"]["definitions"].extend(
            {"kind": "player", "id": f"玩家{i:02}"} for i in range(20))
        dialog = self.open_dialog(project)
        dialog.resize(320, 340)
        self.application.processEvents()
        self.assertLessEqual(dialog.width(), 320)
        self.assertLessEqual(dialog.height(), 340)
        scroll = dialog.findChild(QScrollArea)
        self.assertGreater(scroll.verticalScrollBar().maximum(), 0)
        self.assertTrue(dialog.submit_button.isVisible())
        dialog.tabs.setCurrentIndex(1)
        self.application.processEvents()
        self.assertLessEqual(dialog.width(), 320)
        self.assertLessEqual(dialog.height(), 340)
        self.assertTrue(dialog.controllers.isVisible())
