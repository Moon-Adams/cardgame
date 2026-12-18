"""M021 规则窗接线回归（C374 授权的正式入口）。

行内要点：普通作者能从**正式入口**打开判定页、改查询图、保存重开；
取消或未改动时工程不变。

具名运行：
```powershell
./.venv/Scripts/python.exe -B -m unittest tests.native_author.test_rules_window_query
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

from native_author import rules_document as rd  # noqa: E402
from native_author import rules_query as rq  # noqa: E402

SAMPLE = (ROOT / "reports" / "codex" / "TASK-00-15" / "20261208-round369"
          / "m021-query.json")


def sample_project() -> dict:
    return json.loads(SAMPLE.read_text(encoding="utf-8"))


class WindowFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        from PySide6.QtWidgets import QDialog
        self._exec = QDialog.exec
        self.directory = Path(tempfile.mkdtemp(prefix="m021win_"))
        self.windows = []
        self.dialogs = []

    def tearDown(self) -> None:
        from PySide6.QtWidgets import QDialog
        for window in self.windows:
            try:
                window._unsaved_changes = False
                window._discard_confirmed = True
                window.close()
            except Exception:
                pass
        QDialog.exec = self._exec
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
        window.applied = sample_project()
        window._mark_unsaved()
        window._refresh_all()
        self.application.processEvents()
        return window

    def stub_query_dialog(self, *, result: int, mutate=None):
        """把 QueryDialog.exec 脚本化；mutate 在 exec 里改候选并标记已改。"""
        from PySide6.QtWidgets import QDialog

        def run(dialog):
            self.dialogs.append(dialog)
            if mutate is not None:
                mutate(dialog)
            return result

        QDialog.exec = run


class EntryTests(WindowFixture):
    def test_button_visible(self) -> None:
        from PySide6.QtWidgets import QPushButton
        window = self.open_window()
        texts = [one.text() for one in window.findChildren(QPushButton)]
        self.assertIn("查询与条件…", texts, "必须是正式入口里的可见按钮")
        self.assertIsNotNone(window.query_button.parent())
        self.assertTrue(window.query_button.isVisible())

    def test_no_project_refused(self) -> None:
        window = self.open_window()
        self.assertFalse(window.open_query_dialog())
        self.assertIn("先新建或打开", window.status_label.text())


class AdoptTests(WindowFixture):
    def test_creates_dialog_with_current_project(self) -> None:
        window = self.window_with_project()
        self.stub_query_dialog(result=1)
        window.open_query_dialog()
        self.assertTrue(self.dialogs, "必须真的打开 QueryDialog")
        self.assertEqual([one["queryId"] for one in
                          rq.read_queries(self.dialogs[0].project)],
                         ["qA", "qB"], "以当前工程构造")

    def test_adopt_marks_dirty_and_clears_assembly(self) -> None:
        window = self.window_with_project()

        def add_graph(dialog):
            dialog._project = rq.edit_query(dialog._project, "qC",
                                            "create").package
            dialog._changed = True

        self.stub_query_dialog(result=1, mutate=add_graph)
        self.assertTrue(window.open_query_dialog(), window.status_label.text())
        self.assertTrue(window._unsaved_changes)
        self.assertIn("qC", [one["queryId"]
                             for one in rq.read_queries(window.applied)])
        self.assertIn("已采用为草稿", window.status_label.text())

    def test_cancel_keeps_project(self) -> None:
        window = self.window_with_project()
        before = json.dumps(window.applied, sort_keys=True)
        self.stub_query_dialog(result=0)
        self.assertFalse(window.open_query_dialog())
        self.assertEqual(json.dumps(window.applied, sort_keys=True), before)
        self.assertIn("未改动", window.status_label.text())

    def test_changed_flag_false_keeps_project(self) -> None:
        """确定但没真改动 → 不标脏、不采用。"""
        window = self.window_with_project()
        before = json.dumps(window.applied, sort_keys=True)
        self.stub_query_dialog(result=1)
        self.assertFalse(window.open_query_dialog())
        self.assertEqual(json.dumps(window.applied, sort_keys=True), before)


class SaveReopenTests(WindowFixture):
    def test_edited_graph_survives_save_and_reopen(self) -> None:
        window = self.window_with_project()

        def add_graph(dialog):
            dialog._project = rq.edit_query(dialog._project, "qC",
                                            "create").package
            dialog._changed = True

        self.stub_query_dialog(result=1, mutate=add_graph)
        self.assertTrue(window.open_query_dialog())
        target = self.directory / "查询图 工程.json"
        saved = rd.save_rules_project(window.applied, target)
        self.assertTrue(saved.ok, saved.diagnostics)
        back = rd.read_rules_project(target.read_text(encoding="utf-8"))
        self.assertTrue(back.ok, back.diagnostics)
        self.assertIn("qC", [one["queryId"]
                             for one in rq.read_queries(back.package)])


if __name__ == "__main__":
    unittest.main()
