"""Transactional native batch opening placement and the ordinary window entry."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PySide6.QtWidgets import QApplication, QLabel, QPushButton

from python.native_author import rules_placement
from python.native_author.batch_placement import BatchPlacementDialog, place_opening_materials
from python.native_author.rules_document import validate_rules_project
from python.native_author.rules_window import RulesWindow

from .test_movement_dialog import movement_project


def board_project():
    project = movement_project()
    doc = project["document"]
    doc["definitions"].extend([
        {"id": "红色棋子", "kind": "material", "body": {"materialKind": "pawn"}},
        {"id": "蓝色棋子", "kind": "material", "body": {"materialKind": "pawn"}},
    ])
    doc["initialSetup"]["materials"].extend(
        {"id": name, "definitionId": template}
        for template, names in (("红色棋子", ("红一", "红二", "红三")),
                                ("蓝色棋子", ("蓝一", "蓝二")))
        for name in names)
    doc["initialSetup"]["placements"].append({"member": "红一", "region": "H", "facing": "face_down"})
    return project


class BatchPlacementTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_invalid_member_after_a_valid_one_has_no_partial_result(self):
        project = board_project()
        before = deepcopy(project)
        result = place_opening_materials(project, ("红二", "不存在"), "R_one", "face_down")
        self.assertFalse(result.ok)
        self.assertIsNone(result.package)
        self.assertIn("不存在", result.diagnostics[0]["message"])
        self.assertEqual(project, before)

    def test_initial_view_prioritizes_unplaced_then_can_show_existing(self):
        form = BatchPlacementDialog(board_project())
        self.addCleanup(form.deleteLater)
        self.assertEqual(form.templates.currentText(), "全部棋子")
        self.assertTrue(form.unplaced.isChecked())
        self.assertEqual(form.members.count(), 4)
        form.templates.setCurrentIndex(form.templates.findText("红色棋子"))
        self.assertEqual(form.members.count(), 2)
        form.select_all.click()
        self.assertEqual(form._chosen_members(), ("红二", "红三"))
        form.unplaced.setChecked(False)
        self.assertEqual(form.members.count(), 3)
        self.assertIn("红一 · 已在 H", form.members.item(0).text())
        self.assertEqual(form._chosen_members(), ("红二", "红三"))
        self.assertEqual(form.facing.currentText(), "保持原朝向")
        self.assertIsNone(form.facing.currentData())
        form.select_all.click()
        form.region.setCurrentIndex(form.region.findData("R_one"))
        form.accept()
        self.assertIsNotNone(form.value, form.notice.text())
        self.assertEqual(rules_placement.placement_of(form.value.package, "红一"),
                         {"member": "红一", "region": "R_one", "facing": "face_down"})
        self.assertEqual(rules_placement.placement_of(form.value.package, "红二"),
                         {"member": "红二", "region": "R_one", "facing": "face_up"})

    def test_normal_window_cancel_retry_undo_and_save(self):
        window = RulesWindow()
        self.addCleanup(window.close)
        self.addCleanup(window._mark_clean)
        original = board_project()
        self.assertFalse(validate_rules_project(original))
        window._adopt_agent(original)
        single = rules_placement.set_placement

        def run_outer(dialog, *, cancel):
            controls = {button.text(): button for button in dialog.findChildren(QPushButton)}
            self.assertIn("设置摆放…", controls)
            self.assertIn("清除该成员", controls)

            def prepare_red(batch):
                batch.templates.setCurrentIndex(batch.templates.findText("红色棋子"))
                batch.select_all.click()
                batch.region.setCurrentIndex(batch.region.findData("R_one"))
                batch.facing.setCurrentIndex(batch.facing.findData("face_down"))
                batch.accept()
                self.assertIsNotNone(batch.value, batch.notice.text())
                return batch.result()

            with patch("python.native_author.batch_placement.BatchPlacementDialog.exec", new=prepare_red):
                controls["批量摆放…"].click()
            self.assertIs(window.applied, original)
            self.assertTrue(any("设施与骰子" in label.text() for label in dialog.findChildren(QLabel)))

            def prepare_blue(batch):
                batch.templates.setCurrentIndex(batch.templates.findText("蓝色棋子"))
                batch.select_all.click()
                batch.region.setCurrentIndex(batch.region.findData("R_one"))
                batch.facing.setCurrentIndex(batch.facing.findData("face_up"))

                def reject_second(candidate, member, region, facing):
                    if member == "蓝二":
                        return single(candidate, "无效蓝二", region, facing)
                    return single(candidate, member, region, facing)

                with patch("python.native_author.batch_placement.placement.set_placement", side_effect=reject_second):
                    batch.accept()
                self.assertIsNone(batch.value)
                self.assertIn("无效蓝二", batch.notice.text())
                self.assertEqual(batch._chosen_members(), ("蓝一", "蓝二"))
                self.assertEqual(batch.region.currentData(), "R_one")
                self.assertEqual(batch.facing.currentData(), "face_up")
                self.assertIsNone(rules_placement.placement_of(batch.project, "蓝一"))
                self.assertEqual(rules_placement.placement_of(batch.project, "红二")["region"], "R_one")
                batch.region.setCurrentIndex(batch.region.findData("R_two"))
                batch.accept()
                self.assertIsNotNone(batch.value, batch.notice.text())
                return batch.result()

            with patch("python.native_author.batch_placement.BatchPlacementDialog.exec", new=prepare_blue):
                controls["批量摆放…"].click()
            self.assertIs(window.applied, original)
            return 0 if cancel else 1

        with patch("python.native_author.rules_window.QDialog.exec", new=lambda dialog: run_outer(dialog, cancel=True)):
            self.assertFalse(window.open_placement_dialog())
        self.assertIs(window.applied, original)
        with patch("python.native_author.rules_window.QDialog.exec", new=lambda dialog: run_outer(dialog, cancel=False)):
            self.assertTrue(window.open_placement_dialog())
        earlier = rules_placement.read_placements(original)
        final = rules_placement.read_placements(window.applied)
        self.assertEqual(final[:len(earlier)], earlier)
        self.assertEqual(final[len(earlier):], [
            {"member": "红二", "region": "R_one", "facing": "face_down"},
            {"member": "红三", "region": "R_one", "facing": "face_down"},
            {"member": "蓝一", "region": "R_two", "facing": "face_up"},
            {"member": "蓝二", "region": "R_two", "facing": "face_up"},
        ])
        window.undo_button.click()
        self.assertEqual(window.applied, original)
        window.redo_button.click()
        with TemporaryDirectory() as directory:
            path = Path(directory) / "starting-pieces.json"
            self.assertTrue(window._save_to(path))
            self.assertTrue(window.open_project(path))
            self.assertEqual(rules_placement.read_placements(window.applied), final)
