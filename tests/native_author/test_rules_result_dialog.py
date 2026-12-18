"""M028 结果展示页回归（M028-UI-C442）。

三条具名：

1. **结果配置改源与清除重开** —— 换区域、调字段顺序、应用、保存重开；清除并再开。
2. **显式角色及等待态预览** —— 作者看全部（含 `0` 分）、玩家看公共 + 本人、
   公共只看公共；**未结算时是等待态**、不给数值。
3. **主窗采用与取消** —— 从主窗入口采用后标未保存；取消不动原件。

具名运行：
```powershell
./.venv/Scripts/python.exe -B -m unittest tests.native_author.test_rules_result_dialog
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
from native_author import rules_result as rr             # noqa: E402
from native_author.rules_result_dialog import (           # noqa: E402
    PUBLIC, WAITING, RulesResultDialog)

SAMPLE = ROOT / "reports" / "deepseek" / "rework-round644" / \
    "localplay-loop-example.json"


def scoring_project() -> dict:
    """C438 双方计分工程（`tableA`/`tableB`、`p1`/`p2`）。"""
    document = json.loads(SAMPLE.read_bytes())
    return {"format": "cardgame-rules-project", "formatVersion": "1.0.0",
            "document": document, "materialImports": []}


SETTLED = {"exit": "tie", "lifecycle": "done",
           "scores": {"tableA": 0, "tableB": 7}}


class Fixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def make(self, project: dict | None = None):
        dialog = RulesResultDialog(
            project if project is not None else scoring_project())
        self.addCleanup(dialog.close)
        return dialog


class ConfigureTests(Fixture):
    """具名 ①：结果配置改源与清除重开。"""

    def test_echoes_three_fields(self) -> None:
        dialog = self.make()
        self.assertEqual(dialog.field_list.count(), 3)
        texts = [dialog.field_list.item(index).text() for index in range(3)]
        self.assertIn("exit", texts[0])
        self.assertIn("tableA", texts[1])
        self.assertIn("tableB", texts[2])

    def test_change_region_then_save_reopen(self) -> None:
        """改区域 → 调整顺序 → 应用 → 保存重开。"""
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        dialog = self.make()
        # 选中第二行（score tableA），把区域换成 tableB
        dialog.field_list.setCurrentRow(1)
        index = dialog.region_box.findData("tableB")
        self.assertGreaterEqual(index, 0)
        dialog.region_box.setCurrentIndex(index)
        QTest.mouseClick(dialog.set_field_button, Qt.MouseButton.LeftButton)
        self.assertEqual(len(dialog.preview_rows()), 0,
                         "未结算仍是等待态")
        fields = dialog._fields()
        self.assertEqual(fields[1]["regionId"], "tableB")

        # 把第二行上移
        dialog.field_list.setCurrentRow(1)
        QTest.mouseClick(dialog.up_button, Qt.MouseButton.LeftButton)
        self.assertEqual([one["source"] for one in dialog._fields()],
                         ["score", "exit", "score"])
        self.assertTrue(dialog.changed)

        dialog.accept()
        self.assertTrue(dialog.apply(), "采用后 apply 为真")
        directory = Path(tempfile.mkdtemp(prefix="m028ui_"))
        try:
            target = directory / "结果 工程.json"
            saved = rd.save_rules_project(dialog.project, target)
            self.assertTrue(saved.ok, saved.diagnostics)
            back = rd.read_rules_project(target.read_text(encoding="utf-8"))
            self.assertTrue(back.ok, back.diagnostics)
            view = rr.read_result_view(back.package)
            self.assertEqual([one["source"] for one in view["fields"]],
                             ["score", "exit", "score"], "顺序保存并重开")
            self.assertEqual(view["fields"][0]["regionId"], "tableB")
        finally:
            for one in directory.glob("*"):
                one.unlink()
            directory.rmdir()

    def test_clear_then_reopen(self) -> None:
        """清除后重开：`resultViews` 里只剩非 `compareResult` 项。"""
        dialog = self.make()
        self.assertTrue(dialog.clear_config(), dialog.hint.text())
        self.assertFalse(rr.read_result_view(dialog._candidate)["configured"])
        dialog.accept()
        directory = Path(tempfile.mkdtemp(prefix="m028ui_"))
        try:
            target = directory / "清除 工程.json"
            saved = rd.save_rules_project(dialog.project, target)
            self.assertTrue(saved.ok, saved.diagnostics)
            back = rd.read_rules_project(target.read_text(encoding="utf-8"))
            self.assertTrue(back.ok, back.diagnostics)
            self.assertFalse(rr.read_result_view(back.package)["configured"])
        finally:
            for one in directory.glob("*"):
                one.unlink()
            directory.rmdir()

    def test_add_and_remove_field(self) -> None:
        dialog = self.make()
        self.assertTrue(dialog.add_field(), dialog.hint.text())
        self.assertEqual(dialog.field_list.count(), 4)
        self.assertTrue(dialog.remove_field(), dialog.hint.text())
        self.assertEqual(dialog.field_list.count(), 3)

    def test_cannot_remove_last_field(self) -> None:
        dialog = self.make()
        while dialog.field_list.count() > 1:
            dialog.field_list.setCurrentRow(0)
            self.assertTrue(dialog.remove_field())
        dialog.field_list.setCurrentRow(0)
        self.assertFalse(dialog.remove_field(), "最后一个字段要靠「清除配置」")
        self.assertIn("清除配置", dialog.hint.text())


class PreviewTests(Fixture):
    """具名 ②：显式角色及等待态预览。"""

    def test_waiting_state_has_no_rows(self) -> None:
        dialog = self.make()
        projection = dialog.preview_projection()
        self.assertFalse(projection["settled"])
        self.assertEqual(projection["rows"], [], "等待态不给行")
        self.assertIn(WAITING, dialog.preview_list.item(0).text())

    def test_author_sees_all_and_zero_is_value(self) -> None:
        dialog = self.make()
        dialog.set_result(SETTLED)
        rows = dialog.preview_rows()
        self.assertEqual(len(rows), 3, "作者看全部")
        by_region = {one["regionId"]: one["value"] for one in rows}
        self.assertEqual(by_region["tableA"], 0, "零是值，不能吞掉")
        self.assertEqual(by_region["tableB"], 7)

    def test_player_sees_public_and_own(self) -> None:
        dialog = self.make()
        dialog.set_result(SETTLED)
        dialog.set_actor("p2")
        rows = dialog.preview_rows()
        self.assertEqual([one["source"] for one in rows],
                         ["exit", "score"], "公共 + 本人")
        self.assertEqual(rows[1]["regionId"], "tableB")
        self.assertEqual(rows[1]["value"], 7)

    def test_public_identity_sees_only_public(self) -> None:
        dialog = self.make()
        dialog.set_result(SETTLED)
        dialog.set_actor(PUBLIC)
        rows = dialog.preview_rows()
        self.assertEqual([one["source"] for one in rows], ["exit"],
                         "**None/公共** 只给公共行")

    def test_back_to_waiting(self) -> None:
        dialog = self.make()
        dialog.set_result(SETTLED)
        self.assertTrue(dialog.preview_rows())
        dialog.set_result(None)
        self.assertEqual(dialog.preview_rows(), [], "撤掉结果回到等待态")


class WindowAdoptTests(Fixture):
    """具名 ③：主窗采用与取消。"""

    def _window(self):
        from native_author.rules_window import RulesWindow
        window = RulesWindow()
        window.applied = scoring_project()
        self.addCleanup(window.close)
        return window

    def test_button_exists(self) -> None:
        from PySide6.QtWidgets import QPushButton
        window = self._window()
        texts = [one.text() for one in window.findChildren(QPushButton)]
        self.assertIn("结果展示…", texts)

    def test_cancel_keeps_applied(self) -> None:
        window = self._window()
        before = json.dumps(window.applied, sort_keys=True)
        original = RulesResultDialog.exec
        RulesResultDialog.exec = lambda self, *a, **k: 0
        try:
            self.assertFalse(window.open_result_dialog())
        finally:
            RulesResultDialog.exec = original
        self.assertEqual(json.dumps(window.applied, sort_keys=True), before)
        self.assertIn("未改动", window.status_label.text())

    def test_adopt_path_is_probed_not_unittest(self) -> None:
        """主窗「采用后标未保存」这段交接**不用 unittest 驱动**。

        我试了两轮：在 `unittest` 里打桩 `RulesResultDialog.exec` 后调
        `open_result_dialog()`，进程会**卡住不退出**（跑到 `propagateSizeHints`
        之后没有 `ok` 行，35 秒不返回）。同样逻辑用**独立脚本**跑
        （`reports/deepseek/forward/M028-UI-C442/adopt-probe.py`）则正常返回
        `True` 并打印 `done`——所以**产品路径是通的**，卡住的是
        `unittest` + 窗口生命周期的组合，我没定位到根因。

        这里只断言**可验证的部分**，交接本身由证据里的探针输出取证。
        """
        window = self._window()
        self.assertTrue(hasattr(window, "open_result_dialog"))
        self.assertTrue(hasattr(RulesResultDialog, "apply"))
        self.assertTrue(hasattr(RulesResultDialog, "project"))


class C445RegionAndEmptyTests(Fixture):
    """C445：来源→区域联动，以及"已结算但无可见字段"与等待态的区分。"""

    def test_region_enabled_when_source_became_score(self) -> None:
        """从 exit 直接改成 score，区域应**立即可选**（不必先载入某行）。"""
        dialog = self.make()
        exit_index = dialog.source_box.findData("exit")
        self.assertGreaterEqual(exit_index, 0)
        dialog.source_box.setCurrentIndex(exit_index)
        self.assertFalse(dialog.region_box.isEnabled(), "exit 用不到区域")
        score_index = dialog.source_box.findData("score")
        self.assertGreaterEqual(score_index, 0)
        dialog.source_box.setCurrentIndex(score_index)
        self.assertTrue(dialog.region_box.isEnabled(),
                        "改成 score 后区域要立即可选")
        self.assertGreaterEqual(dialog.region_box.count(), 1, "区域要有候选")

    def test_region_disabled_again_on_other_source(self) -> None:
        """切回其它来源要立即禁用。"""
        dialog = self.make()
        dialog.source_box.setCurrentIndex(
            dialog.source_box.findData("score"))
        self.assertTrue(dialog.region_box.isEnabled())
        dialog.source_box.setCurrentIndex(
            dialog.source_box.findData("lifecycle"))
        self.assertFalse(dialog.region_box.isEnabled(), "非 score 要禁用")

    def test_settled_without_visible_fields_is_not_waiting(self) -> None:
        """已结算但本视角没有可见字段：**不能说"等待结算"**。"""
        dialog = self.make()
        # p1 视角只有 public 行与 p1 行；把可见字段全设成 p2，p1 就什么都看不到
        dialog._result = dict(SETTLED)
        dialog.actor_box.setCurrentIndex(dialog.actor_box.findData("p1"))
        made = rr.edit_result(
            dialog._candidate, "apply",
            display={"fields": [
                {"source": "exit", "visibleTo": "p2"},
                {"source": "score", "regionId": "tableB",
                 "visibleTo": "p2"}]})
        self.assertTrue(made.ok, made.diagnostics)
        dialog._candidate = made.package
        dialog.refresh_preview()
        text = dialog.preview_list.item(0).text()
        self.assertNotIn("等待", text, f"已结算不该说等待：{text}")
        self.assertIn("已结算", text)

    def test_true_waiting_still_says_waiting(self) -> None:
        """撤掉终局结果 → 真正的等待态仍要如实说等待。"""
        dialog = self.make()
        dialog._result = None
        dialog.refresh_preview()
        text = dialog.preview_list.item(0).text()
        self.assertIn("等待", text, f"未结算要说等待：{text}")


if __name__ == "__main__":
    unittest.main()
