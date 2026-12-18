"""C356 返修回归：类型字段 v3 的三处（批量赋值 / 连续声明 / 空域）。

- **ENTRY01**：多选赋默认值用 **value_only** 模式（只收成员值、不产声明补丁），
  按**每行真实声明**验证；合法交集/容量成功且各卡声明不变，超容量/域外**整批拒**
  且两行草稿都不变。**不再有伪 maxCount=0**。
- **DECL01-a**：同会话连续操作——先改域/删 minCount，再只改默认值，
  前面的声明意图必须保留（归一到原基线）。
- **DECL01-b**：既有域**明确删空成 `[]`** 要交校验并被拒、留表；
  不能被 `if domain` 当成"没编辑"而静默沿旧域。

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


def _two_cards() -> dict:
    package = md.empty_material_package("v3")
    package = md.add_card_material(package, "a").package
    package = md.add_card_material(package, "b").package
    return package


def _with_set(package: dict, material_id: str, name: str, item_type: str,
              capacity: int, values, domain=None, minimum=None) -> dict:
    patch = {"itemType": item_type, "maxCount": capacity}
    if domain is not None:
        patch["enumValues"] = list(domain)
    if minimum is not None:
        patch["minCount"] = minimum
    result = md.apply_card_field_changes(package, material_id, [
        md.FieldChange("add", name, "bounded_set", typed_value=list(values),
                       declaration_patch=patch)])
    assert result.ok, result.diagnostics
    return result.package


class BatchAssignTests(unittest.TestCase):
    """ENTRY01：多选赋默认值必须真的可用。"""

    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        from PySide6.QtWidgets import QInputDialog, QMessageBox
        self.items: list[tuple[str, bool]] = []
        self.original = {"item": QInputDialog.getItem,
                         "question": QMessageBox.question}
        QInputDialog.getItem = staticmethod(
            lambda *a, **k: self.items.pop(0) if self.items else ("", False))
        QMessageBox.question = staticmethod(
            lambda *a, **k: __import__("PySide6.QtWidgets",
                                       fromlist=["QMessageBox"]).QMessageBox
            .StandardButton.No)
        self.dialogs = []

    def tearDown(self) -> None:
        from PySide6.QtWidgets import QInputDialog, QMessageBox
        QInputDialog.getItem = self.original["item"]
        QMessageBox.question = self.original["question"]
        from native_author.typed_field_dialog import TypedFieldDialog
        TypedFieldDialog.exec = self._real_exec if hasattr(self, "_real_exec") else \
            TypedFieldDialog.exec

    def _table(self, package: dict):
        from native_author.card_table_dialog import CardTableDialog
        dialog = CardTableDialog(package)
        self.dialogs.append(dialog)
        dialog.table.selectAll()
        return dialog

    def _script(self, values: list[str]):
        from native_author.typed_field_dialog import TypedFieldDialog

        def scripted(self):
            # 表单会**预填既有默认值**（正确行为）；要表达"作者改成 X"，
            # 先把成员清空再加入目标值，否则提交的还是原来的值。
            self.members.clear()
            for one in values:
                self.member_edit.setText(one)
                self._add_member()
            self._commit()
            self.captured = self.result_change
            return self.DialogCode.Accepted if self.result_change else 0

        if not hasattr(self, "_real_exec"):
            self._real_exec = TypedFieldDialog.exec
        TypedFieldDialog.exec = scripted

    def test_legal_shared_value_succeeds_across_different_capacities(self) -> None:
        """两卡容量 3 / 1，赋 [1] 都允许 → 必须成功，且各卡容量不变。"""
        package = _with_set(_with_set(_two_cards(), "a", "nums", "integer", 3, []),
                            "b", "nums", "integer", 1, [])
        dialog = self._table(package)
        self.items.append(("nums", True))
        self._script(["1"])
        self.assertTrue(dialog.assign_default_to_selected(),
                        dialog.status_label.text())
        values = [dialog.effective_attributes(row).get("nums", {}).get("default")
                  for row in dialog.draft_rows]
        capacities = [dialog.effective_attributes(row).get("nums", {}).get("maxCount")
                      for row in dialog.draft_rows]
        self.assertEqual(values, [[1], [1]])
        self.assertEqual(capacities, [3, 1], "各卡容量不能被改")

    def test_value_only_mode_never_patches_declaration(self) -> None:
        package = _with_set(_with_set(_two_cards(), "a", "nums", "integer", 3, []),
                            "b", "nums", "integer", 3, [])
        dialog = self._table(package)
        self.items.append(("nums", True))
        self._script(["1"])
        self.assertTrue(dialog.assign_default_to_selected(), dialog.status_label.text())
        for row in dialog.draft_rows:
            for change in row.changes:
                self.assertIsNone(change.declaration_patch,
                                  "赋默认值不许带声明补丁")
                self.assertEqual(change.declaration_remove_keys, ())

    def test_capacity_overflow_rejects_whole_batch(self) -> None:
        """b 的容量只有 1，赋两个成员 → 整批拒、两行都不变。"""
        package = _with_set(_with_set(_two_cards(), "a", "nums", "integer", 3, []),
                            "b", "nums", "integer", 1, [])
        dialog = self._table(package)
        self.items.append(("nums", True))
        self._script(["1", "2"])
        self.assertFalse(dialog.assign_default_to_selected())
        self.assertEqual(dialog.draft_rows[0].changes, [])
        self.assertEqual(dialog.draft_rows[1].changes, [])

    def test_enum_domain_intersection_succeeds(self) -> None:
        """两卡域 [a,b] / [a,c]，赋 [a] 成功且各保自己的域。"""
        package = _with_set(
            _with_set(_two_cards(), "a", "suits", "enum", 3, [],
                      domain=["a", "b"]),
            "b", "suits", "enum", 3, [], domain=["a", "c"])
        dialog = self._table(package)
        self.items.append(("suits", True))
        self._script(["a"])
        self.assertTrue(dialog.assign_default_to_selected(),
                        dialog.status_label.text())
        first = dialog.effective_attributes(dialog.draft_rows[0])["suits"]
        second = dialog.effective_attributes(dialog.draft_rows[1])["suits"]
        self.assertEqual(first["default"], ["a"])
        self.assertEqual(second["default"], ["a"])
        self.assertEqual(first["enumValues"], ["a", "b"], "a 的域不能被传播")
        self.assertEqual(second["enumValues"], ["a", "c"])

    def test_out_of_one_domain_rejects_whole_batch(self) -> None:
        """赋 [b]：a 有、b 没有 → 整批拒、两行不变。"""
        package = _with_set(
            _with_set(_two_cards(), "a", "suits", "enum", 3, [],
                      domain=["a", "b"]),
            "b", "suits", "enum", 3, [], domain=["a", "c"])
        dialog = self._table(package)
        self.items.append(("suits", True))
        self._script(["b"])
        self.assertFalse(dialog.assign_default_to_selected())
        self.assertEqual(dialog.draft_rows[0].changes, [])
        self.assertEqual(dialog.draft_rows[1].changes, [])

    def test_empty_collection_respects_each_min_count(self) -> None:
        """赋 []：b 有 minCount=1 → 拒；都没有 minCount → 允许。"""
        package = _with_set(
            _with_set(_two_cards(), "a", "nums", "integer", 3, [1]),
            "b", "nums", "integer", 3, [1], minimum=1)
        dialog = self._table(package)
        self.items.append(("nums", True))
        self._script([])
        self.assertFalse(dialog.assign_default_to_selected(),
                         "b 有 minCount=1，空集合必须拒")

        okay = _with_set(_with_set(_two_cards(), "a", "nums", "integer", 3, [1]),
                         "b", "nums", "integer", 3, [1])
        dialog2 = self._table(okay)
        self.items.append(("nums", True))
        self._script([])
        self.assertTrue(dialog2.assign_default_to_selected(),
                        dialog2.status_label.text())

    def test_bool_batch_still_works(self) -> None:
        package = _two_cards()
        for material_id in ("a", "b"):
            package = md.apply_card_field_changes(package, material_id, [
                md.FieldChange("add", "flag", "bool", typed_value=True)]).package
        dialog = self._table(package)
        self.items.append(("flag", True))
        self.items.append(("假 false", True))
        self.assertTrue(dialog.assign_default_to_selected(),
                        dialog.status_label.text())
        values = [dialog.effective_attributes(row).get("flag", {}).get("default")
                  for row in dialog.draft_rows]
        self.assertEqual(values, [False, False])
        self.assertIs(type(values[0]), bool)


class ConsecutiveDeclarationTests(unittest.TestCase):
    """DECL01-a：连续操作必须保留此前的声明意图。"""

    def _table(self, package: dict):
        from native_author.card_table_dialog import CardTableDialog
        dialog = CardTableDialog(package)
        dialog.table.selectRow(0)
        return dialog

    def test_new_enum_change_default_keeps_domain(self) -> None:
        """C356 原例：新建 enum 后未应用，再只改默认值 → 域必须保住。"""
        package = _two_cards()
        dialog = self._table(package)
        first = md.FieldChange(
            "add", "symbols", "bounded_set", typed_value=["a|b"],
            declaration_patch={"itemType": "enum", "maxCount": 5,
                               "enumValues": ["a|b", " 梅,花 ", "红桃"]})
        self.assertTrue(dialog._commit_proposals(
            [dialog._replace_change(dialog.draft_rows[0], first)]))
        second = md.FieldChange("set", "symbols", "bounded_set",
                                typed_value=["红桃"])
        self.assertTrue(dialog._commit_proposals(
            [dialog._replace_change(dialog.draft_rows[0], second)]),
            dialog.status_label.text())
        effective = dialog.effective_attributes(dialog.draft_rows[0])["symbols"]
        self.assertEqual(effective["enumValues"], ["a|b", " 梅,花 ", "红桃"],
                         "先前未提交的域不能被丢掉")
        self.assertEqual(effective["default"], ["红桃"])
        self.assertEqual(len(dialog.draft_rows[0].changes), 1,
                         "同字段只留一条最终变更")

    def test_widen_domain_then_change_value_keeps_new_domain(self) -> None:
        package = _with_set(_two_cards(), "a", "suits", "enum", 4, ["a"],
                            domain=["a", "b"])
        dialog = self._table(package)
        widen = md.FieldChange("set", "suits", "bounded_set", typed_value=["a"],
                               declaration_patch={"enumValues": ["a", "b", "c"]})
        self.assertTrue(dialog._commit_proposals(
            [dialog._replace_change(dialog.draft_rows[0], widen)]))
        value_only = md.FieldChange("set", "suits", "bounded_set",
                                    typed_value=["c"])
        self.assertTrue(dialog._commit_proposals(
            [dialog._replace_change(dialog.draft_rows[0], value_only)]),
            dialog.status_label.text())
        effective = dialog.effective_attributes(dialog.draft_rows[0])["suits"]
        self.assertEqual(effective["enumValues"], ["a", "b", "c"])
        self.assertEqual(effective["default"], ["c"])

    def test_clear_min_count_then_set_value_keeps_removal(self) -> None:
        package = _with_set(_two_cards(), "a", "nums", "integer", 3, [0],
                            minimum=1)
        dialog = self._table(package)
        drop = md.FieldChange("set", "nums", "bounded_set", typed_value=[0],
                             declaration_remove_keys=("minCount",))
        self.assertTrue(dialog._commit_proposals(
            [dialog._replace_change(dialog.draft_rows[0], drop)]))
        value_only = md.FieldChange("set", "nums", "bounded_set",
                                    typed_value=[0, 1])
        self.assertTrue(dialog._commit_proposals(
            [dialog._replace_change(dialog.draft_rows[0], value_only)]),
            dialog.status_label.text())
        effective = dialog.effective_attributes(dialog.draft_rows[0])["nums"]
        self.assertNotIn("minCount", effective, "删掉的下限不能回来")
        self.assertEqual(effective["default"], [0, 1])

    def test_apply_keeps_merged_declaration(self) -> None:
        package = _two_cards()
        dialog = self._table(package)
        first = md.FieldChange(
            "add", "symbols", "bounded_set", typed_value=["x"],
            declaration_patch={"itemType": "enum", "maxCount": 4,
                               "enumValues": ["x", "y"]})
        dialog._commit_proposals([dialog._replace_change(dialog.draft_rows[0], first)])
        second = md.FieldChange("set", "symbols", "bounded_set", typed_value=["y"])
        dialog._commit_proposals([dialog._replace_change(dialog.draft_rows[0], second)])
        self.assertTrue(dialog.apply_to_package(), dialog.status_label.text())
        attributes = md.find_material(dialog.applied_candidate,
                                      "a")["body"]["cardAttributes"]
        self.assertEqual(attributes["symbols"]["enumValues"], ["x", "y"])
        self.assertEqual(attributes["symbols"]["default"], ["y"])

    def test_new_then_remove_still_cancels(self) -> None:
        package = _two_cards()
        dialog = self._table(package)
        add = md.FieldChange("add", "gone", "bool", typed_value=True)
        dialog._commit_proposals([dialog._replace_change(dialog.draft_rows[0], add)])
        dialog._commit_proposals([dialog._replace_change(
            dialog.draft_rows[0], md.FieldChange("remove", "gone"))])
        self.assertEqual(dialog.draft_rows[0].changes, [],
                         "新加再删要抵消")


class EmptyDomainIntentTests(unittest.TestCase):
    """DECL01-b：明确删空域不能当"没编辑"。"""

    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def _package(self) -> dict:
        package = _two_cards()
        attributes = md.find_material(package, "a")["body"]["cardAttributes"]
        attributes["pipe_set"] = {"type": "bounded_set", "itemType": "enum",
                                  "maxCount": 4,
                                  "enumValues": ["a|b", "shared"],
                                  "default": []}
        return package

    def test_dialog_emits_empty_domain_patch(self) -> None:
        from native_author.typed_field_dialog import TypedFieldDialog
        dialog = TypedFieldDialog(
            {"type": "bounded_set", "itemType": "enum", "maxCount": 4,
             "enumValues": ["a|b", "shared"], "default": []},
            "pipe_set", None)
        self.assertEqual(dialog._collect_domain(), ["a|b", "shared"])
        dialog.domain_list.clear()          # 作者明确删空
        dialog._commit()
        # 空域必须**被交出去校验并拒绝**（不能静默沿旧域）。
        # 本地校验就拦住 → 不产出变更、表单不关闭、提示要说明原因。
        self.assertIsNone(dialog.result_change, "空域不该被接受")
        self.assertIn("enumValues", dialog.hint_label.text())

    def test_emptying_existing_domain_is_rejected_and_table_kept(self) -> None:
        from native_author.card_table_dialog import CardTableDialog
        package = self._package()
        dialog = CardTableDialog(package)
        dialog.table.selectRow(0)
        change = md.FieldChange("set", "pipe_set", "bounded_set", typed_value=[],
                                declaration_patch={"itemType": "enum",
                                                   "maxCount": 4,
                                                   "enumValues": []})
        self.assertFalse(dialog._commit_proposals(
            [dialog._replace_change(dialog.draft_rows[0], change)]))
        self.assertIn("enumValues", dialog.status_label.text())
        self.assertEqual(dialog.draft_rows[0].changes, [],
                         "被拒后草稿不变")

    def test_unchanged_domain_still_produces_no_patch(self) -> None:
        """域没动就不重建（C355 的正确语义要保住）。"""
        from native_author.typed_field_dialog import TypedFieldDialog
        dialog = TypedFieldDialog(
            {"type": "bounded_set", "itemType": "enum", "maxCount": 4,
             "enumValues": ["a|b", "shared"], "default": []},
            "pipe_set", None)
        dialog._commit()
        self.assertIsNotNone(dialog.result_change)
        self.assertNotIn("enumValues", dialog.result_change.declaration_patch or {})


if __name__ == "__main__":
    unittest.main()
