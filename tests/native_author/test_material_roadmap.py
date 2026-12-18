"""C368 `QA-NONCARD-NAV01`：菜单占位必须与实际已交入口一致。

v1 的 `add_material_roadmap` 固定列出六个"待补专属编辑页面"，但地图、棋子、
旗帜与设施、资源/骰子/标记都已经有真实编辑入口，菜单因此长期显示假待补。
"""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "python"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from native_author import material_roadmap as roadmap  # noqa: E402


class RoadmapMenuTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def _window(self):
        from native_author.material_window import MaterialWindow
        window = MaterialWindow()
        window.show()
        self.application.processEvents()
        roadmap.add_material_roadmap(window)
        self.addCleanup(window.close)
        return window

    def test_delivered_entries_are_reachable_from_menu(self) -> None:
        window = self._window()
        labels = [action.text() for action in window.material_menu.actions()]
        for label, _method in roadmap.DELIVERED_ENTRIES:
            self.assertIn(label, labels, f"菜单缺已交入口：{label}")
            self.assertNotIn(label, roadmap.PENDING_LABELS)

    def test_menu_no_longer_lists_delivered_categories_as_pending(self) -> None:
        window = self._window()
        labels = " ".join(action.text() for action in window.material_menu.actions())
        for stale in ("地图", "棋子", "旗帜与设施", "资源筹码与货币", "骰子", "状态标记"):
            self.assertNotIn(stale, roadmap.PENDING_LABELS,
                             f"{stale} 已交编辑器，不该仍在待补列表")
        if not roadmap.PENDING_LABELS:
            self.assertNotIn("待补物料…", labels,
                             "全部类别已交时不应再出现空的待补入口")

    def test_menu_action_calls_the_existing_editor(self) -> None:
        from native_author.material_window import MaterialWindow
        window = MaterialWindow()
        window.show()
        self.addCleanup(window.close)
        self.application.processEvents()
        from native_author.material_document import empty_material_package
        window.applied = empty_material_package("菜单测试")
        window._refresh_all()
        called: list[str] = []
        for _label, method in roadmap.DELIVERED_ENTRIES:
            setattr(window, method,
                    lambda name=method: called.append(name) or True)
        roadmap.add_material_roadmap(window)
        actions = {action.text(): action for action in window.material_menu.actions()}
        for label, method in roadmap.DELIVERED_ENTRIES:
            actions[label].trigger()
            self.assertIn(method, called, f"{label} 必须调窗口已有的 {method}")


if __name__ == "__main__":
    unittest.main()
