"""Exercise the author-only material template forms with real Qt controls."""

from __future__ import annotations

from copy import deepcopy
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "python"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtGui import QPalette  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QLabel,
    QLineEdit, QListWidget, QPlainTextEdit,
)

from native_author import material_document as md  # noqa: E402
from native_author import material_families, material_maps, material_pawns, material_sites  # noqa: E402
from native_author.card_ui import THEMES  # noqa: E402
from native_author.material_profile import (  # noqa: E402
    MaterialProfileDialog, PROFILE_KEY, profile_summary,
)


def package_for(kind, version=md.MATERIAL_PACKAGE_VERSION):
    package = md.empty_material_package("profile-test")
    package["formatVersion"] = version
    if kind == "map":
        created = material_maps.edit_map(package, kind, ["港口", "广场"], "create")
    elif kind == "pawn":
        created = material_pawns.edit_pawn(package, kind, operation="create")
    elif kind == "site_piece":
        created = material_sites.edit_site(package, kind, operation="create")
    else:
        created = material_families.edit_family(package, kind, kind, operation="create")
    if not created.ok:
        raise AssertionError(created.diagnostics)
    return created.package


class MaterialProfileTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def show_profile(self, package, kind):
        dialog = MaterialProfileDialog(package, kind)
        self.addCleanup(dialog.close)
        dialog.show()
        self.app.processEvents()
        return dialog

    def click_button(self, dialog, button=QDialogButtonBox.StandardButton.Ok):
        buttons = dialog.findChild(QDialogButtonBox)
        QTest.mouseClick(buttons.button(button), Qt.MouseButton.LeftButton)
        self.app.processEvents()

    def set_choice(self, dialog, key, value):
        combo = dialog.findChild(QComboBox, key)
        self.assertGreaterEqual(combo.findData(value), 0)
        combo.setCurrentIndex(combo.findData(value))

    def test_map_route_keeps_formal_locations_and_roundtrips_both_versions(self):
        for version in (md.MATERIAL_PACKAGE_VERSION, md.NEW_FORMAT_VERSION):
            with self.subTest(version=version):
                package = package_for("map", version)
                original = package["materials"][0]["body"]
                original["map"]["x-import-note"] = {"legacy": [False, None]}
                dialog = self.show_profile(package, "map")
                locations = dialog.findChild(QListWidget, "profileLocations")
                self.assertEqual([locations.item(i).text() for i in range(locations.count())],
                                 ["港口", "广场"])
                self.set_choice(dialog, "routeType", "loop")
                self.click_button(dialog)
                self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)
                with tempfile.TemporaryDirectory() as temp:
                    target = Path(temp) / "materials.json"
                    saved = md.save_material_package(dialog.result_package, target)
                    self.assertTrue(saved.ok, saved.diagnostics)
                    reopened = md.read_material_package(target.read_text(encoding="utf-8"))
                self.assertTrue(reopened.ok, reopened.diagnostics)
                body = reopened.package["materials"][0]["body"]
                self.assertEqual(body["map"], original["map"])
                self.assertEqual(body[PROFILE_KEY], {"routeType": "loop"})
                self.assertEqual(profile_summary(reopened.package, "map"), "路线类型：环形")
                self.assertNotIn(PROFILE_KEY, original)

    def test_pawn_resource_and_marker_have_distinct_controls(self):
        for kind in ("pawn", "resource", "marker"):
            with self.subTest(kind=kind):
                package = package_for(kind)
                dialog = self.show_profile(package, kind)
                if kind == "pawn":
                    dialog.findChild(QLineEdit, "pieceType").setText("先锋")
                    dialog.findChild(QLineEdit, "moveSteps").setText("0")
                    expected = {"pieceType": "先锋", "moveSteps": 0}
                elif kind == "resource":
                    self.set_choice(dialog, "resourceMode", "inventory")
                    dialog.findChild(QLineEdit, "unit").setText("枚")
                    dialog.findChild(QLineEdit, "denomination").setText("5")
                    expected = {"resourceMode": "inventory", "unit": "枚", "denomination": 5}
                else:
                    player = dialog.findChild(QCheckBox, "attach_player")
                    QTest.mouseClick(player, Qt.MouseButton.LeftButton,
                                     pos=QPoint(6, player.height() // 2))
                    dialog.findChild(QCheckBox, "attach_die").setChecked(True)
                    dialog.findChild(QLineEdit, "defaultUses").setText("2")
                    expected = {"attachmentKinds": ["player", "die"], "defaultUses": 2}
                self.click_button(dialog)
                self.assertEqual(dialog.result_package["materials"][0]["body"][PROFILE_KEY], expected)

    def test_facility_defaults_follow_purpose_and_preserve_other_extensions(self):
        package = package_for("site_piece")
        body = package["materials"][0]["body"]
        body["x-other"] = ["unchanged", {"typed": True}]
        body[PROFILE_KEY] = {"x-partner": {"count": 4}}
        dialog = self.show_profile(package, "site_piece")
        self.assertFalse(dialog.findChild(QLineEdit, "defaultLevel").isVisible())
        self.set_choice(dialog, "sitePurpose", "facility")
        level = dialog.findChild(QLineEdit, "defaultLevel")
        self.assertTrue(level.isVisible())
        level.setText("2")
        self.click_button(dialog)
        configured = dialog.result_package
        self.assertEqual(configured["materials"][0]["body"][PROFILE_KEY], {
            "sitePurpose": "facility", "defaultLevel": 2, "x-partner": {"count": 4},
        })
        self.assertEqual(configured["materials"][0]["body"]["x-other"], body["x-other"])
        self.assertEqual(body[PROFILE_KEY], {"x-partner": {"count": 4}})
        flag = self.show_profile(configured, "site_piece")
        self.set_choice(flag, "sitePurpose", "flag")
        self.click_button(flag)
        self.assertEqual(profile_summary(flag.result_package, "site_piece"), "摆放用途：旗帜")
        self.assertEqual(flag.result_package["materials"][0]["body"][PROFILE_KEY]["defaultLevel"], 2)

    def test_dice_reports_line_and_keeps_input_then_accepts_repeated_faces(self):
        package = package_for("die")
        dialog = self.show_profile(package, "die")
        faces = dialog.findChild(QPlainTextEdit, "faceValues")
        faces.setPlainText("2\n错\n2")
        self.click_button(dialog)
        self.assertIsNone(dialog.result_package)
        self.assertTrue(dialog.isVisible())
        self.assertIn("第 2 行", dialog.findChild(QLabel, "profileError").text())
        self.assertEqual(faces.toPlainText(), "2\n错\n2")
        self.assertTrue(faces.hasFocus())
        self.assertNotIn(PROFILE_KEY, package["materials"][0]["body"])
        faces.setPlainText("2\n-1\n2")
        self.click_button(dialog)
        self.assertEqual(dialog.result_package["materials"][0]["body"][PROFILE_KEY],
                         {"faceValues": [2, -1, 2]})

    def test_cancel_and_unedited_accept_preserve_profile_and_types(self):
        package = package_for("marker")
        package["materials"][0]["body"][PROFILE_KEY] = {
            "description": "已有说明", "defaultUses": False,
            "attachmentKinds": ["future_kind", "pawn"], "x-future": {"value": None},
        }
        original = deepcopy(package)
        dialog = self.show_profile(package, "marker")
        note = dialog.findChild(QPlainTextEdit, "description")
        self.assertEqual(note.toPlainText(), "已有说明")
        self.assertFalse(dialog.findChild(QLineEdit, "defaultUses").isEnabled())
        self.assertFalse(dialog.findChild(QCheckBox, "attach_pawn").isEnabled())
        note.setPlainText("取消的改动")
        self.click_button(dialog, QDialogButtonBox.StandardButton.Cancel)
        self.assertIsNone(dialog.result_package)
        self.assertEqual(package, original)
        dialog = self.show_profile(package, "marker")
        self.click_button(dialog)
        self.assertEqual(dialog.result_package, original)
        self.assertIsNot(dialog.result_package, package)

    def test_validation_failure_keeps_open_and_can_retry(self):
        package = package_for("pawn")
        dialog = self.show_profile(package, "pawn")
        steps = dialog.findChild(QLineEdit, "moveSteps")
        steps.setText("-1")
        self.click_button(dialog)
        self.assertIn("非负整数", dialog.findChild(QLabel, "profileError").text())
        self.assertEqual(steps.text(), "-1")
        self.assertIsNone(dialog.result_package)
        steps.setText("3")
        with patch.object(md, "validate_material_package",
                          return_value=[md.Diagnostic("$.materials", "契约校验失败")]):
            self.click_button(dialog)
            self.assertIn("契约校验失败", dialog.findChild(QLabel, "profileError").text())
            self.assertIsNone(dialog.result_package)
        self.click_button(dialog)
        self.assertEqual(dialog.result_package["materials"][0]["body"][PROFILE_KEY],
                         {"moveSteps": 3})

    def test_narrow_marker_dialog_keeps_controls_visible_in_all_themes(self):
        original_theme = self.app.property("cardgameTheme")
        self.addCleanup(self.app.setProperty, "cardgameTheme", original_theme)
        for theme, (colors, _, _) in THEMES.items():
            with self.subTest(theme=theme):
                self.app.setProperty("cardgameTheme", theme)
                dialog = self.show_profile(package_for("marker"), "marker")
                dialog.resize(300, 280)
                self.app.processEvents()
                self.assertEqual(dialog.palette().color(QPalette.ColorRole.Window).name(),
                                 "#" + colors.split()[0].lower())
                buttons = dialog.findChild(QDialogButtonBox)
                back = buttons.button(QDialogButtonBox.StandardButton.Cancel)
                self.assertEqual(dialog.size().toTuple(), (300, 280))
                for button in buttons.buttons():
                    self.assertTrue(button.isVisible())
                    bottom_right = button.mapTo(dialog, button.rect().bottomRight())
                    self.assertTrue(dialog.rect().contains(bottom_right))
                QTest.keyClick(back, Qt.Key.Key_Escape)
                self.assertEqual(dialog.result(), QDialog.DialogCode.Rejected)
                self.assertIsNone(dialog.result_package)

