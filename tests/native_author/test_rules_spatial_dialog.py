"""M020 区域移动界面回归（M020-UI-C421，新增文件独写）。

三条具名测试：

1. **地点按实例切换并排除旧选择** —— 换地图实例后地点列表重取，
   原来那项若不属于新实例就**被清掉**并给出提示，不静默沿用。
2. **区域移动保存重开后单步核 placement** —— 界面登记移动 → 保存重开 →
   `RegionEventSessionManager` 单步核成员换区与 `placement.region` 变化。
3. **不可执行方法说明与取消保旧** —— 无处理器的方法给出具名原因；
   取消回滚到打开时那份。

模型层 `rules_spatial.py` 由返修持有，本测试只经界面调其公开接口。

具名运行：
```powershell
./.venv/Scripts/python.exe -B -m unittest tests.native_author.test_rules_spatial_dialog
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

from native_author import rules_assembly as ra       # noqa: E402
from native_author import rules_document as rd        # noqa: E402
from native_author.rules_invocation_dialog import InvocationDialog  # noqa: E402


class Fixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def make(self) -> InvocationDialog:
        dialog = InvocationDialog(ra.load_sample_project())
        self.addCleanup(dialog.close)
        return dialog

    @staticmethod
    def choose(box, data: str) -> None:
        for index in range(box.count()):
            if box.itemData(index) == data:
                box.setCurrentIndex(index)
                return
        raise AssertionError(f"列表里没有 {data}")


class MapSwitchTests(Fixture):
    """具名测试 ①：地点按实例切换并排除旧选择。"""

    def test_map_box_lists_instances(self) -> None:
        dialog = self.make()
        self.assertGreaterEqual(dialog.map_box.count(), 2)
        self.assertGreater(dialog.location_box.count(), 0)

    def test_switching_instance_refills_locations(self) -> None:
        dialog = self.make()
        first = dialog.map_box.itemData(0)
        second = dialog.map_box.itemData(1)
        self.choose(dialog.map_box, first)
        before = [dialog.location_box.itemData(index)
                  for index in range(dialog.location_box.count())]
        self.choose(dialog.map_box, second)
        after = [dialog.location_box.itemData(index)
                 for index in range(dialog.location_box.count())]
        self.assertTrue(all(one.startswith(f"{second}/") for one in after),
                        "地点要按新实例重取")
        # 旧选择若不属于新实例就被清掉，并给出提示
        stale = [one for one in before if one not in after]
        if stale:
            self.assertIn("已切换地图实例", dialog.move_hint.text())

    def test_stale_selection_is_replaced_not_kept(self) -> None:
        """把地点选中放到只在实例 A 存在的项上，再切到 B。"""
        from native_author import rules_spatial as rs
        dialog = self.make()
        project = dialog._candidate
        instances = rs._map_instances(project)
        if len(instances) < 2:
            self.skipTest("样例只有一张地图")
        self.choose(dialog.map_box, instances[0])
        only_first = [one["locationId"]
                      for one in rs.location_choices(project, instances[0])]
        second_ids = {one["locationId"]
                      for one in rs.location_choices(project, instances[1])}
        exclusive = [one for one in only_first if one not in second_ids]
        if not exclusive:
            self.skipTest("两张地图地点完全同名")
        dialog.location_box.setCurrentIndex(
            [dialog.location_box.itemData(index)
             for index in range(dialog.location_box.count())]
            .index(f"{instances[0]}/{exclusive[0]}"))
        self.choose(dialog.map_box, instances[1])
        current = dialog.location_box.currentData()
        self.assertNotEqual(current, f"{instances[0]}/{exclusive[0]}",
                            "旧实例的地点选择必须被排除")
        self.assertIn("已切换地图实例", dialog.move_hint.text())

    def test_regions_and_members_come_from_project(self) -> None:
        dialog = self.make()
        regions = [dialog.source_box.itemData(index)
                   for index in range(dialog.source_box.count())]
        self.assertIn("table", regions)
        self.assertIn("discard", regions)
        self.assertGreater(dialog.member_box.count(), 0)


class MoveRuntimeTests(Fixture):
    """具名测试 ②：区域移动保存重开后单步核 placement。"""

    def test_move_then_save_reopen_then_step(self) -> None:
        dialog = self.make()
        self.choose(dialog.map_box, dialog.map_box.itemData(0))
        self.choose(dialog.source_box, "discard")
        self.choose(dialog.target_box, "table")
        dialog.id_edit.setText("mvUi")
        dialog.member_box.setCurrentText("right")
        self.assertTrue(dialog._do_move(), dialog.move_hint.text())
        self.assertTrue(dialog.changed)
        # 新建调用时界面**不替作者绑事件**，但必须明说（否则挂进事件段会被编译拒）
        self.assertIn("还没有绑定事件", dialog.move_hint.text())
        # `project` 只在 `accept()` 之后才露出候选（C384 ACCEPT01 的设计）
        dialog.accept()

        package = dialog.project
        # 作者要把它挂进事件段，就得补归属事件
        for one in package["document"]["invocations"]:
            if one["id"] == "mvUi":
                one["eventId"] = "qaFace"
                one["flowId"] = "main"
        # 把这条调用挂进事件结果段，才能被运行端消费
        for event in package["document"]["events"]:
            if event["id"] == "qaFace":
                event.setdefault("segments", {}).setdefault(
                    "resultInvocationIds", []).append("mvUi")
        record = next(one for one in package["document"]["invocations"]
                      if one["id"] == "mvUi")

        directory = Path(tempfile.mkdtemp(prefix="m020ui_"))
        try:
            target = directory / "移动 界面.json"
            saved = rd.save_rules_project(package, target)
            self.assertTrue(saved.ok, saved.diagnostics)
            back = rd.read_rules_project(target.read_text(encoding="utf-8"))
            self.assertTrue(back.ok, back.diagnostics)
            reopened = next(one for one in
                            back.package["document"]["invocations"]
                            if one["id"] == "mvUi")
            self.assertEqual(reopened["parameters"]["target"],
                             {"region": "table"}, "运行端要 target.region")

            from region_event_session import RegionEventSessionManager
            assembled = ra.assemble_project(back.package)
            self.assertTrue(assembled.ok, assembled.diagnostics)
            manager = RegionEventSessionManager()
            opened = manager.open({"package": assembled.document,
                                   "planSource": "author",
                                   "entries": [{"eventId": "qaFace"}],
                                   "selections": []})
            self.assertTrue(opened.get("ok"),
                            opened.get("diagnostics") or opened.get("error"))
            before = opened["regions"]["placements"]["right"]["region"]
            self.assertEqual(before, "discard")
            stepped = manager.command(opened["sessionId"], "s1", "step", {})
            self.assertTrue(stepped.get("ok"), stepped.get("error"))
            after = stepped["regions"]["placements"]["right"]["region"]
            self.assertEqual(after, "table", "placement 要跟着换区")
            self.assertIn("right",
                          stepped["regions"]["regions"]["table"]["members"])
            self.assertEqual(record["receiverBinding"]["instanceId"], "discard")
        finally:
            for one in directory.glob("*"):
                one.unlink()
            directory.rmdir()


class C422UiTests(Fixture):
    """C422 `STATUSUI01` / `DIAG01`。"""

    def test_method_switch_shows_reason_in_visible_area(self) -> None:
        """`STATUSUI01`：三个无处理器方法要在**作者可见区**显示具体原因。"""
        dialog = self.make()
        for method_id in ("T.MOVE", "T.RELOCATE", "Z.QUANTITY"):
            index = dialog.method_box.findText(method_id)
            self.assertGreaterEqual(index, 0, f"{method_id} 应在下拉框里")
            dialog.method_box.setCurrentIndex(index)
            self.application.processEvents()
            text = dialog.move_hint.text()
            self.assertIn(method_id, text, f"{method_id} 的提示要含方法名")
            self.assertIn("不可执行", text)
            self.assertIn("运行端", text, "要给『没接处理器』的具体原因")

    def test_legal_method_clears_old_hint(self) -> None:
        """`STATUSUI01`：切到 `Z.TRANSFER` 要**清掉旧提示**、不误报。"""
        dialog = self.make()
        bad = dialog.method_box.findText("Z.QUANTITY")
        dialog.method_box.setCurrentIndex(bad)
        self.application.processEvents()
        self.assertTrue(dialog.move_hint.text())
        good = dialog.method_box.findText("Z.TRANSFER")
        dialog.method_box.setCurrentIndex(good)
        self.application.processEvents()
        self.assertEqual(dialog.move_hint.text(), "", "合法方法不该留旧提示")

    def test_in_use_move_is_refused_without_exception(self) -> None:
        """`DIAG01`：`Diagnostic` 对象不能当字典用；要定位引用且保原工程。

        `qaFaceOp` 被 `events[0].segments.resultInvocationIds[0]` 引用，
        改成转移应被拒（**不能抛 `AttributeError`**），候选不变。
        """
        dialog = self.make()
        before = json.dumps(dialog._candidate, sort_keys=True,
                            ensure_ascii=False)
        dialog.id_edit.setText("qaFaceOp")
        self.choose(dialog.source_box, "table")
        self.choose(dialog.target_box, "discard")
        dialog.member_box.setCurrentText("pawnA")
        try:
            accepted = dialog._do_move()
        except AttributeError as error:      # noqa: BLE001 - 正是要防的那个崩溃
            self.fail(f"被拒时不该抛异常：{error}")
        self.assertFalse(accepted, "在用调用不能被改")
        hint = dialog.move_hint.text()
        self.assertIn("被拒", hint)
        self.assertIn("resultInvocationIds", hint, "要定位到事件段引用")
        self.assertIn("$", hint, "要保留字段路径")
        self.assertEqual(
            json.dumps(dialog._candidate, sort_keys=True, ensure_ascii=False),
            before, "被拒后候选不变")
        self.assertFalse(dialog.changed, "被拒不得标脏")



    """具名测试 ③：不可执行方法说明与取消保旧。"""

    def test_unimplemented_method_gives_reason(self) -> None:
        dialog = self.make()
        reason = dialog.move_method_reason("Z.QUANTITY")
        self.assertIn("运行端", reason)
        self.assertIn("Z.QUANTITY", reason)
        self.assertEqual(dialog.move_method_reason("Z.TRANSFER"),
                         "运行端已接入")

    def test_unknown_method_is_located(self) -> None:
        dialog = self.make()
        self.assertIn("不是区域方法", dialog.move_method_reason("NOPE"))

    def test_move_rejects_same_region(self) -> None:
        dialog = self.make()
        self.choose(dialog.source_box, "table")
        self.choose(dialog.target_box, "table")
        dialog.id_edit.setText("mvBad")
        dialog.member_box.setCurrentText("right")
        self.assertFalse(dialog._do_move())
        self.assertIn("不能是同一个", dialog.move_hint.text())
        self.assertFalse(dialog.changed, "被拒不得标脏")

    def test_move_requires_invocation_id(self) -> None:
        dialog = self.make()
        dialog.id_edit.setText("")
        self.assertFalse(dialog._do_move())
        self.assertIn("调用 ID", dialog.move_hint.text())

    def test_cancel_keeps_opened_project(self) -> None:
        dialog = self.make()
        before = json.dumps(dialog._opened, sort_keys=True)
        self.choose(dialog.source_box, "discard")
        self.choose(dialog.target_box, "table")
        dialog.id_edit.setText("mvCancel")
        dialog.member_box.setCurrentText("right")
        self.assertTrue(dialog._do_move(), dialog.move_hint.text())
        dialog.reject()
        self.assertEqual(json.dumps(dialog._opened, sort_keys=True), before,
                         "打开时那份不变")
        self.assertFalse(dialog.changed)
        self.assertEqual(dialog.result(), 0)


if __name__ == "__main__":
    unittest.main()
