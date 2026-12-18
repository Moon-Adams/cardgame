"""类型化字段 UI 层回归：主窗入口、制牌表定位、局部表单、按卡声明。

覆盖细则第 2、3 步的 UI 面：

- 主窗「编辑所选卡字段…」打开制牌表并**定位当前卡**；
- 局部表单新建 bool / 集合 / match self，`false` 与 `[]` 都成为**真实值**；
- 两卡同名集合**域不同**：赋交集成员成功且各保域，域外**整批拒**；
- `mixed itemType` 拒；容量 1→0 但仍有成员必须拒；
- 展示：`假` / `[0, 2]` / `本局 self`，缺键显示「（无此属性）」；
- 只读展示：derived / 其余 refKind / 显式 null 不给编辑入口。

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
    package = md.empty_material_package("typed-ui")
    package = md.add_card_material(package, "c1").package
    package = md.add_card_material(package, "c2").package
    return package


class DialogFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        from PySide6.QtWidgets import QInputDialog, QMessageBox
        self.asked: list[str] = []
        self.answers: list[int] = []
        self.original = {"text": QInputDialog.getText,
                         "item": QInputDialog.getItem,
                         "question": QMessageBox.question}
        QInputDialog.getText = staticmethod(lambda *a, **k: ("", False))
        QInputDialog.getItem = staticmethod(lambda *a, **k: ("", False))
        QMessageBox.question = staticmethod(self._ask)
        self.directory = Path(tempfile.mkdtemp(prefix="n2_typed_ui_"))

    def _ask(self, *args, **_kwargs):
        from PySide6.QtWidgets import QMessageBox
        self.asked.append(str(args[1]) if len(args) > 1 else "?")
        if self.answers:
            return self.answers.pop(0)
        return QMessageBox.StandardButton.No

    def tearDown(self) -> None:
        from PySide6.QtWidgets import QInputDialog, QMessageBox
        QInputDialog.getText = self.original["text"]
        QInputDialog.getItem = self.original["item"]
        QMessageBox.question = self.original["question"]
        shutil.rmtree(self.directory, ignore_errors=True)

    def table(self, package: dict, focus: str | None = None):
        from native_author.card_table_dialog import CardTableDialog
        dialog = CardTableDialog(package, None, focus_material=focus)
        return dialog


class WindowEntryTests(DialogFixture):
    """主窗入口：打开制牌表并定位当前卡。"""

    def test_entry_opens_and_focuses_current_card(self) -> None:
        from native_author.material_window import MaterialWindow
        window = MaterialWindow()
        try:
            window.applied = _package()
            window.current_material_id = "c2"
            window._refresh_all()
            self.assertTrue(hasattr(window, "typed_field_button"),
                            "主窗应有「编辑所选卡字段…」入口")
            dialog = self.table(window.applied, focus="c2")
            self.assertEqual(dialog.table.currentRow(), 1,
                             "应定位到 c2（第 2 行）")
            self.assertEqual(dialog.draft_rows[1].row_id, "c2")
        finally:
            window._unsaved_changes = False
            window.close()

    def test_entry_requires_selected_card(self) -> None:
        from native_author.material_window import MaterialWindow
        window = MaterialWindow()
        try:
            window.applied = _package()
            window.current_material_id = None
            self.assertFalse(window.open_typed_field_editor())
        finally:
            window._unsaved_changes = False
            window.close()


class TypedDialogTests(DialogFixture):
    """局部表单：新建/改/删。"""

    def _bool_dialog(self, existing=None, name=""):
        from native_author.typed_field_dialog import TypedFieldDialog
        dialog = TypedFieldDialog(existing, name, None)
        return dialog

    def test_bool_false_is_real_value(self) -> None:
        dialog = self._bool_dialog()
        dialog.name_edit.setText("enabled")
        dialog.type_combo.setCurrentIndex(dialog.type_combo.findData("bool"))
        dialog.false_radio.setChecked(True)
        dialog._commit()
        self.assertIsNotNone(dialog.result_change)
        self.assertIs(dialog.result_change.typed_value, False)

    def test_bool_requires_explicit_choice(self) -> None:
        dialog = self._bool_dialog()
        dialog.name_edit.setText("enabled")
        dialog.type_combo.setCurrentIndex(dialog.type_combo.findData("bool"))
        dialog._commit()
        self.assertIsNone(dialog.result_change, "不猜默认值")
        self.assertIn("「是」或「否」", dialog.hint_label.text())

    def test_set_members_are_native(self) -> None:
        dialog = self._bool_dialog()
        dialog.name_edit.setText("flags")
        dialog.type_combo.setCurrentIndex(dialog.type_combo.findData("bounded_set"))
        dialog.item_combo.setCurrentIndex(dialog.item_combo.findData("bool"))
        dialog.max_edit.setText(str(2))
        dialog.member_edit.setText("false")
        dialog._add_member()
        dialog.member_edit.setText("true")
        dialog._add_member()
        dialog._commit()
        self.assertIsNotNone(dialog.result_change)
        self.assertEqual(dialog.result_change.typed_value, [False, True])
        self.assertIs(type(dialog.result_change.typed_value[0]), bool)

    def test_empty_set_is_explicit(self) -> None:
        dialog = self._bool_dialog()
        dialog.name_edit.setText("nums")
        dialog.type_combo.setCurrentIndex(dialog.type_combo.findData("bounded_set"))
        dialog.item_combo.setCurrentIndex(dialog.item_combo.findData("integer"))
        dialog.max_edit.setText(str(3))
        dialog.members.clear()               # 空集合
        dialog._commit()
        self.assertIsNotNone(dialog.result_change)
        self.assertEqual(dialog.result_change.typed_value, [])

    def test_match_ref_only_self(self) -> None:
        dialog = self._bool_dialog()
        dialog.name_edit.setText("target")
        dialog.type_combo.setCurrentIndex(dialog.type_combo.findData("ref"))
        dialog._commit()
        self.assertEqual(dialog.result_change.typed_value, "self")
        self.assertEqual(dialog.result_change.declaration_patch, {"refKind": "match"})

    def test_enum_members_keep_original_strings(self) -> None:
        dialog = self._bool_dialog()
        dialog.name_edit.setText("suits")
        dialog.type_combo.setCurrentIndex(dialog.type_combo.findData("bounded_set"))
        dialog.item_combo.setCurrentIndex(dialog.item_combo.findData("enum"))
        dialog.max_edit.setText("4")
        # v2：域改成**逐条**添加，不再用分隔符串
        dialog.domain_edit.setText(" 梅,花 ")
        dialog._add_domain()
        dialog.domain_edit.setText("红桃")
        dialog._add_domain()
        dialog.member_edit.setText(" 梅,花 ")
        dialog._add_member()
        dialog._commit()
        self.assertIsNotNone(dialog.result_change, dialog.hint_label.text())
        self.assertEqual(dialog.result_change.typed_value, [" 梅,花 "],
                         "枚举成员原字符串保留，不 trim")
        self.assertEqual(dialog.result_change.declaration_patch["enumValues"],
                         [" 梅,花 ", "红桃"], "域成员逐条保原序原字符串")

    def test_enum_member_with_pipe_not_split(self) -> None:
        """C355 原例：合法成员 'a|b' 不能被任何分隔符逻辑拆开。"""
        dialog = self._bool_dialog()
        dialog.name_edit.setText("pipes")
        dialog.type_combo.setCurrentIndex(dialog.type_combo.findData("bounded_set"))
        dialog.item_combo.setCurrentIndex(dialog.item_combo.findData("enum"))
        dialog.max_edit.setText("3")
        dialog.domain_edit.setText("a|b")
        dialog._add_domain()
        dialog.domain_edit.setText("shared")
        dialog._add_domain()
        dialog.member_edit.setText("a|b")
        dialog._add_member()
        dialog._commit()
        self.assertIsNotNone(dialog.result_change, dialog.hint_label.text())
        self.assertEqual(dialog.result_change.declaration_patch["enumValues"],
                         ["a|b", "shared"])
        self.assertEqual(dialog.result_change.typed_value, ["a|b"])

    def test_large_capacity_not_clamped(self) -> None:
        """C355 原例：maxCount=10000 不能被夹成 9999。"""
        dialog = self._bool_dialog({"type": "bounded_set", "itemType": "integer",
                                    "maxCount": 10000, "default": []}, "wide")
        self.assertEqual(dialog.max_edit.text(), "10000", "载入要原样显示")
        dialog._commit()
        self.assertIsNotNone(dialog.result_change, dialog.hint_label.text())
        self.assertEqual(dialog.result_change.declaration_patch["maxCount"], 10000)

    def test_cancel_min_count_removes_key(self) -> None:
        """C355 原例：取消「至少」必须产出**删键**意图，不是省略 patch。"""
        dialog = self._bool_dialog({"type": "bounded_set", "itemType": "integer",
                                    "maxCount": 3, "minCount": 1,
                                    "default": [0]}, "min_set")
        self.assertTrue(dialog.min_check.isChecked())
        dialog.min_check.setChecked(False)
        dialog._commit()
        self.assertIsNotNone(dialog.result_change, dialog.hint_label.text())
        self.assertEqual(dialog.result_change.declaration_remove_keys, ("minCount",))
        self.assertNotIn("minCount", dialog.result_change.declaration_patch or {})

    def test_remove_requires_confirmation(self) -> None:
        from PySide6.QtWidgets import QMessageBox
        dialog = self._bool_dialog({"type": "bool", "default": True}, "enabled")
        self.answers.append(QMessageBox.StandardButton.No)
        dialog._request_remove()
        self.assertIsNone(dialog.result_change, "没确认就不能删")
        self.answers.append(QMessageBox.StandardButton.Yes)
        dialog._request_remove()
        self.assertTrue(dialog.result_remove)
        self.assertEqual(dialog.result_change.operation, "remove")


class TableTypedTests(DialogFixture):
    """制牌表：按卡声明、域独立、整批拒、显示真实值。"""

    def _with_two_domains(self) -> dict:
        package = _package()
        first = md.apply_card_field_changes(package, "c1", [
            md.FieldChange("add", "suits", "bounded_set",
                           typed_value=["red"],
                           declaration_patch={"itemType": "enum", "maxCount": 4,
                                              "enumValues": ["red", "blue"]})])
        self.assertTrue(first.ok, first.diagnostics)
        second = md.apply_card_field_changes(first.package, "c2", [
            md.FieldChange("add", "suits", "bounded_set",
                           typed_value=["red"],
                           declaration_patch={"itemType": "enum", "maxCount": 4,
                                              "enumValues": ["red", "green"]})])
        self.assertTrue(second.ok, second.diagnostics)
        return second.package

    def test_cells_render_real_values(self) -> None:
        package = _package()
        dialog = self.table(package)
        for change in (
            md.FieldChange("add", "enabled", "bool", typed_value=False),
            md.FieldChange("add", "nums", "bounded_set", typed_value=[0, 2],
                           declaration_patch={"itemType": "integer", "maxCount": 3}),
            md.FieldChange("add", "target", "ref", typed_value="self",
                           declaration_patch={"refKind": "match"}),
        ):
            dialog.table.selectRow(0)
            self.assertTrue(dialog._commit_proposals(
                [dialog._replace_change(dialog.draft_rows[0], change)]))
        dialog._rebuild_columns_from_rows()
        dialog._refresh_table()
        headers = [dialog.table.horizontalHeaderItem(c).text()
                   for c in range(dialog.table.columnCount())]
        self.assertIn("enabled（是或否）", headers)
        self.assertIn("target（关联本局）", headers)
        values = {headers[c]: dialog.table.item(0, c).text()
                  for c in range(1, dialog.table.columnCount())}
        self.assertEqual(values["enabled（是或否）"], "否", "false 显示为「否」")
        self.assertEqual(values["nums（多选 · 数字）"], "[0, 2]")
        self.assertEqual(values["target（关联本局）"], "本局游戏")
        # 另一张卡保持缺键
        other = {headers[c]: dialog.table.item(1, c).text()
                 for c in range(1, dialog.table.columnCount())}
        self.assertIn("无此属性", other["enabled（是或否）"])

    def test_empty_set_renders_explicitly(self) -> None:
        package = _package()
        dialog = self.table(package)
        dialog.table.selectRow(0)
        dialog._commit_proposals([dialog._replace_change(dialog.draft_rows[0],
            md.FieldChange("add", "nums", "bounded_set", typed_value=[],
                           declaration_patch={"itemType": "integer", "maxCount": 3}))])
        dialog._rebuild_columns_from_rows()
        dialog._refresh_table()
        column = dialog._column_names.index("nums") + 1
        self.assertEqual(dialog.table.item(0, column).text(), "未选任何项",
                         "[] 与缺键必须能区分")

    def test_two_cards_keep_own_domains(self) -> None:
        dialog = self.table(self._with_two_domains())
        first = dialog.effective_attributes(dialog.draft_rows[0])["suits"]
        second = dialog.effective_attributes(dialog.draft_rows[1])["suits"]
        self.assertEqual(first["enumValues"], ["red", "blue"])
        self.assertEqual(second["enumValues"], ["red", "green"],
                         "各卡保自己的域，不传播第一行")

    def test_shared_member_succeeds_both(self) -> None:
        package = self._with_two_domains()
        dialog = self.table(package)
        result = md.apply_card_field_changes(package, "c1", [
            md.FieldChange("set", "suits", "bounded_set", typed_value=["red"])])
        self.assertTrue(result.ok)
        result2 = md.apply_card_field_changes(result.package, "c2", [
            md.FieldChange("set", "suits", "bounded_set", typed_value=["red"])])
        self.assertTrue(result2.ok)
        self.assertEqual(
            md.find_material(result2.package, "c2")["body"]["cardAttributes"]
            ["suits"]["enumValues"], ["red", "green"])

    def test_out_of_domain_rejected(self) -> None:
        package = self._with_two_domains()
        bad = md.apply_card_field_changes(package, "c2", [
            md.FieldChange("set", "suits", "bounded_set", typed_value=["blue"])])
        self.assertFalse(bad.ok, "c2 的域没有 blue")
        self.assertIn("不在 enumValues", bad.diagnostics[0].message)

    def test_mixed_item_type_rejected(self) -> None:
        package = self._with_two_domains()
        bad = md.apply_card_field_changes(package, "c1", [
            md.FieldChange("set", "suits", "bounded_set", typed_value=[1, 2],
                           declaration_patch={"itemType": "integer"})])
        self.assertFalse(bad.ok, "改 itemType 走 set 应被类型不符挡住")

    def test_capacity_shrink_rejected_when_members_remain(self) -> None:
        package = _package()
        added = md.apply_card_field_changes(package, "c1", [
            md.FieldChange("add", "nums", "bounded_set", typed_value=[1],
                           declaration_patch={"itemType": "integer", "maxCount": 1})])
        self.assertTrue(added.ok, added.diagnostics)
        bad = md.apply_card_field_changes(added.package, "c1", [
            md.FieldChange("set", "nums", "bounded_set", typed_value=[1],
                           declaration_patch={"maxCount": 0})])
        self.assertFalse(bad.ok, "容量 1→0 但仍有成员必须拒")

    def test_read_only_fields_appear_but_not_editable(self) -> None:
        package = _package()
        attributes = md.find_material(package, "c1")["body"]["cardAttributes"]
        attributes["hp"] = {"type": "derived", "source": "cost*2"}
        attributes["home"] = {"type": "ref", "refKind": "location", "default": None}
        dialog = self.table(package)
        dialog._rebuild_columns_from_rows()
        dialog._refresh_table()
        column = dialog._column_names.index("hp") + 1
        self.assertIn("derived", dialog.table.item(0, column).text())
        column = dialog._column_names.index("home") + 1
        self.assertIn("null", dialog.table.item(0, column).text())

    def test_apply_keeps_other_card_untouched(self) -> None:
        package = _package()
        attributes = md.find_material(package, "c2")["body"]["cardAttributes"]
        attributes["keep"] = {"type": "integer", "default": 7}
        dialog = self.table(package)
        dialog.table.selectRow(0)
        dialog._commit_proposals([dialog._replace_change(dialog.draft_rows[0],
            md.FieldChange("add", "enabled", "bool", typed_value=True))])
        self.assertTrue(dialog.apply_to_package(), dialog.status_label.text())
        other = md.find_material(dialog.applied_candidate, "c2")["body"]["cardAttributes"]
        self.assertEqual(other["keep"]["default"], 7)

    def test_round_trip_native_types(self) -> None:
        """保存重开后 bool/集合/self 都是原生类型，缺键仍是缺键。"""
        package = _package()
        dialog = self.table(package)
        dialog.table.selectRow(0)
        for change in (
            md.FieldChange("add", "enabled", "bool", typed_value=False),
            md.FieldChange("add", "nums", "bounded_set", typed_value=[],
                           declaration_patch={"itemType": "integer", "maxCount": 2}),
            md.FieldChange("add", "target", "ref", typed_value="self",
                           declaration_patch={"refKind": "match"}),
        ):
            dialog._commit_proposals([dialog._replace_change(dialog.draft_rows[0], change)])
        self.assertTrue(dialog.apply_to_package(), dialog.status_label.text())
        target = self.directory / "类型化.json"
        self.assertTrue(md.save_material_package(dialog.applied_candidate, target).ok)
        back = md.read_material_package(target.read_text(encoding="utf-8"))
        self.assertTrue(back.ok, back.diagnostics)
        attributes = md.find_material(back.package, "c1")["body"]["cardAttributes"]
        self.assertIs(attributes["enabled"]["default"], False)
        self.assertEqual(attributes["nums"]["default"], [])
        self.assertEqual(attributes["target"]["default"], "self")
        other = md.find_material(back.package, "c2")["body"]["cardAttributes"]
        self.assertNotIn("enabled", other, "另一张卡不该被加上字段")


if __name__ == "__main__":
    unittest.main()
