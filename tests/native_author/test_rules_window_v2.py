"""C358 返修回归：视图残留/键名/自由属性（VIEW01）、错误输入（READ01）、禁用占位（PLACEHOLDER01）。

`EC-NEXT-N2B-RULES-WINDOW / 2026-12-06-v2` 细则第 1—3 条。

- **VIEW01**：切工程/空槽时图片、备注、依赖提示、树**全部**清干净（不留旧图旧文）；
  形态/面按契约键 **`formId`/`faceId`** 显示（不是 `id`）；
  **自由 JSON** 属性（如 `{"label":"Ace","points":3}`）必须只读展示且不中断刷新。
- **READ01**：非 UTF-8 文件、超大整数都由文件入口转成**具名诊断**并保旧，
  不许把 `UnicodeDecodeError`/`ValueError` 抛进 Qt 槽。
- **PLACEHOLDER01**：「更新物料快照…」「试玩…」**具名禁用**占位存在。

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
from native_author import rules_document as rd  # noqa: E402

TINY_PNG = ROOT / "reports" / "deepseek" / "native-n1" / "samples" / "tiny-valid.png"


def _package_with_image() -> dict:
    package = md.empty_material_package("qa_card")
    package = md.add_card_material(package, "qa_card").package
    package = md.add_form(package, "qa_card", "front").package
    package = md.add_face(package, "qa_card", "front", "default").package
    added = md.import_image(package, "lighthouse", TINY_PNG,
                            package_path="assets/lh.png")
    assert added.ok, added.diagnostics
    styled = md.set_face_style(added.package, "qa_card", "front", "default",
                               {"text": "牌面", "imageAssetId": "lighthouse"})
    assert styled.ok, styled.diagnostics
    return styled.package


def _free_attribute_project() -> dict:
    """一个 `cardAttributes` 是**自由 JSON** 的合法工程。"""
    package = md.empty_material_package("free_body")
    package = md.add_card_material(package, "card_x").package
    snapshot = rd.build_snapshot(package)
    snapshot["materials"][0]["body"]["cardAttributes"] = {"label": "Ace",
                                                         "points": 3}
    probe = {
        "format": "cardgame-material-package", "formatVersion": "1.0.0",
        "packageId": snapshot["packageId"], "revision": snapshot["revision"],
        "materials": snapshot["materials"], "assets": snapshot["assets"],
        "files": snapshot["files"], "dependencies": snapshot["dependencies"],
    }
    snapshot["contentDigest"] = md.identity_of(probe)
    project = rd.new_rules_project()
    project["materialImports"] = [snapshot]
    return project


class _QtCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        from PySide6.QtWidgets import QMessageBox
        self._question = QMessageBox.question
        QMessageBox.question = staticmethod(
            lambda *a, **k: QMessageBox.StandardButton.Discard)
        self.directory = Path(tempfile.mkdtemp(prefix="c358_"))
        self.windows = []

    def tearDown(self) -> None:
        from PySide6.QtWidgets import QMessageBox
        QMessageBox.question = self._question
        for window in self.windows:
            try:
                window._unsaved_changes = False
                window._discard_confirmed = True
                window.close()
            except Exception:
                pass
        shutil.rmtree(self.directory, ignore_errors=True)

    def make_window(self):
        from native_author.rules_window import RulesWindow
        window = RulesWindow()
        self.windows.append(window)
        window.show()
        self.application.processEvents()
        return window


class ViewResidueTests(_QtCase):
    """VIEW01 原例1：切工程/空槽不许留旧图、旧备注、旧依赖提示。"""

    def test_new_project_clears_image_and_notes(self) -> None:
        window = self.make_window()
        window.new_project()
        self.assertTrue(window.import_material_text(
            json.dumps(_package_with_image(), ensure_ascii=False)))
        self.application.processEvents()
        pixmap = window.image_label.pixmap()
        self.assertFalse(pixmap is None or pixmap.isNull(), "先要有图")
        self.assertIn("lighthouse", window.image_note.text())

        window.new_button.click()
        self.application.processEvents()
        after = window.image_label.pixmap()
        self.assertTrue(after is None or after.isNull(), "新建后不能还挂着旧图")
        self.assertEqual(window.image_note.text(), "", "旧素材备注要清")
        self.assertIn("检查开局", window.note_label.text(), "依赖提示要回默认")
        self.assertEqual(window.slot_list.count(), 0)
        self.assertEqual(window.material_list.count(), 0)
        self.assertEqual(window.detail_tree.topLevelItemCount(), 0)

    def test_switching_to_project_without_snapshot_clears_view(self) -> None:
        window = self.make_window()
        window.new_project()
        window.import_material_text(json.dumps(_package_with_image(),
                                               ensure_ascii=False))
        self.application.processEvents()
        # 打开一个没有快照的工程
        empty = self.directory / "空.json"
        self.assertTrue(rd.save_rules_project(rd.new_rules_project(), empty).ok)
        window._unsaved_changes = False
        self.assertTrue(window.open_project(empty))
        self.application.processEvents()
        pixmap = window.image_label.pixmap()
        self.assertTrue(pixmap is None or pixmap.isNull())
        self.assertEqual(window.image_note.text(), "")

    def test_dependency_hint_resets_after_new(self) -> None:
        window = self.make_window()
        project = rd.new_rules_project()
        package = md.empty_material_package("dep_shop")
        package["dependencies"]["methods"] = ["legacy_method"]
        snapshot = rd.build_snapshot(package)
        project["materialImports"] = [snapshot]
        path = self.directory / "带依赖.json"
        self.assertTrue(rd.save_rules_project(project, path).ok)
        self.assertTrue(window.open_project(path))
        self.application.processEvents()
        self.assertIn("依赖", window.note_label.text())
        window.new_button.click()
        self.application.processEvents()
        self.assertNotIn("尚未解析", window.note_label.text())


class FormFaceKeyTests(_QtCase):
    """VIEW01 原例2：形态/面用契约键 formId/faceId。"""

    def test_form_and_face_show_real_ids_not_none(self) -> None:
        window = self.make_window()
        window.new_project()
        window.import_material_text(json.dumps(_package_with_image(),
                                               ensure_ascii=False))
        self.application.processEvents()
        tree = window.detail_tree
        appearance = None
        for index in range(tree.topLevelItemCount()):
            if tree.topLevelItem(index).text(0) == "外观":
                appearance = tree.topLevelItem(index)
        self.assertIsNotNone(appearance, "要列出 appearance.forms")
        form_item = appearance.child(0)
        self.assertEqual(form_item.text(0), "front", "必须读 formId")
        self.assertNotEqual(form_item.text(0), "None")
        self.assertGreaterEqual(form_item.childCount(), 1)
        face_item = form_item.child(0)
        self.assertEqual(face_item.text(0), "default", "必须读 faceId")
        self.assertNotEqual(face_item.text(0), "None")


class FreeAttributeTests(_QtCase):
    """VIEW01 原例3：自由 JSON 属性只读展示，不许中断刷新。"""

    def test_free_attributes_render_readonly(self) -> None:
        window = self.make_window()
        path = self.directory / "legal-free.json"
        path.write_text(json.dumps(_free_attribute_project(), ensure_ascii=False),
                        encoding="utf-8")
        self.assertTrue(window.open_project(path), window.status_label.text())
        self.application.processEvents()
        self.assertEqual(window.applied["materialImports"][0]["packageId"],
                         "free_body")
        tree = window.detail_tree
        self.assertGreater(tree.topLevelItemCount(), 0, "刷新不能中断")
        attributes = None
        for index in range(tree.topLevelItemCount()):
            if tree.topLevelItem(index).text(0) == "卡牌属性":
                attributes = tree.topLevelItem(index)
        self.assertIsNotNone(attributes)
        rendered = {attributes.child(i).text(0): attributes.child(i).text(1)
                    for i in range(attributes.childCount())}
        self.assertEqual(set(rendered), {"label", "points"})
        self.assertIn("Ace", rendered["label"], "原内容要保留")
        self.assertIn("3", rendered["points"])
        self.assertTrue(window.raw_view.toPlainText().strip(), "原始 JSON 要有内容")

    def test_free_project_passes_formal_validation(self) -> None:
        """自由属性不是无效夹具：正式校验必须接受。"""
        project = _free_attribute_project()
        self.assertEqual(rd.validate_rules_project(project), [])


class BadInputTests(_QtCase):
    """READ01：错误输入要具名拒且保旧，不许抛异常。"""

    def test_non_utf8_file_rejected_with_named_diagnostic(self) -> None:
        window = self.make_window()
        window.new_project()
        window._unsaved_changes = False
        before = json.dumps(window.applied, sort_keys=True)
        bad = self.directory / "not-utf8.json"
        bad.write_bytes(b"\xff\xfe\x00A\x00")
        self.assertFalse(window.open_project(bad))
        self.assertIn("UTF-8", window.status_label.text())
        self.assertEqual(json.dumps(window.applied, sort_keys=True), before,
                         "拒了要保旧工程")

    def test_oversized_integer_rejected_with_named_diagnostic(self) -> None:
        window = self.make_window()
        window.new_project()
        window._unsaved_changes = False
        before = json.dumps(window.applied, sort_keys=True)
        project = rd.new_rules_project()
        project["document"]["revision"] = 9007199254740992
        bad = self.directory / "oversized.json"
        bad.write_text(json.dumps(project), encoding="utf-8")
        self.assertFalse(window.open_project(bad))
        self.assertIn("2^53-1", window.status_label.text())
        self.assertEqual(json.dumps(window.applied, sort_keys=True), before)

    def test_reader_returns_result_instead_of_raising(self) -> None:
        """模型层也必须返回 ReadResult，不能把 ValueError 抛给调用方。"""
        project = rd.new_rules_project()
        project["document"]["revision"] = 9007199254740992
        result = rd.read_rules_project(json.dumps(project))
        self.assertFalse(result.ok)
        self.assertTrue(result.diagnostics)

    def test_non_utf8_import_rejected(self) -> None:
        window = self.make_window()
        window.new_project()
        before = json.dumps(window.applied, sort_keys=True)
        bad = self.directory / "坏物料.json"
        bad.write_bytes(b"\xff\xfe\x00A\x00")
        self.assertFalse(window._read_text(bad, what="物料包") is not None)
        self.assertIn("UTF-8", window.status_label.text())
        self.assertEqual(json.dumps(window.applied, sort_keys=True), before)


class PlaceholderTests(_QtCase):
    """PLACEHOLDER01：未实现能力要有具名禁用占位。"""

    def test_update_and_playtest_are_named_and_disabled(self) -> None:
        from PySide6.QtWidgets import QPushButton
        window = self.make_window()
        buttons = {button.text(): button for button in window.findChildren(QPushButton)}
        self.assertIn("更新物料快照…", buttons, "要有具名占位")
        self.assertIn("试玩…", buttons)
        self.assertFalse(buttons["更新物料快照…"].isEnabled(), "占位必须禁用")
        self.assertFalse(buttons["试玩…"].isEnabled())
        self.assertTrue(buttons["更新物料快照…"].toolTip(), "要说明为什么还没做")
        self.assertTrue(buttons["试玩…"].toolTip())

    def test_placeholder_buttons_are_visible(self) -> None:
        window = self.make_window()
        self.assertIsNotNone(window.update_snapshot_button.parent())
        window.navigation["物料快照"].click()
        self.assertTrue(window.update_snapshot_button.isVisible())
        window.navigation["试玩"].click()
        self.assertTrue(window.playtest_button.isVisible())


if __name__ == "__main__":
    unittest.main()
