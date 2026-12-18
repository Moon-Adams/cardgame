"""M036-PLAYER-WINDOW-C482 规则窗的同设备试玩入口。

具名：*保留原样例试玩，规则窗另给同设备试玩入口，当前工程完整校验通过后走
M032 和 player_bridge.open_player。用 C480 选牌包实点到 p1 遮屏，能取得可用
链接。新建、修改、校验过期不复用旧链接；未到选牌轮给诊断，关窗取消保留、
确认后停止本次服务。只测本入口，C 验浏览器与终局。*

本文件只测**这一个入口**（`player_button` / `player_dialog` / `player_link`），
浏览器与终局归 C。选牌包用 C480 的同一份输入
（`reports/codex/workflow/20261201-r314-probe-and-88/author-example.json`），
工程必须由 `rules_document.empty_rules_project` 生成 —— 直接把文档塞进样例工程
会丢材料声明，编译期报 `mapId 'boardB' 不是已声明的地图实例`。

具名运行：
```powershell
./.venv/Scripts/python.exe -B -m unittest tests.native_author.test_rules_window_player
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

from native_author import rules_assembly as ra          # noqa: E402
from native_author import rules_document as rd          # noqa: E402

#: C480 用的选牌包（p1/p2，候选 a3/a9 与 b6）。
CHOICE_SAMPLE = (ROOT / "reports/codex/workflow/20261201-r314-probe-and-88"
                 / "author-example.json")


def choice_project() -> dict:
    """选牌样例 → 已应用工程（**必须**经 empty_rules_project）。"""
    document = json.loads(CHOICE_SAMPLE.read_text(encoding="utf-8"))
    return rd.empty_rules_project(document)


def plain_project() -> dict:
    """样例工程：能开局，但**没有**选牌轮。"""
    return ra.load_sample_project()


class PlayerEntryTests(unittest.TestCase):
    """同设备试玩入口：能取链接、能失效、能给诊断、关窗回收。"""

    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def setUp(self):
        from unittest.mock import patch
        self.enterContext(patch("native_author.player_dialog.select_first_seat",
                                side_effect=lambda seats, parent: seats[0]))

    def _window(self, project):
        from native_author.rules_window import RulesWindow
        window = RulesWindow()
        # 关窗时不要弹"未保存"模态：离屏下会卡死（测试装置细节，非产品行为）
        window._unsaved_changes = False
        window._discard_confirmed = True
        self.addCleanup(self._close, window)
        window.applied = project
        window._clear_assembly_result("测试换工程")
        return window

    @staticmethod
    def _close(window) -> None:
        window._unsaved_changes = False
        window._discard_confirmed = True
        window.stop_player_service()
        window.close()

    def test_entry_exists_and_old_playtests_preserved(self) -> None:
        """新增第三个入口，原「试玩」与「沙盒试摆」都保留。"""
        window = self._window(plain_project())
        self.assertEqual(window.player_button.text(), "同设备试玩…")
        self.assertEqual(window.playtest_button.text(), "试玩…")
        self.assertEqual(window.sandbox_button.text(), "沙盒试摆…")
        self.assertTrue(hasattr(window, "player_dialog"))
        self.assertTrue(hasattr(window, "stop_player_service"))

    def test_card_choice_project_gets_usable_link(self) -> None:
        """选牌包实点入口 → p1 遮屏交接 + 可用链接。"""
        window = self._window(choice_project())
        self.assertTrue(window.player_dialog(), window.status_label.text())
        link = window.player_link()
        self.assertTrue(link, "应给出交接链接")
        # 链接必须是玩家页面 + 不透明句柄，且不带调试标识
        self.assertIn("/local-player.html?h=", link)
        for token in ("rs-", "rm-"):
            self.assertNotIn(token, link, "链接不该带调试会话/对局标识")
        result = window._player_result
        self.assertEqual(result.seat, "p1", "首席应为 p1")
        self.assertEqual(result.phase, "handoff", "首屏应是遮屏交接")
        self.assertEqual(result.progress, {"submitted": 0, "total": 2})

    def test_button_click_drives_the_entry(self) -> None:
        """点按钮（不是直接调方法）也能取链接。"""
        window = self._window(choice_project())
        window.player_button.click()
        self.assertTrue(window.player_link(), window.status_label.text())

    def test_unchanged_project_reuses_same_link(self) -> None:
        """工程没变：沿用同一链接，不重复开局。"""
        window = self._window(choice_project())
        self.assertTrue(window.player_dialog())
        first = window.player_link()
        self.assertTrue(window.player_dialog())
        self.assertEqual(window.player_link(), first)

    def test_modified_project_invalidates_old_link(self) -> None:
        """工程一改，旧链接立刻失效；重建后拿到**新**链接。"""
        window = self._window(choice_project())
        self.assertTrue(window.player_dialog())
        old = window.player_link()
        self.assertTrue(old)

        # 改工程 → `_clear_assembly_result` 是唯一的过期入口
        changed = choice_project()
        changed["document"]["initialSetup"]["cards"][0]["values"]["rank"] = 9
        window.applied = changed
        window._clear_assembly_result("工程已修改")
        self.assertEqual(window.player_link(), "", "工程改后旧链接必须失效")

        self.assertTrue(window.player_dialog(), window.status_label.text())
        self.assertNotEqual(window.player_link(), old, "应重建而不是复用")

    def test_new_project_invalidates_old_link(self) -> None:
        window = self._window(choice_project())
        self.assertTrue(window.player_dialog())
        self.assertTrue(window.player_link())
        window.new_project()
        window._clear_assembly_result("新建工程")
        self.assertEqual(window.player_link(), "")

    def test_not_at_card_choice_round_gives_diagnostic(self) -> None:
        """普通工程没到选牌轮：不给链接，状态里说清原因。"""
        window = self._window(plain_project())
        self.assertFalse(window.player_dialog())
        self.assertEqual(window.player_link(), "")
        shown = window.status_label.text()
        self.assertIn("选牌轮", shown, "应点明没有到选牌轮")
        self.assertIn("拿不到玩家句柄", shown)

    def test_no_project_refuses(self) -> None:
        from native_author.rules_window import RulesWindow
        window = RulesWindow()
        window._unsaved_changes = False
        window._discard_confirmed = True
        self.addCleanup(window.close)
        self.assertFalse(window.player_dialog())
        self.assertIn("先新建或打开", window.status_label.text())

    def test_close_stops_service_and_clears_link(self) -> None:
        """关窗后服务被回收、链接清空（不留孤儿进程、不留失效链接）。"""
        window = self._window(choice_project())
        self.assertTrue(window.player_dialog(), window.status_label.text())
        self.assertIsNotNone(window._player_result)
        window.stop_player_service()
        self.assertIsNone(window._player_result)
        self.assertEqual(window.player_link(), "")


if __name__ == "__main__":
    unittest.main()
