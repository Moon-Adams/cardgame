"""M025 流程页（`rules_flow_dialog`）回归。

行内要点：独立控件契约（`project`/`changed`/`apply()`/取消保旧）、状态引用提示、
以及「在用状态删除被拒」从界面上就能看到原因。

具名运行：
```powershell
./.venv/Scripts/python.exe -B -m unittest tests.native_author.test_rules_flow_dialog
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

from native_author import rules_assembly as ra     # noqa: E402
from native_author import rules_flow as rf         # noqa: E402


class DialogFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        from PySide6.QtWidgets import QDialog, QInputDialog, QMessageBox
        self._exec = QDialog.exec
        self._get_text = QInputDialog.getText
        self._question = QMessageBox.question
        self.dialogs = []

    def tearDown(self) -> None:
        from PySide6.QtWidgets import QDialog, QInputDialog, QMessageBox
        QDialog.exec = self._exec
        QInputDialog.getText = self._get_text
        QMessageBox.question = self._question

    def make(self):
        from native_author.rules_flow_dialog import FlowDialog
        dialog = FlowDialog(ra.load_sample_project())
        self.dialogs.append(dialog)
        return dialog

    def select_flow(self, dialog, flow_id: str = "main") -> None:
        from PySide6.QtCore import Qt
        for row in range(dialog.flow_list.count()):
            item = dialog.flow_list.item(row)
            if item.data(Qt.ItemDataRole.UserRole) == flow_id:
                dialog.flow_list.setCurrentRow(row)
                return
        raise AssertionError(f"列表里没有流程 {flow_id}")

    def select_state(self, dialog, state_id: str) -> None:
        from PySide6.QtCore import Qt
        for row in range(dialog.state_list.count()):
            item = dialog.state_list.item(row)
            if item.data(Qt.ItemDataRole.UserRole) == state_id:
                dialog.state_list.setCurrentRow(row)
                return
        raise AssertionError(f"列表里没有状态 {state_id}")


class ListTests(DialogFixture):
    def test_shows_flow_with_entry_marked(self) -> None:
        dialog = self.make()
        self.assertEqual(dialog.flow_list.count(), 1)
        self.assertEqual(dialog.state_list.count(), 1)
        self.assertIn("入口", dialog.state_list.item(0).text())

    def test_reference_label_shows_in_use(self) -> None:
        """选中在用状态 → 提示里给出引用位置（作者能看懂为什么删不掉）。"""
        dialog = self.make()
        self.select_flow(dialog)
        self.select_state(dialog, "tie")
        text = dialog.reference_label.text()
        self.assertIn("仍在用", text)
        self.assertIn("binding.state", text)


class AdoptTests(DialogFixture):
    def test_add_state_marks_changed(self) -> None:
        from PySide6.QtWidgets import QInputDialog
        QInputDialog.getText = staticmethod(lambda *a, **k: ("tie2", True))
        dialog = self.make()
        self.select_flow(dialog)
        self.assertTrue(dialog.add_state(), dialog.hint.text())
        self.assertTrue(dialog.changed)
        self.assertTrue(dialog.apply())
        self.assertEqual(
            [one["states"] for one in rf.read_flows(dialog.project)
             if one["flowId"] == "main"][0], ["tie", "tie2"])

    def test_remove_in_use_state_shows_reason(self) -> None:
        dialog = self.make()
        self.select_flow(dialog)
        self.select_state(dialog, "tie")
        self.assertFalse(dialog.remove_state())
        self.assertFalse(dialog.changed, "被拒不得标脏")
        self.assertIn("被拒", dialog.hint.text())
        self.assertIn("binding.state", dialog.hint.text())

    def test_move_down_then_up(self) -> None:
        from PySide6.QtWidgets import QInputDialog
        QInputDialog.getText = staticmethod(lambda *a, **k: ("tie2", True))
        dialog = self.make()
        self.select_flow(dialog)
        dialog.add_state()
        self.select_state(dialog, "tie2")
        self.assertFalse(dialog.move_state(1), "已在末尾，不能继续下移")
        self.assertTrue(dialog.move_state(-1), dialog.hint.text())
        states = [one["states"] for one in rf.read_flows(dialog.project)
                  if one["flowId"] == "main"][0]
        self.assertEqual(states, ["tie2", "tie"], "上移后首项变入口")


class CancelTests(DialogFixture):
    def test_cancel_keeps_opened_project(self) -> None:
        from PySide6.QtWidgets import QInputDialog
        QInputDialog.getText = staticmethod(lambda *a, **k: ("tie2", True))
        dialog = self.make()
        before = json.dumps(dialog.project, sort_keys=True)
        self.select_flow(dialog)
        dialog.add_state()
        dialog.reject()
        self.assertEqual(json.dumps(dialog.project, sort_keys=True), before,
                         "取消要保留打开时那份")
        self.assertFalse(dialog.changed)

    def test_pending_blocks_confirm(self) -> None:
        dialog = self.make()
        dialog.mark_pending()
        dialog.accept()
        self.assertEqual(dialog.result(), 0, "有待应用输入时确定不关闭")
        self.assertIn("未应用", dialog.hint.text())

    def test_pending_cancel_asks_first(self) -> None:
        from PySide6.QtWidgets import QMessageBox
        QMessageBox.question = staticmethod(
            lambda *a, **k: QMessageBox.StandardButton.Cancel)
        dialog = self.make()
        before = json.dumps(dialog.project, sort_keys=True)
        dialog.mark_pending()
        dialog.reject()
        self.assertTrue(dialog.has_pending_input(), "选了取消则不放行")
        self.assertEqual(json.dumps(dialog.project, sort_keys=True), before)


class InputRoundUiTests(DialogFixture):
    """M025 续作（C411-F 第 1 项）：页面能配输入轮。"""

    def make_with_rounds(self):
        import json
        from native_author.rules_flow_dialog import FlowDialog
        path = (ROOT / "reports/codex/TASK-00-15/20261209-round411/input1.json")
        inner = json.loads(path.read_text(encoding="utf-8"))["package"]
        project = ra.load_sample_project()
        project["document"] = inner
        dialog = FlowDialog(project)
        self.dialogs.append(dialog)
        return dialog

    def test_round_list_shows_declaration(self) -> None:
        dialog = self.make_with_rounds()
        self.assertEqual(dialog.round_list.count(), 1)
        text = dialog.round_list.item(0).text()
        self.assertIn("pick", text)
        self.assertIn("choose", text)
        self.assertIn("tableA", text)

    def test_edit_round_adds_second_and_keeps_first(self) -> None:
        from PySide6.QtWidgets import QInputDialog
        from native_author import rules_flow_authoring as rfa
        answers = iter([
            ("second", True),          # 轮 ID
            ("win", True),             # 状态
            ("p1, p2", True),          # 参与者
            ("cardId", True),          # 输入字段
            ("tableA", True),          # p1 区
            ("tableB", True),          # p2 区
        ])
        QInputDialog.getText = staticmethod(lambda *a, **k: next(answers))
        QInputDialog.getItem = staticmethod(lambda *a, **k: next(answers))
        dialog = self.make_with_rounds()
        self.select_flow(dialog)
        self.assertTrue(dialog.edit_round(), dialog.hint.text())
        self.assertTrue(dialog.changed)
        ids = [one["id"] for one in
               rfa.read_input_rounds(dialog.project, "main")]
        self.assertEqual(ids, ["pick", "second"], "原 pick 保留")
        self.assertEqual(dialog.round_list.count(), 2)

    def test_rejected_round_keeps_project(self) -> None:
        """参与者重复 → 在问取牌区**之前**就拒（照 `pageState.ts` 的判定顺序）。"""
        import json
        from PySide6.QtWidgets import QInputDialog
        answers = iter([
            ("third", True),
            ("win", True),
            ("p1, p1", True),          # 重复参与者 → 立即被拒
        ])
        QInputDialog.getText = staticmethod(lambda *a, **k: next(answers))
        QInputDialog.getItem = staticmethod(lambda *a, **k: next(answers))
        dialog = self.make_with_rounds()
        before = json.dumps(dialog.project, sort_keys=True)
        self.select_flow(dialog)
        self.assertFalse(dialog.edit_round())
        self.assertFalse(dialog.changed, "被拒不得标脏")
        self.assertIn("被拒", dialog.hint.text())
        self.assertIn("p1", dialog.hint.text())
        self.assertEqual(json.dumps(dialog.project, sort_keys=True), before,
                         "被拒要保原工程")

    def test_drop_choice_removes_card_choice(self) -> None:
        from native_author import rules_flow_authoring as rfa
        dialog = self.make_with_rounds()
        self.select_flow(dialog)
        dialog.round_list.setCurrentRow(0)
        self.assertTrue(dialog.drop_round_choice(), dialog.hint.text())
        self.assertNotIn("cardChoice",
                         rfa.read_input_round(dialog.project, "main", "pick"))


class RenameStateUiTests(DialogFixture):
    """C417 第 1 项：状态改名入口。

    用 C411 实测的 `input1.json` 文档（`main` 的状态是 choose/win/loss/tie，
    其中四个都被 `compare` 事件引用），才谈得上"在用"与"未用"两种情形。
    """

    def make_input1(self):
        import json
        from native_author.rules_flow_dialog import FlowDialog
        path = (ROOT / "reports/codex/TASK-00-15/20261209-round411/input1.json")
        inner = json.loads(path.read_text(encoding="utf-8"))["package"]
        project = ra.load_sample_project()
        project["document"] = inner
        dialog = FlowDialog(project)
        self.dialogs.append(dialog)
        return dialog

    def make_spare(self):
        """加一个没人引用的状态，才谈得上改名。"""
        from native_author import rules_flow as rf
        dialog = self.make_input1()
        made = rf.edit_flow(dialog.project, "main", "add_state",
                            states=["spare"])
        self.assertTrue(made.ok, made.diagnostics)
        dialog._project = made.package
        dialog._refresh_flows("main")
        return dialog

    def test_rename_success_keeps_new_name_selected(self) -> None:
        from PySide6.QtWidgets import QInputDialog
        from native_author import rules_flow as rf
        QInputDialog.getText = staticmethod(lambda *a, **k: ("reserve", True))
        dialog = self.make_spare()
        self.select_flow(dialog)
        self.select_state(dialog, "spare")
        self.assertTrue(dialog.rename_state(), dialog.hint.text())
        self.assertTrue(dialog.changed)
        states = [one["states"] for one in rf.read_flows(dialog.project)
                  if one["flowId"] == "main"][0]
        self.assertEqual(states, ["choose", "win", "loss", "tie", "reserve"])
        self.assertEqual(dialog._current_state(), "reserve",
                         "成功后仍选中新名")

    def test_in_use_state_keeps_original_and_lists_references(self) -> None:
        """**在用**：保留原名，并显示引用位置。"""
        from PySide6.QtWidgets import QInputDialog
        from native_author import rules_flow as rf
        QInputDialog.getText = staticmethod(lambda *a, **k: ("defeat", True))
        dialog = self.make_input1()
        before = json.dumps(dialog.project, sort_keys=True)
        self.select_flow(dialog)
        self.select_state(dialog, "loss")
        self.assertFalse(dialog.rename_state())
        self.assertFalse(dialog.changed, "被拒不得标脏")
        self.assertIn("被拒", dialog.hint.text())
        states = [one["states"] for one in rf.read_flows(dialog.project)
                  if one["flowId"] == "main"][0]
        self.assertIn("loss", states, "原名保留")
        self.assertNotIn("defeat", states)
        self.assertEqual(dialog._current_state(), "loss", "仍选中原名")
        self.assertIn("compare", dialog.reference_label.text(),
                      "要显示引用位置")
        self.assertEqual(json.dumps(dialog.project, sort_keys=True), before)

    def test_cancel_does_not_change_project(self) -> None:
        from PySide6.QtWidgets import QInputDialog
        QInputDialog.getText = staticmethod(lambda *a, **k: ("", False))
        dialog = self.make_spare()
        before = json.dumps(dialog.project, sort_keys=True)
        self.select_flow(dialog)
        self.select_state(dialog, "spare")
        self.assertFalse(dialog.rename_state())
        self.assertFalse(dialog.changed)
        self.assertEqual(json.dumps(dialog.project, sort_keys=True), before)


class BuildStateQueryUiTests(DialogFixture):
    """C417 第 2 项：从状态建图入口。"""

    def _no_queries(self):
        from native_author.rules_flow_dialog import FlowDialog
        project = ra.load_sample_project()
        project["document"]["queries"] = []
        project["document"].pop("patterns", None)
        dialog = FlowDialog(project)
        self.dialogs.append(dialog)
        return dialog

    def test_creates_graph_with_go_exit(self) -> None:
        from PySide6.QtWidgets import QInputDialog
        answers = iter([("tie", True), ("q1", True), ("true", True)])
        QInputDialog.getItem = staticmethod(lambda *a, **k: next(answers))
        QInputDialog.getText = staticmethod(lambda *a, **k: next(answers))
        dialog = self._no_queries()
        self.select_flow(dialog)
        self.select_state(dialog, "tie")
        self.assertTrue(dialog.build_state_query(), dialog.hint.text())
        bag = dialog.project["document"]["queries"]
        self.assertEqual(len(bag), 1)
        self.assertEqual(bag[0]["id"], "q1")
        self.assertEqual(bag[0]["expression"]["exits"],
                         [{"id": "go", "flow": "main", "state": "tie",
                           "condition": "allow", "target": "tie"}])

    def test_existing_graph_is_located_with_collection(self) -> None:
        """已有图 → 只定位并显示集合与 ID，**不新建**。"""
        from PySide6.QtWidgets import QInputDialog
        from native_author import rules_flow_authoring as rfa
        dialog = self._no_queries()
        made = rfa.build_state_query(dialog.project, query_id="qA",
                                     flow_id="main", state_id="tie",
                                     target="tie", condition="true")
        self.assertTrue(made.ok, made.diagnostics)
        dialog._project = made.package
        dialog._refresh_flows("main")
        before = json.dumps(dialog.project, sort_keys=True)
        called = []
        QInputDialog.getItem = staticmethod(
            lambda *a, **k: called.append(1) or ("x", False))
        self.select_flow(dialog)
        self.select_state(dialog, "tie")
        self.assertFalse(dialog.build_state_query())
        self.assertEqual(called, [], "已有图时不该再问目标状态")
        self.assertIn("qA", dialog.hint.text())
        self.assertIn("查询", dialog.hint.text(), "要显示集合")
        self.assertFalse(dialog.changed)
        self.assertEqual(json.dumps(dialog.project, sort_keys=True), before)

    def test_cancel_leaves_project_untouched(self) -> None:
        from PySide6.QtWidgets import QInputDialog
        QInputDialog.getItem = staticmethod(lambda *a, **k: ("tie", False))
        dialog = self._no_queries()
        before = json.dumps(dialog.project, sort_keys=True)
        self.select_flow(dialog)
        self.select_state(dialog, "tie")
        self.assertFalse(dialog.build_state_query())
        self.assertFalse(dialog.changed)
        self.assertIn("未改动", dialog.hint.text())
        self.assertEqual(json.dumps(dialog.project, sort_keys=True), before)

    def test_built_graph_survives_save_reopen(self) -> None:
        """C417 第 3 项：保存重开后核**实际 go 出口**。"""
        import tempfile
        from pathlib import Path
        from native_author import rules_document as rd
        from PySide6.QtWidgets import QInputDialog
        answers = iter([("tie", True), ("qGo", True), ("false", True)])
        QInputDialog.getItem = staticmethod(lambda *a, **k: next(answers))
        QInputDialog.getText = staticmethod(lambda *a, **k: next(answers))
        dialog = self._no_queries()
        self.select_flow(dialog)
        self.select_state(dialog, "tie")
        self.assertTrue(dialog.build_state_query(), dialog.hint.text())
        directory = Path(tempfile.mkdtemp(prefix="m025btn_"))
        try:
            target = directory / "建图 工程.json"
            saved = rd.save_rules_project(dialog.project, target)
            self.assertTrue(saved.ok, saved.diagnostics)
            back = rd.read_rules_project(target.read_text(encoding="utf-8"))
            self.assertTrue(back.ok, back.diagnostics)
            bag = back.package["document"]["queries"]
            self.assertEqual([one["id"] for one in bag], ["qGo"])
            self.assertEqual(bag[0]["expression"]["exits"][0]["id"], "go")
            self.assertFalse(
                bag[0]["expression"]["nodes"][0]["literal"]["value"],
                "false 条件要写进 literal.value")
        finally:
            for one in directory.glob("*"):
                one.unlink()
            directory.rmdir()


if __name__ == "__main__":
    unittest.main()
