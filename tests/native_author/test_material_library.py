"""Exercise a mixed, real package in both windows with no external services."""
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QComboBox, QLineEdit, QPlainTextEdit, QMessageBox

from python.native_author import material_document as md
from python.native_author.material_families import edit_family
from python.native_author.material_maps import edit_map
from python.native_author.material_pawns import edit_pawn
from python.native_author.material_sites import edit_site
from python.native_author.material_window import MaterialWindow
from python.native_author.feature_directory import FeatureDirectory


def mixed():
    p = md.empty_material_package("旅行棋")
    p = edit_map(p, "环岛", ["码头", "驿站", "灯塔"], "create").package
    p = md.add_card_material(p, "乘船券").package
    p = md.add_integer_field(p, "乘船券", "rank", "3").package
    p = edit_pawn(p, "旅行者", operation="create").package
    p = edit_site(p, "营地旗", operation="create").package
    for kind, title in (("resource", "金币"), ("die", "行进骰"), ("marker", "保护")):
        p = edit_family(p, title, kind, operation="create").package
    return p


class LibraryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "mixed.json"
        self.package = mixed()
        self.assertTrue(md.save_material_package(self.package, self.path).ok)
        self.w = MaterialWindow(str(self.path))
        self.addCleanup(self.w.deleteLater)
        self.addCleanup(self.w.hide)
        self.w.resize(900, 600)
        self.w.show()
        self.app.processEvents()

    def choose(self, kind):
        self.w.categories.setCurrentIndex(self.w.categories.findData(kind))
        self.app.processEvents()

    def test_typed_profiles_roundtrip_and_preserve_order(self):
        w = self.w
        for kind, field, value in (("map", "routeType", "loop"), ("pawn", "moveSteps", "3"),
                                   ("site_piece", "sitePurpose", "flag"), ("resource", "unit", "枚"),
                                   ("die", "faceValues", "1\n2\n3\n4\n5\n6"), ("marker", "defaultUses", "2")):
            self.choose(kind)
            self.assertFalse(w.integer_group.isVisible())
            self.assertTrue(w.profile_button.isVisible())
            self.assertEqual(w.sections.currentIndex(), 0)
            results = []

            def fill():
                d = self.app.activeModalWidget()
                try:
                    if field in ("routeType", "sitePurpose"):
                        box = d.findChild(QComboBox, field)
                        box.setCurrentIndex(box.findData(value))
                    elif field == "faceValues":
                        d.findChild(QPlainTextEdit, field).setPlainText(value)
                    else:
                        d.findChild(QLineEdit, field).setText(value)
                    d._ok.click()
                    results.append(d.result())
                finally:
                    if d.isVisible():
                        d.reject()
            QTimer.singleShot(0, fill)
            w.profile_button.click()
            self.assertEqual(results, [1], kind)
            self.assertTrue(w.kind_summary.text())
            self.assertEqual(w.categories.currentData(), kind)
        self.assertTrue(w.save_project())
        self.assertTrue(w.open_project(self.path))
        self.assertEqual([m["id"] for m in w.applied["materials"]], [m["id"] for m in self.package["materials"]])
        for name, key, value in [("环岛", "routeType", "loop"), ("旅行者", "moveSteps", 3),
                                 ("营地旗", "sitePurpose", "flag"), ("金币", "unit", "枚"),
                                 ("行进骰", "faceValues", [1,2,3,4,5,6]), ("保护", "defaultUses", 2)]:
            self.assertEqual(md.find_material(w.applied, name)["body"]["x-author-profile"][key], value)

    def test_cancel_switch_and_return(self):
        w = self.w
        self.choose("card")
        w.integer_edits["rank"].setText("11")
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Cancel):
            self.choose("map")
            w.home_action.trigger()
        self.assertEqual(w.categories.currentData(), "card")
        self.assertEqual(w.current_material_id, "乘船券")
        w.rules_window_button.click()
        r = w._rules_window
        r.material_button.click()
        self.assertIs(w, r._material_window)
        self.assertEqual(w.integer_edits["rank"].text(), "11")
        r.close()
        self.assertIsNone(w._rules_window)
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No):
            w.home_action.trigger()
        self.assertTrue(w.welcome.isVisible())
        self.assertIsNone(w.applied)

    def test_derived_integer_no_spurious_draft(self):
        package = self.package
        fields = md.find_material(package, "乘船券")["body"]["cardAttributes"]
        fields["copy_rank"] = {"type": "integer", "source": "derived", "derive": {"nodes": []}}
        self.assertTrue(md.save_material_package(package, self.path).ok)
        w = MaterialWindow(str(self.path))
        self.addCleanup(w.deleteLater)
        self.addCleanup(w.hide)
        w.show()
        w.categories.setCurrentIndex(w.categories.findData("card"))
        self.app.processEvents()
        self.assertEqual(w.current_material_id, "乘船券")
        self.assertEqual(list(w.integer_edits), ["rank"])
        self.assertFalse(w._has_unapplied_input())
        self.assertFalse(md.set_integer_default(package, "乘船券", "copy_rank", "0").ok)
        w.integer_edits["rank"].setText("9")
        self.assertTrue(w._has_unapplied_input())

    def test_navigate_all_categories_and_return(self):
        from python.native_author.feature_directory import MATERIAL_CATEGORIES, go_to
        w = self.w
        for title, kind in MATERIAL_CATEGORIES.items():
            go_to(w, title)
            self.app.processEvents()
            self.assertEqual(w.categories.currentData(), kind)
            self.assertEqual(md.find_material(w.applied, w.current_material_id)["body"]["materialKind"], kind)
            self.assertTrue(w.profile_button.isVisible())
            w.sections.setCurrentIndex(1)
            go_to(w, title)
            self.assertEqual(w.sections.currentIndex(), 0)
        go_to(w, "卡牌属性")
        self.assertEqual(w.current_material_id, "乘船券")

    def test_directory_back(self):
        d = FeatureDirectory(self.w)
        d.show()
        for i in range(d.categories.count()):
            d.categories.setCurrentRow(i)
            self.app.processEvents()
            self.assertTrue(d.pages.widget(i).isVisible())
        d.reject()
        self.assertTrue(self.w.isVisible())

    def dialog(self, button, fill):
        result = []
        def handle():
            d = self.app.activeModalWidget()
            try:
                fill(d)
                result.append(d.result())
            except Exception as exc:
                result.append(str(exc))
            finally:
                if d and d.isVisible():
                    d.reject()
        QTimer.singleShot(0, handle)
        button.click()
        self.assertEqual(result, [1])

    def test_rename_fields_and_material_via_window(self):
        w = self.w
        self.choose("card")
        def rename(d, name):
            d.name_edit.setText(name)
            d.ok_button.click()
        self.dialog(w.rename_field_button, lambda d: rename(d,"points"))
        self.dialog(w.rename_material_button, lambda d: rename(d,"往返船票"))
        self.assertEqual(w.current_material_id, "往返船票")
        self.assertTrue(w.save_project())
        self.assertTrue(w.open_project(self.path))
        self.assertIn("points", md.find_material(w.applied, "往返船票")["body"]["cardAttributes"])

    def test_piece_appearance_and_zoom_no_card_substitution(self):
        w = self.w
        self.choose("pawn")
        self.assertFalse(w.zoom_button.isEnabled())
        w.design_button.click()
        self.assertEqual(w._bound_face_target(), ("旅行者", "standard", "front"))
        def check(d):
            self.assertEqual(d._current_id(), "旅行者")
            self.assertFalse(d.copy_button.isVisible())
            d.accept()
        self.dialog(w.zoom_button, check)
        with patch("PySide6.QtWidgets.QInputDialog.getText", return_value=("visible",True)):
            w.face_management_buttons[0].click()
        self.assertEqual(w._bound_face_target(), ("旅行者","standard","visible"))
        with patch.object(QMessageBox, "question",return_value=QMessageBox.StandardButton.No):
            w.face_management_buttons[1].click()
        self.assertEqual(w.form_combo.count(),1)
        with patch.object(QMessageBox, "question",return_value=QMessageBox.StandardButton.Yes):
            w.face_management_buttons[1].click()
        self.assertEqual(w.form_combo.count(),0)
        w.design_button.click()
        with patch.object(QMessageBox, "question",return_value=QMessageBox.StandardButton.Yes):
            w.face_management_buttons[2].click()
        self.assertEqual(w.form_combo.count(),0)
        self.assertTrue(w.save_project())
        self.assertTrue(w.open_project(self.path))
        self.assertFalse(md.find_material(w.applied,"旅行者")["body"]["appearance"]["forms"])

    def test_transition_blocks_removing_referenced_form(self):
        w = self.w
        self.choose("card")
        package = md.add_form(w.applied, "乘船券", "plain").package
        w.applied = md.add_face(package,"乘船券","plain","front").package
        w._refresh_all()
        def fill(d):
            d.active.setChecked(True)
            d.initial.setCurrentIndex(d.initial.findData("plain"))
            d.accept()
        self.dialog(w.transitions_button, fill)
        self.assertEqual(md.find_material(w.applied,"乘船券")["body"]["cardForms"]["initial"],"plain")
        with patch.object(QMessageBox, "question",return_value=QMessageBox.StandardButton.Yes):
            w.face_management_buttons[2].click()
        self.assertEqual(w.form_combo.count(),1)
        self.assertIn("初始形态",w.status_label.text())
