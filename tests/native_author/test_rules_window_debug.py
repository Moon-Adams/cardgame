"""M033 规则窗调试入口（M033-DEBUG-C464 具名 ①）。

从已验的 M032 装配经 Qt 调试入口编译并开局：读**会话与身份**，
坏字段定位到作者来源路径，且**保留最近成功身份**。

具名运行：
```powershell
./.venv/Scripts/python.exe -B -m unittest tests.native_author.test_rules_window_debug
```
"""
from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "python"), str(ROOT / "tools")]
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from native_author import rules_assembly as ra       # noqa: E402


class DebugEntryTests(unittest.TestCase):
    """窗口入口：编译并开局、显示三块、失败保留上一次。"""

    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def _window(self):
        from native_author.rules_window import RulesWindow
        window = RulesWindow()
        window.applied = ra.load_sample_project()
        self.addCleanup(window.close)
        return window

    def test_entry_exists_and_starts_disabled_state_clean(self) -> None:
        window = self._window()
        self.assertEqual(window.debug_button.text(), "编译并开局…")
        self.assertTrue(hasattr(window, "run_debug_start"))
        self.assertTrue(hasattr(window, "debug_view"))
        self.assertTrue(hasattr(window, "debug_label"))
        self.assertEqual(window.debug_view.toPlainText(), "",
                         "开页不该有上一次的残留")

    def test_start_shows_config_compile_and_identity(self) -> None:
        window = self._window()
        self.assertTrue(window.run_debug_start(), window.status_label.text())
        shown = window.debug_view.toPlainText()
        self.assertIn("当前配置", shown)
        self.assertIn("运行身份", shown)
        self.assertIn("编译摘要", shown)
        self.assertIn("main", shown)
        self.assertIn("已编译并开局", window.debug_label.text())
        self.assertIn("流程", window.status_label.text())

    def test_shows_generation_when_checked(self) -> None:
        """有已校验的导出时，调试区显示**代次**。"""
        window = self._window()
        self.assertTrue(window.run_full_preflight(),
                        window.status_label.text())
        generation = window._debug_generation()
        self.assertIsNotNone(generation)
        self.assertEqual(len(generation), 8)
        self.assertTrue(window.run_debug_start())
        self.assertIn(generation, window.debug_view.toPlainText())

    def test_failure_locates_and_keeps_previous(self) -> None:
        """坏字段定位且**保留最近成功身份**。"""
        window = self._window()
        self.assertTrue(window.run_debug_start())
        previous = window._debug_last_success
        self.assertIsNotNone(previous, "第一次成功要记下")
        match_id = (previous.session or {}).get("matchId")

        window.applied = json.loads(json.dumps(window.applied))
        window.applied["document"]["events"][0]["segments"][
            "resultInvocationIds"] = ["no-such-invocation"]
        window.run_debug_start()

        shown = window.debug_view.toPlainText()
        self.assertTrue("来源" in shown or "上一次成功" in shown, shown[:300])
        self.assertIsNotNone(window._debug_last_success,
                             "上一次成功不能被清空")
        self.assertEqual(
            (window._debug_last_success.session or {}).get("matchId"),
            match_id, "保留的仍是那一次成功的会话")

    def test_no_project_refuses(self) -> None:
        """C468：全新窗口点「编译并开局…」会先让作者**选 M032 导出包**。

        没有内存工程时，取消选包应当拒绝并提示先新建/打开；这里把文件选择
        模拟成「取消」（返回空路径），不再依赖真人点击。
        """
        import native_author.rules_window as module
        from native_author.rules_window import RulesWindow
        window = RulesWindow()
        self.addCleanup(window.close)
        original = module.QFileDialog.getOpenFileName
        module.QFileDialog.getOpenFileName = staticmethod(
            lambda *a, **k: ("", ""))
        try:
            self.assertFalse(window.run_debug_start())
        finally:
            module.QFileDialog.getOpenFileName = original
        self.assertIn("先新建或打开", window.status_label.text())
        self.assertIsNone(window.applied, "取消选包不该改动工程")


class C468ExportPackageEntryTests(unittest.TestCase):
    """C468 `QA-M033-AUTHOR-ENTRY01-v1`：作者可以从磁盘选 **M032 导出包**开局。

    C468 原文：「`RulesWindow.run_debug_start` 给作者从磁盘选择 M032 导出包的入口，
    **保留已有工程和草稿**，复用现有导入解析。传入选定包的可复查代次、流程和初始化输入，
    由 `debug_adapter.compile_and_start` 用真实 `setup`、`entries` 开局。」
    """

    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        import tempfile
        self.directory = Path(tempfile.mkdtemp(prefix="c468entry_"))
        self.addCleanup(__import__("shutil").rmtree, self.directory, True)

    def _export_package(self) -> Path:
        """用真实 M032 路径导出一份游戏包（走校验，不用假数据）。"""
        from PySide6.QtWidgets import QFileDialog
        from native_author.rules_window import RulesWindow
        source = ROOT / "python/native/examples/playable-0.2.9.json"
        window = RulesWindow()
        try:
            self.assertTrue(window.open_project(source))
            self.assertTrue(window.run_full_preflight(),
                            window.status_label.text())
            target = self.directory / "调试包.json"
            original = QFileDialog.getSaveFileName
            QFileDialog.getSaveFileName = staticmethod(
                lambda *a, **k: (str(target), ""))
            try:
                window.export_game_button.click()
            finally:
                QFileDialog.getSaveFileName = original
            self.assertTrue(target.exists(), window.status_label.text())
        finally:
            window.close()
        return target

    def _pick(self, target: Path):
        import native_author.rules_window as module
        original = module.QFileDialog.getOpenFileName
        module.QFileDialog.getOpenFileName = staticmethod(
            lambda *a, **k: (str(target), ""))
        return original, module

    def test_fresh_window_picks_export_and_starts(self) -> None:
        """全新窗口（无内存工程）：选包 → 开局（C470 拆成两个动作）。"""
        from native_author.rules_window import RulesWindow
        package = self._export_package()
        window = RulesWindow()
        self.addCleanup(window.close)
        self.assertIsNone(window.applied, "起点应是空窗口")
        original, module = self._pick(package)
        try:
            picked = window.pick_package_for_debug()
            started = window.run_debug_start()
        finally:
            module.QFileDialog.getOpenFileName = original
        self.assertTrue(picked, window.status_label.text())
        self.assertTrue(started, window.status_label.text())
        self.assertTrue(window._debug_result.ok)
        self.assertTrue((window._debug_result.session or {}).get("matchId"))
        self.assertTrue(window._debug_result.generation,
                        "要有可复查代次")
        view = window.debug_view.toPlainText()
        self.assertIn("运行身份", view)
        self.application.processEvents()

    def test_existing_draft_is_not_replaced_by_picking(self) -> None:
        """选包开局**不改动**已有工程与草稿。"""
        from native_author.rules_window import RulesWindow
        package = self._export_package()
        window = RulesWindow()
        self.addCleanup(window.close)
        original, module = self._pick(package)
        try:
            window.run_debug_start()
        finally:
            module.QFileDialog.getOpenFileName = original
        self.assertIsNone(window.applied,
                          "选包开局不该把包塞进内存工程（保留空草稿）")
        self.application.processEvents()

    def test_export_package_reader_rejects_garbage(self) -> None:
        """读包失败要给出可读原因，不抛异常。"""
        from native_author.rules_window import RulesWindow
        window = RulesWindow()
        self.addCleanup(window.close)
        broken = self.directory / "坏.json"
        broken.write_text("{not json", encoding="utf-8")
        loaded, problem = window._read_export_package(broken)
        self.assertIsNone(loaded)
        self.assertIn("JSON", problem)
        empty = self.directory / "空.json"
        empty.write_text("{}", encoding="utf-8")
        loaded, problem = window._read_export_package(empty)
        self.assertIsNone(loaded)
        self.assertTrue(problem)


class C471SingleEventTests(unittest.TestCase):
    """C471：双流程包里选 `extra/extraFace` 时，**entries 只能含 extraFace**。

    C471 实测：夹带 `qaFace`（归 `main`）会被 manager 拒掉整个请求。
    """

    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def _window(self):
        from native_author.rules_window import RulesWindow
        window = RulesWindow()
        self.addCleanup(window.close)
        return window

    def test_entries_contain_only_the_chosen_event(self) -> None:
        window = self._window()
        package = {"document": {
            "flows": [{"id": "main", "states": ["tie"]},
                      {"id": "extra", "states": ["tie"]}],
            "events": [{"id": "qaFace", "flowId": "main", "segments": {}},
                       {"id": "extraFace", "flowId": "extra", "segments": {}}]}}
        window._refresh_debug_selectors(package)
        window.debug_flow_box.setCurrentText("extra")
        window.debug_event_box.setCurrentText("extraFace")
        entries = window._selected_entries(package)
        self.assertEqual(entries, [{"eventId": "extraFace"}],
                         "不能夹带未选中的事件（C471 的缺陷）")
        self.application.processEvents()

    def test_events_are_scoped_to_the_chosen_flow(self) -> None:
        window = self._window()
        package = {"document": {
            "flows": [{"id": "main"}, {"id": "extra"}],
            "events": [{"id": "qaFace", "flowId": "main"},
                       {"id": "extraFace", "flowId": "extra"}]}}
        window._refresh_debug_selectors(package)
        window.debug_flow_box.setCurrentText("extra")
        events = [window.debug_event_box.itemText(index)
                  for index in range(window.debug_event_box.count())]
        self.assertEqual(events, ["extraFace"])
        self.application.processEvents()

    def test_setup_edit_parses_region_members(self) -> None:
        window = self._window()
        window.debug_setup_edit.setText("table = token\nboardB = pawnB, pawnC")
        setup = window._setup_from_edit()
        self.assertEqual(setup["regions"][0],
                         {"id": "table", "members": ["token"],
                          "ordered": False})
        self.assertEqual(setup["regions"][1]["members"], ["pawnB", "pawnC"])
        self.application.processEvents()

    def test_current_project_start_clears_external_package(self) -> None:
        from native_author import rules_assembly as ra
        window = self._window()
        window._debug_pending_package = {"document": {"flows": [],
                                                      "events": []}}
        window.applied = ra.load_sample_project()
        window.run_debug_start()
        self.assertIsNone(window._debug_pending_package,
                          "切回当前工程要丢掉外部包（C471）")
        self.application.processEvents()


class C472IndexAndResetTests(unittest.TestCase):
    """C472：按 `fieldPath` 的**数组下标**定位；外包来源要能切回当前工程。"""

    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def _window(self):
        from native_author.rules_window import RulesWindow
        window = RulesWindow()
        self.addCleanup(window.close)
        return window

    def test_segment_target_reads_name_and_index(self) -> None:
        window = self._window()
        self.assertEqual(
            window._segment_target("segments.resultInvocationIds[1]"),
            ("resultInvocationIds", 1))
        self.assertEqual(
            window._segment_target("segments.paymentInvocationIds[0]"),
            ("paymentInvocationIds", 0))
        self.assertEqual(window._segment_target("segments.resultInvocationIds"),
                         ("resultInvocationIds", None))
        self.assertEqual(window._segment_target(""), (None, None))
        self.application.processEvents()

    def test_actual_value_uses_the_index_not_zero(self) -> None:
        """`resultInvocationIds[1]` 要选第 1 项；下标 0 是合法的 qaFaceOp。"""
        window = self._window()
        package = {"document": {"events": [{
            "id": "qaFace",
            "segments": {"resultInvocationIds": ["qaFaceOp",
                                                 "missing-c471-1"]}}]}}
        text = json.dumps(package, ensure_ascii=False)
        chosen = window._actual_value_to_select(
            text, "qaFace", "segments.resultInvocationIds[1]")
        self.assertEqual(chosen, "missing-c471-1",
                         "要按 fieldPath 的下标取，不能一律取第 0 项")
        first = window._actual_value_to_select(
            text, "qaFace", "segments.resultInvocationIds[0]")
        self.assertEqual(first, "qaFaceOp")
        self.application.processEvents()

    def test_open_project_resets_external_source(self) -> None:
        """采用新工程后，调试来源必须回到当前工程（C472）。"""
        from native_author import rules_assembly as ra
        window = self._window()
        window._debug_use_external = True
        window._debug_pending_package = {"document": {"flows": [],
                                                      "events": []}}
        window._debug_pending_path = None
        window._debug_located = {"selectedValue": "stale"}
        window.applied = ra.load_sample_project()
        self.assertTrue(window.use_current_project_for_debug(),
                        window.status_label.text())
        self.assertFalse(window._debug_use_external)
        self.assertIsNone(window._debug_pending_package)
        self.assertIsNone(window._debug_located)
        self.application.processEvents()

    def test_reset_keeps_last_successful_run(self) -> None:
        """清外包来源**保留**最近成功运行（回归保护）。"""
        from native_author import rules_assembly as ra
        window = self._window()
        window.applied = ra.load_sample_project()
        sentinel = object()
        window._debug_last_success = sentinel
        window._debug_use_external = True
        window.use_current_project_for_debug()
        self.assertIs(window._debug_last_success, sentinel,
                      "最近成功运行不能被清理掉")
        self.application.processEvents()


if __name__ == "__main__":
    unittest.main()
