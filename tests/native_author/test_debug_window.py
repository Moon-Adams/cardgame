"""M034 调试面板与规则窗接线（M034-DEBUG-CONTROL-C467）。

具名：**用 M033 编译会话与 M023 的输入完成单步、继续、断点、重开和关闭；
只读查看保留状态，命令失败保留原会话。**

本文件验**界面**：规则窗持有的 `RegionEventSessionManager` 与面板按钮。
控制层本身在 `test_debug_session.py`（两事件包也由它提供，避免两处各造一份）。

具名运行：
```powershell
./.venv/Scripts/python.exe -B -m unittest tests.native_author.test_debug_window
```
"""
from __future__ import annotations

import copy
import json
import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "python"), str(ROOT / "tools")]
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from tests.native_author.test_debug_session import (   # noqa: E402
    FIRST, SECOND, two_event_document,
)

from native_author import rules_assembly as ra          # noqa: E402
from native_author.debug_window import (               # noqa: E402
    DebugControlPanel, _split_ids,
)


class SplitIdsTests(unittest.TestCase):
    """断点输入行的解析（空行 = 清空）。"""

    def test_comma_and_space(self) -> None:
        self.assertEqual(_split_ids("a, b"), ["a", "b"])
        self.assertEqual(_split_ids("a b"), ["a", "b"])
        self.assertEqual(_split_ids(" a ，b、c "), ["a", "b", "c"])

    def test_empty_means_clear(self) -> None:
        self.assertEqual(_split_ids(""), [])
        self.assertEqual(_split_ids("   "), [])


class PanelTests(unittest.TestCase):
    """面板本身：未开局与绑定后的按钮状态。"""

    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def test_buttons_and_placeholder(self) -> None:
        panel = DebugControlPanel()
        self.addCleanup(panel.close)
        self.assertEqual(panel.step_button.text(), "单步")
        self.assertEqual(panel.run_button.text(), "继续")
        self.assertEqual(panel.breakpoint_button.text(), "设断点")
        self.assertEqual(panel.restart_button.text(), "重开")
        self.assertEqual(panel.close_button.text(), "关闭会话")
        self.assertEqual(panel.status_button.text(), "只读查看")

    def test_no_session_refuses_with_message(self) -> None:
        seen: list[tuple[str, bool]] = []
        panel = DebugControlPanel(notify=lambda text, error=False:
                                  seen.append((text, error)))
        self.addCleanup(panel.close)
        self.assertFalse(panel.step())
        self.assertTrue(seen, "未开局时要点明原因")
        self.assertIn("开局", seen[-1][0])
        self.assertTrue(seen[-1][1], "应标为错误")

    def test_close_disabled_until_session(self) -> None:
        panel = DebugControlPanel()
        self.addCleanup(panel.close)
        self.assertFalse(panel.close_button.isEnabled())
        self.assertFalse(panel.step_button.isEnabled())


class WindowWiringTests(unittest.TestCase):
    """规则窗：持有同一个 manager、按钮驱动真实会话。"""

    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def _window(self, document=None):
        from native_author.rules_window import RulesWindow
        window = RulesWindow()
        self.addCleanup(window.close)
        if document is None:
            window.applied = ra.load_sample_project()
        else:
            # 由两事件文档造一个已应用工程（保持既有工程形状）
            project = copy.deepcopy(ra.load_sample_project())
            project["document"] = document
            window.applied = project
        return window

    def test_panel_present_and_initially_unbound(self) -> None:
        window = self._window()
        self.assertIsNotNone(window._debug_control)
        self.assertIsNone(window._debug_session)
        self.assertIsNone(window._debug_manager, "开局前不该先建 manager")

    def test_start_binds_session_and_shares_one_manager(self) -> None:
        window = self._window()
        self.assertTrue(window.run_debug_start(), window.status_label.text())
        self.assertIsNotNone(window._debug_manager)
        self.assertIsNotNone(window._debug_session)
        # C474：面板驱动的是**同一个** manager 里的会话
        self.assertIs(window._debug_session.manager, window._debug_manager)
        self.assertIs(window._debug_control.session, window._debug_session)
        self.assertIn(window._debug_session.session_id,
                      window._debug_manager.sessions)

    def test_manager_is_reused_across_starts(self) -> None:
        """两次开局必须复用同一个 manager，否则会话按 id 找不到。"""
        window = self._window()
        self.assertTrue(window.run_debug_start())
        manager = window._debug_manager
        first = window._debug_session.session_id
        self.assertTrue(window.run_debug_start())
        self.assertIs(window._debug_manager, manager)
        self.assertIn(window._debug_session.session_id, manager.sessions)
        self.assertNotEqual(window._debug_session.session_id, first)

    def test_full_author_sequence_on_two_events(self) -> None:
        """选包级动作链：只读 → 单步 → 断点 → 继续 → 清断点 → 重开 → 关闭。"""
        window = self._window(two_event_document())
        self.assertTrue(window.run_debug_start(), window.status_label.text())
        panel = window._debug_control
        session = window._debug_session

        # ① 只读查看：不执行
        self.assertTrue(panel.refresh())
        self.assertIn("只读查看完成", window.status_label.text())
        self.assertEqual(session.status().pending(), [FIRST, SECOND])

        # ② 单步：只走第一件
        self.assertTrue(panel.step())
        self.assertIn("执行 " + FIRST, window.status_label.text())
        self.assertEqual(session.status().pending(), [SECOND])

        # ③ 断点设在第二件
        panel.breakpoint_edit.setText(SECOND)
        self.assertTrue(panel.apply_breakpoints())
        self.assertEqual(session.breakpoints, (SECOND,))

        # ④ 继续：停在断点前
        self.assertTrue(panel.run())
        self.assertIn("paused-at-breakpoint", panel.trace_view.toPlainText())
        self.assertEqual(session.status().pending(), [SECOND])

        # ⑤ 清断点后继续：走完
        panel.breakpoint_edit.setText("")
        self.assertTrue(panel.apply_breakpoints())
        self.assertTrue(panel.run())
        self.assertIn("执行 " + SECOND, window.status_label.text())
        self.assertEqual(session.status().pending(), [])

        # ⑥ 重开：回到待执行两件
        before = session.session_id
        self.assertTrue(panel.restart())
        self.assertNotEqual(window._debug_session.session_id, before)
        self.assertEqual(window._debug_session.status().pending(),
                         [FIRST, SECOND])

        # ⑦ 关闭：之后按钮被拒
        self.assertTrue(panel.close_session())
        self.assertIn("会话已关闭", window.status_label.text())
        self.assertTrue(window._debug_session.closed)
        self.assertFalse(panel.step())
        self.assertIn("关闭", window.status_label.text())

    def test_failed_command_keeps_session(self) -> None:
        """命令失败保留原会话：面板仍能只读查看。"""
        window = self._window(two_event_document())
        self.assertTrue(window.run_debug_start())
        panel = window._debug_control
        session = window._debug_session
        before = session.session_id
        # 绕过文本框直接发一条缺列表的断点命令
        rejected = session.send("breakpoints", {})
        self.assertFalse(rejected.ok)
        self.assertEqual(session.session_id, before)
        self.assertTrue(panel.refresh(), "被拒后仍应能只读查看")
        self.assertEqual(session.status().pending(), [FIRST, SECOND])

    def test_panel_reports_actual_region_and_cards(self) -> None:
        """回包展示要含区域与牌的**实际值**，不是只有状态。"""
        window = self._window(two_event_document())
        self.assertTrue(window.run_debug_start())
        panel = window._debug_control
        panel.step()
        panel.step()
        shown = panel.trace_view.toPlainText()
        self.assertIn("区域", shown)
        self.assertIn("牌", shown)
        self.assertIn("仍待执行：空", shown)


#: 配了**真条件**的样例：`inspectRank` 在 `s2` 用 `condition.graph` 读左右牌点数。
#: 用它才能验到「条件真的被判定」，而不是清一色 `not_configured`。
CONDITIONED_SAMPLE = (ROOT / "reports/codex/TASK-00-15/20261130-round274"
                      / "author-example.json")


def conditioned_control(with_opener: bool = False):
    """单步 `turnCard` 到 `s2` 后返回 `(manager, DebugSession)`。

    `with_opener=True` 时给一个真 `opener`（重开要用它）；默认不给，
    免得不需要重开的用例多跑一次编译开局。
    """
    from region_event_session import RegionEventSessionManager
    from native_author import debug_session as ds
    manager = RegionEventSessionManager()
    package = json.loads(CONDITIONED_SAMPLE.read_text(encoding="utf-8"))
    entries = [{"eventId": "turnCard", "payment": [], "result": []}]
    opened = manager.open({
        "package": package,
        "planSource": "author",
        "entries": entries,
        "selections": [],
    })
    if not opened.get("ok"):
        raise AssertionError(opened)

    opener = None
    if with_opener:
        from native_author import debug_adapter as da

        def opener():
            reply = manager.open({
                "package": package,
                "planSource": "author",
                "entries": entries,
                "selections": [],
            })
            return da.DebugResult(
                bool(reply.get("ok")), stage="open",
                session=dict(reply) if isinstance(reply, dict) else None,
                generation=None, identity=None, diagnostics=[])

    control = ds.DebugSession(manager, opened["sessionId"], label="预览",
                              opener=opener)
    control.step()                       # 走到 s2，inspectRank 才有条件可判
    return manager, control


class PreviewTests(unittest.TestCase):
    """M034-PREVIEW-C478：资格预览 / 记录匹配 / 条件批次 **三项只读**。

    具名：*DebugControlPanel 已绑定的同局执行前后，以事件 id 查看资格、订阅和
    条件批次。三项只读，不消耗待办，不改变断点和记录。关闭、重开后不复用旧结果。*
    """

    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def _panel(self, control):
        panel = DebugControlPanel()
        self.addCleanup(panel.close)
        panel.bind(control)
        return panel

    def test_three_buttons_exist_and_disable_without_session(self) -> None:
        panel = DebugControlPanel()
        self.addCleanup(panel.close)
        self.assertEqual(panel.preview_condition_button.text(), "资格预览")
        self.assertEqual(panel.preview_records_button.text(), "记录匹配")
        self.assertEqual(panel.preview_batch_button.text(), "条件批次")
        for button in (panel.preview_condition_button,
                       panel.preview_records_button,
                       panel.preview_batch_button):
            self.assertFalse(button.isEnabled(), "没有会话时预览应禁用")

    def test_condition_preview_reports_real_outcome(self) -> None:
        """配了条件的事件要出**真结论**，并明确「请求完成」不等于「条件成立」。"""
        _, control = conditioned_control()
        panel = self._panel(control)
        panel.preview_event_box.setCurrentText("inspectRank")
        self.assertTrue(panel.preview_condition())
        shown = panel.preview_view.toPlainText()
        self.assertIn("inspectRank", shown)
        self.assertIn("请求完成", shown)
        self.assertIn("不是'条件成立'", shown)
        # 真判定结果（左牌 8 vs 右牌原值 → gt 出口）
        self.assertIn("higher-exit", shown)
        self.assertNotIn("not_configured", shown)

    def test_records_and_batch_preview_run(self) -> None:
        _, control = conditioned_control()
        panel = self._panel(control)
        self.assertTrue(panel.preview_records())
        self.assertIn("记录匹配", panel.preview_view.toPlainText())
        self.assertIn("recordCount", panel.preview_view.toPlainText())
        self.assertTrue(panel.preview_batch())
        batch = panel.preview_view.toPlainText()
        self.assertIn("条件批次", batch)
        self.assertIn("hasErrors", batch)

    def test_preview_is_read_only(self) -> None:
        """三项预览都**不消耗待办、不改变断点和记录、不推进 revision**。"""
        _, control = conditioned_control()
        panel = self._panel(control)
        control.set_breakpoints(["turnCard"])
        before = control.status()
        before_pending = before.pending()
        before_revision = before.value("revision")
        before_records = before.value("regionRecordSeq")
        before_breakpoints = control.breakpoints

        panel.preview_event_box.setCurrentText("inspectRank")
        panel.preview_condition()
        panel.preview_records()
        panel.preview_batch()

        after = control.status()
        self.assertEqual(after.pending(), before_pending, "预览不该消耗待办")
        self.assertEqual(after.value("revision"), before_revision,
                         "预览不该推进 revision")
        self.assertEqual(after.value("regionRecordSeq"), before_records,
                         "预览不该增加记录")
        self.assertEqual(control.breakpoints, before_breakpoints,
                         "预览不该改断点")
        # 也不该占掉单步的幂等缓存：之后仍能正常单步
        later = control.run()
        self.assertTrue(later.ok, later.error)

    def test_preview_refuses_without_event_id(self) -> None:
        _, control = conditioned_control()
        panel = self._panel(control)
        panel.preview_event_box.setCurrentText("")
        self.assertFalse(panel.preview_condition())
        self.assertIn("事件 id", panel.preview_view.toPlainText())

    def test_disabled_after_close_and_cleared_on_rebind(self) -> None:
        """关闭后禁用；重新绑定时清掉旧预览结果（旧局结论对新局无意义）。"""
        _, control = conditioned_control()
        panel = self._panel(control)
        panel.preview_event_box.setCurrentText("inspectRank")
        panel.preview_condition()
        self.assertTrue(panel.preview_view.toPlainText().strip())

        control.close()
        panel.bind(control)
        for button in (panel.preview_condition_button,
                       panel.preview_records_button,
                       panel.preview_batch_button):
            self.assertFalse(button.isEnabled(), "关闭后预览应禁用")
        self.assertEqual(panel.preview_view.toPlainText(), "",
                         "重新绑定要清掉旧预览")

    def test_restart_does_not_reuse_old_preview(self) -> None:
        """点「重开」后旧预览必须清空，新局自己出结果（C482）。

        C482：旧用例 `control.restart()` 之后**手动** `panel.bind(control)`，
        绕过了界面实际路径，于是「点按钮会不会清预览」这点从没被验过。
        这里改成真的点 `restart_button`。
        """
        _, control = conditioned_control(with_opener=True)
        panel = self._panel(control)
        panel.preview_event_box.setCurrentText("inspectRank")
        panel.preview_condition()
        old = panel.preview_view.toPlainText()
        self.assertIn("higher-exit", old)
        old_match = getattr(control, "match_id", None)

        # **点按钮**，不手动 bind
        panel.restart_button.click()
        self.assertEqual(panel.preview_view.toPlainText(), "",
                         "重开后不该还留着上一局结论")
        self.assertEqual(panel.trace_view.toPlainText().find("higher-exit"),
                         -1, "旧回包不该留在追踪区")

        panel.preview_batch()
        fresh = panel.preview_view.toPlainText()
        self.assertTrue(fresh.strip(), "新局要能自己出预览结果")
        self.assertNotEqual(fresh, old, "新局结果是新的一次请求")
        new_match = getattr(control, "match_id", None)
        if old_match is not None and new_match is not None:
            self.assertNotEqual(new_match, old_match,
                                "重开应换新局编号")

    def test_event_candidates_come_from_session(self) -> None:
        """下拉候选来自**本局已知事件**（最近一条回包的执行/待执行 + 断点），并可手填。

        注意：本片不读工程文档，所以下拉**不是**完整事件表 —— 这里只断言
        "会话暴露过的事件会出现"和"可以手填"，不假装它有全量清单。
        """
        _, control = conditioned_control()
        panel = self._panel(control)          # 此时 last 是 step：已执行 turnCard
        items = [panel.preview_event_box.itemText(index)
                 for index in range(panel.preview_event_box.count())]
        self.assertTrue(items, "应能从本局拿到事件候选")
        self.assertIn("turnCard", items, "刚执行过的事件应出现在候选里")
        self.assertTrue(panel.preview_event_box.isEditable(),
                        "下拉是候选，必须允许手填工程里的其它事件")
        # 设了断点后重新绑定，断点事件也进候选
        control.set_breakpoints(["inspectRank"])
        panel.bind(control)
        refreshed = [panel.preview_event_box.itemText(index)
                     for index in range(panel.preview_event_box.count())]
        self.assertIn("inspectRank", refreshed, "断点事件也属本局已知")


class PreviewWindowTests(unittest.TestCase):
    """规则窗里的预览控件：绑的是同一个会话。"""

    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def test_window_panel_previews_same_session(self) -> None:
        from native_author.rules_window import RulesWindow
        window = RulesWindow()
        self.addCleanup(window.close)
        window.applied = ra.load_sample_project()
        self.assertTrue(window.run_debug_start(), window.status_label.text())
        panel = window._debug_control
        # 未开局前禁用，开局后可用
        self.assertTrue(panel.preview_batch_button.isEnabled())
        self.assertTrue(panel.preview_records())
        self.assertIn("记录匹配", panel.preview_view.toPlainText())


#: 检查点/调度共用的真夹具（与既有检查点测试同一份，能真造检查点）。
PANEL_FIXTURE = ROOT / "reports/deepseek/_fixture_r202_batch.json"


def _wrapper(reply):
    """`DebugSession.opener` 期望的对象形状（`ok` + `session`）。"""
    from native_author import debug_adapter as da
    return da.DebugResult(bool(reply.get("ok")), stage="open",
                          session=dict(reply), generation=None,
                          identity=None, diagnostics=[])


def panel_control():
    """真夹具上的 `(manager, DebugSession)`，带可用 `opener`（重开要用）。"""
    from region_event_session import RegionEventSessionManager
    from native_author import debug_session as session_module
    manager = RegionEventSessionManager()

    def payload():
        return {
            "package": json.loads(PANEL_FIXTURE.read_text(encoding="utf-8")),
            "setup": {"regions": [{"id": "table",
                                   "members": ["a", "b", "c"]}]},
            "entries": [{"eventId": "ev1"}],
            "planSource": "author",
        }

    opened = manager.open(payload())
    if not opened.get("ok"):
        raise AssertionError(opened)
    control = session_module.DebugSession(
        manager, opened["sessionId"], label="集成",
        opener=lambda: _wrapper(manager.open(payload())))
    return manager, control


class PanelIntegrationTests(unittest.TestCase):
    """M034-PANEL-C486：把两个已签组件装进 DebugControlPanel。

    具名：*在现有 DebugControlPanel 装入 CheckpointPanel、SchedulePanel。
    同一 DebugSession 的 manager、session_id、next_command_id 共享，真实规则窗
    点按钮验证，查看不发写命令。从当前会话冻结、查看、裁决，调度断点暂停后
    恢复并显示最新执行记录。重开成功换局清旧，重开失败保留，关闭禁用。*
    """

    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def _panel(self, control=None):
        panel = DebugControlPanel()
        self.addCleanup(panel.close)
        if control is None:
            _, control = panel_control()
        panel.bind(control)
        return panel, control

    def test_both_panels_mounted(self) -> None:
        """两个组件都装上了；未绑定时禁用、绑定后可用。"""
        fresh = DebugControlPanel()
        self.addCleanup(fresh.close)
        self.assertIsNotNone(fresh.checkpoint_panel)
        self.assertIsNotNone(fresh.schedule_panel)
        # 新面板**未绑定** → 两个子面板都禁用
        self.assertFalse(fresh.checkpoint_panel.freeze_button.isEnabled())
        self.assertFalse(fresh.schedule_panel.view_button.isEnabled())
        # 绑定真实会话后可用
        _, control = panel_control()
        fresh.bind(control)
        self.assertTrue(fresh.checkpoint_panel.freeze_button.isEnabled())
        self.assertTrue(fresh.schedule_panel.view_button.isEnabled())

    def test_shares_one_session(self) -> None:
        """三个面板指向**同一条**会话：同一 manager、同一 sessionId。"""
        panel, control = self._panel()
        for child in (panel.checkpoint_panel, panel.schedule_panel):
            self.assertIs(child._manager, control.manager,
                          "必须共用同一个 manager")
            self.assertEqual(child._session_id, control.session_id,
                             "必须共用同一个 sessionId")

    def test_shared_command_counter_advances_across_panels(self) -> None:
        """命令号来自**同一个**计数器：两个面板取号连续递增。

        `session.next_command_id` 每次取都是新的绑定 method 对象，不能按 `is`
        比；按"同一函数 + 同一会话"和"取号连续"判才成立。
        """
        panel, control = self._panel()
        cp_next = panel.checkpoint_panel._next_command_id
        sch_next = panel.schedule_panel._next_command_id
        self.assertIs(getattr(cp_next, "__func__", cp_next),
                      control.next_command_id.__func__)
        self.assertIs(getattr(cp_next, "__self__", None), control)
        first = cp_next()
        second = sch_next()
        self.assertNotEqual(first, second, "两面板取号不能相同")
        # 同一个计数器：后取的号一定排在前面那个之后
        self.assertTrue(second.endswith(
            str(int(second.rsplit("-", 1)[-1]))))
        self.assertEqual(int(second.rsplit("-", 1)[-1]),
                         int(first.rsplit("-", 1)[-1]) + 1,
                         "命令号应连续递增（共用一个计数器）")

    def test_freeze_view_arbitrate_from_current_session(self) -> None:
        """从当前会话冻结、查看、裁决——都点按钮。"""
        panel, control = self._panel()
        # 待办未清 → 冻结被拒
        self.assertFalse(panel.checkpoint_panel.freeze())
        self.assertIn("queue_not_drained",
                      panel.checkpoint_panel.detail_view.toPlainText())
        # 清完待办 → 冻结成功
        self.assertTrue(panel.step(), panel.trace_view.toPlainText())
        self.assertTrue(panel.checkpoint_panel.freeze(),
                        panel.checkpoint_panel.detail_view.toPlainText())
        checkpoint_id = ((panel.checkpoint_panel.last_result or {}
                          ).get("checkpoint") or {}).get("checkpointId")
        self.assertTrue(checkpoint_id)
        # 列表 + 查看
        self.assertTrue(panel.checkpoint_panel.list_checkpoints())
        self.assertTrue(panel.checkpoint_panel.view_checkpoint())
        shown = panel.checkpoint_panel.detail_view.toPlainText()
        self.assertIn("冻结资格", shown)
        # 裁决
        self.assertTrue(panel.checkpoint_panel.arbitrate())
        self.assertEqual((panel.checkpoint_panel.last_result or {}
                          ).get("checkpointId"), checkpoint_id)

    def test_viewing_does_not_consume_write_command_ids(self) -> None:
        """查看/列表**不发写命令**：命令号计数不动。"""
        panel, control = self._panel()
        panel.step()
        panel.checkpoint_panel.freeze()
        before = control._sequence
        panel.checkpoint_panel.list_checkpoints()
        panel.checkpoint_panel.view_checkpoint()
        panel.schedule_panel.view_schedule()
        self.assertEqual(control._sequence, before,
                         "只读查看不该消耗写命令号")

    def test_schedule_view_does_not_build_chain(self) -> None:
        panel, control = self._panel()
        session = control.manager.sessions.get(control.session_id)
        self.assertIsNone(getattr(session, "schedule", None))
        self.assertTrue(panel.schedule_panel.view_schedule())
        self.assertIsNone(getattr(session, "schedule", None),
                          "只读查看不能建链")

    def test_schedule_shows_latest_record(self) -> None:
        """调度推进后显示最新执行记录（相位/进度/下一项）。"""
        panel, control = self._panel()
        self.assertTrue(panel.schedule_panel.advance(),
                        panel.schedule_panel.detail_view.toPlainText())
        shown = panel.schedule_panel.detail_view.toPlainText()
        for key in ("相位", "chainId", "进度", "下一项"):
            self.assertIn(key, shown, f"调度回执应显示 {key}")
        self.assertIsNotNone(getattr(
            control.manager.sessions.get(control.session_id),
            "schedule", None), "写命令后才建链")

    def test_restart_rebinds_children_to_new_session(self) -> None:
        """重开成功：换局并把两个子面板**重绑到新局**、清掉旧显示。"""
        panel, control = self._panel()
        panel.step()
        panel.checkpoint_panel.freeze()
        old_id = control.session_id
        old_shown = panel.checkpoint_panel.detail_view.toPlainText()
        self.assertTrue(old_shown.strip(), "重开前应有旧显示")

        self.assertTrue(panel.restart(), panel.trace_view.toPlainText())
        new_id = control.session_id
        self.assertNotEqual(new_id, old_id, "重开应换会话")
        for child in (panel.checkpoint_panel, panel.schedule_panel):
            self.assertEqual(child._session_id, new_id,
                             "重开后子面板必须指向新会话")
        self.assertEqual(panel.checkpoint_panel.detail_view.toPlainText(), "",
                         "重开后旧检查点显示要清掉")

    def test_restart_failure_keeps_old_session(self) -> None:
        """重开失败：保留原会话，子面板仍指向它。"""
        panel, control = self._panel()
        old_id = control.session_id
        control.opener = None            # 让重开如实失败
        self.assertFalse(panel.restart())
        self.assertEqual(control.session_id, old_id, "失败不该换会话")
        for child in (panel.checkpoint_panel, panel.schedule_panel):
            self.assertEqual(child._session_id, old_id, "失败后仍指原会话")

    def test_close_disables_children(self) -> None:
        panel, control = self._panel()
        self.assertTrue(panel.close_session(), panel.trace_view.toPlainText())
        self.assertFalse(panel.checkpoint_panel.freeze_button.isEnabled())
        self.assertFalse(panel.schedule_panel.view_button.isEnabled())

    def test_unbind_disables_children(self) -> None:
        panel, _ = self._panel()
        panel.bind(None)
        self.assertFalse(panel.checkpoint_panel.freeze_button.isEnabled())
        self.assertFalse(panel.schedule_panel.view_button.isEnabled())

    def test_real_rules_window_mounts_both_panels(self) -> None:
        """真实规则窗开局后，两个子面板跟着可用并共享同一会话。"""
        from native_author.rules_window import RulesWindow
        window = RulesWindow()
        self.addCleanup(window.close)
        window.applied = ra.load_sample_project()
        self.assertTrue(window.run_debug_start(), window.status_label.text())
        panel = window._debug_control
        control = window._debug_session
        self.assertIsNotNone(panel.checkpoint_panel)
        self.assertIsNotNone(panel.schedule_panel)
        for child in (panel.checkpoint_panel, panel.schedule_panel):
            self.assertIs(child._manager, window._debug_manager,
                          "子面板必须用窗口持有的同一个 manager")
            self.assertEqual(child._session_id, control.session_id)
        # 调度只读查看在真实窗里也能用，且不建链
        self.assertTrue(panel.schedule_panel.view_schedule())
        session = window._debug_manager.sessions.get(control.session_id)
        self.assertIsNone(getattr(session, "schedule", None))


class C487HostRecordTests(unittest.TestCase):
    """C487：子面板写了东西，**主执行记录**也要跟着更新。

    旧实现把两个子面板的 `changed` 直接转发出去，主记录只在 `_report` 里写，
    于是「裁决把 ev2 入了队」「调度恢复推进了版本」在主记录上看不到。
    """

    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def _panel(self):
        panel = DebugControlPanel()
        self.addCleanup(panel.close)
        return panel

    def test_arbitration_writes_pending_into_host_record(self) -> None:
        """裁决后主记录出现 ev2 待办，且与「已执行」分开。"""
        from types import SimpleNamespace

        panel = self._panel()
        panel.bind(SimpleNamespace(describe=lambda: "会话", last=None,
                                   breakpoints=()))
        panel.checkpoint_panel.last_result = {
            "ok": True,
            "arbitration": {
                "items": [
                    {"candidateId": "cand-1", "status": "picked",
                     "key": {"eventId": "ev2", "targetInstance": "main#1"}},
                    {"candidateId": "cand-2", "status": "skipped",
                     "reason": "quota"},
                ]},
            "queued": ["ev-1-cand-1"],
        }
        panel.checkpoint_panel.changed.emit()
        shown = panel.trace_view.toPlainText()
        self.assertIn("获选入队：ev2", shown)
        self.assertIn("待执行", shown)
        self.assertNotIn("已执行：ev2", shown,
                         "入队不等于已经执行")
        self.application.processEvents()

    def test_schedule_resume_writes_version_and_executed(self) -> None:
        """调度恢复后主记录出现 revision 与实际执行的事件。"""
        from types import SimpleNamespace

        panel = self._panel()
        panel.bind(SimpleNamespace(describe=lambda: "会话", last=None,
                                   breakpoints=()))
        panel.schedule_panel.last_result = {
            "ok": True,
            "revision": 1,
            "schedule": {"phase": "budget_pause", "revision": 0},
            "trace": [],
            "traceAll": [{"eventId": "ev1", "phase": "failed"},
                         {"eventId": "ev2"}],
        }
        panel.schedule_panel.changed.emit()
        shown = panel.trace_view.toPlainText()
        self.assertIn("revision", shown, "版本要写进主记录")
        self.assertIn("1", shown)
        self.assertIn("本次执行：ev1", shown)
        self.application.processEvents()

    def test_read_only_view_does_not_overwrite_host_record(self) -> None:
        """只读查看不动主记录。

        C488 第 2 条：真实 `view_region_schedule` **只有** `ok`/`protocolVersion`/
        `schedule`，没有写回执才有的顶层 `revision` 与 `traceAll`。旧用例注入的
        查看回包带着 `revision`，与实际不符，这里改成真实形状。
        """
        from types import SimpleNamespace

        panel = self._panel()
        panel.bind(SimpleNamespace(describe=lambda: "会话", last=None,
                                   breakpoints=()))
        # 一次写入：带顶层 revision 与 traceAll
        panel.schedule_panel.last_result = {
            "ok": True, "revision": 1,
            "schedule": {"phase": "budget_pause"},
            "traceAll": [{"eventId": "ev1"}],
        }
        panel.schedule_panel.changed.emit()
        first = panel.trace_view.toPlainText()
        self.assertIn("ev1", first)

        # 真实「查看」的回包形状：没有 revision、没有 traceAll
        panel.schedule_panel.last_result = {
            "ok": True,
            "protocolVersion": 1,
            "schedule": {"phase": "budget_pause", "chainId": "chain-x"},
        }
        panel.schedule_panel.changed.emit()
        self.assertEqual(panel.trace_view.toPlainText(), first,
                         "查看不该覆盖最近执行")
        self.application.processEvents()


class C490PendingDrainTests(unittest.TestCase):
    """C490：同一局里待办**由有到空**，主记录两行都要跟着走。

    缺陷：`_pending_event_ids` 固定用 `host-pending-readonly` 做请求号，
    管理器按「同局 + 同请求号」重放首个断点状态，于是首次恢复后
    待执行仍显示 ev1。现在优先用写回包顶层 `pending`（空列表直接表示空），
    需要另行查询时每次用新的独立只读号。
    """

    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def _panel(self):
        panel = DebugControlPanel()
        self.addCleanup(panel.close)
        return panel

    def _bind(self, panel, session_id="rs-c490"):
        from types import SimpleNamespace

        panel.bind(SimpleNamespace(describe=lambda: "会话", last=None,
                                   breakpoints=(),
                                   session_id=session_id))

    def _lines(self, shown: str) -> dict[str, str]:
        found: dict[str, str] = {}
        for line in shown.splitlines():
            text = line.strip()
            for label in ("本次执行", "待执行"):
                if text.startswith(label + "：") or text.startswith(label + ":"):
                    found[label] = text.split("：", 1)[-1].split(":", 1)[-1]
        return found

    def test_pending_goes_from_occupied_to_empty(self) -> None:
        """同局：先有待办，写回包 pending 为空后两行都变为空。"""
        panel = self._panel()
        self._bind(panel)

        # 一次写入回执：本次执行 ev1，待办仍是 ev1
        panel.schedule_panel.last_result = {
            "ok": True, "revision": 1,
            "schedule": {"phase": "budget_pause"},
            "traceAll": [{"eventId": "ev1"}],
            "pending": [{"itemId": "rs-c490#1", "eventId": "ev1"}],
        }
        panel.schedule_panel.changed.emit()
        first = self._lines(panel.trace_view.toPlainText())
        self.assertEqual(first.get("本次执行"), "ev1")
        self.assertEqual(first.get("待执行"), "ev1",
                         "首轮待办应显示 ev1")

        # 再一次写入回执：**pending 为空列表**，本次执行 ev2
        panel.schedule_panel.last_result = {
            "ok": True, "revision": 2,
            "schedule": {"phase": "budget_pause"},
            "traceAll": [{"eventId": "ev1"}, {"eventId": "ev2"}],
            "pending": [],
        }
        panel.schedule_panel.changed.emit()
        second = self._lines(panel.trace_view.toPlainText())
        self.assertEqual(second.get("本次执行"), "ev2",
                         "本次执行只列新增的 ev2")
        self.assertEqual(second.get("待执行"), "（空）",
                         "写回包 pending 为空就是空，不能还留着 ev1")
        self.application.processEvents()


if __name__ == "__main__":
    unittest.main()
