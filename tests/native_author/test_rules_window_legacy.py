"""M010 **规则窗页**回归：旧工程导入、工程说明。

行内验收：从范围内的旧网页工程**显式另存**原生文件，原文件 SHA、规则版本与带图素材保真；
**修改名称说明标签后重开**，失败及取消保持现工程。

模型语义在 `test_legacy_project.py`；本文件只测窗口行为。
按 B 的要求用**具名用例**运行，不用全目录 discover 当交付门：
```powershell
./.venv/Scripts/python.exe -B -m unittest tests.native_author.test_rules_window_legacy
```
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

from PySide6.QtWidgets import QPushButton  # noqa: E402
from native_author import legacy_project as lp  # noqa: E402
from native_author import rules_document as rd  # noqa: E402

LEGACY = (ROOT / "reports" / "codex" / "workflow" / "20261207-m029-font-size"
          / "legacy" / "lighthouse-12.5.cardgame-project.json")


def integer_legacy_text() -> str:
    """12.5 换成 12 的**整数对照**（小数属 M029，本片不导入）。"""
    return LEGACY.read_text(encoding="utf-8").replace(
        '"fontSize": 12.5', '"fontSize": 12')


class _QtCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        from PySide6.QtWidgets import QFileDialog, QInputDialog, QMessageBox
        self._open = QFileDialog.getOpenFileName
        self._get_text = QInputDialog.getText
        self._question = QMessageBox.question
        self.opens: list[str] = []
        self.texts: list[str] = []
        QFileDialog.getOpenFileName = staticmethod(
            lambda *a, **k: (self.opens.pop(0) if self.opens else "", ""))
        QInputDialog.getText = staticmethod(
            lambda *a, **k: ((self.texts.pop(0), True) if self.texts
                             else ("", False)))
        QMessageBox.question = staticmethod(
            lambda *a, **k: QMessageBox.StandardButton.Discard)
        self.directory = Path(tempfile.mkdtemp(prefix="m010ui_"))
        self.windows = []

    def tearDown(self) -> None:
        from PySide6.QtWidgets import QFileDialog, QInputDialog, QMessageBox
        for window in self.windows:
            try:
                window._unsaved_changes = False
                window._discard_confirmed = True
                window.close()
            except Exception:
                pass
        QFileDialog.getOpenFileName = self._open
        QInputDialog.getText = self._get_text
        QMessageBox.question = self._question
        shutil.rmtree(self.directory, ignore_errors=True)

    def open_window(self):
        from native_author.rules_window import RulesWindow
        window = RulesWindow()
        self.windows.append(window)
        window.show()
        self.application.processEvents()
        return window

    def write_legacy(self, text: str) -> Path:
        target = self.directory / "旧工程.json"
        target.write_text(text, encoding="utf-8")
        return target


class EntryTests(_QtCase):
    def test_buttons_visible(self) -> None:
        window = self.open_window()
        texts = [b.text() for b in window.findChildren(QPushButton)]
        for expected in ("旧工程导入…", "工程说明…"):
            self.assertIn(expected, texts, "必须是真实可见按钮")
        # 从首页到版本页，再返回规则编辑页，按实际导航逐一核对。
        for page, attribute in (("工程与版本", "legacy_import_button"),
                                ("规则编辑", "metadata_button")):
            tab = window.navigation[page]
            self.assertTrue(tab.isVisible() and tab.isEnabled(), page)
            tab.click()
            self.application.processEvents()
            widget = getattr(window, attribute)
            self.assertTrue(widget.isEnabled(), attribute)
            self.assertIsNotNone(widget.parent(), f"{attribute} 必须在布局里")
            self.assertTrue(widget.isVisible())

    def test_metadata_needs_project(self) -> None:
        window = self.open_window()
        self.assertFalse(window.edit_metadata_dialog())
        self.assertIn("先新建、打开或导入", window.status_label.text())


class ImportTests(_QtCase):
    def test_import_integer_legacy(self) -> None:
        window = self.open_window()
        self.opens.append(str(self.write_legacy(integer_legacy_text())))
        self.assertTrue(window.import_legacy_dialog(),
                        window.status_label.text())
        self.assertEqual(len(window.applied["materialImports"]), 1,
                         "素材应随一个只带素材的快照进来")
        self.assertIsNone(window.path, "导入后是未保存的新工程")
        self.assertTrue(window._unsaved_changes)

    def test_import_document_preserved(self) -> None:
        window = self.open_window()
        legacy = json.loads(integer_legacy_text())
        self.opens.append(str(self.write_legacy(integer_legacy_text())))
        self.assertTrue(window.import_legacy_dialog())
        self.assertEqual(
            json.dumps(window.applied["document"], sort_keys=True),
            json.dumps(legacy["document"], sort_keys=True))

    def test_decimal_legacy_refused_and_project_kept(self) -> None:
        """12.5 属 M029：必须拒，且不动当前工程。"""
        window = self.open_window()
        self.assertTrue(window.new_assembly_sample())
        before = json.dumps(window.applied, sort_keys=True)
        self.opens.append(str(self.write_legacy(
            LEGACY.read_text(encoding="utf-8"))))
        self.assertFalse(window.import_legacy_dialog())
        self.assertEqual(json.dumps(window.applied, sort_keys=True), before)
        self.assertIn("被拒", window.status_label.text())

    def test_cancel_file_choice_keeps_project(self) -> None:
        window = self.open_window()
        self.assertTrue(window.new_assembly_sample())
        before = json.dumps(window.applied, sort_keys=True)
        self.assertFalse(window.import_legacy_dialog())
        self.assertEqual(json.dumps(window.applied, sort_keys=True), before)
        self.assertIn("已取消", window.status_label.text())


class MetadataTests(_QtCase):
    def test_edit_metadata_from_ui(self) -> None:
        window = self.open_window()
        window.new_project()
        self.texts = ["我的工程", "一句说明", '["a", "b"]']
        self.assertTrue(window.edit_metadata_dialog(),
                        window.status_label.text())
        self.assertEqual(lp.read_metadata(window.applied),
                         {"name": "我的工程", "description": "一句说明",
                          "tags": ["a", "b"]})
        self.assertTrue(window._unsaved_changes)

    def test_identity_and_version_unchanged(self) -> None:
        window = self.open_window()
        window.new_project()
        before = {key: window.applied["document"].get(key)
                  for key in ("packageId", "revision", "schemaVersion",
                              "semanticVersion")}
        self.texts = ["x", "", "[]"]
        self.assertTrue(window.edit_metadata_dialog())
        for key, value in before.items():
            self.assertEqual(window.applied["document"].get(key), value)

    def test_bad_tags_json_refused(self) -> None:
        window = self.open_window()
        window.new_project()
        before = json.dumps(window.applied, sort_keys=True)
        self.texts = ["x", "", "a,b"]
        self.assertFalse(window.edit_metadata_dialog())
        self.assertEqual(json.dumps(window.applied, sort_keys=True), before)
        self.assertIn("JSON", window.status_label.text())

    def test_non_list_tags_refused(self) -> None:
        window = self.open_window()
        window.new_project()
        before = json.dumps(window.applied, sort_keys=True)
        self.texts = ["x", "", '{"a": 1}']
        self.assertFalse(window.edit_metadata_dialog())
        self.assertEqual(json.dumps(window.applied, sort_keys=True), before)

    def test_metadata_survives_save_and_reopen(self) -> None:
        window = self.open_window()
        window.new_project()
        self.texts = ["重开仍在", "说明", '["t1"]']
        self.assertTrue(window.edit_metadata_dialog())
        target = self.directory / "说明 工程.json"
        saved = rd.save_rules_project(window.applied, target)
        self.assertTrue(saved.ok, saved.diagnostics)
        back = rd.read_rules_project(target.read_text(encoding="utf-8"))
        self.assertTrue(back.ok, back.diagnostics)
        self.assertEqual(lp.read_metadata(back.package)["name"], "重开仍在")
        self.assertEqual(lp.read_metadata(back.package)["tags"], ["t1"])


if __name__ == "__main__":
    unittest.main()
