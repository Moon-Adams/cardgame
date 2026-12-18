"""M034-SCHEDULE-C478 独立 Qt 自动调度组件（真实 manager）。

具名：*独立 Qt 自动调度组件走真实 manager。只读查看不建链，单步推进与运行到
暂停、恢复区分，换局清空旧状态，关闭后禁用。*

夹具用 `tests/rules_v1/runtime/test_region_checkpoint_session.py` 的同一份
`_fixture_r202_batch.json`；本文件造自己的会话，不导入邻片。

全部动作走面板按钮（`view_button` / `advance_button` / `run_button` /
`resume_button`），不直接调 manager 再手动刷新。

具名运行：
```powershell
./.venv/Scripts/python.exe -B -m unittest tests.native_author.test_debug_schedule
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

from native_author.debug_schedule import SchedulePanel      # noqa: E402
from region_event_session import RegionEventSessionManager    # noqa: E402

FIXTURE = ROOT / "reports/deepseek/_fixture_r202_batch.json"


def counter(prefix: str = "sch") -> object:
    state = {"n": 0}

    def next_id() -> str:
        state["n"] += 1
        return f"{prefix}-cmd-{state['n']}"
    return next_id


def open_author_session(manager, plan_source: str = "author"):
    """用真夹具建会话；experiment 模式要自己给两段。"""
    document = json.loads(FIXTURE.read_text(encoding="utf-8"))
    entry: dict = {"eventId": "ev1"}
    if plan_source == "experiment":
        entry["paymentInvocationIds"] = ["pay1"]
        entry["resultInvocationIds"] = []
    opened = manager.open({
        "package": document,
        "setup": {"regions": [{"id": "table", "members": ["a", "b", "c"]}]},
        "entries": [entry],
        "planSource": plan_source,
    })
    if not opened.get("ok"):
        raise AssertionError(opened)
    return opened


def chain_of(manager, session_id: str):
    """内部调度状态：`None` 表示**还没有建链**。"""
    session = manager.sessions.get(session_id)
    return getattr(session, "schedule", None)


class BindingTests(unittest.TestCase):
    """空绑定禁用；换局清空旧状态。"""

    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def test_empty_binding_disables_everything(self) -> None:
        panel = SchedulePanel()
        self.addCleanup(panel.close)
        self.assertFalse(panel.bound)
        for button in (panel.view_button, panel.advance_button,
                       panel.run_button, panel.resume_button):
            self.assertFalse(button.isEnabled(), "空绑定应禁用")
        self.assertFalse(panel.view_schedule())
        self.assertIn("未绑定", panel.detail_view.toPlainText())

    def test_rebind_clears_old_state(self) -> None:
        """换局后旧显示与旧回执都要清掉。"""
        manager = RegionEventSessionManager()
        first = open_author_session(manager)
        panel = SchedulePanel()
        self.addCleanup(panel.close)
        panel.bind(manager, first["sessionId"], counter())
        self.assertTrue(panel.advance())
        self.assertTrue(panel.detail_view.toPlainText().strip())
        self.assertIsNotNone(panel.last_result)

        second = open_author_session(manager)
        panel.bind(manager, second["sessionId"], counter("sch2"))
        self.assertEqual(panel.detail_view.toPlainText(), "", "换局要清旧显示")
        self.assertIsNone(panel.last_result, "换局要清旧回执")
        self.assertIn(second["sessionId"][:14], panel.label.text())


class ReadOnlyViewTests(unittest.TestCase):
    """**只读查看不建链** —— 本片最关键的一条。"""

    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def test_view_does_not_build_chain(self) -> None:
        manager = RegionEventSessionManager()
        opened = open_author_session(manager)
        session_id = opened["sessionId"]
        panel = SchedulePanel()
        self.addCleanup(panel.close)
        panel.bind(manager, session_id, counter())

        self.assertIsNone(chain_of(manager, session_id), "开局不该已有链")
        self.assertTrue(panel.view_schedule(), panel.detail_view.toPlainText())
        self.assertIsNone(chain_of(manager, session_id),
                          "只读查看**不能**建链")
        # 再查一次也不建
        self.assertTrue(panel.view_schedule())
        self.assertIsNone(chain_of(manager, session_id))

    def test_view_shows_phase_and_counts(self) -> None:
        manager = RegionEventSessionManager()
        opened = open_author_session(manager)
        panel = SchedulePanel()
        self.addCleanup(panel.close)
        panel.bind(manager, opened["sessionId"], counter())
        self.assertTrue(panel.view_schedule())
        shown = panel.detail_view.toPlainText()
        self.assertIn("相位", shown)
        self.assertIn("chainId", shown)
        self.assertIn("limit", shown)
        schedule = (panel.last_result or {}).get("schedule") or {}
        self.assertEqual(schedule.get("phase"), "ready")
        self.assertEqual(schedule.get("attempted"), 0)

    def test_view_does_not_advance(self) -> None:
        manager = RegionEventSessionManager()
        opened = open_author_session(manager)
        session_id = opened["sessionId"]
        panel = SchedulePanel()
        self.addCleanup(panel.close)
        panel.bind(manager, session_id, counter())
        before = manager.view_region_schedule(session_id)
        panel.view_schedule()
        after = manager.view_region_schedule(session_id)
        self.assertEqual(before.get("schedule"), after.get("schedule"),
                         "只读查看不该改变调度视图")


class ActionTests(unittest.TestCase):
    """单步推进、运行到暂停、恢复三者要能区分。"""

    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def _panel(self):
        manager = RegionEventSessionManager()
        opened = open_author_session(manager)
        panel = SchedulePanel()
        self.addCleanup(panel.close)
        panel.bind(manager, opened["sessionId"], counter())
        return manager, opened["sessionId"], panel

    def test_advance_moves_one_step_and_builds_chain(self) -> None:
        manager, session_id, panel = self._panel()
        self.assertTrue(panel.advance(), panel.detail_view.toPlainText())
        schedule = (panel.last_result or {}).get("schedule") or {}
        self.assertEqual(schedule.get("attempted"), 1, "走一步只推一段")
        self.assertIsNotNone(chain_of(manager, session_id),
                             "写命令会建链")
        # 回执要带下一项位置，作者才知道停在哪
        self.assertIn("下一项", panel.detail_view.toPlainText())

    def test_run_reaches_pause_and_reports_phase(self) -> None:
        manager, session_id, panel = self._panel()
        self.assertTrue(panel.run(), panel.detail_view.toPlainText())
        schedule = (panel.last_result or {}).get("schedule") or {}
        # 本夹具没有更多工作，run 会到 quiescent（不是预算/断点暂停）
        self.assertIn(schedule.get("phase"),
                      ("quiescent", "budget_pause", "breakpoint"))
        shown = panel.detail_view.toPlainText()
        self.assertIn("相位", shown)
        if schedule.get("phase") == "quiescent":
            self.assertIn("静止", shown)

    def test_resume_from_quiescent_is_not_an_error(self) -> None:
        """静止时恢复只提示"没有待处理事项"，不是失败。"""
        manager, session_id, panel = self._panel()
        self.assertTrue(panel.run())
        self.assertEqual(((panel.last_result or {}).get("schedule") or {}
                          ).get("phase"), "quiescent")
        # 静止态下再点恢复
        self.assertTrue(panel.resume(), panel.detail_view.toPlainText())
        reply = panel.last_result or {}
        self.assertTrue(reply.get("ok"), "静止态恢复不是失败")
        self.assertIn("没有待处理事项", panel.detail_view.toPlainText())

    def test_advance_and_run_are_distinguishable(self) -> None:
        """走一步只推一段；运行会推到非 ready。两者计数不同。"""
        manager, session_id, panel = self._panel()
        panel.advance()
        after_advance = ((panel.last_result or {}).get("schedule") or {}
                         ).get("attempted")
        panel.run()
        after_run = (panel.last_result or {}).get("schedule") or {}
        self.assertEqual(after_advance, 1)
        self.assertNotEqual(after_run.get("phase"), "ready",
                            "运行到暂停后不该还在 ready")


class RejectionTests(unittest.TestCase):
    """非 author 会话的写动作被拒；只读查看仍可用。"""

    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def test_experiment_session_write_refused(self) -> None:
        manager = RegionEventSessionManager()
        opened = open_author_session(manager, plan_source="experiment")
        panel = SchedulePanel()
        self.addCleanup(panel.close)
        panel.bind(manager, opened["sessionId"], counter())
        self.assertFalse(panel.advance())
        shown = panel.detail_view.toPlainText()
        self.assertIn("author", shown, "应说明只接 author 来源")
        self.assertIn("失败", shown)
        reply = panel.last_result or {}
        self.assertFalse(reply.get("ok"))
        self.assertEqual(reply.get("stage"), "command")

    def test_experiment_session_readonly_view_still_works(self) -> None:
        manager = RegionEventSessionManager()
        opened = open_author_session(manager, plan_source="experiment")
        panel = SchedulePanel()
        self.addCleanup(panel.close)
        panel.bind(manager, opened["sessionId"], counter())
        self.assertTrue(panel.view_schedule(),
                        "只读查看不受 author 限制")

    def test_closed_session_disables_by_rebind(self) -> None:
        """会话关掉后重新绑定为空，动作禁用。"""
        manager = RegionEventSessionManager()
        opened = open_author_session(manager)
        panel = SchedulePanel()
        self.addCleanup(panel.close)
        panel.bind(manager, opened["sessionId"], counter())
        manager.command(opened["sessionId"], "cl", "close", {})
        panel.bind(None, "", None)
        for button in (panel.view_button, panel.advance_button,
                       panel.run_button, panel.resume_button):
            self.assertFalse(button.isEnabled())


if __name__ == "__main__":
    unittest.main()
