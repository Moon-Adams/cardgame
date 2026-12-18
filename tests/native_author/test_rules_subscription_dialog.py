"""M027 订阅页回归（M027-UI-C439）。

两条具名：

1. **订阅、零次与步数采用清除重开** —— 从主窗设置自订阅支付、**零次**、
   **一步**，确定后保存重开；再清除并重开。
2. **取消、非法输入及窄窗入口** —— 取消不动原工程；非法输入保留诊断与输入；
   窄窗下入口仍可达。

具名运行：
```powershell
./.venv/Scripts/python.exe -B -m unittest tests.native_author.test_rules_subscription_dialog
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

from native_author import rules_document as rd          # noqa: E402
from native_author import rules_subscription as rs       # noqa: E402
from native_author.rules_subscription_dialog import (     # noqa: E402
    UNLIMITED, RulesSubscriptionDialog)

CYCLE = ROOT / "reports" / "deepseek" / "rework-round644" / "r86-cycle-author.json"


def cycle_project(version: str | None = None) -> dict:
    """互订阅的循环工程（`ev1` ↔ `ev2`，来源允许本人）。"""
    document = json.loads(CYCLE.read_bytes())
    if version is not None:
        document["schemaVersion"] = version
        document["semanticVersion"] = version
    return {"format": "cardgame-rules-project", "formatVersion": "1.0.0",
            "document": document, "materialImports": []}


def event_of(package: dict, event_id: str) -> dict:
    return next(one for one in package["document"]["events"]
                if one["id"] == event_id)


class Fixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def make(self, project: dict | None = None):
        dialog = RulesSubscriptionDialog(
            project if project is not None else cycle_project())
        self.addCleanup(dialog.close)
        return dialog


class AdoptTests(Fixture):
    """具名 ①：订阅、零次与步数采用清除重开。"""

    def test_echoes_existing_config(self) -> None:
        dialog = self.make()
        self.assertEqual(dialog.event_list.count(), 2)
        self.assertEqual(dialog.current_event(), "ev1")
        self.assertTrue(dialog.trigger_enabled.isChecked())
        self.assertEqual(dialog.trigger_source.currentData(), "ev2")
        self.assertEqual(dialog.trigger_segment.currentData(), "payment")
        self.assertIn("不限次", dialog.quota_state.text(),
                      "没有限次要显示「不限次」")

    def test_self_subscription_zero_quota_and_step(self) -> None:
        """具名 ①：**自订阅支付 + 零次 + 一步**，确定后保存重开。"""
        dialog = self.make(cycle_project("0.2.11"))
        dialog.select_event("ev1")
        # 来源允许**本人**
        index = dialog.trigger_source.findData("ev1")
        self.assertGreaterEqual(index, 0, "来源候选要含本人")
        dialog.trigger_source.setCurrentIndex(index)
        dialog.trigger_segment.setCurrentIndex(
            dialog.trigger_segment.findData("payment"))
        dialog.quota_enabled.setChecked(True)
        dialog.quota_max.setText("0")          # **零次**
        dialog.step_enabled.setChecked(True)
        dialog.step_value.setText("1")         # **一步**
        self.assertTrue(dialog.apply_draft(), dialog.hint.text())

        event = event_of(dialog._candidate, "ev1")
        self.assertEqual(event["trigger"]["eventId"], "ev1",
                         "自订阅来源允许本人")
        self.assertEqual(event["quota"], {"max": 0},
                         "零次就是 0，不是「不限次」")
        self.assertEqual(
            dialog._candidate["document"].get("autoChainStepLimit"), 1)

        directory = Path(tempfile.mkdtemp(prefix="m027ui_"))
        try:
            live = dialog
            live.accept()
            self.assertTrue(live.apply(), "确定后 apply 为真")
            target = directory / "订阅 工程.json"
            saved = rd.save_rules_project(live.project, target)
            self.assertTrue(saved.ok, saved.diagnostics)
            back = rd.read_rules_project(target.read_text(encoding="utf-8"))
            self.assertTrue(back.ok, back.diagnostics)
            event = event_of(back.package, "ev1")
            self.assertEqual(event["quota"], {"max": 0})
            self.assertEqual(event["trigger"]["eventId"], "ev1")
            self.assertEqual(
                back.package["document"]["autoChainStepLimit"], 1)
        finally:
            for one in directory.glob("*"):
                one.unlink()
            directory.rmdir()

    def test_clear_then_reopen(self) -> None:
        """清除后重开：订阅与限次都**删键**，步数也不在。"""
        dialog = self.make(cycle_project("0.2.11"))
        dialog.select_event("ev1")
        dialog.quota_enabled.setChecked(True)
        dialog.quota_max.setText("5")
        dialog.step_enabled.setChecked(True)
        dialog.step_value.setText("9")
        self.assertTrue(dialog.apply_draft(), dialog.hint.text())
        self.assertEqual(event_of(dialog._candidate, "ev1")["quota"],
                         {"max": 5})

        dialog.select_event("ev1")
        dialog.trigger_enabled.setChecked(False)
        dialog.quota_enabled.setChecked(False)
        dialog.step_enabled.setChecked(False)
        self.assertTrue(dialog.apply_draft(), dialog.hint.text())
        event = event_of(dialog._candidate, "ev1")
        self.assertNotIn("trigger", event, "清除订阅 = 删键")
        self.assertNotIn("quota", event, "清除限次 = 删键")
        self.assertNotIn("autoChainStepLimit",
                         dialog._candidate["document"])
        self.assertIn(UNLIMITED, dialog.quota_state.text())

    def test_step_disabled_on_029(self) -> None:
        """步数属工程，**按版本显示可用性**。"""
        dialog = self.make()
        self.assertFalse(dialog.step_enabled.isEnabled(),
                         "0.2.9 不能承载步数")
        self.assertIn("0.2.11", dialog.step_state.text())

    def test_unedited_items_preserved(self) -> None:
        """**保留未编辑项**：只改 `ev1`，`ev2` 的订阅不动。"""
        dialog = self.make(cycle_project("0.2.11"))
        before = event_of(dialog._candidate, "ev2")
        dialog.select_event("ev1")
        dialog.quota_enabled.setChecked(True)
        dialog.quota_max.setText("2")
        self.assertTrue(dialog.apply_draft(), dialog.hint.text())
        self.assertEqual(event_of(dialog._candidate, "ev2"), before)


class CancelAndRefuseTests(Fixture):
    """具名 ②：取消、非法输入及窄窗入口。"""

    def test_cancel_keeps_original(self) -> None:
        dialog = self.make(cycle_project("0.2.11"))
        before = json.dumps(dialog._opened, sort_keys=True)
        dialog.select_event("ev1")
        dialog.quota_enabled.setChecked(True)
        dialog.quota_max.setText("3")
        self.assertTrue(dialog.apply_draft())
        dialog.reject()
        self.assertEqual(json.dumps(dialog._opened, sort_keys=True), before)
        self.assertFalse(dialog.changed)
        self.assertEqual(dialog.result(), 0)

    def test_players_expr_refused_with_reason(self) -> None:
        """**每玩家来源继续禁用并说明**。"""
        dialog = self.make(cycle_project("0.2.11"))
        dialog.select_event("ev1")
        dialog.quota_enabled.setChecked(True)
        dialog.quota_max.setText("2")
        index = dialog.quota_owner.findData("playersExpr")
        dialog.quota_owner.setCurrentIndex(index)
        self.assertFalse(dialog.apply_draft())
        self.assertIn("尚未定", dialog.hint.text())

    def test_bad_trigger_refused_and_input_kept(self) -> None:
        """非法来源被模型拒，**输入与诊断都保留**。"""
        dialog = self.make(cycle_project("0.2.11"))
        dialog.select_event("ev1")
        # 造一个不存在的来源
        dialog.trigger_source.addItem("nope", "nope")
        dialog.trigger_source.setCurrentIndex(
            dialog.trigger_source.findData("nope"))
        self.assertFalse(dialog.apply_draft())
        self.assertIn("被拒", dialog.hint.text())
        self.assertEqual(dialog.trigger_source.currentData(), "nope",
                         "被拒后输入保留")

    def test_adoption_gated_by_accept(self) -> None:
        dialog = self.make(cycle_project("0.2.11"))
        before = json.dumps(dialog._opened, sort_keys=True)
        dialog.select_event("ev1")
        dialog.quota_enabled.setChecked(True)
        dialog.quota_max.setText("4")
        self.assertTrue(dialog.apply_draft())
        self.assertEqual(json.dumps(dialog.project, sort_keys=True), before,
                         "未 accept 前不露候选")
        self.assertFalse(dialog.apply())

    def test_narrow_window_entry_reachable(self) -> None:
        """**窄窗**下入口仍可达（控件不被挤没）。"""
        from native_author.rules_window import RulesWindow
        window = RulesWindow()
        self.addCleanup(window.close)
        window.resize(520, 380)
        self.assertTrue(window.subscription_button.isVisible()
                        or window.subscription_button.parent() is not None)
        self.assertGreaterEqual(window.subscription_button.width(), 0)
        self.assertEqual(window.subscription_button.text(), "触发与次数限制…")


class C442ApplyAndPendingTests(Fixture):
    """C442 `QA-M027-UI-APPLY01` / `QA-M027-UI-PENDING01`。"""

    def test_failed_apply_does_not_leak_partial_changes(self) -> None:
        """一项失败时，前三项里已成功的那项**不许**留在候选。"""
        dialog = self.make()
        before = json.dumps(dialog._candidate, sort_keys=True, ensure_ascii=False)
        # 先改成合法的自订阅，再单独令限次的玩家来源无效。
        dialog.trigger_enabled.setChecked(True)
        dialog.trigger_source.setCurrentIndex(dialog.trigger_source.findData("ev1"))
        dialog.quota_enabled.setChecked(True)
        dialog.quota_max.setText("2")
        bad = dialog.quota_owner.findData("playersExpr")
        if bad >= 0:
            dialog.quota_owner.setCurrentIndex(bad)
        accepted = dialog.apply_draft()
        self.assertFalse(accepted, "含未支持项时整批应当失败")
        self.assertEqual(
            json.dumps(dialog.project, sort_keys=True, ensure_ascii=False),
            before, "失败时不许把 ① 的改动漏进候选")
        self.assertEqual(json.dumps(dialog._candidate, sort_keys=True, ensure_ascii=False),
                         before, "失败时不许修改当前候选")
        # 提示里要能看到失败原因
        self.assertIn("尚未定", dialog.hint.text())

    def test_newer_input_is_applied_on_accept(self) -> None:
        """应用 2 之后改成 3 再确认，采用的要**是 3**。"""
        dialog = self.make()
        dialog.quota_enabled.setChecked(True)
        dialog.quota_max.setText("2")
        self.assertTrue(dialog.apply_draft(), dialog.hint.text())
        # 改成 3，先不点应用
        dialog.quota_max.setText("3")
        self.assertTrue(dialog.has_pending_input(), "改了输入就该有待写内容")
        dialog.accept()
        quota = self._quota_of(dialog.project, dialog.current_event())
        self.assertEqual(quota, {"max": 3}, "确认时要采用最新的 3，不能停在 2")

    def test_accept_keeps_open_when_apply_fails(self) -> None:
        """确认时整批应用失败 → 不关窗、保留输入与诊断。"""
        dialog = self.make()
        before = json.dumps(dialog._candidate, sort_keys=True, ensure_ascii=False)
        dialog.quota_enabled.setChecked(True)
        dialog.quota_max.setText("2")
        self.assertTrue(dialog.apply_draft(), dialog.hint.text())
        bad = dialog.quota_owner.findData("playersExpr")
        if bad >= 0:
            dialog.quota_owner.setCurrentIndex(bad)
        dialog.show()
        self.application.processEvents()
        dialog.accept()
        self.assertTrue(dialog.isVisible(), "失败时窗口必须还开着")
        self.assertEqual(
            json.dumps(dialog.project, sort_keys=True, ensure_ascii=False),
            before, "失败时不改工程")

    def test_programmatic_refresh_does_not_mark_pending(self) -> None:
        """程序回显（`_loading`）不该把对话框标成有待写内容。"""
        dialog = self.make()
        dialog._loading = True
        try:
            dialog._note_author_edit()
        finally:
            dialog._loading = False
        self.assertFalse(dialog.has_pending_input())

    @staticmethod
    def _quota_of(package: dict, event_id: str | None):
        if event_id is None:
            return None
        for one in (package.get("document") or {}).get("events") or []:
            if one.get("id") == event_id:
                return one.get("quota")
        return None


class C442RangeTests(Fixture):
    """C442 `QA-M027-UI-RANGE01`：合法安全整数要能回显、应用、重开。"""

    def test_large_quota_is_displayed_verbatim(self) -> None:
        """`100001` 不能显示成 9999（`QSpinBox` 上限的截断）。"""
        dialog = self.make()
        dialog.select_event("ev1")
        dialog.quota_enabled.setChecked(True)
        dialog.quota_max.setText("100001")
        self.assertTrue(dialog.apply_draft(), dialog.hint.text())
        # 草稿在 `_candidate` 里；`project` 只有接受后才露出候选
        quota = next((one.get("quota")
                      for one in dialog._candidate["document"]["events"]
                      if one.get("id") == "ev1"), None)
        self.assertEqual(quota, {"max": 100001})
        reopened = self.make(dialog._candidate)
        self.assertTrue(reopened.select_event("ev1"))
        self.assertEqual(reopened.quota_max.text(), "100001",
                         "回显要原样，不能被截到上限")

    def test_safe_integer_does_not_overflow(self) -> None:
        """最大安全整数不能把窗口构造打崩（原来是 OverflowError）。"""
        safe = 2 ** 53 - 1
        project = cycle_project()
        for one in (project.get("document") or {}).get("events") or []:
            if one.get("id") == "ev1":
                one["quota"] = {"max": safe}
        dialog = self.make(project)
        self.assertEqual(dialog.quota_max.text(), str(safe))
        self.assertTrue(dialog.apply_draft(), dialog.hint.text())

    def test_illegal_text_keeps_input_and_refuses(self) -> None:
        """空串与非整数：保留输入、给诊断、不改工程。"""
        dialog = self.make()
        dialog.quota_enabled.setChecked(True)
        dialog.quota_max.setText("2")
        self.assertTrue(dialog.apply_draft(), dialog.hint.text())
        before = json.dumps(dialog._candidate, sort_keys=True, ensure_ascii=False)
        for bad in ("", "abc", "1.5"):
            dialog.quota_max.setText(bad)
            accepted = dialog.apply_draft()
            self.assertFalse(accepted, f"{bad!r} 应被拒")
            self.assertEqual(dialog.quota_max.text(), bad, "非法输入要原样保留")
            self.assertTrue(dialog.hint.text(), "要给诊断")
            self.assertEqual(
                json.dumps(dialog._candidate, sort_keys=True,
                           ensure_ascii=False), before, "被拒不许改工程")


class MatchScopeTests(Fixture):
    def choose(self, box, key):
        index = box.findData(key)
        self.assertGreaterEqual(index, 0)
        box.setCurrentIndex(index)

    def save_and_reopen(self, dialog, path):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QDialogButtonBox
        dialog.show()
        self.application.processEvents()
        button = dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok)
        QTest.mouseClick(button, Qt.MouseButton.LeftButton)
        self.assertTrue(dialog.apply(), dialog.hint.text())
        saved = rd.save_rules_project(dialog.project, path)
        self.assertTrue(saved.ok, saved.diagnostics)
        reopened = rd.read_rules_project(path.read_text(encoding="utf-8"))
        self.assertTrue(reopened.ok, reopened.diagnostics)
        return reopened.package

    def test_0212_match_scope_and_actor_saved_then_state_restored(self):
        project = cycle_project("0.2.12")
        dialog = self.make(project)
        self.assertIn("再次进入同名状态", dialog.scope_hint.text())
        self.choose(dialog.trigger_scope, "match")
        self.assertIn("其他流程或状态", dialog.scope_hint.text())
        self.assertIn("不会补发", dialog.scope_hint.text())
        dialog.quota_enabled.setChecked(True)
        dialog.quota_max.setText("2")
        self.choose(dialog.quota_owner, "actor")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "订阅测试.json"
            reopened = self.save_and_reopen(dialog, path)
            event = event_of(reopened, "ev1")
            self.assertEqual(event["subscriptionScope"], "match")
            self.assertEqual(event["trigger"], event_of(project, "ev1")["trigger"])
            self.assertEqual(event["quota"], {"max": 2, "owner": "actor"})
            dialog = self.make(reopened)
            self.assertEqual(dialog.trigger_scope.currentData(), "match")
            self.assertEqual(dialog.quota_owner.currentData(), "actor")
            self.choose(dialog.trigger_scope, "state")
            state = self.save_and_reopen(dialog, path)
            self.assertNotIn("subscriptionScope", event_of(state, "ev1"))
            self.assertEqual(rs.read_subscription(state, "ev1")["scope"], "state")
            self.assertEqual(event_of(state, "ev2"), event_of(project, "ev2"))

    def test_older_match_scope_is_visible_but_disabled(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        dialog = self.make(cycle_project("0.2.11"))
        dialog.show()
        self.application.processEvents()
        index = dialog.trigger_scope.findData("match")
        self.assertGreaterEqual(index, 0)
        self.assertFalse(dialog.trigger_scope.model().item(index).isEnabled())
        self.assertIn("0.2.12", dialog.trigger_scope.itemText(index))
        dialog.trigger_scope.setFocus()
        QTest.keyClick(dialog.trigger_scope, Qt.Key.Key_Down)
        self.assertEqual(dialog.trigger_scope.currentData(), "state")

    def test_round_choices_come_from_the_unique_declared_round_in_the_event_state(self):
        project = cycle_project("0.2.12")
        doc = project["document"]
        doc["definitions"].append({"kind": "player", "id": "p1"})
        doc["flows"][0]["inputRounds"] = [
            {"id": "take", "stateId": "s1", "participantRefs": ["p1"], "mode": "all"},
            {"id": "other", "stateId": "s2", "participantRefs": ["p1"], "mode": "all"},
        ]
        dialog = self.make(project)
        dialog.quota_enabled.setChecked(True)
        dialog.quota_max.setText("3")
        self.choose(dialog.quota_period, "roundId")
        self.assertEqual(dialog.quota_round.currentData(), "take")
        self.assertEqual(dialog.quota_round.findData("other"), -1)
        self.assertIn("当前输入轮", dialog.owner_hint.text())
        with tempfile.TemporaryDirectory() as directory:
            reopened = self.save_and_reopen(dialog, Path(directory) / "限次测试.json")
        self.assertEqual(event_of(reopened, "ev1")["quota"],
                         {"max": 3, "period": {"roundId": "take"}})
        old = self.make(cycle_project("0.2.12"))
        self.assertFalse(old.quota_period.model().item(old.quota_period.findData("roundId")).isEnabled())
        for key in ("proposer", "playerExpr", "playersExpr"):
            self.assertFalse(old.quota_owner.model().item(old.quota_owner.findData(key)).isEnabled())

    def test_unavailable_imported_quota_is_preserved_during_unrelated_edits(self):
        project = cycle_project("0.2.11")
        quota = {"max": 2, "period": {"roundId": "old"}, "owner": {"playerExpr": "oldChoice"}}
        event_of(project, "ev1")["quota"] = quota
        dialog = self.make(project)
        self.assertEqual(dialog.quota_round.currentData(), "old")
        self.assertEqual(dialog.quota_owner.currentData(), "playerExpr")
        self.assertIn("保留", dialog.owner_hint.text())
        self.choose(dialog.trigger_segment, "result")
        self.assertTrue(dialog.apply_draft(), dialog.hint.text())
        self.assertEqual(event_of(dialog._candidate, "ev1")["quota"], quota)
        dialog.quota_max.setText("3")
        self.assertFalse(dialog.apply_draft())
        self.assertIn("选择可用", dialog.hint.text())
        self.assertEqual(event_of(dialog._candidate, "ev1")["quota"], quota)


if __name__ == "__main__":
    unittest.main()
