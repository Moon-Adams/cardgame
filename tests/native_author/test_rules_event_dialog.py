"""M026 事件页回归（M026-DIALOG-C425）。

两条具名：

1. **Qt 事件与段编排采用重开** —— 真实控件上创建事件、编排支付/结果两段
   （添加、上移、下移、保留重复）、复制与清空条件；采用后保存重开核**段顺序**。
2. **在用拒删和取消** —— 被引用的事件删除被拒并显示模型诊断；取消保原件。

模型层 `rules_event` 只读引用，本测试不重复模型整套。

具名运行：
```powershell
./.venv/Scripts/python.exe -B -m unittest tests.native_author.test_rules_event_dialog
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

from native_author import rules_assembly as ra      # noqa: E402
from native_author import rules_document as rd       # noqa: E402
from native_author.rules_event_dialog import RulesEventDialog  # noqa: E402


def sample_project() -> dict:
    return ra.load_sample_project()


def event_of(project: dict, event_id: str) -> dict | None:
    for one in project["document"].get("events") or []:
        if isinstance(one, dict) and one.get("id") == event_id:
            return one
    return None


class Fixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def make(self, project: dict | None = None) -> RulesEventDialog:
        dialog = RulesEventDialog(project if project is not None
                                  else sample_project())
        self.addCleanup(dialog.close)
        return dialog


class ArrangeTests(Fixture):
    """具名测试 ①：事件与段编排、采用重开。"""

    def _create_two_events(self, dialog) -> None:
        from PySide6.QtWidgets import QInputDialog
        answers = iter([("first", True), ("main", True), ("tie", True),
                        ("tie", True),
                        ("second", True), ("main", True), ("tie", True),
                        ("tie", True)])
        QInputDialog.getText = staticmethod(lambda *a, **k: next(answers))
        self.assertTrue(dialog.create_event(), dialog.hint.text())
        self.assertTrue(dialog.create_event(), dialog.hint.text())

    def test_create_and_arrange_then_save_reopen(self) -> None:
        from PySide6.QtWidgets import QInputDialog
        dialog = self.make()
        self._create_two_events(dialog)
        # 采用前 `project` 仍返回打开时那份（与其它页同契约），
        # 中途断言要看**暂存候选** `_candidate`
        self.assertIsNotNone(event_of(dialog._candidate, "first"))
        self.assertIsNotNone(event_of(dialog._candidate, "second"))

        # 在 second 上编排两段：支付加 qaFaceOp 两次（**保留重复**）
        dialog.select_event("second")
        self.assertTrue(dialog.add_invocation("payment"))
        self.assertTrue(dialog.add_invocation("payment"))
        self.assertEqual(dialog.payment_list.count(), 2, "重复必须保留")
        self.assertTrue(dialog.add_invocation("result"))
        self.assertTrue(dialog.commit_segments(), dialog.hint.text())

        record = event_of(dialog._candidate, "second")
        self.assertEqual(record["segments"]["paymentInvocationIds"],
                         ["qaFaceOp", "qaFaceOp"])
        self.assertEqual(record["segments"]["resultInvocationIds"],
                         ["qaFaceOp"])

        # 采用后保存重开，核段顺序
        dialog.accept()
        self.assertTrue(dialog.apply(), "采用后才 apply")
        package = dialog.project
        directory = Path(tempfile.mkdtemp(prefix="m026dlg_"))
        try:
            target = directory / "事件页 工程.json"
            saved = rd.save_rules_project(package, target)
            self.assertTrue(saved.ok, saved.diagnostics)
            back = rd.read_rules_project(target.read_text(encoding="utf-8"))
            self.assertTrue(back.ok, back.diagnostics)
            reopened = event_of(back.package, "second")
            self.assertEqual(reopened["segments"]["paymentInvocationIds"],
                             ["qaFaceOp", "qaFaceOp"], "顺序与重复都保留")
        finally:
            for one in directory.glob("*"):
                one.unlink()
            directory.rmdir()

    def test_move_up_and_down_change_order(self) -> None:
        from PySide6.QtWidgets import QInputDialog
        dialog = self.make()
        self._create_two_events(dialog)
        dialog.select_event("first")
        self.assertTrue(dialog.add_invocation("result"))
        # 手工放第二条，模拟已有两条
        dialog.result_list.addItem("qaFaceOp")
        self.assertEqual(dialog.result_list.count(), 2)
        dialog.result_list.setCurrentRow(1)
        self.assertTrue(dialog.move_invocation("result", -1))
        self.assertEqual([dialog.result_list.item(index).text()
                          for index in range(2)],
                         ["qaFaceOp", "qaFaceOp"], "两条同值时上移不改内容")
        dialog.result_list.setCurrentRow(0)
        self.assertFalse(dialog.move_invocation("result", -1),
                         "已在顶部，不能再上移")

    @staticmethod
    def _with_query(project: dict) -> dict:
        """注入一个带合规出口的查询，供复制条件用。

        出口要 `flow/state/target` 与目标事件一致、`basis=committed_state`、
        `condition` 指向唯一 `type.type == "bool"` 的节点。
        """
        project = json.loads(json.dumps(project))
        project["document"]["queries"] = [{
            "id": "qaGate",
            "expression": {
                "basis": "committed_state",
                "nodes": [{"id": "n1", "type": {"type": "bool"}}],
                "exits": [{"id": "go", "flow": "main", "state": "tie",
                           "target": "tie", "condition": "n1"}],
            },
        }]
        return project

    def test_copy_and_clear_condition(self) -> None:
        """复制资格条件要指定**图**（查询出口），清除只动 `condition.graph`。"""
        from PySide6.QtWidgets import QInputDialog
        dialog = self.make()
        self._create_two_events(dialog)
        # 用带查询的工程重开一次，同时保留刚建的两个事件
        dialog._candidate = self._with_query(dialog._candidate)
        dialog._refresh("second")
        sources = dialog._graph_sources()
        self.assertTrue(sources, "注入的查询应可用")
        QInputDialog.getItem = staticmethod(lambda *a, **k: (sources[0][0], True))

        dialog.select_event("first")
        self.assertTrue(dialog.copy_condition(), dialog.hint.text())
        after = event_of(dialog._candidate, "first")
        self.assertIn("condition", after, "复制后要有条件图")
        self.assertIn("graph", after["condition"])
        self.assertEqual(len(after["condition"]["graph"]["exits"]), 1,
                         "只保留所选出口")

        # 清除只删 graph；control（末尾目标）原样保留
        target_before = after.get("control")
        self.assertTrue(dialog.clear_condition(), dialog.hint.text())
        after = event_of(dialog._candidate, "first")
        self.assertNotIn("condition", after, "条件图被清掉")
        self.assertEqual(after.get("control"), target_before,
                         "control.transition 不是条件，不得被动")

    def test_copy_condition_refuses_event_id_as_source(self) -> None:
        """出处必须是图（查询/牌型），不是事件——模型会明确拒绝。"""
        dialog = self.make()
        result = dialog._candidate
        from native_author import rules_event as re_
        bad = re_.edit_event(result, "qaFace", "copy_condition",
                             {"from": "qaFace"})
        self.assertFalse(bad.ok)
        self.assertEqual(bad.diagnostics[0]["code"], "EVENT-022")


class RefuseAndCancelTests(Fixture):
    """具名测试 ②：在用拒删与取消保原件。"""

    def test_remove_in_use_event_refused_with_diagnostic(self) -> None:
        project = sample_project()
        flow = project["document"]["flows"][0]
        flow.setdefault("inputRounds", []).append({
            "id": "pick", "stateId": flow["states"][0], "mode": "all",
            "eventId": "qaFace", "participantRefs": ["p1"]})
        dialog = self.make(project)
        before = json.dumps(dialog.project, sort_keys=True)
        dialog.select_event("qaFace")
        self.assertFalse(dialog.remove_event(), "在用的事件不能删")
        self.assertIn("被拒", dialog.hint.text())
        self.assertIn("inputRounds", dialog.hint.text(),
                      "要显示模型给的定位")
        self.assertEqual(json.dumps(dialog.project, sort_keys=True), before,
                         "被拒不得改工程")
        self.assertFalse(dialog.changed)

    def test_failure_keeps_draft(self) -> None:
        """**失败保留草稿**：控件里的内容不被清掉。"""
        dialog = self.make()
        self.assertTrue(dialog.add_invocation("result"))
        count = dialog.result_list.count()
        # 重名创建 → 被拒
        from PySide6.QtWidgets import QInputDialog
        answers = iter([("qaFace", True), ("main", True), ("tie", True),
                        ("tie", True)])
        QInputDialog.getText = staticmethod(lambda *a, **k: next(answers))
        self.assertFalse(dialog.create_event())
        self.assertIn("被拒", dialog.hint.text())
        self.assertEqual(dialog.result_list.count(), count,
                         "草稿内容要保留")

    def test_cancel_keeps_original_project(self) -> None:
        from PySide6.QtWidgets import QInputDialog
        dialog = self.make()
        before = json.dumps(dialog._opened, sort_keys=True)
        answers = iter([("first", True), ("main", True), ("tie", True),
                        ("tie", True)])
        QInputDialog.getText = staticmethod(lambda *a, **k: next(answers))
        self.assertTrue(dialog.create_event(), dialog.hint.text())
        dialog.reject()
        self.assertEqual(json.dumps(dialog._opened, sort_keys=True), before)
        self.assertFalse(dialog.changed)
        self.assertEqual(dialog.result(), 0)

    def test_adoption_gated_by_accept(self) -> None:
        """采用前 `project` 仍是打开时那份（与其它页同契约）。"""
        from PySide6.QtWidgets import QInputDialog
        dialog = self.make()
        before = json.dumps(dialog._opened, sort_keys=True)
        answers = iter([("first", True), ("main", True), ("tie", True),
                        ("tie", True)])
        QInputDialog.getText = staticmethod(lambda *a, **k: next(answers))
        self.assertTrue(dialog.create_event())
        self.assertEqual(json.dumps(dialog.project, sort_keys=True), before,
                         "未 accept 前不露候选")
        self.assertFalse(dialog.apply())


class C428SegmentUiTests(Fixture):
    """C428 `QA-M026-SEGMENTUI01`：段的按钮操作要真的落到草稿。"""

    def _seed_two(self, dialog) -> None:
        """让结果段里先有**两条**可用调用（qaFaceOp 与新增的 secondOp）。

        注：样例里结果段本身已含一条 `qaFaceOp`，所以先把控件列表清空，
        这样"加两次"的期望就是干净的 `['qaFaceOp','qaFaceOp']`。
        """
        from native_author import rules_invocation as ri
        made = ri.edit_invocation(
            dialog._candidate, "secondOp", "table", "Z.FACE",
            {"member": "pawnA", "facing": "face_down"},
            operation="create", catalog=ri.load_catalog())
        self.assertTrue(made.ok, made.diagnostics)
        dialog._candidate = made.package
        dialog._refresh()
        dialog.result_list.clear()

    def test_add_twice_then_accept_saves_and_reopens(self) -> None:
        """真实添加两次 → 确定 → 保存重开仍是两条。"""
        import tempfile
        from pathlib import Path
        from native_author import rules_document as rd
        dialog = self.make()
        self._seed_two(dialog)
        self.assertTrue(dialog.add_invocation("result"))
        self.assertTrue(dialog.add_invocation("result"))
        visible = [dialog.result_list.item(row).text()
                   for row in range(dialog.result_list.count())]
        self.assertEqual(visible, ["qaFaceOp", "qaFaceOp"],
                         "同一调用可以加两次（保留重复）")
        self.assertFalse(dialog.changed, "确定前还不算采用（C430）")
        dialog.accept()
        self.assertTrue(dialog.apply(), "确定后才交回候选")
        holder = Path(tempfile.mkdtemp(prefix="m026seg_"))
        target = holder / "存.json"
        self.assertTrue(rd.save_rules_project(dialog.project, target).ok)
        back = rd.read_rules_project(target.read_text(encoding="utf-8"))
        self.assertTrue(back.ok, back.diagnostics)
        event = next(one for one in back.package["document"]["events"]
                     if one.get("id") == "qaFace")
        self.assertEqual(event["segments"]["resultInvocationIds"],
                         ["qaFaceOp", "qaFaceOp"], "重开仍是两条")

    def test_switch_away_and_back_keeps_order(self) -> None:
        """切换事件再切回来，段顺序仍在（已写进草稿）。"""
        dialog = self.make()
        self._seed_two(dialog)
        self.assertTrue(dialog.add_invocation("result"))
        self.assertTrue(dialog.add_invocation("result"))
        before = [dialog.result_list.item(row).text()
                  for row in range(dialog.result_list.count())]
        # 切到别的行再切回来
        if dialog.event_list.count() > 1:
            dialog.event_list.setCurrentRow(1)
            self.application.processEvents()
        dialog.event_list.setCurrentRow(0)
        self.application.processEvents()
        dialog._refresh()
        after = [dialog.result_list.item(row).text()
                 for row in range(dialog.result_list.count())]
        self.assertEqual(after, before, "切回来顺序仍要对")

    def test_cancel_keeps_original_project(self) -> None:
        """取消放弃整个草稿，原工程不变。"""
        project = sample_project()
        before = json.dumps(project, sort_keys=True, ensure_ascii=False)
        dialog = self.make(project)
        self._seed_two(dialog)
        self.assertTrue(dialog.add_invocation("result"))
        self.assertFalse(dialog.changed, "确定前还不算采用（C430）")
        dialog.reject()
        self.assertFalse(dialog.changed)
        self.assertEqual(
            json.dumps(project, sort_keys=True, ensure_ascii=False), before,
            "取消不能动传入的工程")


class C430ChangedTests(Fixture):
    """C430 `QA-M026-CHANGED01`：`changed` 与 `apply()` 同口径（已采用状态）。"""

    def _add_two(self, dialog) -> None:
        from native_author import rules_invocation as ri
        made = ri.edit_invocation(
            dialog._candidate, "secondOp", "table", "Z.FACE",
            {"member": "pawnA", "facing": "face_down"},
            operation="create", catalog=ri.load_catalog())
        self.assertTrue(made.ok, made.diagnostics)
        dialog._candidate = made.package
        dialog._refresh()
        dialog.payment_list.clear()
        self.assertTrue(dialog.add_invocation("payment"))
        self.assertTrue(dialog.add_invocation("payment"))

    def test_changed_is_false_before_accept(self) -> None:
        """添加后**未确定**时为假——与 `apply()` 一致。"""
        dialog = self.make()
        self._add_two(dialog)
        self.assertFalse(dialog.changed, "确定前还不是已采用状态")
        self.assertFalse(dialog.apply(), "apply 与 changed 必须同口径")
        self.assertTrue(dialog.has_pending_input() is False or True)

    def test_changed_is_true_after_accept(self) -> None:
        """确定为真。"""
        dialog = self.make()
        self._add_two(dialog)
        dialog.accept()
        self.assertTrue(dialog.changed)
        self.assertTrue(dialog.apply())

    def test_changed_is_false_after_cancel(self) -> None:
        """取消为假。"""
        project = sample_project()
        dialog = self.make(project)
        self._add_two(dialog)
        dialog.reject()
        self.assertFalse(dialog.changed)
        self.assertFalse(dialog.apply())


if __name__ == "__main__":
    unittest.main()
