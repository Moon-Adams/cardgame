"""M021 独立判定页控件回归（`rules_query_dialog`）。

行内要点：图与节点的**新建 / 改名 / 删除**、节点与出口的**顺序**、非法类型被拒、
**未应用输入保留**（取消时不静默丢改动）。

具名运行：
```powershell
./.venv/Scripts/python.exe -B -m unittest tests.native_author.test_rules_query_dialog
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

from native_author import rules_query as rq  # noqa: E402

SAMPLE = (ROOT / "reports" / "codex" / "TASK-00-15" / "20261208-round369"
          / "m021-query.json")


def sample() -> dict:
    return json.loads(SAMPLE.read_text(encoding="utf-8"))


class DialogFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        from PySide6.QtWidgets import QInputDialog, QMessageBox
        self.original = {"text": QInputDialog.getText,
                         "question": QMessageBox.question}
        self.texts: list[tuple[str, bool]] = []
        self.answers: list = []
        QInputDialog.getText = staticmethod(
            lambda *a, **k: (self.texts.pop(0) if self.texts else ("", False)))
        QMessageBox.question = staticmethod(
            lambda *a, **k: (self.answers.pop(0) if self.answers
                             else QMessageBox.StandardButton.Discard))
        self.dialogs = []

    def tearDown(self) -> None:
        from PySide6.QtWidgets import QInputDialog, QMessageBox
        for dialog in self.dialogs:
            try:
                dialog._changed = False
                dialog.close()
            except Exception:
                pass
        QInputDialog.getText = self.original["text"]
        QMessageBox.question = self.original["question"]

    def open_with(self, project: dict):
        from native_author.rules_query_dialog import QueryDialog
        dialog = QueryDialog(project)
        self.dialogs.append(dialog)
        return dialog


class ListTests(DialogFixture):
    def test_lists_both_graphs(self) -> None:
        dialog = self.open_with(sample())
        self.assertEqual(dialog.query_list.count(), 2)
        self.assertEqual(dialog.query_list.item(0).data(
            __import__("PySide6.QtCore", fromlist=["Qt"]).Qt.ItemDataRole.UserRole),
            "qA")

    def test_shows_nodes_and_exits_in_order(self) -> None:
        dialog = self.open_with(sample())
        self.assertEqual(dialog.node_list.count(), 3)
        self.assertEqual(dialog.exit_list.count(), 1)
        self.assertIn("threshold", dialog.node_list.item(0).text())
        self.assertIn("cmp", dialog.node_list.item(2).text())

    def test_summary_mentions_basis(self) -> None:
        dialog = self.open_with(sample())
        self.assertIn("committed_state", dialog.summary_label.text())


class QueryOperationTests(DialogFixture):
    def test_create_query(self) -> None:
        dialog = self.open_with(sample())
        self.texts.append(("qC", True))
        self.assertTrue(dialog.create_query(), dialog.status_label.text())
        self.assertEqual(dialog.query_list.count(), 3)
        self.assertTrue(dialog.changed)
        self.assertIsNotNone(rq.read_query(dialog.project, "qC"))

    def test_create_cancel_keeps_everything(self) -> None:
        dialog = self.open_with(sample())
        before = json.dumps(dialog.project, sort_keys=True)
        self.texts.append(("", False))
        self.assertFalse(dialog.create_query())
        self.assertEqual(json.dumps(dialog.project, sort_keys=True), before)
        self.assertFalse(dialog.changed)

    def test_rename_query(self) -> None:
        dialog = self.open_with(sample())
        self.texts.append(("qZ", True))
        self.assertTrue(dialog.rename_query(), dialog.status_label.text())
        ids = [one["queryId"] for one in rq.read_queries(dialog.project)]
        self.assertIn("qZ", ids)
        self.assertNotIn("qA", ids)

    def test_remove_query_then_count_drops(self) -> None:
        dialog = self.open_with(sample())
        self.assertTrue(dialog.remove_query(), dialog.status_label.text())
        self.assertEqual(dialog.query_list.count(), 1)


class NodeOperationTests(DialogFixture):
    def test_add_constant(self) -> None:
        dialog = self.open_with(sample())
        self.texts.extend([("two", True), ("2", True)])
        self.assertTrue(dialog.add_constant_node(), dialog.status_label.text())
        ids = [one["id"] for one in rq.read_query(dialog.project, "qA")["nodes"]]
        self.assertEqual(ids, ["threshold", "pcv", "cmp", "two"])

    def test_constant_rejects_non_integer_text(self) -> None:
        dialog = self.open_with(sample())
        self.texts.extend([("two", True), ("2.5", True)])
        self.assertFalse(dialog.add_constant_node())
        self.assertIn("整数", dialog.status_label.text())

    def test_rejected_constant_form_keeps_entered_id(self) -> None:
        """C373 `QA-M021-DRAFT01`：值非法后下次打开要回填已输入的节点 ID。

        v1 直接丢弃，作者再点「加常量」时 ID 框是空的，`retain-id` 得从头重打。
        """
        dialog = self.open_with(sample())
        self.texts.extend([("retain-id", True), ("2.5", True)])
        self.assertFalse(dialog.add_constant_node())
        self.assertIn("整数", dialog.status_label.text())
        self.assertEqual(dialog._pending_inputs.get("constant.id"), "retain-id")
        self.assertEqual(dialog._pending_inputs.get("constant.value"), "2.5")
        # 第二次：作者只把值改成合法整数即可完成（ID 已回填进同一个缓存）
        self.texts.extend([("retain-id", True), ("2", True)])
        self.assertTrue(dialog.add_constant_node(), dialog.status_label.text())
        nodes = rq.read_query(dialog.project, "qA")["nodes"]
        self.assertIn("retain-id", [one["id"] for one in nodes])
        self.assertNotIn("constant.id", dialog._pending_inputs, "成功后清缓存")

    def test_add_read_node(self) -> None:
        dialog = self.open_with(sample())
        self.texts.extend([("pcv2", True), ("game", True), ("pc", True)])
        self.assertTrue(dialog.add_read_node(), dialog.status_label.text())
        nodes = rq.read_query(dialog.project, "qA")["nodes"]
        self.assertEqual(nodes[-1]["kind"], "read")
        self.assertEqual(nodes[-1]["readField"], "pc")

    def test_add_tool_node_uses_ordered_args(self) -> None:
        dialog = self.open_with(sample())
        self.texts.extend([("cmp3", True), ("ge", True), ("threshold, pcv", True)])
        self.assertTrue(dialog.add_tool_node(), dialog.status_label.text())
        nodes = rq.read_query(dialog.project, "qA")["nodes"]
        self.assertEqual([one["from"] for one in nodes[-1]["args"]],
                         ["threshold", "pcv"], "顺序按作者给的顺序")

    def test_tool_node_with_ghost_source_refused(self) -> None:
        dialog = self.open_with(sample())
        self.texts.extend([("cmp3", True), ("ge", True), ("ghost", True)])
        self.assertFalse(dialog.add_tool_node())
        self.assertIn("被拒", dialog.status_label.text())

    def test_remove_in_use_node_is_refused_and_located(self) -> None:
        """`threshold` 被 `cmp.args[1]` 用着 → 拒并指出位置（这是正确行为）。"""
        dialog = self.open_with(sample())
        dialog.node_list.setCurrentRow(0)
        self.assertFalse(dialog.remove_node())
        self.assertIn("args", dialog.status_label.text())
        ids = [one["id"] for one in rq.read_query(dialog.project, "qA")["nodes"]]
        self.assertIn("threshold", ids, "被引用时不许删")

    def test_remove_unused_node(self) -> None:
        dialog = self.open_with(sample())
        self.texts.extend([("two", True), ("2", True)])
        self.assertTrue(dialog.add_constant_node(), dialog.status_label.text())
        for row in range(dialog.node_list.count()):
            if "two" in dialog.node_list.item(row).text():
                dialog.node_list.setCurrentRow(row)
                break
        self.assertTrue(dialog.remove_node(), dialog.status_label.text())
        ids = [one["id"] for one in rq.read_query(dialog.project, "qA")["nodes"]]
        self.assertNotIn("two", ids)


class ExitOperationTests(DialogFixture):
    def test_add_exit_requires_boolean_condition(self) -> None:
        dialog = self.open_with(sample())
        self.texts.extend([("e2", True), ("main", True), ("s1", True),
                           ("threshold", True), ("s2", True)])
        self.assertFalse(dialog.add_exit(), "threshold 是整数节点")
        self.assertIn("布尔", dialog.status_label.text())

    def test_add_valid_exit(self) -> None:
        dialog = self.open_with(sample())
        self.texts.extend([("e2", True), ("main", True), ("s1", True),
                           ("cmp", True), ("s2", True)])
        self.assertTrue(dialog.add_exit(), dialog.status_label.text())
        self.assertEqual(dialog.exit_list.count(), 2)

    def test_remove_exit(self) -> None:
        dialog = self.open_with(sample())
        dialog.exit_list.setCurrentRow(0)
        self.assertTrue(dialog.remove_exit(), dialog.status_label.text())
        self.assertEqual(dialog.exit_list.count(), 0)


class PendingInputTests(DialogFixture):
    def test_pending_flag_visible(self) -> None:
        dialog = self.open_with(sample())
        self.assertFalse(dialog.has_pending_input())
        dialog.mark_pending()
        self.assertTrue(dialog.has_pending_input())
        self.assertIn("未应用", dialog.status_label.text())
        dialog.clear_pending()
        self.assertFalse(dialog.has_pending_input())

    def test_cancel_asks_before_discarding(self) -> None:
        from PySide6.QtWidgets import QMessageBox
        dialog = self.open_with(sample())
        self.texts.append(("qC", True))
        self.assertTrue(dialog.create_query())
        self.answers.append(QMessageBox.StandardButton.Cancel)
        dialog.reject()
        self.assertTrue(dialog.changed, "选「取消」时不许丢改动")

    def test_cancel_confirmed_discards(self) -> None:
        from PySide6.QtWidgets import QMessageBox
        dialog = self.open_with(sample())
        before = json.dumps(dialog.project, sort_keys=True)
        self.texts.append(("qC", True))
        self.assertTrue(dialog.create_query())
        self.answers.append(QMessageBox.StandardButton.Discard)
        dialog.reject()
        self.assertEqual(json.dumps(dialog.project, sort_keys=True), before)
        self.assertFalse(dialog.changed)

    def test_input_project_never_mutated(self) -> None:
        project = sample()
        before = json.dumps(project, sort_keys=True)
        dialog = self.open_with(project)
        self.texts.append(("qC", True))
        dialog.create_query()
        self.assertEqual(json.dumps(project, sort_keys=True), before,
                         "控件只改自己的候选副本")


class ApplyTests(DialogFixture):
    def test_apply_reports_changed(self) -> None:
        dialog = self.open_with(sample())
        self.assertFalse(dialog.apply())
        self.texts.append(("qC", True))
        dialog.create_query()
        self.assertTrue(dialog.apply())


if __name__ == "__main__":
    unittest.main()
