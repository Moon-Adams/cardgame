"""TASK-07 P1 material rename and dialog regression tests."""
from __future__ import annotations

import os
from copy import deepcopy
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "python"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QDialog, QDialogButtonBox  # noqa: E402

from native_author import material_document as md  # noqa: E402
from native_author.material_rename import (  # noqa: E402
    MaterialRenameDialog, MaterialRenameError, rename_card_field, rename_material,
)


def material_package(version: str = "1.0.0") -> dict:
    package = md.empty_material_package("rename-sample", revision=4)
    package["formatVersion"] = version
    package["dependencies"] = {
        "definitions": ["cardA", "externalDefinition", "token"],
        "markers": ["externalMarker", "token"],
        "methods": ["token"],
        "events": ["cardA"],
    }
    package["materials"] = [
        {
            "id": "cardA", "kind": "material",
            "body": {
                "cardAttributes": {
                    "rank": {"type": "integer", "default": 3,
                             "writes": {"T.FORM": ["set"]}, "note": "rank"},
                    "token_ref": {"type": "ref", "refKind": "marker", "default": "token"},
                    "label": {"type": "enum", "default": "token", "enumValues": ["token"]},
                    "copy_rank": {"type": "integer", "source": "derived", "derive": {
                        "result": "read_rank", "nodes": [
                            {"id": "read_rank", "kind": "read", "readFrom": "self",
                             "readField": "rank", "type": "integer"},
                        ],
                    }},
                },
                "appearance": {"version": "1.0.0", "forms": [
                    {"formId": "rank", "faces": [
                        {"faceId": "cardA", "style": {
                            "text": "token", "fontSize": 12.5 if version == "1.1.0" else 12,
                        }},
                    ]},
                    {"formId": "strong", "faces": []},
                ]},
                "cardForms": {"initial": "rank", "transitions": [
                    {"from": "rank", "to": "strong", "set": {"rank": 0}, "note": "rank"},
                    {"from": "strong", "to": "rank", "set": {"rank": 3}},
                ]},
                "x-extension": {"definitionId": "token", "rank": "rank"},
            },
        },
        {"id": "token", "kind": "material", "body": {"materialKind": "marker"}},
        {"id": "cardB", "kind": "material", "body": {
            "cardAttributes": {"rank": {"type": "integer", "default": 7}},
            "cardForms": {"initial": "rank", "transitions": [
                {"from": "rank", "to": "strong", "set": {"rank": 1}},
            ]},
        }},
    ]
    return package


class MaterialRenameTests(unittest.TestCase):
    def test_material_id_updates_typed_dependencies_only_in_both_versions(self):
        for version in ("1.0.0", "1.1.0"):
            with self.subTest(version=version):
                package = material_package(version)
                original = deepcopy(package)
                candidate = rename_material(package, "token", "  标记二  ")
                self.assertEqual(package, original)
                expected = deepcopy(original)
                expected["materials"][1]["id"] = "标记二"
                expected["dependencies"]["definitions"][2] = "标记二"
                expected["dependencies"]["markers"][1] = "标记二"
                self.assertEqual(candidate, expected)
                reopened = md.read_material_package(md.write_material_package(candidate))
                self.assertTrue(reopened.ok, reopened.diagnostics)
                self.assertEqual(reopened.package, expected)

    def test_card_rename_keeps_instance_candidates_and_name_in_other_namespaces(self):
        package = material_package()
        candidate = rename_material(package, "cardA", "playing-card")
        self.assertEqual(candidate["materials"][0]["id"], "playing-card")
        self.assertEqual(candidate["dependencies"]["definitions"][0], "playing-card")
        self.assertEqual(candidate["dependencies"]["events"], ["cardA"])
        self.assertEqual(candidate["materials"][0]["body"], package["materials"][0]["body"])

    def test_card_field_updates_all_own_writes_and_self_reads(self):
        for version in ("1.0.0", "1.1.0"):
            with self.subTest(version=version):
                package = material_package(version)
                original = deepcopy(package)
                candidate = rename_card_field(package, "cardA", "rank", "  value  ")
                self.assertEqual(package, original)
                old_body = original["materials"][0]["body"]
                body = candidate["materials"][0]["body"]
                self.assertEqual(list(body["cardAttributes"]),
                                 ["value", "token_ref", "label", "copy_rank"])
                self.assertEqual(body["cardAttributes"]["value"],
                                 old_body["cardAttributes"]["rank"])
                self.assertEqual(body["cardAttributes"]["copy_rank"]["derive"]["nodes"][0]
                                 ["readField"], "value")
                transitions = body["cardForms"]["transitions"]
                self.assertEqual([item["set"] for item in transitions],
                                 [{"value": 0}, {"value": 3}])
                self.assertEqual(transitions[0]["note"], "rank")
                self.assertEqual(body["cardForms"]["initial"], "rank")
                self.assertEqual(body["appearance"], old_body["appearance"])
                self.assertEqual(body["x-extension"], old_body["x-extension"])
                self.assertEqual(candidate["materials"][2], original["materials"][2])
                self.assertEqual(candidate["revision"], original["revision"])
                self.assertEqual(md.read_material_package(md.write_material_package(candidate))
                                 .package, candidate)

    def test_material_rename_rejects_missing_duplicate_and_ambiguous_names(self):
        package = material_package()
        original = deepcopy(package)
        for old, new, message in (
            (" token ", "fine", "无法唯一定位"),
            ("token", "cardA", "已存在"),
            ("token", "has space", "不能含空白"),
            ("token", "token", "相同"),
            ("token", "", "填写"),
            ("token", "externalDefinition", r"dependencies\.definitions"),
            ("token", "externalMarker", r"dependencies\.markers"),
        ):
            with self.subTest(old=old, new=new):
                with self.assertRaisesRegex(MaterialRenameError, message):
                    rename_material(package, old, new)
                self.assertEqual(package, original)
        package["materials"].append(deepcopy(package["materials"][1]))
        with self.assertRaisesRegex(MaterialRenameError, "无法唯一定位"):
            rename_material(package, "token", "token")

    def test_material_rename_rejects_marker_dependency_with_unknown_origin(self):
        package = material_package()
        package["dependencies"]["markers"].append("cardA")
        original = deepcopy(package)
        with self.assertRaisesRegex(MaterialRenameError, r"dependencies\.markers"):
            rename_material(package, "cardA", "newCard")
        self.assertEqual(package, original)

    def test_field_rejects_non_card_missing_invalid_and_duplicate(self):
        package = material_package()
        original = deepcopy(package)
        for material, old, new, message in (
            ("token", "rank", "new_rank", "没有可选的卡牌属性"),
            ("cardA", " rank ", "new_rank", "没有可改名的属性"),
            ("cardA", "rank", "9rank", "下划线"),
            ("cardA", "rank", "token_ref", "已有"),
            ("cardA", "rank", "rank", "相同"),
        ):
            with self.subTest(material=material, old=old, new=new):
                with self.assertRaisesRegex(MaterialRenameError, message):
                    rename_card_field(package, material, old, new)
                self.assertEqual(package, original)

    def test_field_rejects_transition_capture_even_if_old_absent(self):
        package = material_package()
        package["materials"][0]["body"]["cardForms"]["transitions"][1]["set"] = {"value": 8}
        original = deepcopy(package)
        with self.assertRaisesRegex(MaterialRenameError, r"transitions\[1\]\.set"):
            rename_card_field(package, "cardA", "rank", "value")
        self.assertEqual(package, original)

    def test_field_rejects_malformed_transition_set(self):
        package = material_package()
        package["materials"][0]["body"]["cardForms"]["transitions"][1]["set"] = ["rank"]
        original = deepcopy(package)
        with self.assertRaisesRegex(MaterialRenameError, r"transitions\[1\]\.set"):
            rename_card_field(package, "cardA", "rank", "value")
        self.assertEqual(package, original)

    def test_field_rejects_ambiguous_derived_read_and_capture(self):
        for owner, name in (("another", "rank"), ("self", "value")):
            with self.subTest(owner=owner, name=name):
                package = material_package()
                attributes = package["materials"][0]["body"]["cardAttributes"]
                node = attributes["copy_rank"]["derive"]["nodes"][0]
                node.update(readFrom=owner, readField=name)
                original = deepcopy(package)
                with self.assertRaisesRegex(MaterialRenameError, r"derive\.nodes\[0\]"):
                    rename_card_field(package, "cardA", "rank", "value")
                self.assertEqual(package, original)

    def test_rename_rejects_invalid_material_candidate_and_snapshot_envelope(self):
        package = material_package("1.1.0")
        package["materials"][0]["body"]["appearance"]["forms"][0]["faces"][0]["style"][
            "fontSize"] = 0
        original = deepcopy(package)
        with self.assertRaisesRegex(MaterialRenameError, "fontSize"):
            rename_material(package, "token", "newToken")
        self.assertEqual(package, original)
        package["format"] = "cardgame-rules-project"
        with self.assertRaisesRegex(MaterialRenameError, "原始物料包"):
            rename_material(package, "token", "newToken")


class MaterialRenameDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.application = QApplication.instance() or QApplication([])

    def test_narrow_field_dialog_failure_then_keyboard_confirm(self):
        package = material_package()
        dialog = MaterialRenameDialog(package, "cardA", field=True)
        self.addCleanup(dialog.close)
        dialog.resize(320, 340)
        dialog.show()
        self.application.processEvents()
        self.assertLessEqual(dialog.width(), 320)
        self.assertEqual(dialog.field_box.currentData(), "rank")
        self.assertTrue(dialog.buttons.isVisible())
        dialog.name_edit.setText("token_ref")
        QTest.mouseClick(dialog.ok_button, Qt.MouseButton.LeftButton)
        self.assertTrue(dialog.isVisible())
        self.assertTrue(dialog.error_label.isVisible())
        self.assertIsNone(dialog.result_package)
        self.assertEqual(dialog.name_edit.text(), "token_ref")
        self.assertEqual(dialog.field_box.currentData(), "rank")
        dialog.name_edit.setText("points")
        QTest.keyClick(dialog.name_edit, Qt.Key.Key_Return)
        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)
        self.assertEqual(dialog.selected_id, "cardA")
        self.assertIn("points", dialog.result_package["materials"][0]["body"]["cardAttributes"])

    def test_material_dialog_acceptance_and_cancellation(self):
        package = material_package()
        cancel = MaterialRenameDialog(package, "cardA")
        self.addCleanup(cancel.close)
        cancel.show()
        cancel.name_edit.setText("cardNew")
        QTest.keyClick(cancel.name_edit, Qt.Key.Key_Escape)
        self.assertEqual(cancel.result(), QDialog.DialogCode.Rejected)
        self.assertIsNone(cancel.result_package)
        self.assertEqual(package["materials"][0]["id"], "cardA")

        dialog = MaterialRenameDialog(package, "cardA")
        self.addCleanup(dialog.close)
        dialog.show()
        dialog.name_edit.setText(" newCard ")
        QTest.mouseClick(dialog.ok_button, Qt.MouseButton.LeftButton)
        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)
        self.assertEqual(dialog.selected_id, "newCard")
        self.assertEqual(dialog.result_package["materials"][0]["id"], "newCard")

    def test_field_dialog_disables_confirmation_with_no_attributes(self):
        dialog = MaterialRenameDialog(material_package(), "token", field=True)
        self.addCleanup(dialog.close)
        dialog.show()
        self.assertFalse(dialog.ok_button.isEnabled())
        self.assertTrue(dialog.error_label.isVisible())
        QTest.mouseClick(dialog.buttons.button(QDialogButtonBox.StandardButton.Cancel),
                         Qt.MouseButton.LeftButton)
        self.assertIsNone(dialog.result_package)
