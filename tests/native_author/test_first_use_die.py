"""Native first-use creation of dice and continued author editing."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PySide6.QtWidgets import QApplication

from python.author_agent.creation import edit
from python.native_author.facility_dialog import FacilityEditor
from python.native_author.facility_rules import facility_rows, material_candidates
from python.native_author.first_use_die import create_opening_die
from python.native_author.material_document import empty_material_package, write_material_package
from python.native_author.material_families import edit_family
from python.native_author.rules_document import import_material_snapshot
from python.native_author.rules_window import RulesWindow


def blank():
    return edit({}, "new_project", {"package_id": "dice", "schema_version": "0.2.12"})


def die_faces(project):
    return {row["instanceId"]: [face["value"] for face in row["faces"]] for row in facility_rows(project, "dice")}


class FirstUseDieTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_missing_dice_can_be_created_and_outer_cancel_keeps_original(self):
        project = blank()
        window = RulesWindow()
        self.addCleanup(window.close)
        self.addCleanup(window._mark_clean)
        window._adopt_agent(project)

        def fill_die(form):
            self.assertEqual(form.faces.text(), "1, 2, 3, 4, 5, 6")
            form.name.setText("自制骰")
            form.faces.setText("2, 不合法")
            form.accept()
            self.assertIsNone(form.value)
            self.assertIn("第 2 面", form.notice.text())
            self.assertEqual(form.name.text(), "自制骰")
            self.assertEqual(form.faces.text(), "2, 不合法")
            form.faces.setText("2，4，4，9")
            form.accept()
            self.assertIsNotNone(form.value, form.notice.text())
            return form.result()

        def prepare_dice(editor, *, cancel):
            self.assertFalse(editor.actions["dice"][0].isEnabled())
            self.assertTrue(editor.create_die_button.isEnabled())
            self.assertIn("创建骰子", editor.empty["dice"].text())
            with patch("python.native_author.facility_dialog.CreateDieDialog.exec", new=fill_die):
                editor.create_die_button.click()
            self.assertEqual(editor._selected("dice"), "自制骰")
            self.assertEqual(die_faces(editor._draft), {"自制骰": [2, 4, 4, 9]})
            self.assertIs(window.applied, project)
            self.assertIn("创建事件后", editor.status.text())
            if cancel:
                editor.reject()
            else:
                editor.accept()
                self.assertTrue(editor.changed, editor.status.text())
            return editor.result()

        with patch("python.native_author.facility_dialog.FacilityEditor.exec",
                   new=lambda editor: prepare_dice(editor, cancel=True)):
            window.facility_editor_button.click()
        self.assertIs(window.applied, project)

        with patch("python.native_author.facility_dialog.FacilityEditor.exec",
                   new=lambda editor: prepare_dice(editor, cancel=False)):
            window.facility_editor_button.click()
        self.assertEqual(die_faces(window.applied), {"自制骰": [2, 4, 4, 9]})
        self.assertEqual(material_candidates(window.applied, "dice"), {"自制骰": "自制骰-模板"})
        window.undo_button.click()
        self.assertEqual(window.applied, project)
        window.redo_button.click()
        with TemporaryDirectory() as directory:
            path = Path(directory) / "dice.json"
            self.assertTrue(window._save_to(path))
            self.assertTrue(window.open_project(path))
            self.assertEqual(die_faces(window.applied), {"自制骰": [2, 4, 4, 9]})

    def test_adding_another_die_keeps_unadopted_face_edits(self):
        first = create_opening_die(blank(), "首骰", [1, 2])
        self.assertTrue(first.ok, first.diagnostics)
        dialog = FacilityEditor(first.package)
        self.addCleanup(dialog.deleteLater)

        def edit_first(form):
            form.rows[0][1].value.setText("5")
            form.accept()
            return form.result()

        with patch("python.native_author.facility_dialog.FacilityProfileForm.exec", new=edit_first):
            dialog.actions["dice"][1].click()
        self.assertEqual(die_faces(dialog._draft), {"首骰": [5, 2]})

        def add_second(form):
            form.name.setText("次骰")
            form.accept()
            self.assertIsNotNone(form.value, form.notice.text())
            return form.result()

        with patch("python.native_author.facility_dialog.CreateDieDialog.exec", new=add_second):
            dialog.create_die_button.click()
        dialog.accept()
        self.assertTrue(dialog.changed, dialog.status.text())
        self.assertEqual(die_faces(dialog.project), {"首骰": [5, 2], "次骰": [1, 2, 3, 4, 5, 6]})
        self.assertEqual(die_faces(first.package), {"首骰": [1, 2]})

    def test_dice_creation_preserves_existing_snapshot_and_rejects_duplicate(self):
        material = edit_family(empty_material_package("materials", 0), "pawn-related", "resource",
                               operation="create")
        self.assertTrue(material.ok, material.diagnostics)
        imported = import_material_snapshot(blank(), write_material_package(material.package))
        self.assertTrue(imported.ok, imported.diagnostics)
        source = deepcopy(imported.project)
        created = create_opening_die(imported.project, "回合骰", [1, 2, 3, 4, 5, 6])
        self.assertTrue(created.ok, created.diagnostics)
        self.assertEqual(created.package["materialImports"], source["materialImports"])
        self.assertEqual(imported.project, source)
        refused = create_opening_die(created.package, "回合骰", [1, 2])
        self.assertFalse(refused.ok)
        self.assertIn("已存在", refused.diagnostics[0].message)
        self.assertEqual(die_faces(created.package), {"回合骰": [1, 2, 3, 4, 5, 6]})
