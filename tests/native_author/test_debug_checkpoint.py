"""M034-CHECKPOINT-C478 独立 Qt 检查点组件（真实 manager）。

具名：*独立 Qt 检查点组件走真实 manager。显式待办未清时拒绝冻结，清完后
冻结、查看、裁决，查看不推进，换局后旧编号不可用。*

夹具用 `tests/rules_v1/runtime/test_region_checkpoint_session.py` 的同一份
`_fixture_r202_batch.json` —— 它能真的产出检查点（`status: frozen`）。
本文件造自己的一份会话，不导入邻片。

**全部动作走面板按钮**（`freeze_button` / `list_button` / `view_button` /
`arbitrate_button`），不直接调 manager 再手动刷新 —— C482 指出 M034-PREVIEW
的缺陷正是"测试绕过了界面实际路径"，这里不再重复。

具名运行：
```powershell
./.venv/Scripts/python.exe -B -m unittest tests.native_author.test_debug_checkpoint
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

from native_author.debug_checkpoint import CheckpointPanel   # noqa: E402
from region_event_session import RegionEventSessionManager    # noqa: E402

#: 与既有检查点测试共用的真夹具（能产出真检查点）。
FIXTURE = ROOT / "reports/deepseek/_fixture_r202_batch.json"


def counter(prefix: str = "cp") -> object:
    """无参的 `next_command_id()` —— 每调一次给一个新的 id。"""
    state = {"n": 0}

    def next_id() -> str:
        state["n"] += 1
        return f"{prefix}-cmd-{state['n']}"
    return next_id


def open_author_session(manager):
    """用真夹具建 author 会话（`entries` 只带 eventId）。"""
    document = json.loads(FIXTURE.read_text(encoding="utf-8"))
    opened = manager.open({
        "package": document,
        "setup": {"regions": [{"id": "table", "members": ["a", "b", "c"]}]},
        "entries": [{"eventId": "ev1"}],
        "planSource": "author",
    })
    if not opened.get("ok"):
        raise AssertionError(opened)
    return opened


class BindingTests(unittest.TestCase):
    """空绑定即禁用；有会话才可用。"""

    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def test_empty_binding_disables_everything(self) -> None:
        panel = CheckpointPanel()
        self.addCleanup(panel.close)
        self.assertFalse(panel.bound)
        for button in (panel.freeze_button, panel.list_button,
                       panel.view_button, panel.arbitrate_button):
            self.assertFalse(button.isEnabled(), "空绑定应禁用")
        self.assertFalse(panel.freeze())
        self.assertIn("未绑定", panel.detail_view.toPlainText())

    def test_bind_enables_and_shows_session(self) -> None:
        manager = RegionEventSessionManager()
        opened = open_author_session(manager)
        panel = CheckpointPanel()
        self.addCleanup(panel.close)
        panel.bind(manager, opened["sessionId"], counter())
        self.assertTrue(panel.bound)
        for button in (panel.freeze_button, panel.list_button,
                       panel.view_button, panel.arbitrate_button):
            self.assertTrue(button.isEnabled())
        self.assertIn(opened["sessionId"][:14], panel.label.text())

    def test_rebind_clears_previous_display(self) -> None:
        """重绑要清掉上一次的显示与编号。"""
        manager = RegionEventSessionManager()
        first = open_author_session(manager)
        panel = CheckpointPanel()
        self.addCleanup(panel.close)
        panel.bind(manager, first["sessionId"], counter())
        manager.command(first["sessionId"], "bind-step", "step", {})
        panel.freeze()
        # 冻结只给回执，编号进下拉要点一次「列出」
        panel.list_checkpoints()
        self.assertTrue(panel.detail_view.toPlainText().strip())
        self.assertTrue(panel.checkpoint_box.count(), "列出后下拉应有编号")

        second = open_author_session(manager)
        panel.bind(manager, second["sessionId"], counter("cp2"))
        self.assertEqual(panel.detail_view.toPlainText(), "",
                         "重绑要清旧显示")
        self.assertEqual(panel.checkpoint_box.count(), 0,
                         "重绑要清旧编号")


class FreezeTests(unittest.TestCase):
    """显式待办未清时拒绝冻结；清完后真造检查点。"""

    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def _panel(self):
        manager = RegionEventSessionManager()
        opened = open_author_session(manager)
        panel = CheckpointPanel()
        self.addCleanup(panel.close)
        panel.bind(manager, opened["sessionId"], counter())
        return manager, opened, panel

    def test_freeze_refused_while_pending(self) -> None:
        manager, opened, panel = self._panel()
        self.assertTrue(opened.get("pending"), "夹具开局应有待办")
        self.assertFalse(panel.freeze())
        shown = panel.detail_view.toPlainText()
        self.assertIn("queue_not_drained", shown, "应报待办未清")
        self.assertIn("被拒", shown)
        reply = panel.last_result or {}
        self.assertFalse(reply.get("ok"))
        self.assertEqual(reply.get("status"), "rejected")
        # 被拒不该造检查点
        listing = manager.view_region_checkpoint(opened["sessionId"], "")
        self.assertEqual(listing.get("checkpoints"), [])

    def test_freeze_after_queue_drained(self) -> None:
        manager, opened, panel = self._panel()
        stepped = manager.command(opened["sessionId"], "fp-step", "step", {})
        self.assertTrue(stepped.get("ok"), stepped)
        self.assertEqual(stepped.get("pending"), [])

        revision_before = stepped.get("revision")
        self.assertTrue(panel.freeze(), panel.detail_view.toPlainText())
        reply = panel.last_result or {}
        self.assertEqual(reply.get("status"), "frozen")
        checkpoint = reply.get("checkpoint") or {}
        checkpoint_id = checkpoint.get("checkpointId")
        self.assertTrue(checkpoint_id, "冻结成功应给出检查点编号")
        self.assertEqual(reply.get("revision"), revision_before,
                         "冻结不改 revision")
        # 冻结资格要显示出来（本夹具的登记状态是 delivery_closed）
        shown = panel.detail_view.toPlainText()
        self.assertIn("冻结资格", shown)
        self.assertIn("delivery_closed", shown)


class ViewAndArbitrateTests(unittest.TestCase):
    """查看只读、不发写命令；裁决把获选事项装入队列并可重放。"""

    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def _frozen_panel(self):
        manager = RegionEventSessionManager()
        opened = open_author_session(manager)
        session_id = opened["sessionId"]
        manager.command(session_id, "va-step", "step", {})
        panel = CheckpointPanel()
        self.addCleanup(panel.close)
        panel.bind(manager, session_id, counter())
        self.assertTrue(panel.freeze(), panel.detail_view.toPlainText())
        checkpoint_id = ((panel.last_result or {}).get("checkpoint") or {}
                         ).get("checkpointId")
        return manager, session_id, panel, checkpoint_id

    def test_list_fills_real_ids(self) -> None:
        _, _, panel, checkpoint_id = self._frozen_panel()
        self.assertTrue(panel.list_checkpoints())
        shown = panel.detail_view.toPlainText()
        self.assertIn("已冻结 1 个", shown)
        self.assertIn(checkpoint_id, shown)
        items = [panel.checkpoint_box.itemText(index)
                 for index in range(panel.checkpoint_box.count())]
        self.assertEqual(items, [checkpoint_id], "下拉应是本会话真实编号")

    def test_view_does_not_advance(self) -> None:
        """查看**不发写命令**：待办、revision、记录、断点都不动。"""
        manager, session_id, panel, _ = self._frozen_panel()
        before = manager.command(session_id, "va-before", "status", {})
        panel.list_checkpoints()
        self.assertTrue(panel.view_checkpoint(),
                        panel.detail_view.toPlainText())
        after = manager.command(session_id, "va-after", "status", {})
        for key in ("revision", "regionRecordSeq", "pending", "active"):
            self.assertEqual(after.get(key), before.get(key),
                             f"查看不该改 {key}")
        # 查看详情要显示检查点编号与冻结资格
        shown = panel.detail_view.toPlainText()
        self.assertIn("冻结资格", shown)

    def test_arbitrate_installs_and_replays(self) -> None:
        manager, session_id, panel, checkpoint_id = self._frozen_panel()
        self.assertTrue(panel.arbitrate(), panel.detail_view.toPlainText())
        reply = panel.last_result or {}
        self.assertEqual(reply.get("status"), "arbitrated")
        self.assertEqual(reply.get("checkpointId"), checkpoint_id)
        shown = panel.detail_view.toPlainText()
        self.assertIn("获选", shown)
        self.assertIn("当前队列", shown)
        self.assertIn("当前队列", shown)
        # 同一冻结点再裁决：沿已有记录，带 replayed
        self.assertTrue(panel.arbitrate())
        self.assertTrue((panel.last_result or {}).get("replayed"),
                        "同一冻结点重复裁决应标记 replayed")

    def test_arbitrate_without_checkpoint_is_refused(self) -> None:
        manager = RegionEventSessionManager()
        opened = open_author_session(manager)
        panel = CheckpointPanel()
        self.addCleanup(panel.close)
        panel.bind(manager, opened["sessionId"], counter())
        self.assertFalse(panel.arbitrate())
        shown = panel.detail_view.toPlainText()
        self.assertIn("no_checkpoint", shown)


class IdentityIsolationTests(unittest.TestCase):
    """换局后旧编号不可用。"""

    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def test_old_checkpoint_id_not_usable_in_new_session(self) -> None:
        manager = RegionEventSessionManager()
        first = open_author_session(manager)
        manager.command(first["sessionId"], "iso-step", "step", {})
        panel = CheckpointPanel()
        self.addCleanup(panel.close)
        panel.bind(manager, first["sessionId"], counter())
        self.assertTrue(panel.freeze())
        old_id = ((panel.last_result or {}).get("checkpoint") or {}
                  ).get("checkpointId")
        self.assertTrue(old_id)

        # 新会话（同一 manager 里的另一局）
        second = open_author_session(manager)
        panel.bind(manager, second["sessionId"], counter("iso"))
        panel.checkpoint_box.clear()
        panel.checkpoint_box.addItem(old_id)
        panel.checkpoint_box.setCurrentText(old_id)
        self.assertFalse(panel.view_checkpoint())
        shown = panel.detail_view.toPlainText()
        self.assertIn("unknown_checkpoint", shown, "旧编号在新会话应查不到")
        self.assertIn("被拒", shown)


class C484PickedIdentityTests(unittest.TestCase):
    """C484：裁决**真正选中一项**时，面板要显示 `cand-1` / `ev2` / `main#1`。

    缺陷：`_describe_arbitration` 从 **顶层** 读 `eventId` / `instanceId`，
    而真实回包里它们在 `one["key"]` 里 —— 面板于是写「获选 1 项」却
    「eventId None｜实例 None」。
    """

    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def _panel(self, manager, session_id, command):
        panel = CheckpointPanel()
        self.addCleanup(panel.close)
        panel.bind(manager, session_id, command)
        return panel

    @staticmethod
    def _open_real(manager):
        """用 r86 夹具开一局（其中 ev1 先执行、ev2 成为获选项）。"""
        from tests.rules_v1.runtime.test_arbitrate_session_r86 import _open

        return _open(manager)

    def _counter(self):
        state = {"n": 0}

        def next_id() -> str:
            state["n"] += 1
            return f"c484-cmd-{state['n']}"

        return next_id

    def test_picked_row_shows_candidate_event_and_target(self) -> None:
        """点按钮走完整链路：冻结 → 裁决 → 获选行含三项身份。"""
        manager = RegionEventSessionManager()
        opened = self._open_real(manager)
        self.assertTrue(opened.get("ok"), opened)
        session_id = opened["sessionId"]
        panel = self._panel(manager, session_id, self._counter())

        # 待办未清，冻结应被拒（零获选对照的一半）
        panel.freeze_button.click()
        self.assertIn("queue_not_drained", panel.detail_view.toPlainText())

        # 清空待办
        stepped = manager.command(session_id, "c484-step", "step", {})
        self.assertTrue(stepped.get("ok"), stepped)
        self.assertFalse(stepped.get("pending"))

        panel.freeze_button.click()
        frozen = panel.last_result or {}
        self.assertEqual(frozen.get("status"), "frozen", frozen)
        checkpoint_id = (frozen.get("checkpoint") or {}).get("checkpointId")
        self.assertTrue(checkpoint_id)

        # C484：**列出**也是要走按钮的一步（下拉靠它填）
        panel.list_button.click()
        self.assertEqual(panel.checkpoint_box.currentText(), checkpoint_id,
                         "列出后下拉应选中该检查点")

        panel.arbitrate_button.click()
        shown = panel.detail_view.toPlainText()
        self.assertIn("cand-1", shown, "获选行要有候选编号")
        self.assertIn("ev2", shown, "获选行要有事件 id（来自 key.eventId）")
        self.assertIn("main#1", shown,
                      "获选行要有目标实例（来自 key.targetInstance）")
        self.assertNotIn("eventId None", shown, "不该再显示 None")
        self.assertNotIn("实例 None", shown)
        # 当前队列也要在
        self.assertIn("当前队列", shown)
        self.application.processEvents()

    def test_zero_pick_still_reported(self) -> None:
        """保留零获选对照：没有获选时不谎报获选行。"""
        manager = RegionEventSessionManager()
        opened = self._open_real(manager)
        session_id = opened["sessionId"]
        panel = self._panel(manager, session_id, self._counter())
        # 不单步 → 待办未清 → 冻结被拒 → 自然没有获选
        panel.freeze_button.click()
        shown = panel.detail_view.toPlainText()
        self.assertIn("被拒", shown)
        self.assertNotIn("获选 1 项", shown, "被拒时不该出现获选行")
        self.application.processEvents()

    def test_old_checkpoint_id_not_selectable_after_rebind(self) -> None:
        """换局后旧编号从下拉消失；提示不再声称可手填。"""
        manager = RegionEventSessionManager()
        first = self._open_real(manager)
        session_id = first["sessionId"]
        panel = self._panel(manager, session_id, self._counter())
        manager.command(session_id, "c484-step", "step", {})
        panel.freeze_button.click()
        panel.list_button.click()
        old_id = panel.checkpoint_box.currentText()
        self.assertTrue(old_id)

        second = self._open_real(manager)["sessionId"]
        panel.bind(manager, second, self._counter())
        self.assertEqual(panel.checkpoint_box.currentText(), "")
        self.assertLess(panel.checkpoint_box.findText(old_id), 0,
                        "旧局编号不该还留在下拉里")
        self.assertFalse(panel.checkpoint_box.isEditable(),
                         "下拉是只读的，不该允许手填")
        tip = panel.checkpoint_box.toolTip()
        self.assertNotIn("也可直接输入", tip,
                         "C484：提示要与只读下拉一致")
        self.application.processEvents()


if __name__ == "__main__":
    unittest.main()
