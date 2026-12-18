"""M010 v2 回归：旧源不被覆盖 + 声明必须配到字节。

对应 C369 的两条：
- QA-M010-SOURCE01：另存不许覆盖本次导入的旧网页源文件。
- QA-M010-ASSET01：`document.assets` 的每条声明都要有字节，`files` 为空也要逐条核。

具名运行：
```powershell
./.venv/Scripts/python.exe -B -m unittest tests.native_author.test_legacy_project_v2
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

from native_author import legacy_project as lp  # noqa: E402
from native_author import rules_document as rd  # noqa: E402

LEGACY = (ROOT / "reports" / "codex" / "workflow" / "20261207-m029-font-size"
          / "legacy" / "lighthouse-12.5.cardgame-project.json")
MISSING = (ROOT / "reports" / "codex" / "TASK-00-15" / "20261208-round369"
           / "missing-image-legacy.json")


def integer_legacy_text() -> str:
    return LEGACY.read_text(encoding="utf-8").replace(
        '"fontSize": 12.5', '"fontSize": 12')


class MissingAssetTests(unittest.TestCase):
    """QA-M010-ASSET01：声明了却没有字节 → 拒，并指到声明路径。"""

    def test_c369_input_rejected(self) -> None:
        result = lp.import_legacy(MISSING.read_text(encoding="utf-8"))
        self.assertFalse(result["ok"])
        self.assertIsNone(result["project"])
        message = " ".join(str(one) for one in result["diagnostics"])
        self.assertIn("$.document.assets[0].packagePath", message)
        self.assertIn("没有", message)

    def test_empty_files_with_declarations_rejected(self) -> None:
        legacy = json.loads(integer_legacy_text())
        legacy["files"] = []
        result = lp.import_legacy(json.dumps(legacy, ensure_ascii=False))
        self.assertFalse(result["ok"],
                         "files 为空但有声明，必须拒（不能只看给了字节的那些）")
        self.assertIn("$.document.assets[0].packagePath",
                      " ".join(str(one) for one in result["diagnostics"]))

    def test_with_image_control_still_imports(self) -> None:
        result = lp.import_legacy(integer_legacy_text())
        self.assertTrue(result["ok"], result["diagnostics"])
        self.assertEqual(result["assetIds"], ["lighthouse-front"])

    def test_declaration_digest_mismatch_rejected(self) -> None:
        legacy = json.loads(integer_legacy_text())
        legacy["document"]["assets"][0]["contentDigest"] = "sha256:deadbeef"
        result = lp.import_legacy(json.dumps(legacy, ensure_ascii=False))
        self.assertFalse(result["ok"])
        self.assertIn("contentDigest",
                      " ".join(str(one) for one in result["diagnostics"]))


class _QtCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        from PySide6.QtWidgets import QFileDialog, QMessageBox
        self._open = QFileDialog.getOpenFileName
        self._save = QFileDialog.getSaveFileName
        self._question = QMessageBox.question
        self.opens: list[str] = []
        self.saves: list[str] = []
        QFileDialog.getOpenFileName = staticmethod(
            lambda *a, **k: (self.opens.pop(0) if self.opens else "", ""))
        QFileDialog.getSaveFileName = staticmethod(
            lambda *a, **k: (self.saves.pop(0) if self.saves else "", ""))
        QMessageBox.question = staticmethod(
            lambda *a, **k: QMessageBox.StandardButton.Discard)
        self.directory = Path(tempfile.mkdtemp(prefix="m010v2_"))
        self.windows = []

    def tearDown(self) -> None:
        from PySide6.QtWidgets import QFileDialog, QMessageBox
        for window in self.windows:
            try:
                window._unsaved_changes = False
                window._discard_confirmed = True
                window.close()
            except Exception:
                pass
        QFileDialog.getOpenFileName = self._open
        QFileDialog.getSaveFileName = self._save
        QMessageBox.question = self._question
        shutil.rmtree(self.directory, ignore_errors=True)

    def open_window(self):
        from native_author.rules_window import RulesWindow
        window = RulesWindow()
        self.windows.append(window)
        window.show()
        self.application.processEvents()
        return window

    def imported(self):
        """导入整数带图旧包的**临时副本**，返回（窗口，旧源路径）。"""
        window = self.open_window()
        source = self.directory / "旧包 副本.json"
        source.write_text(integer_legacy_text(), encoding="utf-8")
        self.opens.append(str(source))
        self.assertTrue(window.import_legacy_dialog(),
                        window.status_label.text())
        return window, source


class LegacySourceTests(_QtCase):
    """QA-M010-SOURCE01：另存回旧源要拒，且原字节与草稿都保留。"""

    def test_save_as_onto_legacy_source_refused(self) -> None:
        window, source = self.imported()
        before = source.read_bytes()
        draft_before = json.dumps(window.applied, sort_keys=True)
        self.saves.append(str(source))
        self.assertFalse(window.save_as())
        self.assertEqual(source.read_bytes(), before, "旧格式文件原字节必须不变")
        self.assertEqual(json.dumps(window.applied, sort_keys=True), draft_before,
                         "当前未保存草稿必须保留")
        self.assertFalse(source.read_text(encoding="utf-8").startswith(
            '{\n  "format": "cardgame-rules-project"'),
            "旧文件不许被写成原生工程")
        self.assertIn("旧网页源文件", window.status_label.text())

    def test_save_as_to_new_path_works_and_switches_state(self) -> None:
        window, source = self.imported()
        target = self.directory / "新的原生工程.json"
        self.saves.append(str(target))
        self.assertTrue(window.save_as(), window.status_label.text())
        self.assertTrue(target.exists())
        self.assertEqual(window.path, target)
        self.assertIsNone(window._legacy_source, "成功后应切换文件状态")
        self.assertFalse(window._unsaved_changes)
        reopened = rd.read_rules_project(target.read_text(encoding="utf-8"))
        self.assertTrue(reopened.ok, reopened.diagnostics)

    def test_first_save_also_guarded(self) -> None:
        """普通保存首次选路径（等于另存）同样不许覆盖旧源。"""
        window, source = self.imported()
        before = source.read_bytes()
        self.saves.append(str(source))
        self.assertFalse(window.save_project())
        self.assertEqual(source.read_bytes(), before)

    def test_relative_and_absolute_same_file_refused(self) -> None:
        window, source = self.imported()
        before = source.read_bytes()
        # 用 .. 绕一下，仍是同一个文件
        trick = source.parent / ".." / source.parent.name / source.name
        self.saves.append(str(trick))
        self.assertFalse(window.save_as())
        self.assertEqual(source.read_bytes(), before)

    def test_png_bytes_survive_round_trip(self) -> None:
        """带图整数对照：另存到新路径后，PNG 字节与旧源里的一致。"""
        window, source = self.imported()
        legacy = json.loads(source.read_text(encoding="utf-8"))
        original = legacy["files"][0]["dataBase64"]
        target = self.directory / "带图工程.json"
        self.saves.append(str(target))
        self.assertTrue(window.save_as(), window.status_label.text())
        saved = json.loads(target.read_text(encoding="utf-8"))
        snapshot = saved["materialImports"][0]
        self.assertEqual(
            snapshot["files"][0]["dataBase64"], original,
            "导出后 PNG 字节必须原样")


if __name__ == "__main__":
    unittest.main()
