"""C355 返修回归：类型字段 v2 的三处（ENTRY / DECL / VALIDATE）。

- **VALIDATE01**：enum 集合**始终**核 enumValues 非空、不重复、非空字符串，
  即便 `default=[]`；收紧域/容量后**既存 resets** 必须仍相容，否则整次拒且不改原包。
- **DECL01**：`declaration_remove_keys` 只在 `minCount` 上允许；显式删键要真正落成缺键；
  合法大容量（10000 及安全整数上限）不被静默夹值。
- **ENTRY01**：制牌表里有**真实可见**的「新建/编辑类型化字段…」按钮与
  「给所选卡赋默认值…」按钮，且通过按钮能完成新建（不看方法是否存在）。

运行：.venv/Scripts/python.exe -B -m unittest discover -s tests/native_author -t .
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "python"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from native_author import material_document as md  # noqa: E402


def _package() -> dict:
    package = md.empty_material_package("v2")
    package = md.add_card_material(package, "c1").package
    package = md.add_card_material(package, "c2").package
    return package


def _attrs(package: dict, material_id: str = "c1") -> dict:
    return md.find_material(package, material_id)["body"]["cardAttributes"]


class EnumDomainValidationTests(unittest.TestCase):
    """VALIDATE01：enum 集合的域本身必须合法，与默认值是否为空无关。"""

    def test_empty_domain_rejected_even_with_empty_default(self) -> None:
        problems = md.validate_typed_default(
            {"type": "bounded_set", "itemType": "enum", "maxCount": 3,
             "enumValues": []}, [])
        self.assertTrue(problems, "空域 + 空默认也必须拒")
        self.assertIn("非空 enumValues", problems[0].message)

    def test_missing_domain_rejected(self) -> None:
        problems = md.validate_typed_default(
            {"type": "bounded_set", "itemType": "enum", "maxCount": 3}, [])
        self.assertTrue(problems)

    def test_duplicate_domain_rejected(self) -> None:
        problems = md.validate_typed_default(
            {"type": "bounded_set", "itemType": "enum", "maxCount": 3,
             "enumValues": ["a", "a"]}, ["a"])
        self.assertTrue(problems)
        self.assertIn("重复", problems[0].message)

    def test_empty_string_member_rejected(self) -> None:
        problems = md.validate_typed_default(
            {"type": "bounded_set", "itemType": "enum", "maxCount": 3,
             "enumValues": [""]}, [])
        self.assertTrue(problems)
        self.assertIn("非空字符串", problems[0].message)

    def test_domain_keeps_original_strings_and_order(self) -> None:
        declaration = {"type": "bounded_set", "itemType": "enum", "maxCount": 3,
                       "enumValues": ["a|b", " 梅,花 ", "红桃"]}
        self.assertEqual(md.validate_typed_default(declaration, []), [],
                         "含竖线/空格/逗号/中文的成员都合法且保序")

    def test_full_apply_rejects_empty_domain(self) -> None:
        """完整入口也不能接受"无域 enum 空集合"。"""
        bad = md.apply_card_field_changes(_package(), "c1", [
            md.FieldChange("add", "dom", "bounded_set", typed_value=[],
                           declaration_patch={"itemType": "enum", "maxCount": 3})])
        self.assertFalse(bad.ok)
        self.assertIn("enumValues", bad.diagnostics[0].message)


class ResetsCompatibilityTests(unittest.TestCase):
    """收紧域/容量后，既存 resets 必须仍相容；不相容整次拒、不改原包。"""

    def _with_resets(self) -> dict:
        package = _package()
        _attrs(package)["suits"] = {
            "type": "bounded_set", "itemType": "enum", "maxCount": 4,
            "enumValues": ["红桃", "黑桃"],
            "default": ["红桃"],
            "resets": {"round_start": ["黑桃"]},
        }
        return package

    def test_narrowing_domain_that_breaks_resets_is_rejected(self) -> None:
        package = self._with_resets()
        before = json.dumps(package, sort_keys=True)
        bad = md.apply_card_field_changes(package, "c1", [
            md.FieldChange("set", "suits", "bounded_set", typed_value=["红桃"],
                           declaration_patch={"enumValues": ["红桃"]})])
        self.assertFalse(bad.ok, "resets 里的 黑桃 已不在域内，必须拒")
        self.assertIn("resets", bad.diagnostics[0].message)
        self.assertEqual(json.dumps(package, sort_keys=True), before,
                         "拒了就不许改原包，也不许删 resets")

    def test_narrowing_domain_keeping_resets_is_allowed(self) -> None:
        package = self._with_resets()
        good = md.apply_card_field_changes(package, "c1", [
            md.FieldChange("set", "suits", "bounded_set", typed_value=["红桃"],
                           declaration_patch={"enumValues": ["红桃", "黑桃"]})])
        self.assertTrue(good.ok, good.diagnostics)
        self.assertEqual(_attrs(good.package)["suits"]["resets"],
                         {"round_start": ["黑桃"]}, "resets 原样保留")

    def test_narrowing_max_count_below_resets_members_rejected(self) -> None:
        package = self._with_resets()
        bad = md.apply_card_field_changes(package, "c1", [
            md.FieldChange("set", "suits", "bounded_set", typed_value=["红桃"],
                           declaration_patch={"maxCount": 0})])
        self.assertFalse(bad.ok)


class DeclarationRemoveTests(unittest.TestCase):
    """DECL01：显式删键 + 大容量不夹值。"""

    def _with_min(self) -> dict:
        package = _package()
        _attrs(package)["nums"] = {
            "type": "bounded_set", "itemType": "integer", "maxCount": 3,
            "minCount": 1, "default": [0]}
        return package

    def test_remove_min_count_key(self) -> None:
        package = self._with_min()
        result = md.apply_card_field_changes(package, "c1", [
            md.FieldChange("set", "nums", "bounded_set", typed_value=[0],
                           declaration_remove_keys=("minCount",))])
        self.assertTrue(result.ok, result.diagnostics)
        self.assertNotIn("minCount", _attrs(result.package)["nums"],
                         "取消「至少」必须真的删键")

    def test_remove_only_allows_min_count(self) -> None:
        package = self._with_min()
        bad = md.apply_card_field_changes(package, "c1", [
            md.FieldChange("set", "nums", "bounded_set", typed_value=[0],
                           declaration_remove_keys=("maxCount",))])
        self.assertFalse(bad.ok)
        self.assertIn("minCount", bad.diagnostics[0].message)

    def test_empty_patch_does_not_remove_max_count(self) -> None:
        package = _package()
        added = md.apply_card_field_changes(package, "c1", [
            md.FieldChange("add", "nums", "bounded_set", typed_value=[],
                           declaration_patch={"itemType": "integer", "maxCount": 3})])
        self.assertTrue(added.ok, added.diagnostics)
        result = md.apply_card_field_changes(added.package, "c1", [
            md.FieldChange("set", "nums", "bounded_set", typed_value=[])])
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(_attrs(result.package)["nums"]["maxCount"], 3,
                         "空列表不代表删除 maxCount")

    def test_large_capacity_preserved(self) -> None:
        package = _package()
        for capacity in (10000, 9007199254740991):
            with self.subTest(capacity=capacity):
                result = md.apply_card_field_changes(package, "c1", [
                    md.FieldChange("add", f"wide{capacity}", "bounded_set",
                                   typed_value=[],
                                   declaration_patch={"itemType": "integer",
                                                      "maxCount": capacity})])
                self.assertTrue(result.ok, result.diagnostics)
                self.assertEqual(_attrs(result.package)[f"wide{capacity}"]["maxCount"],
                                 capacity, "安全整数容量不得被夹值")

    def test_field_change_positional_compat(self) -> None:
        """新增字段必须有默认值，旧的位置参数调用不受影响。"""
        change = md.FieldChange("add", "x", "integer", "5")
        self.assertEqual(change.declaration_remove_keys, ())
        self.assertIs(change.typed_value, md._UNSET_VALUE)


class EntryTests(unittest.TestCase):
    """ENTRY01：按钮真实存在、可点击、走得到。"""

    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        from PySide6.QtWidgets import QInputDialog, QMessageBox
        self.original = {"text": QInputDialog.getText,
                         "item": QInputDialog.getItem,
                         "question": QMessageBox.question}
        QInputDialog.getText = staticmethod(lambda *a, **k: ("", False))
        QInputDialog.getItem = staticmethod(lambda *a, **k: ("", False))
        QMessageBox.question = staticmethod(
            lambda *a, **k: __import__("PySide6.QtWidgets",
                                       fromlist=["QMessageBox"]).QMessageBox
            .StandardButton.No)
        # 单卡编辑会**真实弹起** TypedFieldDialog；测试里一律按"取消"处理，
        # 否则模态阻塞（实测踩过）
        from native_author.typed_field_dialog import TypedFieldDialog
        self._typed_exec = TypedFieldDialog.exec
        TypedFieldDialog.exec = lambda self: 0
        self.directory = Path(tempfile.mkdtemp(prefix="n2_typed_v2_"))

    def tearDown(self) -> None:
        from PySide6.QtWidgets import QInputDialog, QMessageBox
        QInputDialog.getText = self.original["text"]
        QInputDialog.getItem = self.original["item"]
        QMessageBox.question = self.original["question"]
        from native_author.typed_field_dialog import TypedFieldDialog
        TypedFieldDialog.exec = self._typed_exec
        shutil.rmtree(self.directory, ignore_errors=True)

    def test_button_is_present_and_connected(self) -> None:
        from PySide6.QtWidgets import QPushButton
        from native_author.card_table_dialog import CardTableDialog
        dialog = CardTableDialog(_package())
        texts = [button.text() for button in dialog.findChildren(QPushButton)]
        self.assertIn("新建/编辑类型化字段…", texts, "必须是真实可见按钮")
        self.assertIn("给所选卡赋默认值…", texts)
        # 真的连着：点一下会走到 edit_typed_field（无选中行时给具名提示）
        dialog.typed_field_button.click()
        self.assertIn("选中", dialog.status_label.text())

    def test_no_selection_gives_actionable_message(self) -> None:
        from native_author.card_table_dialog import CardTableDialog
        dialog = CardTableDialog(_package())
        dialog.table.clearSelection()
        self.assertFalse(dialog.edit_typed_field())
        self.assertIn("选中", dialog.status_label.text())
        self.assertIn("赋默认值", dialog.status_label.text(),
                      "提示里要告诉作者另一条路")
        self.assertFalse(any(True for _ in []))

    def test_single_row_declaration_edit_through_button(self) -> None:
        from PySide6.QtWidgets import QPushButton
        from native_author.card_table_dialog import CardTableDialog
        from native_author.typed_field_dialog import TypedFieldDialog
        dialog = CardTableDialog(_package())
        dialog.table.selectRow(0)
        original_exec = TypedFieldDialog.exec

        def scripted_exec(self):
            self.name_edit.setText("enabled")
            self.type_combo.setCurrentIndex(self.type_combo.findData("bool"))
            self.false_radio.setChecked(True)
            self._commit()
            return self.DialogCode.Accepted if self.result_change else 0

        TypedFieldDialog.exec = scripted_exec
        try:
            dialog.typed_field_button.click()
        finally:
            TypedFieldDialog.exec = original_exec
        effective = dialog.effective_attributes(dialog.draft_rows[0])
        self.assertIn("enabled", effective, "通过按钮能真的建出字段")
        self.assertIs(effective["enabled"]["default"], False)

    def test_multi_row_discriminates_from_single(self) -> None:
        from native_author.card_table_dialog import CardTableDialog
        dialog = CardTableDialog(_package())
        # 真多选：selectRow 会**替换**选中，要用 selectAll
        dialog.table.selectAll()
        self.assertEqual(len(dialog._selected_row_indexes()), 2)
        # 多行不该走单卡声明编辑
        self.assertFalse(dialog.edit_typed_field())
        self.assertIn("单卡", dialog.status_label.text())
        # 单选也不该走"赋默认值"（那是多行用的）
        dialog.table.clearSelection()
        dialog.table.selectRow(0)
        self.assertEqual(len(dialog._selected_row_indexes()), 1)
        self.assertFalse(dialog.assign_default_to_selected())
        self.assertIn("多张卡", dialog.status_label.text())


if __name__ == "__main__":
    unittest.main()
