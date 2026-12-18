"""M023 条件样例回归（C404 交还三文件后由前向领，C403 细则 1）。

行内要点：

- `run_sample(applied_snapshot, query_id, sample, generation)` 以**应用快照**选定查询；
- 在**实验副本**中把选中图接到预览事件，调 `RegionEventSessionManager.preview_condition`
  （参数 `package`/`eventId`/`values`）；`query_id` 选图、`eventId` 选事件；
- 结果携带 `generation`；作者改动后旧结果标**过期**；同一请求执行中**禁止重复启动**；
- **样例值只进实验副本**；保存重开后规则文件不含实验值。

机制照 C401 `pipeline/qt-probe.py` 的 `payload_for_preview` 与 `preview_condition` 调用。

具名运行：
```powershell
./.venv/Scripts/python.exe -B -m unittest tests.native_author.test_query_sample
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

from native_author import query_pipeline as qp    # noqa: E402
from native_author import query_sample as qs      # noqa: E402
from native_author import rules_assembly as ra     # noqa: E402
from native_author import rules_document as rd     # noqa: E402
from native_author import rules_query as rq       # noqa: E402


def project_with_pair_query(values: list, with_exit: bool = True) -> dict:
    """真实样例 + 一张「集合常量 → all_equal」的图（可选出口）。"""
    project = ra.load_sample_project()
    created = rq.edit_query(project, "pairs", "create",
                            {"basis": "committed_state"})
    if not created.ok:
        raise AssertionError(f"建图失败：{created.diagnostics[:3]}")
    added = qp.edit_pipeline(
        created.package, "pairs",
        nodes=[qp.collection_constant("c1", "integer", values),
               qp.collection_tool_node("t1", "all_equal",
                                       [{"param": "values", "from": "c1"}])])
    if not added.ok:
        raise AssertionError(f"加节点失败：{added.diagnostics[:3]}")
    if not with_exit:
        return added.package
    with_exit = rq.edit_query(added.package, "pairs", "add_exit", {
        "exit": {"id": "e1", "flow": "main", "state": "tie",
                 "condition": "t1", "target": "tie"}})
    if not with_exit.ok:
        raise AssertionError(f"加出口失败：{with_exit.diagnostics[:3]}")
    return with_exit.package


def kind_of(outcome: qs.SampleOutcome):
    if isinstance(outcome.outcome, dict):
        return outcome.outcome.get("kind")
    return None


class PreviewPackageTests(unittest.TestCase):
    def test_only_selected_query_is_kept(self) -> None:
        """实验副本里只留选中的那一张图（C401 探针同做法）。"""
        package = project_with_pair_query([5, 5])
        preview = qs.build_preview_package(package, "pairs", "qaFace")
        self.assertEqual([one["id"] for one in preview["queries"]], ["pairs"])

    def test_event_condition_points_at_selected_graph(self) -> None:
        package = project_with_pair_query([5, 5])
        preview = qs.build_preview_package(package, "pairs", "qaFace")
        event = [one for one in preview["events"] if one["id"] == "qaFace"][0]
        self.assertIn("graph", event["condition"])
        nodes = [one["id"] for one in event["condition"]["graph"]["nodes"]]
        self.assertEqual(nodes, ["allow", "c1", "t1"])

    def test_native_project_is_assembled_first(self) -> None:
        """原生工程的卡模板只在物料快照里，必须先装配才能编译。"""
        package = project_with_pair_query([5, 5])
        # 不装配直接取内层文档会缺 black，装配后才有
        raw = package["document"]
        self.assertNotIn("black",
                         [one.get("id") for one in raw.get("definitions") or []])
        preview = qs.build_preview_package(package, "pairs", "qaFace")
        self.assertIn("black",
                      [one.get("id") for one in preview.get("definitions") or []])

    def test_preview_is_a_copy(self) -> None:
        """预览包是深拷贝：改它不影响应用快照。"""
        package = project_with_pair_query([5, 5])
        before = json.dumps(package, sort_keys=True)
        preview = qs.build_preview_package(package, "pairs", "qaFace")
        preview["events"][0]["id"] = "changed"
        self.assertEqual(json.dumps(package, sort_keys=True), before)

    def test_unknown_query_and_event_are_located(self) -> None:
        package = project_with_pair_query([5, 5])
        with self.assertRaises(ValueError) as caught:
            qs.build_preview_package(package, "nope", "qaFace")
        self.assertIn("pairs", str(caught.exception), "应列出可选图")
        with self.assertRaises(ValueError) as caught2:
            qs.build_preview_package(package, "pairs", "nope")
        self.assertIn("qaFace", str(caught2.exception), "应列出可选事件")


class TrueFalseTests(unittest.TestCase):
    def test_pair_gives_candidate(self) -> None:
        """对子（同值）→ `candidate`。"""
        package = project_with_pair_query([5, 5])
        outcome = qs.run_sample(package, "pairs",
                                {"eventId": "qaFace", "values": {}}, 1)
        self.assertTrue(outcome.ok, outcome.diagnostics)
        self.assertEqual(outcome.stage, qs.PREVIEW_STAGE)
        self.assertEqual(kind_of(outcome), "candidate")

    def test_non_pair_gives_hold(self) -> None:
        """非对子（互异）→ `hold`。"""
        package = project_with_pair_query([5, 7])
        outcome = qs.run_sample(package, "pairs",
                                {"eventId": "qaFace", "values": {}}, 2)
        self.assertTrue(outcome.ok, outcome.diagnostics)
        self.assertEqual(kind_of(outcome), "hold")

    def test_generation_is_carried_back(self) -> None:
        package = project_with_pair_query([5, 5])
        outcome = qs.run_sample(package, "pairs",
                                {"eventId": "qaFace", "values": {}}, 42)
        self.assertEqual(outcome.generation, 42)

    def test_no_exit_reports_error_honestly(self) -> None:
        """图没有出口 → 预览成功但 outcome 是 `error`，**不伪装成 candidate**。"""
        package = project_with_pair_query([5, 5], with_exit=False)
        outcome = qs.run_sample(package, "pairs",
                                {"eventId": "qaFace", "values": {}}, 3)
        self.assertEqual(kind_of(outcome), "error")
        self.assertIn("出口", (outcome.outcome or {}).get("reason", ""))

    def test_values_only_affect_the_experiment_copy(self) -> None:
        """`values` 只进实验副本，不改应用快照。"""
        package = project_with_pair_query([5, 5])
        before = json.dumps(package, sort_keys=True)
        qs.run_sample(package, "pairs",
                      {"eventId": "qaFace", "values": {"left": {"cost": 5}}}, 4)
        self.assertEqual(json.dumps(package, sort_keys=True), before)


class MissingInputTests(unittest.TestCase):
    def test_missing_query_is_a_named_diagnostic(self) -> None:
        package = project_with_pair_query([5, 5])
        outcome = qs.run_sample(package, "absent",
                                {"eventId": "qaFace", "values": {}}, 5)
        self.assertFalse(outcome.ok)
        self.assertEqual(outcome.diagnostics[0]["code"], "SAMPLE-001")

    def test_project_without_events_is_located(self) -> None:
        package = project_with_pair_query([5, 5])
        for one in package["document"]["events"]:
            one.pop("id", None)
        outcome = qs.run_sample(package, "pairs", {"values": {}}, 6)
        self.assertFalse(outcome.ok)
        self.assertEqual(outcome.diagnostics[0]["code"], "SAMPLE-000")


class RunnerTests(unittest.TestCase):
    def test_edit_marks_previous_result_stale(self) -> None:
        """作者改动 → 主代前进，旧结果标过期。"""
        runner = qs.SampleRunner()
        package = project_with_pair_query([5, 5])
        first = runner.run(package, "pairs", {"eventId": "qaFace"})
        self.assertFalse(first.stale)
        runner.bump()
        self.assertTrue(first.stale, "旧结果必须标过期")
        self.assertEqual(runner.generation, 1)

    def test_same_generation_is_not_restarted(self) -> None:
        """同一主代已有成功结果 → 不重复启动，直接复用。"""
        runner = qs.SampleRunner()
        package = project_with_pair_query([5, 5])
        first = runner.run(package, "pairs", {"eventId": "qaFace"})
        again = runner.run(package, "pairs", {"eventId": "qaFace"})
        self.assertIs(again, first, "同一主代应复用同一结果")

    def test_retry_after_failure_runs_again(self) -> None:
        """失败后重试要真的再跑（`retry=True`）。"""
        runner = qs.SampleRunner()
        package = project_with_pair_query([5, 5])
        failed = runner.run(package, "absent", {"eventId": "qaFace"})
        self.assertFalse(failed.ok)
        retried = runner.run(package, "pairs", {"eventId": "qaFace"},
                             retry=True)
        self.assertTrue(retried.ok, retried.diagnostics)

    def test_new_generation_runs_again(self) -> None:
        runner = qs.SampleRunner()
        package = project_with_pair_query([5, 5])
        first = runner.run(package, "pairs", {"eventId": "qaFace"})
        runner.bump()
        second = runner.run(package, "pairs", {"eventId": "qaFace"})
        self.assertIsNot(second, first)
        self.assertEqual(second.generation, 1)

    def test_concurrent_start_is_refused(self) -> None:
        """同一请求执行中再次启动 → `skipped=True`（不并发交同一操作）。"""
        runner = qs.SampleRunner()
        runner._running = True
        outcome = runner.run(project_with_pair_query([5, 5]), "pairs",
                             {"eventId": "qaFace"})
        self.assertTrue(outcome.skipped)
        self.assertEqual(outcome.diagnostics[0]["code"], "SAMPLE-002")


class SavedFileTests(unittest.TestCase):
    def test_saved_project_has_no_sample_values(self) -> None:
        """保存重开后规则文件**不含实验值**。"""
        package = project_with_pair_query([5, 5])
        directory = Path(tempfile.mkdtemp(prefix="m023sample_"))
        try:
            target = directory / "样例 工程.json"
            saved = rd.save_rules_project(package, target)
            self.assertTrue(saved.ok, saved.diagnostics)
            text = target.read_text(encoding="utf-8")
            qs.run_sample(package, "pairs",
                          {"eventId": "qaFace",
                           "values": {"left": {"cost": 99999}}}, 7)
            after = target.read_text(encoding="utf-8")
            self.assertEqual(after, text, "预览不得改动磁盘上的规则文件")
            self.assertNotIn("99999", after, "实验值不得写进规则文件")
            self.assertNotIn("condition_preview", after)
        finally:
            for one in directory.glob("*"):
                one.unlink()
            directory.rmdir()


class DialogWiringTests(unittest.TestCase):
    """判定页上的正式入口（C403：M023 直接接判定页）。"""

    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        from PySide6.QtWidgets import QInputDialog
        self._get_item = QInputDialog.getItem
        self._get_text = QInputDialog.getText

    def tearDown(self) -> None:
        from PySide6.QtWidgets import QInputDialog
        QInputDialog.getItem = self._get_item
        QInputDialog.getText = self._get_text

    def _dialog(self, package):
        from native_author.rules_query_dialog import QueryDialog
        dialog = QueryDialog(package)
        dialog._refresh_queries()
        for row in range(dialog.query_list.count()):
            item = dialog.query_list.item(row)
            if item and item.data(0x0100) == "pairs":
                dialog.query_list.setCurrentRow(row)
                break
        return dialog

    def test_preview_button_exists(self) -> None:
        from PySide6.QtWidgets import QPushButton
        dialog = self._dialog(project_with_pair_query([5, 5]))
        texts = [one.text() for one in dialog.findChildren(QPushButton)]
        self.assertIn("预览样例…", texts)
        dialog._unsaved_changes = False
        dialog.close()

    def test_preview_reports_candidate_in_status(self) -> None:
        from PySide6.QtWidgets import QInputDialog
        QInputDialog.getItem = staticmethod(
            lambda *a, **k: ("qaFace", True))
        QInputDialog.getText = staticmethod(lambda *a, **k: ("", True))
        dialog = self._dialog(project_with_pair_query([5, 5]))
        self.assertTrue(dialog.preview_sample(), dialog.status_label.text())
        self.assertIn("candidate", dialog.status_label.text())
        dialog.close()

    def test_preview_does_not_change_project(self) -> None:
        from PySide6.QtWidgets import QInputDialog
        QInputDialog.getItem = staticmethod(
            lambda *a, **k: ("qaFace", True))
        QInputDialog.getText = staticmethod(
            lambda *a, **k: ('{"left": {"cost": 5}}', True))
        package = project_with_pair_query([5, 5])
        dialog = self._dialog(package)
        before = json.dumps(dialog.project, sort_keys=True)
        dialog.preview_sample()
        self.assertEqual(json.dumps(dialog.project, sort_keys=True), before,
                         "预览不得改判定页里的工程")
        self.assertFalse(dialog.changed, "预览不算工程改动")
        dialog.close()


class IdentityAndStaleTests(unittest.TestCase):
    """C405 `QA-M023-IDENTITY01` / `QA-M023-STALE01`。"""

    def _package(self) -> dict:
        return project_with_pair_query([5, 5])

    def test_changed_values_are_reevaluated(self) -> None:
        """同一窗口把实验值从 5 改成 7：请求不同，必须**重新求值**。

        v1 只看主代与"上一条 ok"，于是改值后仍显示上一次的 candidate。
        """
        package = self._package()

        class Manager:
            def __init__(self) -> None:
                self.calls: list[dict] = []

            def preview_condition(self, payload):
                self.calls.append(dict(payload))
                return {"ok": True, "stage": "condition_preview",
                        "outcome": {"kind": "candidate"}}

        manager = Manager()
        runner = qs.SampleRunner(manager)
        first = runner.run(package, "pairs",
                           {"eventId": "qaFace", "values": {"left": {"cost": 5}}})
        again = runner.run(package, "pairs",
                           {"eventId": "qaFace", "values": {"left": {"cost": 5}}})
        self.assertIs(again, first, "同一请求才复用")
        self.assertEqual(len(manager.calls), 1)
        changed = runner.run(package, "pairs",
                             {"eventId": "qaFace", "values": {"left": {"cost": 7}}})
        self.assertIsNot(changed, first, "换了实验值必须重新求值")
        self.assertEqual(len(manager.calls), 2)

    def test_error_result_does_not_block_retry(self) -> None:
        """求值 error 不能拦住修正或重试（错误结果不算"可复用成功"）。"""
        package = self._package()

        class Manager:
            def __init__(self) -> None:
                self.calls = 0

            def preview_condition(self, payload):
                self.calls += 1
                if self.calls == 1:
                    return {"ok": False, "stage": "condition_preview",
                            "diagnostics": [{"path": "condition",
                                             "message": "field not readable: left.cost"}]}
                return {"ok": True, "stage": "condition_preview",
                        "outcome": {"kind": "candidate"}}

        manager = Manager()
        runner = qs.SampleRunner(manager)
        failed = runner.run(package, "pairs", {"eventId": "qaFace"})
        self.assertFalse(failed.ok)
        self.assertEqual([one["field"] for one in failed.field_problems],
                         ["left.cost"], "缺值要能定位到字段")
        retried = runner.run(package, "pairs",
                             {"eventId": "qaFace", "values": {"left": {"cost": 5}}})
        self.assertTrue(retried.ok, "修正后必须能重新求值")
        self.assertEqual(manager.calls, 2)

    def test_inflight_result_does_not_overwrite(self) -> None:
        """执行中 bump：回执标 `stale=True` 且**不覆盖**当前有效结果。"""
        package = self._package()
        runner = qs.SampleRunner()

        class Manager:
            def preview_condition(self, payload):
                runner.bump()          # 求值期间作者改了工程
                return {"ok": True, "stage": "condition_preview",
                        "outcome": {"kind": "candidate"}}

        runner._manager = Manager()
        outcome = runner.run(package, "pairs", {"eventId": "qaFace"})
        self.assertTrue(outcome.stale, "完成时对照当前代，过期结果要标出")
        self.assertIsNone(runner.last, "过期结果不得覆盖当前有效结果")
        self.assertEqual(outcome.generation, 0)
        self.assertEqual(runner.generation, 1)

    def test_bump_marks_last_stale(self) -> None:
        """界面编辑后旧结果标过期（`bump` 的既有语义）。"""
        package = self._package()
        runner = qs.SampleRunner()
        first = runner.run(package, "pairs", {"eventId": "qaFace"})
        runner.bump()
        self.assertTrue(first.stale)
        self.assertIs(runner.last, first)


class InnerResultTests(unittest.TestCase):
    """C406 `QA-M023-IDENTITY01`：外层 ok 不等于判定成功。"""

    def _outer_ok_error(self) -> dict:
        """照真实回执的样子：外层 ok=True，内层 kind=error + 字段诊断。"""
        return {"ok": True, "stage": "condition_preview",
                "outcome": {"ok": False, "kind": "error",
                            "diagnostics": ["exit candidateExit: "
                                            "field not readable: left.cost"]}}

    def test_inner_error_is_not_reusable(self) -> None:
        """相同缺值连续两次确认要**调用预览两次**（v2 复用了一次）。"""
        package = project_with_pair_query([5, 5])

        class Manager:
            def __init__(self) -> None:
                self.calls = 0

            def preview_condition(self, payload):
                self.calls += 1
                return {"ok": True, "stage": "condition_preview",
                        "outcome": {"ok": False, "kind": "error",
                                    "diagnostics": ["field not readable: "
                                                    "left.cost"]}}

        manager = Manager()
        runner = qs.SampleRunner(manager)
        first = runner.run(package, "pairs", {"eventId": "qaFace"})
        second = runner.run(package, "pairs", {"eventId": "qaFace"})
        self.assertEqual(manager.calls, 2, "内层 error 不能被当成可复用结果")
        self.assertIsNot(second, first)

    def test_inner_result_view(self) -> None:
        """外层 ok=True 但内层 kind=error 时，`is_error` 要为真。"""
        outcome = qs.SampleOutcome(0, True, stage="condition_preview",
                                   outcome=self._outer_ok_error()["outcome"])
        self.assertTrue(outcome.ok, "外层确实成功")
        self.assertTrue(outcome.is_error, "内层是 error")
        self.assertEqual(outcome.inner_kind, "error")
        self.assertEqual([one["field"] for one in outcome.field_problems],
                         ["left.cost"], "字段诊断从内层取")

    def test_successful_inner_result_is_reused(self) -> None:
        """对照：内层成功时，同一请求仍可复用。"""
        package = project_with_pair_query([5, 5])

        class Manager:
            def __init__(self) -> None:
                self.calls = 0

            def preview_condition(self, payload):
                self.calls += 1
                return {"ok": True, "stage": "condition_preview",
                        "outcome": {"ok": True, "kind": "candidate"}}

        manager = Manager()
        runner = qs.SampleRunner(manager)
        first = runner.run(package, "pairs", {"eventId": "qaFace"})
        again = runner.run(package, "pairs", {"eventId": "qaFace"})
        self.assertEqual(manager.calls, 1)
        self.assertIs(again, first)


class StaleErrorHintTests(unittest.TestCase):
    """C407 `QA-M023-STALE01`：错误回执也要显示**过期**后缀。"""

    def _dialog(self, package):
        from native_author.rules_query_dialog import QueryDialog
        dialog = QueryDialog(package)
        dialog._refresh_queries()
        for row in range(dialog.query_list.count()):
            item = dialog.query_list.item(row)
            if item and item.data(0x0100) == "pairs":
                dialog.query_list.setCurrentRow(row)
                break
        return dialog

    def _run(self, outcome: "qs.SampleOutcome") -> str:
        """把给定 outcome 塞进对话框，点预览，返回状态栏文本。"""
        from PySide6.QtWidgets import QInputDialog
        QInputDialog.getItem = staticmethod(lambda *a, **k: ("qaFace", True))
        QInputDialog.getText = staticmethod(lambda *a, **k: ("", True))

        class Runner:
            def __init__(self, result):
                self._result = result

            def run(self, *args, **kwargs):
                return self._result

            def bump(self):
                return 1

            @property
            def last(self):
                return self._result

        dialog = self._dialog(project_with_pair_query([5, 5]))
        dialog._sample_runner = Runner(outcome)
        dialog.preview_sample()
        text = dialog.status_label.text()
        dialog._unsaved_changes = False
        dialog.close()
        return text

    def _error_outcome(self, *, stale: bool) -> "qs.SampleOutcome":
        return qs.SampleOutcome(
            0, True, stage="condition_preview",
            outcome={"ok": False, "kind": "error",
                     "diagnostics": ["exit candidateExit: "
                                     "field not readable: left.cost"]},
            stale=stale)

    def test_stale_error_shows_note_and_field(self) -> None:
        """旧代缺值回执：过期字样与字段要**同屏**。"""
        text = self._run(self._error_outcome(stale=True))
        self.assertIn("left.cost", text, "字段仍要显示")
        self.assertIn("已过期", text, "过期后缀也要显示")

    def test_current_error_shows_field_only(self) -> None:
        """当前代缺值回执：只显示字段错误，不带过期字样。"""
        text = self._run(self._error_outcome(stale=False))
        self.assertIn("left.cost", text)
        self.assertNotIn("已过期", text)


if __name__ == "__main__":
    unittest.main()
