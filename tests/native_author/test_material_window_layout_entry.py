"""M030 物料窗的布局位置入口（M030-MATERIAL-ENTRY-C450）。

两条作者路径：

1. **物料窗进已打开工程的布局、采用重开** —— 从物料窗按钮进入已打开的规则工程，
   调整位置、采用并在规则窗保存重开；**物料文件与草稿保持原值**。
2. **取消保留物料及规则工程** —— 规则窗首次打开时取消选文件或放弃布局，
   保留原工作。

具名运行：
```powershell
./.venv/Scripts/python.exe -B -m unittest tests.native_author.test_material_window_layout_entry
```
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "python"), str(ROOT / "tools")]
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from native_author import layout_model as lm          # noqa: E402
from native_author import rules_document as rd         # noqa: E402
from native_author.material_window import MaterialWindow  # noqa: E402

SNAPSHOT_120 = (ROOT / "packages" / "contracts" / "schema" / "native-author"
                / "1.2.0" / "geometry.json")


class Fixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def make(self):
        window = MaterialWindow()
        self.addCleanup(window.close)
        return window

    @staticmethod
    def _rules_project() -> dict:
        """带命名面的规则工程（`1.2.0` 原版几何样例）。"""
        project = json.loads(SNAPSHOT_120.read_text(encoding="utf-8"))
        project["formatVersion"] = "1.2.0"
        return project


class EntryTests(Fixture):
    """具名 ①：进已打开工程的布局、采用重开。"""

    def test_button_is_actionable_and_not_pending(self) -> None:
        window = self.make()
        self.assertTrue(window.layout_position_button.isEnabled(),
                        "入口要可操作")
        self.assertEqual(window.layout_position_button.text(),
                         "牌面布局位置…")
        labels = [one.text() for one in window.face_pending_buttons]
        self.assertNotIn("牌面布局位置", labels, "不应再列在待接项里")
        self.assertEqual(labels, [])
        self.assertCountEqual([b.text().rstrip("…") for b in window.face_management_buttons if b.isEnabled()],
                              ["更改牌面标识", "删除形态", "重建牌面"])
        for button in (window.face_rename_button, window.face_remove_button, window.face_copy_button):
            self.assertNotIn(button, window.face_pending_buttons)
            self.assertIsNotNone(button.parent())

    def test_enters_existing_rules_project_layout(self) -> None:
        """已打开的规则工程 → 直接进它的布局草稿，提示属于哪个工程。"""
        from native_author.rules_window import RulesWindow
        window = self.make()
        rules = RulesWindow()
        self.addCleanup(rules.close)
        rules.applied = self._rules_project()
        rules.path = Path("C:/tmp/规则 工程.json")
        window._rules_window = rules

        called: list[bool] = []
        original = RulesWindow.open_layout_dialog
        RulesWindow.open_layout_dialog = lambda self: called.append(True) or True
        try:
            self.assertTrue(window.open_layout_position(),
                            window.status_label.text())
        finally:
            RulesWindow.open_layout_dialog = original
        self.assertEqual(called, [True], "要复用规则窗已签的布局入口")
        self.assertIn("规则工程", window.status_label.text())
        self.assertIn("物料文件不受影响", window.status_label.text())

    def test_layout_edits_do_not_touch_material_window(self) -> None:
        """物料窗的工程与未保存编辑**保持原值**。"""
        import json as _json
        from native_author.rules_window import RulesWindow
        window = self.make()
        before_applied = (_json.dumps(window.applied, sort_keys=True)
                          if window.applied is not None else None)
        before_path = window.path
        rules = RulesWindow()
        self.addCleanup(rules.close)
        rules.applied = self._rules_project()
        window._rules_window = rules
        original = RulesWindow.open_layout_dialog
        RulesWindow.open_layout_dialog = lambda self: True
        try:
            window.open_layout_position()
        finally:
            RulesWindow.open_layout_dialog = original
        after_applied = (_json.dumps(window.applied, sort_keys=True)
                         if window.applied is not None else None)
        self.assertEqual(after_applied, before_applied, "物料工程不变")
        self.assertEqual(window.path, before_path, "物料路径不变")

    def test_rules_project_layout_can_be_adopted_and_reopened(self) -> None:
        """规则工程侧：改位置 → 采用 → 保存 → 重开仍在。"""
        project = self._rules_project()
        element = lm.read_elements(project)[0]
        result = lm.edit_element(project, element["id"], "update",
                                 geometry={"x": 55, "y": 66})
        self.assertTrue(result.ok, result.diagnostics)
        directory = Path(tempfile.mkdtemp(prefix="m030me_"))
        try:
            target = directory / "布局 规则工程.json"
            saved = rd.save_rules_project(result.package, target)
            self.assertTrue(saved.ok, saved.diagnostics)
            back = rd.read_rules_project(target.read_text(encoding="utf-8"))
            self.assertTrue(back.ok, back.diagnostics)
            after = next(one for one in lm.read_elements(back.package)
                         if one["id"] == element["id"])
            self.assertEqual((after["x"], after["y"]), (55, 66),
                             "位置由规则工程保存")
        finally:
            for one in directory.glob("*"):
                one.unlink()
            directory.rmdir()


class CancelTests(Fixture):
    """具名 ②：取消保留物料及规则工程。"""

    def test_cancel_project_dialog_keeps_everything(self) -> None:
        """规则窗还没工程时取消选文件 → 收住，什么都不改。"""
        from native_author.rules_window import RulesWindow
        window = self.make()
        rules = RulesWindow()
        self.addCleanup(rules.close)
        rules.applied = None
        window._rules_window = rules
        original = RulesWindow.open_project_dialog
        RulesWindow.open_project_dialog = lambda self: False
        try:
            self.assertFalse(window.open_layout_position(),
                             "取消选文件要收住")
        finally:
            RulesWindow.open_project_dialog = original
        self.assertIsNone(rules.applied, "规则工程仍未打开")
        self.assertIn("未改动", window.status_label.text())

    def test_abandon_layout_keeps_rules_project(self) -> None:
        """放弃布局草稿 → 规则工程与物料窗都不变。"""
        import json as _json
        from native_author.rules_window import RulesWindow
        window = self.make()
        rules = RulesWindow()
        self.addCleanup(rules.close)
        rules.applied = self._rules_project()
        window._rules_window = rules
        before = _json.dumps(rules.applied, sort_keys=True)
        original = RulesWindow.open_layout_dialog
        RulesWindow.open_layout_dialog = lambda self: False   # 作者取消
        try:
            self.assertFalse(window.open_layout_position())
        finally:
            RulesWindow.open_layout_dialog = original
        self.assertEqual(_json.dumps(rules.applied, sort_keys=True), before,
                         "放弃布局不动规则工程")

    def test_entry_needs_no_visible_window(self) -> None:
        """入口不依赖窗口是否可见（离屏也能建、能取方法）。"""
        window = self.make()
        self.assertTrue(window.layout_position_button.isEnabled())
        self.assertTrue(hasattr(window, "open_layout_position"))


if __name__ == "__main__":
    unittest.main()
