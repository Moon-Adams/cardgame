"""Export selected snapshots as editable material packages."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

from python.author_agent.creation import edit
from python.native_author import material_document as md, rules_document as rd
from python.native_author.material_maps import edit_map
from python.native_author.material_pawns import edit_pawn
from python.native_author.material_window import MaterialWindow
from python.native_author.rules_window import RulesWindow
from python.native_author.snapshot_export import save_snapshot


ROOT = Path(__file__).resolve().parents[2]


def board_project():
    project = edit({}, "new_project", {"package_id": "boards", "schema_version": "0.2.12"})
    sample = md.add_card_material(md.empty_material_package("another-kit", 3), "plain-card").package
    board = edit_map(md.empty_material_package("board-kit", 7), "board", ["start", "end"], "create").package
    board = edit_pawn(board, "plane", operation="create").package
    project["materialImports"] = [rd.build_snapshot(sample), rd.build_snapshot(board)]
    return project


class SnapshotExportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def rule_window(self, project=None):
        window = RulesWindow()
        self.addCleanup(window.close)
        self.addCleanup(window._mark_clean)
        if project is not None:
            self.assertFalse(rd.validate_rules_project(project))
            window._adopt_agent(project)
        return window

    def test_selected_export_can_be_opened_incremented_and_updated(self):
        project = board_project()
        before = deepcopy(project)
        window = self.rule_window(project)
        self.assertTrue(window.export_snapshot_button.isEnabled())
        window.resize(720, 620)
        window.show()
        window.navigation["物料快照"].click()
        self.app.processEvents()
        self.assertTrue(window.export_snapshot_button.isVisible())
        self.assertFalse(window.save_material_sample_button.isVisible())
        window.slot_list.setCurrentRow(1)
        with TemporaryDirectory() as directory:
            target = Path(directory) / "board-kit.json"
            with patch.object(QFileDialog, "getSaveFileName", return_value=(str(target), "")):
                window.export_snapshot_button.click()
            self.assertTrue(target.exists(), window.status_label.text())
            self.assertIn("另存下一版", window.status_label.text())
            package = md.read_material_package(target.read_text(encoding="utf-8"))
            self.assertTrue(package.ok, package.diagnostics)
            self.assertEqual(package.package["packageId"], "board-kit")
            self.assertEqual(package.package["revision"], 7)
            self.assertEqual([row["id"] for row in package.package["materials"]], ["board", "plane"])
            self.assertEqual(window.applied, before)
            self.assertEqual(window.slot_list.currentRow(), 1)

            assets = MaterialWindow()
            self.addCleanup(assets.close)
            self.assertTrue(assets.open_project(target), assets.status_label.text())
            updated = Path(directory) / "board-kit-r8.json"
            with patch.object(QFileDialog, "getSaveFileName", return_value=(str(updated), "")),                     patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Ok):
                self.assertTrue(assets.save_next_revision_dialog(), assets.status_label.text())

            with patch.object(QFileDialog, "getOpenFileName", return_value=(str(updated), "")),                     patch.object(window, "_confirm_snapshot_update", return_value=True):
                self.assertTrue(window.update_material_dialog(), window.status_label.text())
            self.assertEqual(window.applied["materialImports"][0], before["materialImports"][0])
            self.assertEqual(window.applied["materialImports"][1]["importId"], before["materialImports"][1]["importId"])
            self.assertEqual(window.applied["materialImports"][1]["revision"], 8)

            window.navigation["工程与版本"].click()
            self.assertTrue(window.save_material_sample_button.isVisible())
            sample = Path(directory) / "sample.json"
            with patch.object(QFileDialog, "getSaveFileName", return_value=(str(sample), "")):
                window.save_material_sample_button.click()
            known = md.read_material_package(sample.read_text(encoding="utf-8"))
            self.assertTrue(known.ok, known.diagnostics)
            self.assertNotEqual(known.package["packageId"], "board-kit")

    def test_cancel_and_same_file_protects_rule_project_for_both_exports(self):
        window = self.rule_window()
        self.assertFalse(window.export_snapshot_button.isEnabled())
        self.assertFalse(window.export_snapshot_dialog())
        project = board_project()
        with TemporaryDirectory() as directory:
            source = Path(directory) / "rules.json"
            self.assertTrue(rd.save_rules_project(project, source).ok)
            self.assertTrue(window.open_project(source))
            original = source.read_bytes()
            with patch.object(QFileDialog, "getSaveFileName", return_value=("", "")):
                self.assertFalse(window.export_snapshot_dialog())
            with patch.object(QFileDialog, "getSaveFileName", return_value=(str(source), "")):
                self.assertFalse(window.export_snapshot_dialog())
                self.assertFalse(window.save_material_sample())
            self.assertEqual(source.read_bytes(), original)
            self.assertFalse(window._unsaved_changes)
            window.slot_list.setCurrentRow(-1)
            self.assertFalse(window.export_snapshot_button.isEnabled())

    def test_keeps_decimal_materials_for_both_newer_rule_formats(self):
        example = ROOT / "packages/contracts/schema/native-author/1.1.0/examples/rules-snapshot.json"
        project = json.loads(example.read_text(encoding="utf-8"))
        with TemporaryDirectory() as directory:
            target = Path(directory) / "decimal-material.json"
            for version in ("1.1.0", "1.2.0"):
                project["formatVersion"] = version
                self.assertFalse(rd.validate_rules_project(project))
                snapshot = project["materialImports"][0]
                result = save_snapshot(project, snapshot, target)
                self.assertTrue(result.ok, result.diagnostics)
                package = md.read_material_package(target.read_text(encoding="utf-8"))
                self.assertTrue(package.ok, package.diagnostics)
                self.assertEqual(package.package["formatVersion"], "1.1.0")
                self.assertEqual(package.package["materials"], snapshot["materials"])
                self.assertEqual(package.package["files"], snapshot["files"])
                self.assertEqual(md.identity_of(package.package), snapshot["contentDigest"])
