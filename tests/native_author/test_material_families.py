"""M014 资源、骰子、状态标记回归（模型 + 物料窗入口）。

行内验收：**逐类新建、编辑可用专属字段、导出并重开**。
行内明确不在本项：完整库存（E06a）、骰权重与掷骰（E06c）、标记到期（E05c）
—— 本文件**不**断言这些能力存在，也不替它们造字段。
契约事实：1.0.0 `materials[].body` 只有 `{"type": "object"}`，无按类别的字段白名单，
因此"可用专属字段"只能按键合并。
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
from native_author import material_families as mf  # noqa: E402


def empty() -> dict:
    return md.empty_material_package("shop")


class KindValidationTests(unittest.TestCase):
    def test_legal_kinds(self) -> None:
        self.assertEqual(mf.FAMILY_KINDS, ("resource", "die", "marker"))

    def test_illegal_kind_rejected(self) -> None:
        result = mf.edit_family(empty(), "x", "map", {}, operation="create")
        self.assertFalse(result.ok)
        self.assertIn("类别必须是", str(result.diagnostics[0]))

    def test_kind_mismatch_on_update_rejected(self) -> None:
        created = mf.edit_family(empty(), "gold", "resource", {},
                                 operation="create")
        self.assertTrue(created.ok, created.diagnostics)
        result = mf.edit_family(created.package, "gold", "die",
                                {"weight": 1})
        self.assertFalse(result.ok)
        self.assertIn("现在是 resource", str(result.diagnostics[0]))


class CreateTests(unittest.TestCase):
    def test_create_each_kind(self) -> None:
        package = empty()
        for kind, identifier in (("resource", "gold"), ("die", "d6"),
                                 ("marker", "poison")):
            with self.subTest(kind=kind):
                result = mf.edit_family(package, identifier, kind, {},
                                        operation="create")
                self.assertTrue(result.ok, result.diagnostics)
                package = result.package
                body = next(one for one in package["materials"]
                            if one["id"] == identifier)["body"]
                self.assertEqual(body["materialKind"], kind)
        self.assertEqual([one["materialId"] for one in mf.read_families(package)],
                         ["gold", "d6", "poison"])

    def test_create_with_initial_fields(self) -> None:
        result = mf.edit_family(empty(), "gold", "resource",
                                {"note": "初始"}, operation="create")
        self.assertTrue(result.ok, result.diagnostics)
        fields = mf.read_families(result.package, "resource")[0]["fields"]
        self.assertEqual(fields.get("note"), "初始")

    def test_duplicate_id_rejected(self) -> None:
        created = mf.edit_family(empty(), "gold", "resource", {},
                                 operation="create")
        result = mf.edit_family(created.package, "gold", "die", {},
                                operation="create")
        self.assertFalse(result.ok)
        self.assertIn("已存在", str(result.diagnostics[0]))

    def test_material_kind_field_rejected(self) -> None:
        result = mf.edit_family(empty(), "gold", "resource",
                                {"materialKind": "die"}, operation="create")
        self.assertFalse(result.ok)
        self.assertIn("类别声明", str(result.diagnostics[0]))


class ReadTests(unittest.TestCase):
    def setUp(self) -> None:
        package = empty()
        for kind, identifier in (("resource", "gold"), ("die", "d6"),
                                 ("marker", "poison")):
            result = mf.edit_family(package, identifier, kind, {},
                                    operation="create")
            self.assertTrue(result.ok, result.diagnostics)
            package = result.package
        self.package = package

    def test_read_all_lists_three_kinds(self) -> None:
        self.assertEqual([(one["materialId"], one["kind"])
                          for one in mf.read_families(self.package)],
                         [("gold", "resource"), ("d6", "die"),
                          ("poison", "marker")])

    def test_read_filters_by_kind(self) -> None:
        self.assertEqual([one["materialId"]
                          for one in mf.read_families(self.package, "die")],
                         ["d6"])

    def test_read_excludes_cards(self) -> None:
        with_card = md.add_card_material(self.package, "card_a").package
        ids = [one["materialId"] for one in mf.read_families(with_card)]
        self.assertNotIn("card_a", ids, "卡牌不该被当成资源/骰子/标记")


class UpdateTests(unittest.TestCase):
    def setUp(self) -> None:
        created = mf.edit_family(empty(), "gold", "resource",
                                 {"note": "扩展"}, operation="create")
        self.assertTrue(created.ok, created.diagnostics)
        self.package = created.package

    def test_merge_keeps_other_fields(self) -> None:
        result = mf.edit_family(self.package, "gold", "resource",
                                {"amount": 5})
        self.assertTrue(result.ok, result.diagnostics)
        fields = mf.read_families(result.package, "resource")[0]["fields"]
        self.assertEqual(fields.get("amount"), 5)
        self.assertEqual(fields.get("note"), "扩展")

    def test_input_not_mutated(self) -> None:
        before = json.dumps(self.package, sort_keys=True)
        mf.edit_family(self.package, "gold", "resource", {"amount": 9})
        self.assertEqual(json.dumps(self.package, sort_keys=True), before)

    def test_non_family_material_rejected(self) -> None:
        with_card = md.add_card_material(empty(), "card_a").package
        result = mf.edit_family(with_card, "card_a", "resource", {"a": 1})
        self.assertFalse(result.ok)
        self.assertIn("不是资源/骰子/标记定义", str(result.diagnostics[0]))

    def test_empty_fields_without_appearance_rejected(self) -> None:
        result = mf.edit_family(self.package, "gold", "resource", {})
        self.assertFalse(result.ok)
        self.assertIn("没有要修改的字段", str(result.diagnostics[0]))

    def test_unknown_operation_rejected(self) -> None:
        self.assertFalse(mf.edit_family(self.package, "gold", "resource",
                                        {"a": 1}, operation="boom").ok)


class AppearanceTests(unittest.TestCase):
    def setUp(self) -> None:
        created = mf.edit_family(empty(), "d6", "die", {},
                                 operation="create")
        self.assertTrue(created.ok, created.diagnostics)
        formed = md.add_form(created.package, "d6", "box")
        self.assertTrue(formed.ok, formed.diagnostics)
        faced = md.add_face(formed.package, "d6", "box", "front")
        self.assertTrue(faced.ok, faced.diagnostics)
        self.package = faced.package

    def test_appearance_only_update_works(self) -> None:
        result = mf.edit_family(self.package, "d6", "die", None,
                                operation="update",
                                appearance={"formId": "box",
                                            "faceId": "front",
                                            "style": {"text": "骰"}})
        self.assertTrue(result.ok, result.diagnostics)
        face = (result.package["materials"][0]["body"]["appearance"]
                ["forms"][0]["faces"][0])
        self.assertEqual(face["style"]["text"], "骰")


class RoundTripTests(unittest.TestCase):
    def test_three_kinds_survive_export_and_reopen(self) -> None:
        package = empty()
        for kind, identifier, fields in (
                ("resource", "gold", {"amount": 10}),
                ("die", "d6", {"faces": 6}),
                ("marker", "poison", {"note": "剧毒"})):
            result = mf.edit_family(package, identifier, kind, fields,
                                    operation="create")
            self.assertTrue(result.ok, result.diagnostics)
            package = result.package
        directory = Path(tempfile.mkdtemp(prefix="fam_"))
        try:
            target = directory / "家族 工程.json"
            self.assertTrue(md.save_material_package(package, target).ok)
            back = md.read_material_package(target.read_text(encoding="utf-8"))
            self.assertTrue(back.ok, back.diagnostics)
            families = mf.read_families(back.package)
            self.assertEqual([(one["materialId"], one["kind"])
                              for one in families],
                             [("gold", "resource"), ("d6", "die"),
                              ("poison", "marker")])
            self.assertEqual(families[0]["fields"].get("amount"), 10)
            self.assertEqual(families[1]["fields"].get("faces"), 6)
            self.assertEqual(families[2]["fields"].get("note"), "剧毒")
            self.assertEqual(json.dumps(back.package, sort_keys=True),
                             json.dumps(package, sort_keys=True))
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
        self.pick_row: int | None = None
        self.pick_kind: str | None = None
        QMessageBox.question = staticmethod(
            lambda *a, **k: QMessageBox.StandardButton.Discard)
        QInputDialog.getText = staticmethod(
            lambda *a, **k: ((self.texts.pop(0), True) if self.texts
                             else ("", False)))

        def run(dialog):
            # 先按作者意图切换类别，再点选列表行（`QA-NONCARD-ID01` 复现必需）
            if self.pick_kind is not None:
                from PySide6.QtWidgets import QComboBox
                for box in dialog.findChildren(QComboBox):
                    for index in range(box.count()):
                        if box.itemData(index) == self.pick_kind:
                            box.setCurrentIndex(index)
                            break
            if self.pick_row is not None:
                from PySide6.QtWidgets import QListWidget
                for box in dialog.findChildren(QListWidget):
                    if box.count() > self.pick_row:
                        box.setCurrentRow(self.pick_row)
                        break
            for label in self.clicks:
                for button in dialog.findChildren(QPushButton):
                    if button.text() == label:
                        button.click()
                        break
            return 1

        QDialog.exec = run
        self.directory = Path(tempfile.mkdtemp(prefix="famui_"))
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
        source = self.directory / "家族 工程.json"
        self.assertTrue(md.save_material_package(empty(), source).ok)
        return source

    def test_button_visible(self) -> None:
        window = self.open_window()
        texts = [b.text() for b in window.findChildren(QPushButton)]
        self.assertIn("资源/骰子/标记…", texts, "必须是真实可见按钮")
        self.assertIsNotNone(window.family_editor_button.parent())
        self.assertTrue(window.family_editor_button.isVisible())

    def test_no_project_refused(self) -> None:
        window = self.open_window()
        self.assertFalse(window.open_family_editor())
        self.assertIn("先新建或打开", window.status_label.text())

    def test_create_resource_save_and_reopen(self) -> None:
        window = self.open_window()
        source = self._source()
        self.assertTrue(window.open_project(source))
        self.texts = ["gold"]
        self.clicks = ["新建所选类别…"]
        self.assertTrue(window.open_family_editor(), window.status_label.text())
        self.assertEqual([one["materialId"]
                          for one in mf.read_families(window.applied, "resource")],
                         ["gold"])
        self.assertTrue(window.save_project(), window.status_label.text())
        back = md.read_material_package(source.read_text(encoding="utf-8"))
        self.assertTrue(back.ok, back.diagnostics)
        self.assertEqual([one["materialId"]
                          for one in mf.read_families(back.package, "resource")],
                         ["gold"])

    def test_set_field_from_window(self) -> None:
        window = self.open_window()
        source = self.directory / "已有资源.json"
        created = mf.edit_family(empty(), "gold", "resource", {"note": "扩展"},
                                 operation="create")
        self.assertTrue(created.ok, created.diagnostics)
        self.assertTrue(md.save_material_package(created.package, source).ok)
        self.assertTrue(window.open_project(source))
        self.texts = ["amount", "7"]
        self.clicks = ["编辑属性…"]
        self.assertTrue(window.open_family_editor(), window.status_label.text())
        fields = mf.read_families(window.applied, "resource")[0]["fields"]
        self.assertEqual(fields.get("amount"), 7, "数字按 JSON 解析成整数")
        self.assertEqual(fields.get("note"), "扩展", "原有字段保留")

    def test_selecting_prefixed_id_edits_only_that_definition(self) -> None:
        """`QA-NONCARD-ID01`：C 的原例 `标` / `标：一`（状态标记类别）。"""
        window = self.open_window()
        package = empty()
        for name in ("标", "标：一"):
            made = mf.edit_family(package, name, "marker", {"note": "扩展"},
                                  operation="create")
            self.assertTrue(made.ok, made.diagnostics)
            package = made.package
        source = self.directory / "同前缀标记.json"
        self.assertTrue(md.save_material_package(package, source).ok)
        self.assertTrue(window.open_project(source))
        self.texts = ["label", '"新增辨识"']
        self.clicks = ["编辑属性…"]
        self.pick_kind = "marker"               # 先切到状态标记类别
        self.pick_row = 1                       # 作者点的是 `标：一`
        self.assertTrue(window.open_family_editor(), window.status_label.text())
        fields = {one["materialId"]: one["fields"]
                  for one in mf.read_families(window.applied, "marker")}
        self.assertEqual(fields["标"].get("label"), None, "短 ID 不得被写入")
        self.assertEqual(fields["标：一"].get("label"), "新增辨识")
        self.assertTrue(window.save_project(), window.status_label.text())
        back = md.read_material_package(source.read_text(encoding="utf-8"))
        self.assertTrue(back.ok, back.diagnostics)
        saved = {one["materialId"]: one["fields"]
                 for one in mf.read_families(back.package, "marker")}
        self.assertEqual(saved["标：一"].get("label"), "新增辨识", "重开后归属正确")

    def test_unapplied_input_blocks_family_editor(self) -> None:
        window = self.open_window()
        source = self._source()
        self.assertTrue(window.open_project(source))
        edit = window.integer_edits.get("cost")
        if edit is not None:
            edit.setText("99")
            self.application.processEvents()
        self.assertFalse(window.open_family_editor())


if __name__ == "__main__":
    unittest.main()
