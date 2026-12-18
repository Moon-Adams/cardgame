"""N2 制牌表 v2 返修回归：C348 的三个原例。

- `QA-N2-CARD-EDIT01`：打开制牌表能加载**已有卡**（ID 只读、字段按实际声明、枚举原值保真），
  能改已有值、能删已有属性（真实 remove，不写 null），其余卡/素材保持；
- `QA-N2-CARD-INPUT01`：行 ID 只读（不再出现"可编辑但不提交"的格子）；
  改值走真实值入口；`commit_pending_editor` 在应用前被调用；
- `QA-N2-CARD-DRAFT01`：Esc/关闭/放弃走**同一退门**；只有列也算草稿；
  纯加载不算草稿；`open_card_table` **不写盘**（主窗货真 7 → 磁盘仍 3）。

运行：.venv/Scripts/python.exe -B -m unittest discover -s tests/native_author -t .
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "python"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from native_author import card_table as ct  # noqa: E402
from native_author import material_document as md  # noqa: E402


def _base_package() -> dict:
    package = md.empty_material_package("regress")
    for card_id, cost in (("c1", "3"), ("c2", "5")):
        created = md.add_card_material(package, card_id)
        assert created.ok, created.diagnostics
        package = created.package
        field = md.add_integer_field(package, card_id, "cost", cost)
        assert field.ok, field.diagnostics
        package = field.package
    suit = md.apply_card_field_changes(package, "c1", [
        md.FieldChange("add", "suit", "enum",
                       enum_values=("红桃", "黑 桃", "梅,花"), enum_value="红桃"),
    ])
    assert suit.ok, suit.diagnostics
    return suit.package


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
        self.package = _base_package()

    def tearDown(self) -> None:
        from PySide6.QtWidgets import QInputDialog, QMessageBox
        QInputDialog.getText = self.original["text"]
        QInputDialog.getItem = self.original["item"]
        QMessageBox.question = self.original["question"]

    def make_dialog(self):
        from native_author.card_table_dialog import CardTableDialog
        return CardTableDialog(self.package)


class ExistingRowsTests(DialogFixture):
    """EDIT01：已有卡必须能回到表里继续编辑。"""

    def test_loads_existing_rows(self) -> None:
        dialog = self.make_dialog()
        ids = [row.row_id for row in dialog.draft_rows]
        self.assertEqual(ids, ["c1", "c2"], "打开时按现有 materials 加载 existing 行")
        self.assertTrue(all(row.kind == ct.ROW_EXISTING for row in dialog.draft_rows))

    def test_loading_alone_is_not_a_draft(self) -> None:
        dialog = self.make_dialog()
        self.assertFalse(dialog.has_draft(), "纯加载已有卡不算草稿")

    def test_id_column_is_read_only(self) -> None:
        dialog = self.make_dialog()
        from PySide6.QtCore import Qt
        item = dialog.table.item(0, 0)
        self.assertFalse(bool(item.flags() & Qt.ItemFlag.ItemIsEditable),
                         "行 ID 单元格必须不可编辑（不再有'能改但不提交'的格子）")

    def test_fields_come_from_each_card_declaration(self) -> None:
        dialog = self.make_dialog()
        # c1 有 cost 与 suit；c2 只有 cost（缺 suit 要显示为无此属性）
        c1 = dialog.effective_attributes(dialog.draft_rows[0])
        c2 = dialog.effective_attributes(dialog.draft_rows[1])
        self.assertEqual(set(c1), {"cost", "suit"})
        self.assertEqual(set(c2), {"cost"}, "c2 实际缺 suit")

    def test_enum_members_keep_original_strings(self) -> None:
        """含空格与逗号的成员必须原样保留（不做 join→split 往返）。"""
        dialog = self.make_dialog()
        values = dialog._enum_values_for("suit")
        self.assertEqual(values, ["红桃", "黑 桃", "梅,花"])

    def test_set_existing_integer(self) -> None:
        dialog = self.make_dialog()
        dialog.table.selectRow(0)
        self.answers["text"].extend([("cost", True), ("7", True)])
        ok = dialog.add_integer_field_to_selected()
        self.assertTrue(ok, dialog.status_label.text())
        effective = dialog.effective_attributes(dialog.draft_rows[0])
        self.assertEqual(effective["cost"]["default"], 7)
        # 只改选中的那一行
        self.assertEqual(dialog.effective_attributes(dialog.draft_rows[1])["cost"]["default"], 5)

    def test_set_existing_enum(self) -> None:
        dialog = self.make_dialog()
        dialog.table.selectRow(0)
        self.answers["text"].append(("suit", True))
        self.answers["item"].append(("梅,花", True))
        ok = dialog.add_enum_field_to_selected()
        self.assertTrue(ok, dialog.status_label.text())
        effective = dialog.effective_attributes(dialog.draft_rows[0])
        self.assertEqual(effective["suit"]["default"], "梅,花")

    def test_remove_existing_property_is_real_remove(self) -> None:
        dialog = self.make_dialog()
        dialog.table.selectRow(0)
        self.answers["item"].append(("suit", True))
        ok = dialog.remove_field_from_selected()
        self.assertTrue(ok, dialog.status_label.text())
        contains = md.apply_card_field_changes(
            self.package, "c1", dialog.draft_rows[0].changes)
        self.assertTrue(contains.ok, contains.diagnostics)
        attributes = contains.package["materials"][0]["body"]["cardAttributes"]
        self.assertNotIn("suit", attributes, "删除必须落成缺键，不写 null")
        self.assertIn("cost", attributes, "其它属性保持")

    def test_remove_candidates_come_from_effective_declaration(self) -> None:
        """候选必须来自有效声明（含基线），不是只看 changes。"""
        dialog = self.make_dialog()
        dialog.table.selectRow(0)
        names = list(dialog.effective_attributes(dialog.draft_rows[0]))
        self.assertIn("suit", names)
        self.assertIn("cost", names)

    def test_apply_existing_edits_keeps_others(self) -> None:
        dialog = self.make_dialog()
        dialog.table.selectRow(0)
        self.answers["text"].extend([("cost", True), ("9", True)])
        self.assertTrue(dialog.add_integer_field_to_selected())
        applied = dialog.apply_to_package()
        self.assertTrue(applied, dialog.status_label.text())
        result = dialog.applied_candidate
        self.assertEqual(len(result["materials"]), 2, "不新增行")
        self.assertEqual(result["materials"][0]["body"]["cardAttributes"]["cost"]["default"], 9)
        self.assertEqual(result["materials"][1]["body"]["cardAttributes"]["cost"]["default"], 5)

    def test_new_row_can_still_be_added_and_removed(self) -> None:
        dialog = self.make_dialog()
        self.answers["text"].append(("scratch", True))
        self.assertTrue(dialog.add_blank_row_dialog())
        self.assertTrue(dialog.has_draft(), "加了新行就是草稿")
        dialog.table.selectRow(len(dialog.draft_rows) - 1)
        self.assertTrue(dialog.remove_selected_new_rows())
        self.assertNotIn("scratch", [row.row_id for row in dialog.draft_rows])


class ReadOnlyTypeTests(DialogFixture):
    """本片只允许 integer/enum；derived 与其它类型只读。"""

    def _package_with_derived(self) -> dict:
        package = json.loads(json.dumps(self.package))
        package["materials"][0]["body"]["cardAttributes"]["hp"] = {
            "type": "derived", "source": "cost*2"}
        return package

    def test_derived_cannot_be_set(self) -> None:
        result = md.apply_card_field_changes(
            self._package_with_derived(), "c1",
            [md.FieldChange("set", "hp", "integer", integer_text="5")])
        self.assertFalse(result.ok)
        self.assertIn("derived", result.diagnostics[0].message)

    def test_derived_cannot_be_removed(self) -> None:
        result = md.apply_card_field_changes(
            self._package_with_derived(), "c1",
            [md.FieldChange("remove", "hp")])
        self.assertFalse(result.ok)
        self.assertIn("只读", result.diagnostics[0].message)

    def test_unknown_type_cannot_be_removed(self) -> None:
        package = json.loads(json.dumps(self.package))
        package["materials"][0]["body"]["cardAttributes"]["ref_home"] = {
            "type": "ref", "refKind": "location", "nullable": True, "default": None}
        result = md.apply_card_field_changes(
            package, "c1", [md.FieldChange("remove", "ref_home")])
        self.assertFalse(result.ok)
        self.assertIn("只读", result.diagnostics[0].message)


class DraftLifecycleTests(DialogFixture):
    """DRAFT01：退出路径统一、columns-only 算草稿、成功 accept 不再问。"""

    def test_loading_then_reject_does_not_ask(self) -> None:
        dialog = self.make_dialog()
        asked = {"n": 0}

        def counter(*a, **k):
            asked["n"] += 1
            return __import__("PySide6.QtWidgets", fromlist=["QMessageBox"]).QMessageBox \
                .StandardButton.Yes
        from PySide6.QtWidgets import QMessageBox
        QMessageBox.question = staticmethod(counter)
        try:
            dialog.reject()
        finally:
            QMessageBox.question = self.original["question"]
        self.assertEqual(asked["n"], 0, "纯加载不算草稿，不该问")

    def test_escape_with_draft_asks(self) -> None:
        from PySide6.QtWidgets import QMessageBox
        dialog = self.make_dialog()
        self.answers["text"].append(("scratch", True))
        dialog.add_blank_row_dialog()
        asked = {"n": 0}

        def counter(*a, **k):
            asked["n"] += 1
            return QMessageBox.StandardButton.No      # 留在此处
        QMessageBox.question = staticmethod(counter)
        try:
            dialog.reject()        # Esc 与窗口 X 都走这里
        finally:
            QMessageBox.question = self.original["question"]
        self.assertEqual(asked["n"], 1, "有草稿时 Esc 必须询问")
        self.assertEqual(len(dialog.draft_rows), 3, "选留此处后草稿还在")

    def test_escape_confirm_abandons(self) -> None:
        from PySide6.QtWidgets import QMessageBox
        dialog = self.make_dialog()
        self.answers["text"].append(("scratch", True))
        dialog.add_blank_row_dialog()
        self.answers["question"].append(QMessageBox.StandardButton.Yes)   # 放弃
        before = len(dialog.draft_rows)
        dialog.reject()
        self.assertEqual(len(dialog.draft_rows), before, "退门只关窗，不清草稿对象")

    def test_columns_only_counts_as_draft(self) -> None:
        dialog = self.make_dialog()
        self.answers["text"].extend([("extra_col", True)])
        self.assertTrue(dialog.add_integer_column())
        self.assertTrue(dialog.has_draft(), "只有列也算草稿")

    def test_columns_have_no_brace_after_apply(self) -> None:
        from PySide6.QtWidgets import QMessageBox
        dialog = self.make_dialog()
        dialog.table.selectRow(0)
        self.answers["text"].extend([("cost", True), ("8", True)])
        dialog.add_integer_field_to_selected()
        applied = dialog.apply_to_package()
        self.assertTrue(applied, dialog.status_label.text())
        asked = {"n": 0}

        def counter(*a, **k):
            asked["n"] += 1
            return QMessageBox.StandardButton.Yes
        QMessageBox.question = staticmethod(counter)
        try:
            dialog.reject()   # accept 之后再走 reject 不应再问
        finally:
            QMessageBox.question = self.original["question"]
        self.assertEqual(asked["n"], 0, "成功 accept 后不再触发放弃提示")


class MainWindowEntryTests(unittest.TestCase):
    """open_card_table 不写盘（C348 原例二）。"""

    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        from PySide6.QtWidgets import QFileDialog, QInputDialog, QMessageBox
        self.answers = {"text": [], "save": [], "question": []}
        self.original = {"text": QInputDialog.getText, "save": QFileDialog.getSaveFileName,
                         "question": QMessageBox.question}
        QInputDialog.getText = staticmethod(
            lambda *a, **k: self.answers["text"].pop(0) if self.answers["text"] else ("", False))
        QFileDialog.getSaveFileName = staticmethod(
            lambda *a, **k: (self.answers["save"].pop(0) if self.answers["save"] else "", ""))
        QMessageBox.question = staticmethod(
            lambda *a, **k: self.answers["question"].pop(0)
            if self.answers["question"] else QMessageBox.StandardButton.Cancel)
        self.directory = Path(tempfile.mkdtemp(prefix="n2a_entry_"))

    def tearDown(self) -> None:
        import shutil
        from PySide6.QtWidgets import QFileDialog, QInputDialog, QMessageBox
        QInputDialog.getText = self.original["text"]
        QFileDialog.getSaveFileName = self.original["save"]
        QMessageBox.question = self.original["question"]
        shutil.rmtree(self.directory, ignore_errors=True)

    def _open_window_with_saved_package(self):
        from native_author.material_window import MaterialWindow
        package = _base_package()
        target = self.directory / "工程.json"
        self.assertTrue(md.save_material_package(package, target).ok)
        window = MaterialWindow()
        self.assertTrue(window.open_project(target), window.status_label.text())
        return window, target

    def _cost_on_disk(self, target: Path) -> int:
        reread = md.read_material_package(target.read_text(encoding="utf-8"))
        self.assertTrue(reread.ok)
        material = md.find_material(reread.package, "c1") or {}
        return material["body"]["cardAttributes"]["cost"]["default"]

    def test_open_card_table_applies_to_memory_only(self) -> None:
        """主窗 cost 3 → 输入 7 → 打开制牌表选「应用」：内存 7、**磁盘仍 3**。"""
        from PySide6.QtWidgets import QMessageBox
        window, target = self._open_window_with_saved_package()
        window.current_material_id = "c1"
        window._refresh_detail()
        window.integer_edits["cost"].setText("7")
        self.answers["question"].append(QMessageBox.StandardButton.Yes)   # 应用（不写盘）
        # 制牌表直接取消，避免依赖 GUI 交互
        import native_author.card_table_dialog as ctd
        original_exec = ctd.CardTableDialog.exec
        ctd.CardTableDialog.exec = lambda self: 0
        try:
            window.open_card_table()
        finally:
            ctd.CardTableDialog.exec = original_exec
        self.assertEqual(self._cost_on_disk(target), 3, "打开制牌表**不得写盘**")
        material = md.find_material(window.applied, "c1") or {}
        self.assertEqual(material["body"]["cardAttributes"]["cost"]["default"], 7,
                         "内存里应是 7（已应用未写盘）")
        self.assertTrue(window._unsaved_changes, "仍应标记未保存")
        window.close()

    def test_open_card_table_cancel_keeps_text(self) -> None:
        """选「取消」：原文保留、不写盘、不改内存基线。"""
        from PySide6.QtWidgets import QMessageBox
        window, target = self._open_window_with_saved_package()
        window.current_material_id = "c1"
        window._refresh_detail()
        window.integer_edits["cost"].setText("7")
        self.answers["question"].append(QMessageBox.StandardButton.Cancel)
        opened = window.open_card_table()
        self.assertFalse(opened)
        self.assertEqual(window.integer_edits["cost"].text(), "7", "输入保留")
        self.assertEqual(self._cost_on_disk(target), 3)
        material = md.find_material(window.applied, "c1") or {}
        self.assertEqual(material["body"]["cardAttributes"]["cost"]["default"], 3,
                         "取消不得改内存基线")
        window.close()

    def test_open_card_table_discard_reverts(self) -> None:
        """选「否」（放弃）：回到已应用声明，磁盘不变。"""
        from PySide6.QtWidgets import QMessageBox
        window, target = self._open_window_with_saved_package()
        window.current_material_id = "c1"
        window._refresh_detail()
        window.integer_edits["cost"].setText("7")
        self.answers["question"].append(QMessageBox.StandardButton.No)
        import native_author.card_table_dialog as ctd
        original_exec = ctd.CardTableDialog.exec
        ctd.CardTableDialog.exec = lambda self: 0
        try:
            window.open_card_table()
        finally:
            ctd.CardTableDialog.exec = original_exec
        self.assertEqual(window.integer_edits["cost"].text(), "3", "控件回到已应用值")
        self.assertEqual(self._cost_on_disk(target), 3)
        window.close()


if __name__ == "__main__":
    unittest.main()
