"""M009a 规则窗导出与试玩入口回归（C380 派给前向）。

行内：M009a 普通 Qt 导出和试玩两个入口。

- 导出走 `game_export.export_sample`（模型归返修，窗口只调用）：
  先装配，不过就不导出；写盘失败**保旧文件**。
- 试玩 = 导出 + `sandbox_bridge.start_local_sample`（同样只调用）；
  装配通过后才启用按钮；关窗停掉本窗口起的进程。

具名运行：
```powershell
./.venv/Scripts/python.exe -B -m unittest tests.native_author.test_rules_window_playtest
```
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "python"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from native_author import rules_assembly as ra  # noqa: E402
from native_author import rules_document as rd  # noqa: E402

PLAYABLE = ROOT / "python/native/examples/playable-0.2.9.json"


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


class WindowFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        from PySide6.QtWidgets import QFileDialog
        self._get_save = QFileDialog.getSaveFileName
        self.directory = Path(tempfile.mkdtemp(prefix="m009a_win_"))
        self.windows = []

    def tearDown(self) -> None:
        from PySide6.QtWidgets import QFileDialog
        for window in self.windows:
            try:
                window.stop_playtest_service()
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

    def window_with_sample(self):
        """用 ① 的可运行样例（含素材快照，导出才有字节可带）。"""
        from native_author import rules_document as rd
        window = self.open_window()
        result = rd.read_rules_project(PLAYABLE.read_text(encoding="utf-8"))
        self.assertTrue(result.ok, result.diagnostics)
        window.applied = result.package
        window.path = None
        window._refresh_all()
        self.application.processEvents()
        return window

    def stub_save_path(self, path) -> None:
        from PySide6.QtWidgets import QFileDialog
        QFileDialog.getSaveFileName = staticmethod(
            lambda *args, **kwargs: (str(path), "工程容器 (*.json)"))


class EntryTests(WindowFixture):
    def test_both_buttons_visible(self) -> None:
        from PySide6.QtWidgets import QPushButton
        window = self.open_window()
        texts = [one.text() for one in window.findChildren(QPushButton)]
        self.assertIn("导出样例…", texts)
        self.assertIn("试玩…", texts)
        window.navigation["检查与导出"].click()
        self.assertTrue(window.export_button.isVisible())
        self.assertTrue(window.playtest_button.parent() is not None)

    def test_playtest_disabled_before_assembly(self) -> None:
        window = self.window_with_sample()
        self.assertFalse(window.playtest_button.isEnabled(),
                         "装配通过前不该能试玩")

    def test_playtest_enabled_after_passing_assembly(self) -> None:
        window = self.window_with_sample()
        self.assertTrue(window.run_assembly_check(),
                        window.status_label.text())
        self.assertTrue(window.playtest_button.isEnabled())

    def test_export_disabled_before_assembly(self) -> None:
        """C382 `QA-M009A-EXPORT-GATE01`：导出按钮也要装配通过才启用。"""
        window = self.window_with_sample()
        self.assertFalse(window.export_button.isEnabled(),
                         "装配通过前不该能导出")

    def test_export_enabled_after_passing_assembly(self) -> None:
        window = self.window_with_sample()
        self.assertTrue(window.run_assembly_check(),
                        window.status_label.text())
        self.assertTrue(window.export_button.isEnabled())

    def test_assembly_failure_disables_both_buttons(self) -> None:
        """装配失败要把两个下游按钮都收回禁用，不能沿用上次的成功。"""
        window = self.window_with_sample()
        self.assertTrue(window.run_assembly_check(),
                        window.status_label.text())
        self.assertTrue(window.export_button.isEnabled())
        window.applied["document"]["initialSetup"]["placements"] = [
            {"member": "ghost", "region": "table", "facing": "face_down"}]
        self.assertFalse(window.run_assembly_check())
        self.assertFalse(window.export_button.isEnabled(), "失败后导出要禁用")
        self.assertFalse(window.playtest_button.isEnabled(), "失败后试玩要禁用")

    def test_no_project_refused(self) -> None:
        window = self.open_window()
        self.assertFalse(window.export_sample_dialog())
        self.assertIn("先新建或打开", window.status_label.text())


class ExportTests(WindowFixture):
    def test_export_writes_container(self) -> None:
        window = self.window_with_sample()
        target = self.directory / "容器.json"
        self.stub_save_path(target)
        self.assertTrue(window.export_sample_dialog(),
                        window.status_label.text())
        body = json.loads(target.read_text(encoding="utf-8"))
        self.assertEqual(body["format"], "cardgame-project")
        self.assertEqual(body["formatVersion"], "1.0.0")
        self.assertEqual(len(body["files"]), 1, "要带素材字节")

    def test_cancel_writes_nothing(self) -> None:
        window = self.window_with_sample()
        self.stub_save_path("")
        self.assertFalse(window.export_sample_dialog())
        self.assertEqual(list(self.directory.iterdir()), [])
        self.assertIn("未变", window.status_label.text())

    def test_assembly_failure_blocks_export(self) -> None:
        window = self.window_with_sample()
        window.applied["document"]["initialSetup"]["placements"] = [
            {"member": "ghost", "region": "table", "facing": "face_down"}]
        target = self.directory / "不该生成.json"
        self.stub_save_path(target)
        self.assertFalse(window.export_sample_dialog())
        self.assertFalse(target.exists(), "装配不过不许导出")
        self.assertIn("导出失败", window.status_label.text())

    def test_export_to_current_project_path_refused_and_bytes_kept(self) -> None:
        """C382 `QA-M009A-EXPORT-PATH01`（C385 点名的文件丢失项）。

        导出写的是**网页容器**；目标若就是当前原生规则工程，会把作者的原文件
        就地改写成容器，而窗口仍持有原生工程。故障只在临时副本上复现。
        """
        window = self.window_with_sample()
        current = self.directory / "当前工程.json"
        saved = rd.save_rules_project(window.applied, current)
        self.assertTrue(saved.ok, saved.diagnostics)
        window.path = current
        before = current.read_bytes()
        self.stub_save_path(current)
        self.assertFalse(window.export_sample_dialog(), "同路径必须拒")
        self.assertEqual(current.read_bytes(), before, "原字节必须保持不变")
        self.assertIn("原生规则工程", window.status_label.text())
        body = json.loads(current.read_text(encoding="utf-8"))
        self.assertEqual(body.get("format"), "cardgame-rules-project",
                         "仍应是原生规则工程，不是网页容器")

    def test_export_to_new_path_still_works(self) -> None:
        """对照：合法另存仍产出版本 1.0.0 的容器。"""
        window = self.window_with_sample()
        current = self.directory / "当前工程.json"
        saved = rd.save_rules_project(window.applied, current)
        self.assertTrue(saved.ok, saved.diagnostics)
        window.path = current
        before = current.read_bytes()
        target = self.directory / "另存容器.json"
        self.stub_save_path(target)
        self.assertTrue(window.export_sample_dialog(),
                        window.status_label.text())
        body = json.loads(target.read_text(encoding="utf-8"))
        self.assertEqual(body["format"], "cardgame-project")
        self.assertEqual(current.read_bytes(), before, "原工程不该被动过")

    def test_export_to_legacy_source_refused(self) -> None:
        """本次导入的旧网页源同样受保护。"""
        window = self.window_with_sample()
        legacy = self.directory / "旧网页源.json"
        legacy.write_text("{}", encoding="utf-8")
        window._legacy_source = legacy
        before = legacy.read_bytes()
        self.stub_save_path(legacy)
        self.assertFalse(window.export_sample_dialog())
        self.assertEqual(legacy.read_bytes(), before)


class CloseCancelTests(WindowFixture):
    """C382 `QA-M009A-CLOSE-CANCEL01`：取消关闭不得停掉正在监听的服务。"""

    def test_cancel_close_keeps_service_running(self) -> None:
        from PySide6.QtGui import QCloseEvent
        from PySide6.QtWidgets import QMessageBox
        window = self.window_with_sample()
        calls: list[int] = []
        original_stop = window.stop_playtest_service

        def tracked() -> None:
            calls.append(1)
            original_stop()

        window.stop_playtest_service = tracked
        window._unsaved_changes = True
        original = QMessageBox.question
        QMessageBox.question = staticmethod(
            lambda *a, **k: QMessageBox.StandardButton.Cancel)
        event = QCloseEvent()
        try:
            window.closeEvent(event)
        finally:
            QMessageBox.question = original
        self.assertFalse(event.isAccepted(), "取消时必须忽略关闭")
        self.assertEqual(calls, [], "取消关闭**不得**调用回收（v1 在这里就停了服务）")

    def test_accept_close_stops_service(self) -> None:
        from PySide6.QtGui import QCloseEvent
        from PySide6.QtWidgets import QMessageBox
        window = self.window_with_sample()
        calls: list[int] = []
        original_stop = window.stop_playtest_service

        def tracked() -> None:
            calls.append(1)
            original_stop()

        window.stop_playtest_service = tracked
        window._unsaved_changes = True
        original = QMessageBox.question
        QMessageBox.question = staticmethod(
            lambda *a, **k: QMessageBox.StandardButton.Discard)
        event = QCloseEvent()
        try:
            window.closeEvent(event)
        finally:
            QMessageBox.question = original
        self.assertTrue(event.isAccepted(), "确认关闭应接受")
        self.assertEqual(len(calls), 1, "接受关闭要回收一次")


class PlaytestTests(WindowFixture):
    def test_starts_real_service_and_reports_url(self) -> None:
        window = self.window_with_sample()
        port = free_port()
        try:
            self.assertTrue(window.playtest_dialog(port=port),
                            window.status_label.text())
            service = window._playtest_service
            self.assertIsNotNone(service)
            self.assertIn("127.0.0.1", service.url or "")
            self.assertIn(str(port), service.url or "")
            self.assertTrue(window._playtest_export.exists(),
                            "试玩前必须真的导出容器")
        finally:
            window.stop_playtest_service()

    def test_stop_is_idempotent(self) -> None:
        window = self.window_with_sample()
        self.assertTrue(window.playtest_dialog(port=free_port()))
        window.stop_playtest_service()
        window.stop_playtest_service()          # 再调一次不应抛
        self.assertIsNone(window._playtest_service)

    def test_existing_playtest_export_is_a_container(self) -> None:
        window = self.window_with_sample()
        try:
            self.assertTrue(window.playtest_dialog(port=free_port()))
            body = json.loads(
                window._playtest_export.read_text(encoding="utf-8"))
            self.assertEqual(body["format"], "cardgame-project")
        finally:
            window.stop_playtest_service()


if __name__ == "__main__":
    unittest.main()
