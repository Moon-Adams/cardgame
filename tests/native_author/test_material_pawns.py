"""M012 棋子定义回归（模型 + 物料窗棋子页）。

行内验收：由空物料文件**新建、编辑、导出并重开**棋子；**ID 和原有扩展字段保留**；
定义模板与位置中的实例可分别取值（真实建局在 M016、逐步移动在 M020，不在本项）。
外观只复用该种类已支持的**命名面机制**，不另造外观模型。
"""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "python"))

from PySide6.QtWidgets import QPushButton  # noqa: E402
from native_author import material_document as md  # noqa: E402
from native_author import material_pawns as mp  # noqa: E402


def empty() -> dict:
    return md.empty_material_package("shop")


class ReadTests(unittest.TestCase):
    def test_read_lists_only_pawns(self) -> None:
        package = md.add_card_material(empty(), "card_a").package
        created = mp.edit_pawn(package, "pawnA", {"movement": 2},
                               operation="create")
        self.assertTrue(created.ok, created.diagnostics)
        self.assertEqual([one["materialId"] for one in mp.read_pawns(created.package)],
                         ["pawnA"], "卡牌不该被当成棋子")

    def test_read_keeps_extension_fields(self) -> None:
        created = mp.edit_pawn(empty(), "pawnA",
                               {"movement": 2, "note": "扩展"},
                               operation="create")
        self.assertTrue(created.ok, created.diagnostics)
        fields = mp.read_pawns(created.package)[0]["fields"]
        self.assertEqual(fields.get("movement"), 2)
        self.assertEqual(fields.get("note"), "扩展")

    def test_empty_package_has_no_pawns(self) -> None:
        self.assertEqual(mp.read_pawns(empty()), [])


class CreateTests(unittest.TestCase):
    def test_create_from_empty_file(self) -> None:
        result = mp.edit_pawn(empty(), "pawnA", {"movement": 2},
                              operation="create")
        self.assertTrue(result.ok, result.diagnostics)
        body = result.package["materials"][0]["body"]
        self.assertEqual(body["materialKind"], "pawn",
                         "类别靠 body.materialKind 声明")
        self.assertEqual(result.package["materials"][0]["kind"], "material")

    def test_create_blank_id_rejected(self) -> None:
        self.assertFalse(mp.edit_pawn(empty(), "  ", {}, operation="create").ok)

    def test_create_existing_id_rejected(self) -> None:
        with_card = md.add_card_material(empty(), "card_a").package
        self.assertFalse(
            mp.edit_pawn(with_card, "card_a", {}, operation="create").ok)

    def test_create_rejects_material_kind_field(self) -> None:
        result = mp.edit_pawn(empty(), "pawnA", {"materialKind": "die"},
                              operation="create")
        self.assertFalse(result.ok)
        self.assertIn("类别声明", str(result.diagnostics[0]))


class UpdateTests(unittest.TestCase):
    def setUp(self) -> None:
        created = mp.edit_pawn(empty(), "pawnA",
                               {"movement": 2, "note": "扩展"},
                               operation="create")
        self.assertTrue(created.ok, created.diagnostics)
        self.package = created.package

    def test_merge_keeps_other_fields(self) -> None:
        result = mp.edit_pawn(self.package, "pawnA", {"movement": 3})
        self.assertTrue(result.ok, result.diagnostics)
        fields = mp.read_pawns(result.package)[0]["fields"]
        self.assertEqual(fields.get("movement"), 3)
        self.assertEqual(fields.get("note"), "扩展", "没动的扩展字段必须保留")

    def test_input_not_mutated(self) -> None:
        before = json.dumps(self.package, sort_keys=True)
        mp.edit_pawn(self.package, "pawnA", {"movement": 9})
        self.assertEqual(json.dumps(self.package, sort_keys=True), before)

    def test_material_kind_cannot_be_changed(self) -> None:
        result = mp.edit_pawn(self.package, "pawnA", {"materialKind": "die"})
        self.assertFalse(result.ok)
        self.assertIn("类别声明", str(result.diagnostics[0]))

    def test_empty_fields_without_appearance_rejected(self) -> None:
        result = mp.edit_pawn(self.package, "pawnA", {}, operation="update")
        self.assertFalse(result.ok)
        self.assertIn("没有要修改的字段", str(result.diagnostics[0]))

    def test_non_pawn_material_rejected(self) -> None:
        with_card = md.add_card_material(empty(), "card_a").package
        result = mp.edit_pawn(with_card, "card_a", {"movement": 1})
        self.assertFalse(result.ok)
        self.assertIn("不是棋子定义", str(result.diagnostics[0]))

    def test_missing_material_rejected(self) -> None:
        self.assertFalse(mp.edit_pawn(self.package, "nope", {"a": 1}).ok)

    def test_unknown_operation_rejected(self) -> None:
        self.assertFalse(
            mp.edit_pawn(self.package, "pawnA", {"a": 1}, operation="explode").ok)

    def test_fields_must_be_object(self) -> None:
        self.assertFalse(
            mp.edit_pawn(self.package, "pawnA", ["a"], operation="update").ok)


class AppearanceTests(unittest.TestCase):
    """外观只走命名面机制（formId/faceId + 六字段样式）。"""

    def setUp(self) -> None:
        created = mp.edit_pawn(empty(), "pawnA", {"movement": 2},
                               operation="create")
        self.assertTrue(created.ok, created.diagnostics)
        formed = md.add_form(created.package, "pawnA", "stand")
        self.assertTrue(formed.ok, formed.diagnostics)
        faced = md.add_face(formed.package, "pawnA", "stand", "front")
        self.assertTrue(faced.ok, faced.diagnostics)
        self.package = faced.package

    def test_appearance_only_update_works(self) -> None:
        """只改外观、不给字段，必须成功（不能因"没有字段"被拒）。"""
        result = mp.edit_pawn(self.package, "pawnA", None,
                              {"formId": "stand", "faceId": "front",
                               "style": {"text": "棋子"}}, operation="update")
        self.assertTrue(result.ok, result.diagnostics)
        face = (result.package["materials"][0]["body"]["appearance"]
                ["forms"][0]["faces"][0])
        self.assertEqual(face["style"]["text"], "棋子")
        fields = mp.read_pawns(result.package)[0]["fields"]
        self.assertEqual(fields.get("movement"), 2, "改外观不许丢字段")

    def test_appearance_needs_form_and_face(self) -> None:
        result = mp.edit_pawn(self.package, "pawnA", None,
                              {"faceId": "front", "style": {"text": "x"}})
        self.assertFalse(result.ok)
        self.assertIn("formId", str(result.diagnostics[0]))

    def test_appearance_unknown_face_rejected(self) -> None:
        result = mp.edit_pawn(self.package, "pawnA", None,
                              {"formId": "nope", "faceId": "front",
                               "style": {"text": "x"}})
        self.assertFalse(result.ok)


class RoundTripTests(unittest.TestCase):
    def test_create_edit_export_reopen(self) -> None:
        created = mp.edit_pawn(empty(), "pawnA", {"movement": 2},
                               operation="create")
        self.assertTrue(created.ok, created.diagnostics)
        edited = mp.edit_pawn(created.package, "pawnA", {"note": "扩展"})
        self.assertTrue(edited.ok, edited.diagnostics)
        directory = Path(tempfile.mkdtemp(prefix="pawn_"))
        try:
            target = directory / "棋子 工程.json"
            self.assertTrue(md.save_material_package(edited.package, target).ok)
            # read_material_package 接 JSON 文本，不是路径
            back = md.read_material_package(target.read_text(encoding="utf-8"))
            self.assertTrue(back.ok, back.diagnostics)
            pawns = mp.read_pawns(back.package)
            self.assertEqual(pawns[0]["materialId"], "pawnA", "ID 必须保留")
            self.assertEqual(pawns[0]["fields"].get("movement"), 2)
            self.assertEqual(pawns[0]["fields"].get("note"), "扩展")
            self.assertEqual(json.dumps(back.package, sort_keys=True),
                             json.dumps(edited.package, sort_keys=True))
        finally:
            shutil.rmtree(directory, ignore_errors=True)


class _QtWindowCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        from PySide6.QtWidgets import QDialog, QInputDialog, QMessageBox
        self._exec = QDialog.exec
        self._get_text = QInputDialog.getText
        self._question = QMessageBox.question
        self.texts: list[str] = []
        self.clicks: list[str] = []
        QMessageBox.question = staticmethod(
            lambda *a, **k: QMessageBox.StandardButton.Discard)
        # QInputDialog.getText 返回 (文本, 是否确定)
        QInputDialog.getText = staticmethod(
            lambda *a, **k: ((self.texts.pop(0), True) if self.texts
                             else ("", False)))

        def run(dialog):
            for label in self.clicks:
                for button in dialog.findChildren(QPushButton):
                    if button.text() == label:
                        button.click()
                        break
            return 1

        QDialog.exec = run
        self.directory = Path(tempfile.mkdtemp(prefix="pawnui_"))
        self.windows = []

    def tearDown(self) -> None:
        from PySide6.QtWidgets import QDialog, QInputDialog, QMessageBox
        for window in self.windows:
            try:
                window._unsaved_changes = False
                window._discard_confirmed = True
                window.close()
            except Exception:
                pass
        QDialog.exec = self._exec
        QInputDialog.getText = self._get_text
        QMessageBox.question = self._question
        shutil.rmtree(self.directory, ignore_errors=True)

    def open_window(self):
        from native_author.material_window import MaterialWindow
        window = MaterialWindow()
        self.windows.append(window)
        window.show()
        self.application.processEvents()
        return window

    def _source(self) -> Path:
        source = self.directory / "棋子 工程.json"
        self.assertTrue(md.save_material_package(empty(), source).ok)
        return source

    def test_button_visible(self) -> None:
        window = self.open_window()
        texts = [b.text() for b in window.findChildren(QPushButton)]
        self.assertIn("棋子定义…", texts, "必须是真实可见按钮")
        self.assertIsNotNone(window.pawn_editor_button.parent())
        self.assertTrue(window.pawn_editor_button.isVisible())

    def test_no_project_refused(self) -> None:
        window = self.open_window()
        self.assertFalse(window.open_pawn_editor())
        self.assertIn("先新建或打开", window.status_label.text())

    def test_create_pawn_save_and_reopen(self) -> None:
        window = self.open_window()
        source = self._source()
        self.assertTrue(window.open_project(source))
        self.texts = ["pawnA"]
        self.clicks = ["新建棋子…"]
        self.assertTrue(window.open_pawn_editor(), window.status_label.text())
        self.assertEqual([one["materialId"] for one in mp.read_pawns(window.applied)],
                         ["pawnA"])
        self.assertTrue(window._unsaved_changes)
        self.assertTrue(window.save_project(), window.status_label.text())
        back = md.read_material_package(source.read_text(encoding="utf-8"))
        self.assertTrue(back.ok, back.diagnostics)
        self.assertEqual([one["materialId"] for one in mp.read_pawns(back.package)],
                         ["pawnA"])

    def test_add_field_from_window(self) -> None:
        window = self.open_window()
        source = self.directory / "已有棋子.json"
        created = mp.edit_pawn(empty(), "pawnA", {"movement": 2},
                               operation="create")
        self.assertTrue(created.ok, created.diagnostics)
        self.assertTrue(md.save_material_package(created.package, source).ok)
        self.assertTrue(window.open_project(source))
        self.texts = ["note", '"扩展"']
        self.clicks = ["编辑属性…"]
        self.assertTrue(window.open_pawn_editor(), window.status_label.text())
        fields = mp.read_pawns(window.applied)[0]["fields"]
        self.assertEqual(fields.get("note"), "扩展", "JSON 文本按键解析成字符串")
        self.assertEqual(fields.get("movement"), 2, "原有字段保留")

    def test_bad_field_rejected_and_not_adopted(self) -> None:
        window = self.open_window()
        source = self.directory / "坏字段.json"
        created = mp.edit_pawn(empty(), "pawnA", {}, operation="create")
        self.assertTrue(md.save_material_package(created.package, source).ok)
        self.assertTrue(window.open_project(source))
        self.texts = ["materialKind", '"die"']
        self.clicks = ["编辑属性…"]
        self.assertFalse(window.open_pawn_editor())
        self.assertIn("未做改动", window.status_label.text())
        self.assertEqual(mp.read_pawns(window.applied)[0]["fields"], {},
                         "被拒的改动不许采用")

    def test_unapplied_input_blocks_pawn_editor(self) -> None:
        window = self.open_window()
        source = self._source()
        self.assertTrue(window.open_project(source))
        edit = window.integer_edits.get("cost")
        if edit is not None:
            edit.setText("99")
            self.application.processEvents()
        self.assertFalse(window.open_pawn_editor())

    def _field_of(self, raw: str) -> object:
        """在棋子页把一个字段设为 `raw`，返回采用值。"""
        window = self.open_window()
        source = self.directory / f"字段_{abs(hash(raw))}.json"
        created = mp.edit_pawn(empty(), "pawnA", {}, operation="create")
        self.assertTrue(created.ok, created.diagnostics)
        self.assertTrue(md.save_material_package(created.package, source).ok)
        self.assertTrue(window.open_project(source))
        self.texts = ["notation", raw]
        self.clicks = ["编辑属性…"]
        self.assertTrue(window.open_pawn_editor(), window.status_label.text())
        return mp.read_pawns(window.applied)[0]["fields"].get("notation")

    def test_nan_text_saved_as_string(self) -> None:
        """`QA-M012-JSON01`：无引号 NaN 是作者文字，不是小数。"""
        self.assertEqual(self._field_of("NaN"), "NaN")

    def test_infinity_text_saved_as_string(self) -> None:
        self.assertEqual(self._field_of("Infinity"), "Infinity")

    def test_legal_json_keeps_its_type(self) -> None:
        self.assertIsNone(self._field_of("null"))
        self.assertIs(self._field_of("true"), True)
        self.assertEqual(self._field_of("2"), 2)


if __name__ == "__main__":
    unittest.main()
