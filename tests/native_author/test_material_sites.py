"""M013 旗帜与设施定义回归（模型 + 物料窗设施页）。

行内验收：**新建旗帜和设施、分别编辑本版可用字段，重开与导出保值**。
契约事实：1.0.0 的 `materials[].body` 只声明 `{"type": "object"}`，
网页端也只要求 `body.materialKind` 与引用 refKind 相等 —— **没有按类别的字段白名单**，
所以"本版可用字段"只能按键合并实现，不得发明子类别字段。
真实设施升级/替换转 E06c，不在本项。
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
from native_author import material_sites as ms  # noqa: E402


def empty() -> dict:
    return md.empty_material_package("shop")


class ReadTests(unittest.TestCase):
    def test_read_lists_only_site_pieces(self) -> None:
        package = md.add_card_material(empty(), "card_a").package
        created = ms.edit_site(package, "flagA", {"kind": "flag"},
                               operation="create")
        self.assertTrue(created.ok, created.diagnostics)
        self.assertEqual([one["materialId"] for one in ms.read_sites(created.package)],
                         ["flagA"], "卡牌不该被当成设施")

    def test_read_keeps_extension_fields(self) -> None:
        created = ms.edit_site(empty(), "flagA",
                               {"kind": "flag", "note": "扩展"},
                               operation="create")
        self.assertTrue(created.ok, created.diagnostics)
        fields = ms.read_sites(created.package)[0]["fields"]
        self.assertEqual(fields.get("kind"), "flag")
        self.assertEqual(fields.get("note"), "扩展")

    def test_empty_package_has_no_sites(self) -> None:
        self.assertEqual(ms.read_sites(empty()), [])


class CreateTests(unittest.TestCase):
    def test_create_flag(self) -> None:
        result = ms.edit_site(empty(), "flagA", {"kind": "flag"},
                              operation="create")
        self.assertTrue(result.ok, result.diagnostics)
        body = result.package["materials"][0]["body"]
        self.assertEqual(body["materialKind"], "site_piece")
        self.assertEqual(body["kind"], "flag", "用途字段由作者自己给，工具不发明")

    def test_create_facility(self) -> None:
        result = ms.edit_site(empty(), "depotA", {"kind": "facility"},
                              operation="create")
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(result.package["materials"][0]["body"]["kind"], "facility")

    def test_two_sites_coexist(self) -> None:
        flag = ms.edit_site(empty(), "flagA", {"kind": "flag"},
                            operation="create")
        self.assertTrue(flag.ok, flag.diagnostics)
        depot = ms.edit_site(flag.package, "depotA", {"kind": "facility"},
                             operation="create")
        self.assertTrue(depot.ok, depot.diagnostics)
        self.assertEqual([one["materialId"] for one in ms.read_sites(depot.package)],
                         ["flagA", "depotA"])

    def test_blank_id_rejected(self) -> None:
        self.assertFalse(ms.edit_site(empty(), " ", {}, operation="create").ok)

    def test_existing_id_rejected(self) -> None:
        with_card = md.add_card_material(empty(), "card_a").package
        self.assertFalse(
            ms.edit_site(with_card, "card_a", {}, operation="create").ok)

    def test_material_kind_field_rejected(self) -> None:
        result = ms.edit_site(empty(), "flagA", {"materialKind": "pawn"},
                              operation="create")
        self.assertFalse(result.ok)
        self.assertIn("类别声明", str(result.diagnostics[0]))


class UpdateTests(unittest.TestCase):
    def setUp(self) -> None:
        created = ms.edit_site(empty(), "flagA",
                               {"kind": "flag", "note": "扩展"},
                               operation="create")
        self.assertTrue(created.ok, created.diagnostics)
        self.package = created.package

    def test_merge_keeps_other_fields(self) -> None:
        result = ms.edit_site(self.package, "flagA", {"kind": "flag_v2"})
        self.assertTrue(result.ok, result.diagnostics)
        fields = ms.read_sites(result.package)[0]["fields"]
        self.assertEqual(fields.get("kind"), "flag_v2")
        self.assertEqual(fields.get("note"), "扩展", "没动的扩展字段必须保留")

    def test_input_not_mutated(self) -> None:
        before = json.dumps(self.package, sort_keys=True)
        ms.edit_site(self.package, "flagA", {"kind": "x"})
        self.assertEqual(json.dumps(self.package, sort_keys=True), before)

    def test_material_kind_cannot_change(self) -> None:
        result = ms.edit_site(self.package, "flagA", {"materialKind": "pawn"})
        self.assertFalse(result.ok)
        self.assertIn("类别声明", str(result.diagnostics[0]))

    def test_empty_fields_without_appearance_rejected(self) -> None:
        result = ms.edit_site(self.package, "flagA", {}, operation="update")
        self.assertFalse(result.ok)
        self.assertIn("没有要修改的字段", str(result.diagnostics[0]))

    def test_non_site_material_rejected(self) -> None:
        with_card = md.add_card_material(empty(), "card_a").package
        result = ms.edit_site(with_card, "card_a", {"kind": "x"})
        self.assertFalse(result.ok)
        self.assertIn("不是旗帜/设施定义", str(result.diagnostics[0]))

    def test_missing_material_rejected(self) -> None:
        self.assertFalse(ms.edit_site(self.package, "nope", {"a": 1}).ok)

    def test_unknown_operation_rejected(self) -> None:
        self.assertFalse(
            ms.edit_site(self.package, "flagA", {"a": 1}, operation="boom").ok)


class AppearanceTests(unittest.TestCase):
    def setUp(self) -> None:
        created = ms.edit_site(empty(), "flagA", {"kind": "flag"},
                               operation="create")
        self.assertTrue(created.ok, created.diagnostics)
        formed = md.add_form(created.package, "flagA", "pole")
        self.assertTrue(formed.ok, formed.diagnostics)
        faced = md.add_face(formed.package, "flagA", "pole", "front")
        self.assertTrue(faced.ok, faced.diagnostics)
        self.package = faced.package

    def test_appearance_only_update_works(self) -> None:
        result = ms.edit_site(self.package, "flagA", None,
                              {"formId": "pole", "faceId": "front",
                               "style": {"text": "旗"}}, operation="update")
        self.assertTrue(result.ok, result.diagnostics)
        face = (result.package["materials"][0]["body"]["appearance"]
                ["forms"][0]["faces"][0])
        self.assertEqual(face["style"]["text"], "旗")
        self.assertEqual(ms.read_sites(result.package)[0]["fields"].get("kind"),
                         "flag", "改外观不许丢字段")

    def test_appearance_needs_form(self) -> None:
        result = ms.edit_site(self.package, "flagA", None,
                              {"faceId": "front", "style": {"text": "x"}})
        self.assertFalse(result.ok)
        self.assertIn("formId", str(result.diagnostics[0]))


class RoundTripTests(unittest.TestCase):
    def test_flag_and_facility_survive_export_and_reopen(self) -> None:
        flag = ms.edit_site(empty(), "flagA", {"kind": "flag", "size": 2},
                            operation="create")
        self.assertTrue(flag.ok, flag.diagnostics)
        depot = ms.edit_site(flag.package, "depotA",
                             {"kind": "facility", "capacity": 3},
                             operation="create")
        self.assertTrue(depot.ok, depot.diagnostics)
        directory = Path(tempfile.mkdtemp(prefix="site_"))
        try:
            target = directory / "设施 工程.json"
            self.assertTrue(md.save_material_package(depot.package, target).ok)
            back = md.read_material_package(target.read_text(encoding="utf-8"))
            self.assertTrue(back.ok, back.diagnostics)
            sites = ms.read_sites(back.package)
            self.assertEqual([one["materialId"] for one in sites],
                             ["flagA", "depotA"])
            self.assertEqual(sites[0]["fields"].get("size"), 2)
            self.assertEqual(sites[1]["fields"].get("capacity"), 3)
            self.assertEqual(json.dumps(back.package, sort_keys=True),
                             json.dumps(depot.package, sort_keys=True))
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
        QMessageBox.question = staticmethod(
            lambda *a, **k: QMessageBox.StandardButton.Discard)
        QInputDialog.getText = staticmethod(
            lambda *a, **k: ((self.texts.pop(0), True) if self.texts
                             else ("", False)))

        def run(dialog):
            # 先按作者意图点选列表行（`QA-NONCARD-ID01` 的复现必需）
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
        self.directory = Path(tempfile.mkdtemp(prefix="siteui_"))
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
        source = self.directory / "设施 工程.json"
        self.assertTrue(md.save_material_package(empty(), source).ok)
        return source

    def test_button_visible(self) -> None:
        window = self.open_window()
        texts = [b.text() for b in window.findChildren(QPushButton)]
        self.assertIn("旗帜/设施定义…", texts, "必须是真实可见按钮")
        self.assertIsNotNone(window.site_editor_button.parent())
        self.assertTrue(window.site_editor_button.isVisible())

    def test_no_project_refused(self) -> None:
        window = self.open_window()
        self.assertFalse(window.open_site_editor())
        self.assertIn("先新建或打开", window.status_label.text())

    def test_create_flag_save_and_reopen(self) -> None:
        window = self.open_window()
        source = self._source()
        self.assertTrue(window.open_project(source))
        self.texts = ["flagA"]
        self.clicks = ["新建旗帜/设施…"]
        self.assertTrue(window.open_site_editor(), window.status_label.text())
        self.assertEqual([one["materialId"] for one in ms.read_sites(window.applied)],
                         ["flagA"])
        self.assertTrue(window.save_project(), window.status_label.text())
        back = md.read_material_package(source.read_text(encoding="utf-8"))
        self.assertTrue(back.ok, back.diagnostics)
        self.assertEqual([one["materialId"] for one in ms.read_sites(back.package)],
                         ["flagA"])

    def test_set_field_from_window(self) -> None:
        window = self.open_window()
        source = self._source()
        self.assertTrue(window.open_project(source))
        created = ms.edit_site(empty(), "flagA", {"kind": "flag"},
                               operation="create")
        self.assertTrue(md.save_material_package(created.package, source).ok)
        self.assertTrue(window.open_project(source))
        self.texts = ["capacity", "3"]
        self.clicks = ["编辑属性…"]
        self.assertTrue(window.open_site_editor(), window.status_label.text())
        fields = ms.read_sites(window.applied)[0]["fields"]
        self.assertEqual(fields.get("capacity"), 3, "数字要按 JSON 解析成整数")
        self.assertEqual(fields.get("kind"), "flag", "原有字段保留")

    def test_selecting_prefixed_id_edits_only_that_definition(self) -> None:
        """`QA-NONCARD-ID01`：C 的原例 `旗` / `旗：一`。"""
        window = self.open_window()
        package = empty()
        for name in ("旗", "旗：一"):
            made = ms.edit_site(package, name, {"kind": "flag"},
                                operation="create")
            self.assertTrue(made.ok, made.diagnostics)
            package = made.package
        source = self.directory / "同前缀设施.json"
        self.assertTrue(md.save_material_package(package, source).ok)
        self.assertTrue(window.open_project(source))
        self.texts = ["label", '"新增辨识"']
        self.clicks = ["编辑属性…"]
        self.pick_row = 1                       # 作者点的是 `旗：一`
        self.assertTrue(window.open_site_editor(), window.status_label.text())
        fields = {one["materialId"]: one["fields"]
                  for one in ms.read_sites(window.applied)}
        self.assertEqual(fields["旗"].get("label"), None,
                         "短 ID 不得被写入（这是 v1 的错位）")
        self.assertEqual(fields["旗：一"].get("label"), "新增辨识",
                         "被点选的长 ID 才得值")
        self.assertTrue(window.save_project(), window.status_label.text())
        back = md.read_material_package(source.read_text(encoding="utf-8"))
        self.assertTrue(back.ok, back.diagnostics)
        saved = {one["materialId"]: one["fields"]
                 for one in ms.read_sites(back.package)}
        self.assertEqual(saved["旗：一"].get("label"), "新增辨识", "重开后归属仍正确")
        self.assertEqual(saved["旗"].get("label"), None)

    def test_unapplied_input_blocks_site_editor(self) -> None:
        window = self.open_window()
        source = self._source()
        self.assertTrue(window.open_project(source))
        edit = window.integer_edits.get("cost")
        if edit is not None:
            edit.setText("99")
            self.application.processEvents()
        self.assertFalse(window.open_site_editor())


if __name__ == "__main__":
    unittest.main()
