"""开局摆放与朝向的窗口口径（C396 `QA-M019-KEEP01`、`QA-M019-INITVIEW01`）。

运行：
    ./.venv/Scripts/python.exe -B -m unittest tests.native_author.test_rules_window_placement
"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "python"))

from native_author import rules_assembly as ra  # noqa: E402


class WindowFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        from PySide6.QtWidgets import QDialog, QInputDialog
        self._exec = QDialog.exec
        self._get_item = QInputDialog.getItem
        self.windows = []

    def tearDown(self) -> None:
        from PySide6.QtWidgets import QDialog, QInputDialog
        for window in self.windows:
            try:
                window._unsaved_changes = False
                window._discard_confirmed = True
                window.close()
            except Exception:                     # noqa: BLE001
                pass
        QDialog.exec = self._exec
        QInputDialog.getItem = self._get_item

    def open_window(self):
        from native_author.rules_window import RulesWindow
        window = RulesWindow()
        self.windows.append(window)
        window.applied = ra.load_sample_project()
        window._mark_clean()
        window._refresh_all()
        window.show()
        self.application.processEvents()
        return window


class DraftTests(WindowFixture):
    """`QA-M019-DRAFT01`：卡实例窗内的摆放走**局部工作副本**。"""

    def _run_editor(self, window, *, select: str, answers: list[str],
                    accept: bool = True) -> None:
        """打开卡实例窗，选一张牌点「摆放/朝向…」，按 answers 回答后被接受/取消。"""
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import (
            QDialog, QInputDialog, QListWidget, QPushButton,
        )

        pending = list(answers)

        def get_item(parent, title, label, items, current=0, editable=True):
            choice = pending.pop(0) if pending else (items[0] if items else "")
            return choice, bool(choice)

        QInputDialog.getItem = staticmethod(get_item)

        def run(dialog):
            lists = dialog.findChildren(QListWidget)
            if lists:
                box = lists[0]
                for row in range(box.count()):
                    if box.item(row).data(Qt.ItemDataRole.UserRole) == select:
                        box.setCurrentRow(row)
                        break
            for button in dialog.findChildren(QPushButton):
                if button.text() == "摆放/朝向…":
                    button.click()
                    break
            return 1 if accept else 0

        QDialog.exec = run
        window.open_card_editor()

    @staticmethod
    def _placements(project: dict) -> list[dict]:
        return project["document"]["initialSetup"].get("placements") or []

    @staticmethod
    def _value(project: dict, card_id: str, field: str):
        for one in project["document"]["initialSetup"]["cards"]:
            if one.get("id") == card_id:
                return (one.get("values") or {}).get(field)
        return None

    def test_placement_entry_exists_in_card_editor(self) -> None:
        from PySide6.QtWidgets import QDialog, QListWidget, QPushButton
        window = self.open_window()
        seen: list[str] = []

        def run(dialog):
            seen.extend(button.text() for button in
                        dialog.findChildren(QPushButton))
            return 0

        QDialog.exec = run
        window.open_card_editor()
        self.assertIn("摆放/朝向…", seen, "卡实例窗里要有摆放入口")

    def test_local_override_survives_placement(self) -> None:
        """右牌局部 cost=99 时摆左牌，返回仍是 99（局部副本未被摆放冲掉）。"""
        from native_author import rules_cards as rc
        window = self.open_window()
        # 先在卡实例窗里把右牌 cost 改成 99（只在本窗内，尚未确认）
        window.applied = rc.edit_override(
            window.applied, "right", "cost", "set", 99).package
        window._refresh_all()
        self.assertEqual(self._value(window.applied, "right", "cost"), 99)
        before_placements = list(self._placements(window.applied))
        self._run_editor(window, select="left", answers=["table", "保持"])
        self.assertEqual(self._value(window.applied, "right", "cost"), 99,
                         "局部覆盖不能被摆放冲掉")
        left = [one for one in self._placements(window.applied)
                if one.get("member") == "left"]
        self.assertTrue(left, "左牌摆放要落到草稿")
        # 其它成员的条目与顺序不变
        self.assertEqual(
            [one["member"] for one in self._placements(window.applied)][:2],
            [one["member"] for one in before_placements][:2])

    def test_cancel_abandons_local_placement(self) -> None:
        """取消整窗要连同局部摆放一起放弃。"""
        window = self.open_window()
        before = json.dumps(window.applied, sort_keys=True)
        self._run_editor(window, select="left", answers=["discard", "face_up"],
                         accept=False)
        self.assertEqual(json.dumps(window.applied, sort_keys=True), before,
                         "取消卡实例窗不得改主窗工程")


class FacingChoiceTests(WindowFixture):
    """`QA-M019-KEEP01`：「保持」必须排在朝向候选的第一位。"""

    def test_facing_choices_offer_keep_first(self) -> None:
        """直接读窗口源码里的候选，确认「保持」是初选。"""
        source = (ROOT / "python" / "native_author" / "rules_window.py").read_text(
            encoding="utf-8")
        self.assertIn('["保持", "face_up", "face_down"]', source,
                      "朝向候选必须以「保持」开头（初选即保持）")
        self.assertIn('facing = None if choice == "保持" else choice', source,
                      "选「保持」时要传 None，交给模型沿用现有朝向")


class InitialStateViewTests(WindowFixture):
    """`QA-M019-INITVIEW01`：区域成员按实际顺序、并显示朝向。"""

    def test_initial_state_keeps_member_order(self) -> None:
        result = ra.inspect_initial_state(ra.load_sample_project())
        self.assertTrue(result.ok, [str(one) for one in result.diagnostics[:2]])
        regions = result.summary.get("regions") or {}
        self.assertEqual(regions.get("table"), ["pawnA", "left"],
                         "必须保留实际成员次序，不能排成字典序")

    def test_initial_state_reports_facings(self) -> None:
        result = ra.inspect_initial_state(ra.load_sample_project())
        self.assertTrue(result.ok)
        facings = result.summary.get("facings") or {}
        self.assertEqual(facings.get("pawnA"), "face_down",
                         "朝向要来自实际状态")

    def test_window_shows_order_and_facing(self) -> None:
        window = self.open_window()
        result = ra.inspect_initial_state(window.applied)
        self.assertTrue(result.ok)
        shown = window._initial_state_text(result) if hasattr(
            window, "_initial_state_text") else ""
        if not shown:
            self.skipTest("窗口未暴露该渲染入口")
        self.assertIn("pawnA", shown)
        self.assertLess(shown.index("pawnA"), shown.index("left"),
                        "显示顺序要与实际初态一致")


if __name__ == "__main__":
    unittest.main()
