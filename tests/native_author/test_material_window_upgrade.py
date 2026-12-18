"""M029 第 4 项：显式「另存为 1.1.0…」入口。

细则（`m029.md` 第 10 条）要求：
- 普通「保存」「另存」**沿用**当前 `formatVersion`；
- 单独的「另存为 1.1.0…」先对原版已应用工程**创建候选**，
  依 1.1.0 校验**整份包**，**成功写入新路径后才**采用新版本；
- 取消或失败**保持**原工程、原路径和旧磁盘文件；
- 升级后才输入并应用 12.5；旧版草稿已输入小数时**不能**自动带入新文件。

具名运行：
```powershell
./.venv/Scripts/python.exe -B -m unittest tests.native_author.test_material_window_upgrade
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

from native_author import material_document as md  # noqa: E402


def package() -> dict:
    surface = md.empty_material_package("m029-up")
    surface = md.add_card_material(surface, "qa_card").package
    surface = md.add_form(surface, "qa_card", "qa_form").package
    surface = md.add_face(surface, "qa_card", "qa_form", "qa_face").package
    return surface


class WindowFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        from PySide6.QtWidgets import QFileDialog, QInputDialog, QMessageBox
        self.original = {
            "text": QInputDialog.getText,
            "question": QMessageBox.question,
            "open": QFileDialog.getOpenFileName,
            "save": QFileDialog.getSaveFileName,
        }
        self.saves: list[str] = []
        self.texts: list[tuple[str, bool]] = []
        QInputDialog.getText = staticmethod(
            lambda *a, **k: (self.texts.pop(0) if self.texts else ("", False)))
        QMessageBox.question = staticmethod(
            lambda *a, **k: QMessageBox.StandardButton.Discard)
        QFileDialog.getOpenFileName = staticmethod(lambda *a, **k: ("", ""))
        QFileDialog.getSaveFileName = staticmethod(
            lambda *a, **k: ((self.saves.pop(0), "") if self.saves
                             else ("", "")))
        self.directory = Path(tempfile.mkdtemp(prefix="m029up_"))
        self.window = None

    def tearDown(self) -> None:
        from PySide6.QtWidgets import QFileDialog, QInputDialog, QMessageBox
        if self.window is not None:
            self.window._unsaved_changes = False
            self.window.close()
        QInputDialog.getText = self.original["text"]
        QMessageBox.question = self.original["question"]
        QFileDialog.getOpenFileName = self.original["open"]
        QFileDialog.getSaveFileName = self.original["save"]
        shutil.rmtree(self.directory, ignore_errors=True)

    def open_with(self, surface: dict) -> None:
        from native_author.material_window import MaterialWindow
        self.window = MaterialWindow()
        self.window.applied = surface
        self.window.current_material_id = "qa_card"
        self.window._refresh_all()
        self.window.select_face("qa_form", "qa_face")

    def existing_file(self) -> Path:
        """先按原版本落一个真实文件，作为"旧磁盘文件"。"""
        target = self.directory / "原稿.json"
        surface = package()
        self.assertTrue(md.save_material_package(surface, target).ok)
        return target


class UpgradeTests(WindowFixture):
    def test_button_visible(self) -> None:
        from PySide6.QtWidgets import QPushButton
        self.open_with(package())
        texts = [one.text() for one in self.window.findChildren(QPushButton)]
        self.assertIn("另存为 1.1.0…", texts)

    def test_upgrade_writes_new_path_and_adopts(self) -> None:
        self.open_with(package())
        target = self.directory / "升级后.json"
        self.saves.append(str(target))
        self.assertTrue(self.window.save_as_new_version_dialog(),
                        self.window.status_label.text())
        self.assertTrue(target.exists())
        written = json.loads(target.read_text(encoding="utf-8"))
        self.assertEqual(written["formatVersion"], "1.1.0")
        self.assertEqual(self.window.applied["formatVersion"], "1.1.0")
        self.assertEqual(self.window.path, target)

    def test_upgraded_file_reads_back(self) -> None:
        self.open_with(package())
        target = self.directory / "升级后.json"
        self.saves.append(str(target))
        self.assertTrue(self.window.save_as_new_version_dialog())
        back = md.read_material_package(target.read_text(encoding="utf-8"))
        self.assertTrue(back.ok, back.diagnostics)
        self.assertEqual(back.package["formatVersion"], "1.1.0")

    def test_cancel_keeps_everything(self) -> None:
        self.open_with(package())
        before = json.dumps(self.window.applied, sort_keys=True)
        self.saves.append("")           # 用户取消
        self.assertFalse(self.window.save_as_new_version_dialog())
        self.assertEqual(json.dumps(self.window.applied, sort_keys=True), before)
        self.assertIsNone(self.window.path)

    def test_same_path_refused_and_old_file_untouched(self) -> None:
        source = self.existing_file()
        original_bytes = source.read_bytes()
        surface = md.read_material_package(
            source.read_text(encoding="utf-8")).package
        self.open_with(surface)
        self.window.path = source
        self.saves.append(str(source))
        self.assertFalse(self.window.save_as_new_version_dialog())
        self.assertEqual(source.read_bytes(), original_bytes,
                         "旧 1.0.0 文件必须保持原字节")
        self.assertEqual(self.window.applied["formatVersion"], "1.0.0",
                         "失败时不许采用新版本")
        self.assertIn("新路径", self.window.status_label.text())

    def test_ordinary_save_keeps_version(self) -> None:
        source = self.existing_file()
        surface = md.read_material_package(
            source.read_text(encoding="utf-8")).package
        self.open_with(surface)
        self.window.path = source
        self.assertTrue(self.window.save_project(), self.window.status_label.text())
        written = json.loads(source.read_text(encoding="utf-8"))
        self.assertEqual(written["formatVersion"], "1.0.0",
                         "普通保存沿用原版本，不自动升级")

    def test_already_new_version_refused(self) -> None:
        surface = package()
        surface["formatVersion"] = "1.1.0"
        self.open_with(surface)
        self.assertFalse(self.window.save_as_new_version_dialog())
        self.assertIn("已经是 1.1.0", self.window.status_label.text())

    def test_button_disabled_when_already_new(self) -> None:
        surface = package()
        surface["formatVersion"] = "1.1.0"
        self.open_with(surface)
        self.assertFalse(self.window.new_version_button.isEnabled())


class DecimalDraftTests(WindowFixture):
    def test_decimal_in_old_draft_cannot_be_smuggled_in(self) -> None:
        """1.0.0 下字号输入 12.5 被拒 → 草稿收不上来 → 升级也被拦。"""
        self.open_with(package())
        self.window.face_font_size_edit.setText("12.5")
        target = self.directory / "不该生成.json"
        self.saves.append(str(target))
        self.assertFalse(self.window.save_as_new_version_dialog(),
                         "旧版草稿里的小数不许被自动带进 1.1.0 新文件")
        self.assertFalse(target.exists(), "失败时不许写盘")

    def test_after_upgrade_decimal_is_accepted(self) -> None:
        self.open_with(package())
        target = self.directory / "升级后.json"
        self.saves.append(str(target))
        self.assertTrue(self.window.save_as_new_version_dialog())
        value, problem = self.window._parse_font_size_text("12.5")
        self.assertIsNone(problem)
        self.assertEqual(value, 12.5)


if __name__ == "__main__":
    unittest.main()
