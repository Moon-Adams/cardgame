"""M029 规则工程显式升级到 1.1.0 的窗口回归（C379 派给前向）。

行内：M029 规则工程显式升级。模型层 `rules_document` 已按 `formatVersion`
分派并支持 1.1.0 读写的往返；本片只接**正式入口**（按钮 + 次序）。

次序（与物料窗同款）：① 当前校验 → ② 副本改版本 → ③ 1.1.0 校验 →
④ 选目标且拒同路径 → ⑤ 原子写 → ⑥ 写成功才切换。

具名运行：
```powershell
./.venv/Scripts/python.exe -B -m unittest tests.native_author.test_rules_window_upgrade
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
from native_author import rules_assembly as ra  # noqa: E402
from native_author import rules_document as rd  # noqa: E402


class WindowFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        from PySide6.QtWidgets import QFileDialog
        self._get_save = QFileDialog.getSaveFileName
        self.directory = Path(tempfile.mkdtemp(prefix="m029win_"))
        self.windows = []

    def tearDown(self) -> None:
        from PySide6.QtWidgets import QFileDialog
        for window in self.windows:
            try:
                window._unsaved_changes = False
                window._discard_confirmed = True
                window.close()
            except Exception:
                pass
        QFileDialog.getSaveFileName = self._get_save
        shutil.rmtree(self.directory, ignore_errors=True)

    def open_window(self):
        from native_author.rules_window import RulesWindow
        window = RulesWindow()
        self.windows.append(window)
        window.show()
        self.application.processEvents()
        return window

    def window_with_project(self):
        window = self.open_window()
        window.applied = ra.load_sample_project()
        window.path = None
        window._unsaved_changes = True
        window._refresh_all()
        self.application.processEvents()
        return window

    def stub_save_path(self, path: Path | str) -> None:
        from PySide6.QtWidgets import QFileDialog
        QFileDialog.getSaveFileName = staticmethod(
            lambda *args, **kwargs: (str(path), "规则工程 (*.json)"))


class EntryTests(WindowFixture):
    def test_button_visible(self) -> None:
        from PySide6.QtWidgets import QPushButton
        window = self.open_window()
        texts = [one.text() for one in window.findChildren(QPushButton)]
        self.assertIn("另存为 1.1.0…", texts)
        window.navigation["工程与版本"].click()
        self.assertTrue(window.new_version_button.isVisible())

    def test_no_project_refused(self) -> None:
        window = self.open_window()
        self.assertFalse(window.save_as_new_version_dialog())
        self.assertIn("先新建或打开", window.status_label.text())

    def test_already_upgraded_refused(self) -> None:
        window = self.window_with_project()
        window.applied["formatVersion"] = md.NEW_FORMAT_VERSION
        self.assertFalse(window.save_as_new_version_dialog())
        self.assertIn("不需要再升级", window.status_label.text())


class UpgradeTests(WindowFixture):
    def test_upgrades_and_writes_1_1_0(self) -> None:
        window = self.window_with_project()
        self.assertEqual(window.current_format_version(), "1.0.0")
        target = self.directory / "升级后.json"
        self.stub_save_path(target)
        self.assertTrue(window.save_as_new_version_dialog(),
                        window.status_label.text())
        self.assertTrue(target.exists())
        body = json.loads(target.read_text(encoding="utf-8"))
        self.assertEqual(body["formatVersion"], md.NEW_FORMAT_VERSION)
        self.assertEqual(window.current_format_version(), md.NEW_FORMAT_VERSION)
        self.assertEqual(window.path, target)
        self.assertFalse(window._unsaved_changes, "写成功后才算已保存")

    def test_upgraded_file_reloads(self) -> None:
        window = self.window_with_project()
        target = self.directory / "可回读.json"
        self.stub_save_path(target)
        self.assertTrue(window.save_as_new_version_dialog())
        back = rd.read_rules_project(target.read_text(encoding="utf-8"))
        self.assertTrue(back.ok, back.diagnostics)
        self.assertEqual(back.package["formatVersion"], md.NEW_FORMAT_VERSION)

    def test_cancel_changes_nothing(self) -> None:
        window = self.window_with_project()
        before = json.dumps(window.applied, sort_keys=True)
        self.stub_save_path("")
        self.assertFalse(window.save_as_new_version_dialog())
        self.assertEqual(json.dumps(window.applied, sort_keys=True), before)

    def test_reread_failure_keeps_original_path_and_draft(self) -> None:
        """C381 `QA-M029-UPGRADE-READBACK01`：重读失败不得切换窗口状态。

        v1 先把 `path` 改成新文件、清掉 `_legacy_source`，再重读；重读抛
        `OSError` 时窗口已"以为自己在 1.1.0 文件上"，而 `applied` 还是旧 1.0.0，
        之后再保存会把旧内容写进新文件。
        """
        window = self.window_with_project()
        original_path = window.path
        original_legacy = window._legacy_source
        before = json.dumps(window.applied, sort_keys=True)
        target = self.directory / "重读会失败.json"
        self.stub_save_path(target)
        from pathlib import Path as _Path
        real_read_text = _Path.read_text

        def failing_read(self, *args, **kwargs):
            if self.name == target.name:
                raise OSError("注入的重读失败")
            return real_read_text(self, *args, **kwargs)

        _Path.read_text = failing_read
        try:
            self.assertFalse(window.save_as_new_version_dialog())
        finally:
            _Path.read_text = real_read_text
        self.assertTrue(target.exists(), "文件已经写下（这一步是成功的）")
        self.assertIn("已写下", window.status_label.text())
        self.assertEqual(window.path, original_path, "窗口仍停在原路径")
        self.assertEqual(window._legacy_source, original_legacy,
                         "导入来源不得被清掉")
        self.assertEqual(json.dumps(window.applied, sort_keys=True), before,
                         "草稿内容不得变化")
        self.assertEqual(window.current_format_version(), "1.0.0",
                         "版本仍是原 1.0.0")

    def test_normal_save_as_reopen_still_works(self) -> None:
        """对照：正常另存重开不受上面的调整影响。"""
        window = self.window_with_project()
        target = self.directory / "正常升级.json"
        self.stub_save_path(target)
        self.assertTrue(window.save_as_new_version_dialog(),
                        window.status_label.text())
        self.assertEqual(window.current_format_version(), md.NEW_FORMAT_VERSION)
        self.assertEqual(window.path, target)

    def test_same_path_refused_so_original_kept(self) -> None:
        window = self.window_with_project()
        original = self.directory / "原 1.0.0.json"
        saved = rd.save_rules_project(window.applied, original)
        self.assertTrue(saved.ok, saved.diagnostics)
        original_bytes = original.read_bytes()
        window.path = original
        self.stub_save_path(original)
        self.assertFalse(window.save_as_new_version_dialog())
        self.assertEqual(original.read_bytes(), original_bytes,
                         "原 1.0.0 文件必须一个字节都不变")
        self.assertEqual(window.current_format_version(), "1.0.0")
        self.assertIn("请另选", window.status_label.text())

    def test_suggests_new_name_not_current(self) -> None:
        """默认建议名要带版本后缀，避免用户顺手覆盖原文件。"""
        window = self.window_with_project()
        original = self.directory / "工程.json"
        rd.save_rules_project(window.applied, original)
        window.path = original
        seen: list[str] = []
        from PySide6.QtWidgets import QFileDialog

        def capture(parent, title, suggested, filt):
            seen.append(suggested)
            return ("", "")

        QFileDialog.getSaveFileName = staticmethod(capture)
        window.save_as_new_version_dialog()
        self.assertTrue(seen)
        self.assertIn(md.NEW_FORMAT_VERSION, seen[0])
        self.assertNotEqual(Path(seen[0]).name, original.name)


class InvalidContentTests(WindowFixture):
    def test_invalid_content_refused_before_write(self) -> None:
        window = self.window_with_project()
        window.applied["document"]["placements"] = [
            {"member": "ghost", "region": "table", "facing": "face_down"}]
        target = self.directory / "不该生成.json"
        self.stub_save_path(target)
        self.assertFalse(window.save_as_new_version_dialog())
        self.assertFalse(target.exists(), "校验不过就不该写盘")
        self.assertIn("未升级", window.status_label.text())


if __name__ == "__main__":
    unittest.main()
