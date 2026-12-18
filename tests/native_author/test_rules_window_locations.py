"""M018 规则窗接线回归（C394：接到卡实例覆盖入口）。

行内要点：普通作者从**卡实例编辑**的「改地点…」按钮改地点；候选严格按**所选地图实例**
给（boardA／boardB 同定义、地名全同），写入后工程标脏、可保存重开。

具名运行：
```powershell
./.venv/Scripts/python.exe -B -m unittest tests.native_author.test_rules_window_locations
```
"""
from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "python"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from native_author import rules_assembly as ra      # noqa: E402
from native_author import rules_locations as rl    # noqa: E402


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
        self.dialogs = []

    def tearDown(self) -> None:
        from PySide6.QtWidgets import QDialog, QInputDialog
        for window in self.windows:
            try:
                window._unsaved_changes = False
                window._discard_confirmed = True
                window.close()
            except Exception:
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

    def run_card_editor(self, window, *, card_id: str, answers: list[str]):
        """打开卡实例编辑，点「改地点…」，按 answers 依次回答三步选择。"""
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import (
            QDialog, QInputDialog, QListWidget, QPushButton,
        )

        asked: list[tuple[str, list[str]]] = []
        pending = list(answers)

        def get_item(parent, title, label, items, current=0, editable=True):
            asked.append((label, list(items)))
            choice = pending.pop(0) if pending else (items[0] if items else "")
            return choice, bool(choice)

        QInputDialog.getItem = staticmethod(get_item)

        def run(dialog):
            self.dialogs.append(dialog)
            lists = dialog.findChildren(QListWidget)
            if lists:
                box = lists[0]
                for row in range(box.count()):
                    if box.item(row).data(Qt.ItemDataRole.UserRole) == card_id:
                        box.setCurrentRow(row)
                        break
            for button in dialog.findChildren(QPushButton):
                if button.text() == "改地点…":
                    button.click()
                    break
            return 1

        QDialog.exec = run
        window.open_card_editor()
        return asked

    def dialog_status(self) -> str:
        """卡实例对话框**自己**的提示标签文本（`say()` 写的那一个）。"""
        from PySide6.QtWidgets import QLabel
        if not self.dialogs:
            return ""
        texts = [one.text() for one in self.dialogs[-1].findChildren(QLabel)
                 if one.text()]
        return texts[-1] if texts else ""

    @staticmethod
    def card_values(project: dict, card_id: str) -> dict:
        for one in project["document"]["initialSetup"]["cards"]:
            if one.get("id") == card_id:
                return one.get("values") or {}
        raise AssertionError(f"没有卡实例 {card_id}")


class EntryTests(WindowFixture):
    def test_location_button_exists_in_card_editor(self) -> None:
        """卡实例编辑里必须有「改地点…」这个正式入口。"""
        from PySide6.QtWidgets import QDialog, QPushButton

        window = self.open_window()
        seen: list[list[str]] = []

        def run(dialog):
            seen.append([b.text() for b in dialog.findChildren(QPushButton)])
            return 0

        QDialog.exec = run
        window.open_card_editor()
        self.assertTrue(seen, "必须真的打开卡实例编辑")
        self.assertIn("改地点…", seen[0])


class CandidateTests(WindowFixture):
    def test_candidates_follow_selected_map_instance(self) -> None:
        """选 boardC 只给 elsewhere；选 boardA 给 route 的六个地点。"""
        window = self.open_window()
        asked = self.run_card_editor(window, card_id="right",
                                     answers=["home", "boardC", "elsewhere"])
        # 三步询问的顺序固定：① 字段 ② 地图实例 ③ 地点。
        # 注意字段提示里也含「地点」二字（"…的地点字段："），所以按**顺序**取第 3 问，
        # 不能用关键词过滤（我自己踩过：过滤把第 1 问当成地点问了）。
        self.assertGreaterEqual(len(asked), 3, "应依次问字段、实例、地点")
        field_prompt, map_prompt, place_prompt = asked[0], asked[1], asked[2]
        self.assertEqual(field_prompt[1], ["berth", "depot", "home"])
        self.assertEqual(map_prompt[1], ["boardA", "boardB", "boardC"])
        self.assertEqual(place_prompt[1], ["elsewhere"],
                         "候选必须按所选实例（boardC）给")

    def test_same_named_maps_give_same_names_but_instance_differs(self) -> None:
        window = self.open_window()
        asked = self.run_card_editor(window, card_id="right",
                                     answers=["home", "boardB", "camp"])
        self.assertGreaterEqual(len(asked), 3)
        self.assertEqual(asked[2][1], ["start", "port", "camp", "post",
                                       "blankPost", "harbor"],
                         "boardB 给的是 route 定义的地点表")
        self.assertEqual(self.card_values(window.applied, "right")["home"],
                         {"mapId": "boardB", "locationId": "camp"},
                         "写入的 mapId 必须是所选**实例**")


class AdoptTests(WindowFixture):
    def test_location_change_marks_dirty(self) -> None:
        window = self.open_window()
        self.run_card_editor(window, card_id="right",
                             answers=["home", "boardA", "port"])
        self.assertTrue(window._unsaved_changes, "改地点后必须标脏")
        self.assertEqual(self.card_values(window.applied, "right")["home"],
                         {"mapId": "boardA", "locationId": "port"})

    def test_cancel_keeps_project(self) -> None:
        window = self.open_window()
        before = json.dumps(window.applied, sort_keys=True)
        # 第二步返回空 → 取消
        self.run_card_editor(window, card_id="right",
                             answers=["home", ""])
        self.assertEqual(json.dumps(window.applied, sort_keys=True), before,
                         "取消不得改工程")


class CollectionTests(WindowFixture):
    """C396：集合字段的窗口流程（成员显示、操作、目标二元身份）。"""

    def test_append_keeps_inherited_member(self) -> None:
        """`left` 继承 `[boardB/port]`，追加 `boardC/elsewhere` 后两项都在。"""
        window = self.open_window()
        self.run_card_editor(
            window, card_id="left",
            answers=["berth", "追加一项（保留现有成员与顺序）",
                     "boardC", "elsewhere"])
        self.assertEqual(
            self.card_values(window.applied, "left")["berth"],
            [{"mapId": "boardB", "locationId": "port"},
             {"mapId": "boardC", "locationId": "elsewhere"}],
            "继承来的成员必须保留")

    def test_replace_second_member_keeps_first(self) -> None:
        """C395 原例经窗口：替换第二项后第一项仍在。"""
        from native_author import rules_cards as rc
        window = self.open_window()
        setup = rc.edit_override(
            window.applied, "right", "berth", "set",
            [{"mapId": "boardB", "locationId": "camp"},
             {"mapId": "boardA", "locationId": "port"}])
        self.assertTrue(setup.ok, setup.diagnostics)
        window.applied = setup.package
        window._refresh_all()
        self.run_card_editor(
            window, card_id="right",
            answers=["berth", "替换其中一项（按下标身份定位）",
                     "boardA/port", "boardA", "post"])
        self.assertEqual(
            self.card_values(window.applied, "right")["berth"],
            [{"mapId": "boardB", "locationId": "camp"},
             {"mapId": "boardA", "locationId": "post"}])

    def test_cancel_keeps_project(self) -> None:
        window = self.open_window()
        before = json.dumps(window.applied, sort_keys=True)
        self.run_card_editor(window, card_id="left",
                             answers=["berth", ""])
        self.assertEqual(json.dumps(window.applied, sort_keys=True), before,
                         "取消不得改工程")

    def test_remove_needs_no_extra_location_prompt(self) -> None:
        """C397 `QA-M018-REMOVE-TARGET01`：移除只由原成员二元身份完成。

        v1 选完目标又要求选地图实例与地点，还按新选的无关地点报"已移除…"，
        误导作者核对目标。这里断言：不再多问，反馈指向真正的目标。
        """
        from native_author import rules_cards as rc
        window = self.open_window()
        setup = rc.edit_override(
            window.applied, "right", "berth", "set",
            [{"mapId": "boardB", "locationId": "camp"},
             {"mapId": "boardA", "locationId": "port"}])
        self.assertTrue(setup.ok, setup.diagnostics)
        window.applied = setup.package
        window._refresh_all()
        asked = self.run_card_editor(
            window, card_id="right",
            answers=["berth", "移除其中一项", "boardA/port"])
        # 字段、操作、目标 —— 三问为止，不该再问实例与地点
        self.assertEqual(len(asked), 3,
                         f"移除不该追加地点选择，实际问了 {len(asked)} 次")
        self.assertEqual(
            self.card_values(window.applied, "right")["berth"],
            [{"mapId": "boardB", "locationId": "camp"}],
            "只移除 boardA/port，boardB/camp 保留")
        self.assertIn("boardA/port", self.dialog_status(),
                      "反馈要指向真正的被移除目标")

    def test_remove_cancel_keeps_original(self) -> None:
        """对照：取消目标选择后原值保留。"""
        from native_author import rules_cards as rc
        window = self.open_window()
        setup = rc.edit_override(
            window.applied, "right", "berth", "set",
            [{"mapId": "boardB", "locationId": "camp"},
             {"mapId": "boardA", "locationId": "port"}])
        window.applied = setup.package
        window._refresh_all()
        before = json.dumps(window.applied, sort_keys=True)
        self.run_card_editor(window, card_id="right",
                             answers=["berth", "移除其中一项", ""])
        self.assertEqual(json.dumps(window.applied, sort_keys=True), before)


if __name__ == "__main__":
    unittest.main()
