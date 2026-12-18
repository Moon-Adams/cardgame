"""N2 制牌表 v3 回归：C349 三个断链。

- **EDIT01**：字段最终变更按**原基线**归一 —— 新卡 `cost 3→7→9` 仍能重放；
  已有卡"新增后改值"、"新增后删除"（抵消）、"原有字段删除后再设（变 add）"；
- **INPUT01**：组合生成的新行基线为空，**字段列必须可见**；作者新增列不被重绘抹掉；
  删字段后若其它卡仍用则保列；缺键不显示成 0；
- **C349 第 3 条 / B 的 b-enum-results.json**：两卡异域同值批改，**各保自己的域**；
  某行域里没有该值 → 具名整批拒且其它行不变。

运行：.venv/Scripts/python.exe -B -m unittest discover -s tests/native_author -t .
"""
from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "python"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from native_author import card_table as ct  # noqa: E402
from native_author import material_document as md  # noqa: E402


def _empty_with_card(card_id: str = "c1") -> dict:
    package = md.empty_material_package("v3")
    created = md.add_card_material(package, card_id)
    assert created.ok, created.diagnostics
    return created.package


class DialogFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        from PySide6.QtWidgets import QInputDialog, QMessageBox
        self.answers = {"text": [], "item": [], "question": []}
        self.original = {"text": QInputDialog.getText, "item": QInputDialog.getItem,
                         "question": QMessageBox.question}
        QInputDialog.getText = staticmethod(
            lambda *a, **k: self.answers["text"].pop(0) if self.answers["text"] else ("", False))
        QInputDialog.getItem = staticmethod(
            lambda *a, **k: self.answers["item"].pop(0) if self.answers["item"] else ("", False))
        QMessageBox.question = staticmethod(
            lambda *a, **k: self.answers["question"].pop(0)
            if self.answers["question"] else QMessageBox.StandardButton.No)

    def tearDown(self) -> None:
        from PySide6.QtWidgets import QInputDialog, QMessageBox
        QInputDialog.getText = self.original["text"]
        QInputDialog.getItem = self.original["item"]
        QMessageBox.question = self.original["question"]

    def dialog(self, package: dict):
        from native_author.card_table_dialog import CardTableDialog
        return CardTableDialog(package)


class ReplayChainTests(DialogFixture):
    """EDIT01：连续编辑必须能重放。"""

    def _new_row(self, dialog, row_id: str) -> int:
        self.answers["text"].append((row_id, True))
        self.assertTrue(dialog.add_blank_row_dialog(), dialog.status_label.text())
        return len(dialog.draft_rows) - 1

    def test_new_row_repeated_edits_stay_add(self) -> None:
        """新卡 cost 3 → 7 → 9 一直是 add，应用后是 9。"""
        dialog = self.dialog(_empty_with_card("seed"))
        index = self._new_row(dialog, "fresh")
        dialog.table.selectRow(index)
        for value in ("3", "7", "9"):
            self.answers["text"].extend([("cost", True), (value, True)])
            self.assertTrue(dialog.add_integer_field_to_selected(), dialog.status_label.text())
            operations = [one.operation for one in dialog.draft_rows[index].changes]
            self.assertEqual(operations, ["add"], f"改到 {value} 时应仍是 add")
        self.assertTrue(dialog.apply_to_package(), dialog.status_label.text())
        material = md.find_material(dialog.applied_candidate, "fresh") or {}
        self.assertEqual(material["body"]["cardAttributes"]["cost"]["default"], 9)

    def test_existing_card_add_then_change(self) -> None:
        """已有卡新增 extra=3 再改 7：仍是 add，可重放。"""
        package = _empty_with_card("c1")
        dialog = self.dialog(package)
        dialog.table.selectRow(0)
        for value in ("3", "7"):
            self.answers["text"].extend([("extra", True), (value, True)])
            self.assertTrue(dialog.add_integer_field_to_selected(), dialog.status_label.text())
        operations = [one.operation for one in dialog.draft_rows[0].changes]
        self.assertEqual(operations, ["add"], "基线无该键 → 始终 add")
        applied = dialog.apply_to_package()
        self.assertTrue(applied, dialog.status_label.text())
        material = md.find_material(dialog.applied_candidate, "c1") or {}
        self.assertEqual(material["body"]["cardAttributes"]["extra"]["default"], 7)

    def test_existing_card_add_then_remove_cancels(self) -> None:
        """已有卡新增 extra=3 再删除：**抵消**，应用后仍无该键。"""
        package = _empty_with_card("c1")
        dialog = self.dialog(package)
        dialog.table.selectRow(0)
        self.answers["text"].extend([("extra", True), ("3", True)])
        self.assertTrue(dialog.add_integer_field_to_selected())
        self.answers["item"].append(("extra", True))
        self.assertTrue(dialog.remove_field_from_selected(), dialog.status_label.text())
        self.assertEqual(dialog.draft_rows[0].changes, [], "基线无键 → 增删抵消")
        applied = dialog.apply_to_package()
        self.assertTrue(applied, dialog.status_label.text())
        material = md.find_material(dialog.applied_candidate, "c1") or {}
        self.assertNotIn("extra", material["body"]["cardAttributes"])

    def test_baseline_field_remove_then_set_stays_set(self) -> None:
        """已有原 cost 删除后再设 7：最终是 set。

        为什么不是 add：`_replace_change` 按**基线**归一，基线里有 cost，
        重放时 `apply_card_field_changes` 收到 set 能直接命中基线里的声明，
        不需要"先删再加"。细则第 1 条也是「基线有键 → 最终设置归 set」。
        """
        package = _empty_with_card("c1")
        with_cost = md.add_integer_field(package, "c1", "cost", "3")
        self.assertTrue(with_cost.ok, with_cost.diagnostics)
        dialog = self.dialog(with_cost.package)
        dialog.table.selectRow(0)
        self.answers["item"].append(("cost", True))
        self.assertTrue(dialog.remove_field_from_selected(), dialog.status_label.text())
        self.assertEqual([one.operation for one in dialog.draft_rows[0].changes], ["remove"])
        self.answers["text"].extend([("cost", True), ("7", True)])
        self.assertTrue(dialog.add_integer_field_to_selected(), dialog.status_label.text())
        operations = [one.operation for one in dialog.draft_rows[0].changes]
        self.assertEqual(operations, ["set"], "基线有该键 → 最终设置归 set（重放可命中）")
        applied = dialog.apply_to_package()
        self.assertTrue(applied, dialog.status_label.text())
        material = md.find_material(dialog.applied_candidate, "c1") or {}
        self.assertEqual(material["body"]["cardAttributes"]["cost"]["default"], 7)

    def test_baseline_field_set_then_remove_is_remove(self) -> None:
        """已有原 cost 改值再删除：最终是 remove（真实缺键）。"""
        package = _empty_with_card("c1")
        with_cost = md.add_integer_field(package, "c1", "cost", "3")
        dialog = self.dialog(with_cost.package)
        dialog.table.selectRow(0)
        self.answers["text"].extend([("cost", True), ("7", True)])
        self.assertTrue(dialog.add_integer_field_to_selected())
        self.answers["item"].append(("cost", True))
        self.assertTrue(dialog.remove_field_from_selected())
        operations = [one.operation for one in dialog.draft_rows[0].changes]
        self.assertEqual(operations, ["remove"])
        applied = dialog.apply_to_package()
        self.assertTrue(applied, dialog.status_label.text())
        material = md.find_material(dialog.applied_candidate, "c1") or {}
        self.assertNotIn("cost", material["body"]["cardAttributes"])

    def test_invalid_input_keeps_previous_draft(self) -> None:
        """一次非法输入不得破坏之前的合法草稿。"""
        dialog = self.dialog(_empty_with_card("seed"))
        index = self._new_row(dialog, "fresh")
        dialog.table.selectRow(index)
        self.answers["text"].extend([("cost", True), ("5", True)])
        self.assertTrue(dialog.add_integer_field_to_selected())
        before = json.dumps([one.__dict__ for one in dialog.draft_rows[index].changes],
                            default=str, sort_keys=True)
        self.answers["text"].extend([("cost", True), ("true", True)])
        self.assertFalse(dialog.add_integer_field_to_selected())
        after = json.dumps([one.__dict__ for one in dialog.draft_rows[index].changes],
                           default=str, sort_keys=True)
        self.assertEqual(before, after, "非法输入后草稿应保持为之前的合法值")


class ColumnVisibilityTests(DialogFixture):
    """INPUT01：组合生成的新行也要显示字段列。"""

    def test_combination_rows_show_columns(self) -> None:
        """C349 原例：空工程组合 52 卡后，表里必须能看到 suit/rank 列。"""
        dialog = self.dialog(_empty_with_card("seed"))
        self.answers["text"].extend([("suit", True)])
        self.answers["text"].extend([("red", True), ("blue", True), ("", True)])
        self.assertTrue(dialog.add_enum_column(), dialog.status_label.text())
        self.answers["text"].append(("rank", True))
        self.assertTrue(dialog.add_integer_column())
        # 直接构造组合行（跳过 GUI 预览对话框）
        draft = ct.build_combinations(
            [ct.ColumnSpec("suit", "enum", ("red", "blue")),
             ct.ColumnSpec("rank", "integer")],
            [["red", "blue"], ["1", "2"]], "card_", 1)
        self.assertTrue(draft.ok, draft.diagnostics)
        dialog.draft_rows.extend(draft.rows)
        dialog._mark_dirty()
        dialog._rebuild_columns_from_rows()
        dialog._refresh_table()
        names = dialog._column_names
        self.assertIn("suit", names, "组合新行的枚举列必须出现")
        self.assertIn("rank", names, "组合新行的整数列必须出现")
        self.assertGreater(dialog.table.columnCount(), 1)
        # 表里能看到值：挑**组合行**（card_ 前缀）验证，而不是第 0 行（那是原有的 seed 卡）
        combo_index = next(index for index, one in enumerate(dialog.draft_rows)
                           if one.row_id.startswith("card_"))
        suit_column = dialog._column_names.index("suit") + 1
        rank_column = dialog._column_names.index("rank") + 1
        self.assertEqual(dialog.table.item(combo_index, suit_column).text(), "red")
        self.assertEqual(dialog.table.item(combo_index, rank_column).text(), "1")
        # 原有 seed 卡没有这些字段 → 显示「无此属性」，不是 0 也不是空
        self.assertIn("无此属性", dialog.table.item(0, suit_column).text())

    def test_new_field_becomes_visible_column(self) -> None:
        dialog = self.dialog(_empty_with_card("seed"))
        dialog.table.selectRow(0)
        self.answers["text"].extend([("heal", True), ("3", True)])
        self.assertTrue(dialog.add_integer_field_to_selected(), dialog.status_label.text())
        self.assertIn("heal", dialog._column_names, "新增字段立即可见")

    def test_author_column_survives_rebuild(self) -> None:
        """作者新增但还没卡采用的列，不能被重绘抹掉。"""
        dialog = self.dialog(_empty_with_card("seed"))
        self.answers["text"].append(("planned", True))
        self.assertTrue(dialog.add_integer_column())
        dialog._rebuild_columns_from_rows()
        self.assertIn("planned", [one.name for one in dialog.columns])

    def test_missing_key_not_shown_as_zero(self) -> None:
        dialog = self.dialog(_empty_with_card("c1"))
        dialog.table.selectRow(0)
        self.answers["text"].extend([("heal", True), ("0", True)])
        self.assertTrue(dialog.add_integer_field_to_selected())
        # c1 有 heal=0；再造一个没有 heal 的卡应显示「（无此属性）」
        self.answers["text"].append(("c2", True))
        self.assertTrue(dialog.add_blank_row_dialog())
        dialog._rebuild_columns_from_rows()
        dialog._refresh_table()
        heal_column = dialog._column_names.index("heal") + 1
        self.assertEqual(dialog.table.item(0, heal_column).text(), "0")
        c2_row = [one.row_id for one in dialog.draft_rows].index("c2")
        self.assertIn("无此属性", dialog.table.item(c2_row, heal_column).text())

    def test_delete_keeps_column_while_other_card_uses_it(self) -> None:
        package = _empty_with_card("a")
        with_b = md.add_card_material(package, "b")
        package = with_b.package
        with_cost = md.add_integer_field(package, "a", "cost", "1")
        package = with_cost.package
        with_cost2 = md.add_integer_field(package, "b", "cost", "2")
        package = with_cost2.package
        dialog = self.dialog(package)
        dialog.table.selectRow(0)      # 只删 a 的 cost
        self.answers["item"].append(("cost", True))
        self.assertTrue(dialog.remove_field_from_selected())
        self.assertIn("cost", dialog._column_names, "b 还在用 cost，列应保留")


class EnumDomainTests(DialogFixture):
    """C349 第 3 条 / B 的 b-enum-results.json：异域批量赋值不得互相覆盖。"""

    def _two_domains(self) -> dict:
        package = _empty_with_card("a")
        added = md.add_card_material(package, "b")
        package = added.package
        first = md.apply_card_field_changes(package, "a", [
            md.FieldChange("add", "suit", "enum",
                           enum_values=("red", "blue"), enum_value="red")])
        package = first.package
        second = md.apply_card_field_changes(package, "b", [
            md.FieldChange("add", "suit", "enum",
                           enum_values=("red", "green"), enum_value="red")])
        return second.package

    def test_batch_set_shared_value_keeps_each_domain(self) -> None:
        """A[red,blue] 与 B[red,green] 都设 red：各自域原样。"""
        dialog = self.dialog(self._two_domains())
        dialog.table.selectRow(0)
        dialog._selected_row_indexes = lambda: [0, 1]   # 选两行
        self.answers["text"].append(("suit", True))
        self.answers["item"].append(("red", True))
        ok = dialog.add_enum_field_to_selected()
        self.assertTrue(ok, dialog.status_label.text())
        a = dialog.effective_attributes(dialog.draft_rows[0])["suit"]
        b = dialog.effective_attributes(dialog.draft_rows[1])["suit"]
        self.assertEqual(a["enumValues"], ["red", "blue"], "A 的域不能被 B 覆盖")
        self.assertEqual(b["enumValues"], ["red", "green"], "B 的域不能被 A 覆盖")
        self.assertEqual(a["default"], "red")
        self.assertEqual(b["default"], "red")

    def test_batch_value_outside_one_domain_rejected(self) -> None:
        """设 blue：A 有、B 没有 → 整批拒，A 也不变。"""
        dialog = self.dialog(self._two_domains())
        dialog._selected_row_indexes = lambda: [0, 1]
        before = json.dumps([one.changes for one in dialog.draft_rows],
                            default=lambda o: o.__dict__, sort_keys=True)
        self.answers["text"].append(("suit", True))
        self.answers["item"].append(("blue", True))
        ok = dialog.add_enum_field_to_selected()
        self.assertFalse(ok, "B 的域没有 blue，必须整批拒")
        self.assertIn("不含", dialog.status_label.text())
        after = json.dumps([one.changes for one in dialog.draft_rows],
                           default=lambda o: o.__dict__, sort_keys=True)
        self.assertEqual(before, after, "整批拒时其它行也不得变")

    def test_enum_members_with_comma_and_space_preserved(self) -> None:
        package = _empty_with_card("a")
        added = md.apply_card_field_changes(package, "a", [
            md.FieldChange("add", "mark", "enum",
                           enum_values=("红 桃", "梅,花"), enum_value="梅,花")])
        self.assertTrue(added.ok, added.diagnostics)
        dialog = self.dialog(added.package)
        values = dialog._enum_values_for("mark")
        self.assertEqual(values, ["红 桃", "梅,花"], "原字符串与次序保真")


if __name__ == "__main__":
    unittest.main()
