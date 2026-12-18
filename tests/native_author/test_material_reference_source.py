"""M005-SOURCE-C494 物料窗的规则来源选择与只读地点预览。

具名：*用 C492 已验读取入口，Qt 实点选择已保存规则工程，展示来源及双地图同名
地点。只读预览，取消、失败保留，换物料工程清除。*

范围（C494 第 3 条）：只验本片 **Qt 按钮、同名地点、取消或非法来源保留、成功换
物料工程清空**。不验字段写入、不碰 `edit_reference`/`reference_index`、
不勾 M005 整行。

来源文件是 `rules_assembly.load_sample_project()` 写出的**真规则工程**
（`author-example.json` 是游戏包，不是规则工程，用它只会走到"来源不可用"）。

具名运行：
```powershell
./.venv/Scripts/python.exe -B -m unittest tests.native_author.test_material_reference_source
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

from native_author import material_document as md          # noqa: E402
from native_author import rules_assembly as ra             # noqa: E402


def write_rules_project(target: Path) -> Path:
    """写一份真的已保存规则工程（boardA/boardB 同定义、boardC 另一张）。"""
    project = ra.load_sample_project()
    target.write_text(json.dumps(project, ensure_ascii=False), encoding="utf-8")
    return target


def write_material_package(target: Path) -> Path:
    package = md.empty_material_package("source-switch-test")
    result = md.save_material_package(package, target)
    if not result.ok:
        raise AssertionError([one.message for one in result.diagnostics])
    return target


class ReferenceSourceTests(unittest.TestCase):
    """规则来源：选择、只读预览、失败保留、换工程清除。"""

    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self._holder = tempfile.TemporaryDirectory(prefix="m005-source_")
        self.holder = Path(self._holder.name)
        self.rules = write_rules_project(self.holder / "rules-example.json")

    def tearDown(self) -> None:
        self._holder.cleanup()

    def _window(self):
        from native_author.material_window import MaterialWindow
        window = MaterialWindow()
        window._unsaved_changes = False
        window._discard_confirmed = True
        self.addCleanup(self._close, window)
        return window

    @staticmethod
    def _close(window) -> None:
        window._unsaved_changes = False
        window._discard_confirmed = True
        window.close()

    def _groups(self, window) -> dict[str, list[str]]:
        """把只读预览按"地图实例：地点…"解析回结构，供断言用。"""
        grouped: dict[str, list[str]] = {}
        for line in window.reference_source_view.toPlainText().splitlines():
            stripped = line.strip()
            if not stripped or "：" not in stripped:
                continue
            head = stripped.split("：", 1)[0]
            if head in ("来源", "地点候选") or head.startswith("地点候选"):
                continue
            names = stripped.split("：", 1)[1]
            grouped[head] = [one for one in names.split("、") if one]
        return grouped

    # ---- 按钮与初始态 ----

    def test_button_exists_and_starts_empty(self) -> None:
        window = self._window()
        self.assertEqual(window.reference_source_button.text(), "选择规则文件…")
        self.assertIn("未选择", window.reference_source_label.text())
        self.assertEqual(window.reference_source_view.toPlainText(), "")
        self.assertIsNone(window.reference_source_path())

    # ---- 成功加载与同名地点 ----

    def test_load_shows_source_file_name(self) -> None:
        window = self._window()
        self.assertTrue(window.load_reference_source(self.rules),
                        window.status_label.text())
        self.assertIn("rules-example.json",
                      window.reference_source_label.text())
        self.assertEqual(window.reference_source_path(), self.rules)

    def test_same_named_locations_visible_per_map(self) -> None:
        """`boardA/port` 与 `boardB/port` 必须能分别找到。"""
        window = self._window()
        self.assertTrue(window.load_reference_source(self.rules))
        grouped = self._groups(window)
        self.assertIn("boardA", grouped, f"预览应分组，实得 {grouped}")
        self.assertIn("boardB", grouped)
        self.assertIn("port", grouped["boardA"])
        self.assertIn("port", grouped["boardB"])
        # 两组是**不同**的地图实例：同名地点靠 mapId 区分
        self.assertNotEqual(grouped["boardA"], [], "boardA 不该是空组")
        self.assertEqual(grouped["boardC"], ["elsewhere"],
                         "boardC 用另一张地图定义，地点不同")

    def test_preview_lists_every_candidate(self) -> None:
        """预览项数要和已签收的候选一致（不漏不编）。"""
        from native_author import material_refs as mr
        window = self._window()
        self.assertTrue(window.load_reference_source(self.rules))
        grouped = self._groups(window)
        total = sum(len(names) for names in grouped.values())
        expected = mr.reference_candidates(
            ra.load_sample_project(), "location")
        self.assertEqual(total, len(expected),
                         "预览总数要与 reference_candidates 一致")

    # ---- 取消与失败保留 ----

    def test_cancel_keeps_previous_source(self) -> None:
        """作者点按钮但没选文件 → 只给说明，保留原来源。

        真的走 `choose_reference_source`：只把 `QFileDialog.getOpenFileName`
        换成"返回空路径"，不伪造按钮分支。
        """
        from unittest import mock
        from PySide6.QtWidgets import QFileDialog
        window = self._window()
        self.assertTrue(window.load_reference_source(self.rules))
        before_path = window.reference_source_path()
        before_preview = window.reference_source_view.toPlainText()
        with mock.patch.object(QFileDialog, "getOpenFileName",
                               return_value=("", "")):
            self.assertFalse(window.choose_reference_source())
        self.assertIn("未选择规则来源", window.status_label.text())
        self.assertEqual(window.reference_source_path(), before_path)
        self.assertEqual(window.reference_source_view.toPlainText(),
                         before_preview)

    def test_button_pick_loads_chosen_file(self) -> None:
        """按钮真的能选到文件：把对话框换成返回这份规则工程。"""
        from unittest import mock
        from PySide6.QtWidgets import QFileDialog
        window = self._window()
        with mock.patch.object(QFileDialog, "getOpenFileName",
                               return_value=(str(self.rules), "")):
            self.assertTrue(window.choose_reference_source(),
                            window.status_label.text())
        self.assertEqual(window.reference_source_path(), self.rules)
        self.assertIn("rules-example.json",
                      window.reference_source_label.text())

    def test_missing_file_keeps_previous_source(self) -> None:
        window = self._window()
        self.assertTrue(window.load_reference_source(self.rules))
        before_path = window.reference_source_path()
        before_preview = window.reference_source_view.toPlainText()
        self.assertFalse(
            window.load_reference_source(self.holder / "nope.json"))
        self.assertIn("读不到规则来源", window.status_label.text())
        self.assertEqual(window.reference_source_path(), before_path)
        self.assertEqual(window.reference_source_view.toPlainText(),
                         before_preview)

    def test_invalid_source_keeps_previous_source(self) -> None:
        """非法来源：状态区给诊断，来源与预览都不动。"""
        window = self._window()
        self.assertTrue(window.load_reference_source(self.rules))
        before_path = window.reference_source_path()
        before_preview = window.reference_source_view.toPlainText()
        bad = self.holder / "bad.json"
        bad.write_text("{not json", encoding="utf-8")
        self.assertFalse(window.load_reference_source(bad))
        self.assertIn("规则来源不可用", window.status_label.text())
        self.assertIn("JSON", window.status_label.text())
        self.assertEqual(window.reference_source_path(), before_path)
        self.assertEqual(window.reference_source_view.toPlainText(),
                         before_preview)

    def test_failed_first_load_leaves_nothing_selected(self) -> None:
        """第一次就失败：不能留下半个来源。"""
        window = self._window()
        bad = self.holder / "bad2.json"
        bad.write_text("[]", encoding="utf-8")
        self.assertFalse(window.load_reference_source(bad))
        self.assertIsNone(window.reference_source_path())
        self.assertEqual(window.reference_source_view.toPlainText(), "")
        self.assertIn("未选择", window.reference_source_label.text())

    # ---- 换物料工程清除 ----

    def test_open_project_clears_source(self) -> None:
        window = self._window()
        self.assertTrue(window.load_reference_source(self.rules))
        target = write_material_package(self.holder / "material.json")
        self.assertTrue(window.open_project(target),
                        window.status_label.text())
        self.assertIsNone(window.reference_source_path(), "换工程要清来源")
        self.assertEqual(window.reference_source_view.toPlainText(), "")
        self.assertIn("未选择", window.reference_source_label.text())

    def test_source_not_written_into_material_package(self) -> None:
        """来源只在本窗内存：不进物料包、不改保存状态。"""
        window = self._window()
        target = write_material_package(self.holder / "material.json")
        self.assertTrue(window.open_project(target))
        self.assertTrue(window.load_reference_source(self.rules))
        dumped = json.dumps(window.applied, ensure_ascii=False)
        self.assertNotIn(str(self.rules), dumped)
        self.assertNotIn("reference_source", dumped)
        self.assertFalse(window._unsaved_changes,
                         "选来源不该把工程标成未保存")

    def test_clear_reference_source_resets_view(self) -> None:
        window = self._window()
        self.assertTrue(window.load_reference_source(self.rules))
        window.clear_reference_source()
        self.assertIsNone(window.reference_source_path())
        self.assertEqual(window.reference_source_view.toPlainText(), "")
        self.assertIn("未选择", window.reference_source_label.text())


if __name__ == "__main__":
    unittest.main()
