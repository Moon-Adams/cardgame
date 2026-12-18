"""M024 对象方法编辑对话框（`rules_invocation_dialog`）回归。

C384：前向独写本文件与对应测试；当时**规则主窗仍归返修**，所以只验"独立控件可实际
操作"，不声称规则主窗口可达。**C389 已把 `rules_window.py` 正式释放给前向**，主窗接线
由 `test_rules_window_invocation_wiring.py` 验，本文件末尾的归属断言随之翻转为「应已接入」。

具名运行：
```powershell
./.venv/Scripts/python.exe -B -m unittest tests.native_author.test_rules_invocation_dialog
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
# `tools` 也要在 path 上：M020-BIND-C443 的单步用 `tools/region_event_session`
sys.path[:0] = [str(ROOT / "python"), str(ROOT / "tools")]
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import native_author.rules_invocation_dialog as module  # noqa: E402
from native_author import rules_assembly as ra  # noqa: E402
from native_author import rules_invocation as ri  # noqa: E402


def unreferenced() -> dict:
    """把事件段对 `qaFaceOp` 的引用解除，得到一份"可删"的夹具。

    C421 `QA-M024-DIALOGTEST01`：样例里 `events[0].segments.resultInvocationIds`
    引用着 `qaFaceOp`，守卫正确拒删；原来的两条移除用例没先解引用，
    于是断言的是**守卫的拒绝**而不是"选中的行被移除"。
    """
    project = sample()
    for event in project["document"].get("events") or []:
        segments = event.get("segments")
        if not isinstance(segments, dict):
            continue
        for key in ("paymentInvocationIds", "resultInvocationIds"):
            values = segments.get(key)
            if isinstance(values, list):
                segments[key] = [one for one in values if one != "qaFaceOp"]
    return project


def sample() -> dict:
    return ra.load_sample_project()


def _sole_value(parameters, key: str):
    """从**单键字典列表**里取出 `key` 的值，并断言它只出现一次。

    C421 `QA-M024-DIALOGTEST01`：`parameters` 是
    `[{"member": "pawnA"}, {"facing": "face_down"}]` 这种**列表**，没有 `.get`。
    原来写 `record["parameters"].get("facing")` 会直接抛 `AttributeError`，
    三条参数用例其实一直是坏的（报错掩盖了真实断言）。
    """
    if isinstance(parameters, dict):
        return parameters.get(key)
    found = [item[key] for item in parameters
             if isinstance(item, dict) and key in item]
    assert len(found) == 1, f"参数 {key} 应当恰好出现一次，实际 {found!r}"
    return found[0]


class DialogFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self.dialogs = []

    def tearDown(self) -> None:
        for dialog in self.dialogs:
            dialog.clear_pending()
            dialog._changed = False
            try:
                dialog.close()
            except Exception:
                pass

    def make(self, project=None):
        dialog = module.InvocationDialog(project if project is not None
                                         else sample())
        self.dialogs.append(dialog)
        self.application.processEvents()
        return dialog


class ListingTests(DialogFixture):
    def test_lists_existing_invocations(self) -> None:
        dialog = self.make()
        self.assertEqual(dialog.listbox.count(), 1)
        self.assertIn("qaFaceOp", dialog.listbox.item(0).text())

    def test_receivers_are_real_ids(self) -> None:
        dialog = self.make()
        receivers = [dialog.receiver_box.itemText(index)
                     for index in range(dialog.receiver_box.count())]
        self.assertIn("table", receivers, "区域要能当接收者")
        self.assertIn("pawnA", receivers, "开局实例要能当接收者")

    def test_methods_come_from_catalog(self) -> None:
        dialog = self.make()
        methods = [dialog.method_box.itemText(index)
                   for index in range(dialog.method_box.count())]
        self.assertIn("Z.FACE", methods)
        self.assertGreater(len(methods), 5, "方法目录要真的读进来")

    def test_selecting_row_fills_form(self) -> None:
        dialog = self.make()
        dialog.listbox.setCurrentRow(0)
        self.application.processEvents()
        self.assertEqual(dialog.id_edit.text(), "qaFaceOp")
        self.assertEqual(dialog.receiver_box.currentText(), "table")
        self.assertEqual(dialog.method_box.currentText(), "Z.FACE")
        self.assertIn("member", dialog.param_edits)
        self.assertIn("facing", dialog.param_edits)
        self.assertEqual(dialog.param_edits["member"].text(), "pawnA",
                         "表单要带出已存的参数值")


class C387RegressionTests(DialogFixture):
    """C387 点名的三项：`ACCEPT01`、`DRAFT01`、`TARGET01`。"""

    def test_candidate_not_exposed_before_accept(self) -> None:
        """ACCEPT01：点「按所选内容修改」后、未点「确定」前不得交回候选。"""
        dialog = self.make()
        before = json.dumps(dialog.project, sort_keys=True)
        dialog.listbox.setCurrentRow(0)
        self.application.processEvents()
        dialog.param_edits["facing"].setText("face_up")
        dialog._do_update()
        self.assertTrue(dialog.changed)
        self.assertEqual(dialog.result(), 0, "此时对话框还没有被接受")
        self.assertFalse(dialog.apply(), "未确认前 apply 必须 False")
        self.assertEqual(json.dumps(dialog.project, sort_keys=True), before,
                         "未确认前 project 仍是打开时那份")
        dialog.accept()
        self.assertTrue(dialog.apply(), "确认后才交回候选")
        record = ri.read_invocation(dialog.project, "qaFaceOp")
        # C421 `QA-M024-DIALOGTEST01`：`parameters` 是**单键字典列表**，
        # 没有 `.get`；要独立提取、断言只有一个 facing 且值正确。
        self.assertEqual(_sole_value(record["parameters"], "facing"),
                         "face_up")

    def test_receiver_edit_marks_pending_so_cancel_asks(self) -> None:
        """DRAFT01：只改**接收者**再取消，必须提示放弃（v1 直接关窗丢输入）。"""
        dialog = self.make()
        dialog.listbox.setCurrentRow(0)
        self.application.processEvents()
        self.assertFalse(dialog.has_pending_input(), "装载不算未应用输入")
        dialog.receiver_box.setEditText("discard")
        self.assertTrue(dialog.has_pending_input(),
                        "作者改接收者要算未应用输入")
        asked: list[bool] = []
        dialog._confirm_discard = lambda: (asked.append(True), True)[1]
        dialog.reject()
        self.assertTrue(asked, "取消时必须问过")

    def test_remove_targets_selected_row_not_id_box(self) -> None:
        """TARGET01：选中 A、把 ID 框改成 B、点移除——只作用于 A，且明确拒绝。"""
        project = sample()
        result = ri.edit_invocation(
            project, "qaFaceOp", "table", "Z.FACE",
            {"member": "pawnA", "facing": "face_down"},
            operation="update", catalog=ri.load_catalog())
        self.assertTrue(result.ok, result.diagnostics)
        second = ri.edit_invocation(
            result.package, "otherOp", "table", "Z.FACE",
            {"member": "pawnA", "facing": "face_down"},
            operation="create", catalog=ri.load_catalog())
        self.assertTrue(second.ok, second.diagnostics)
        dialog = self.make(second.package)
        dialog.listbox.setCurrentRow(0)
        self.application.processEvents()
        selected = dialog._selected_invocation_id()
        self.assertEqual(selected, "qaFaceOp")
        dialog.id_edit.setText("otherOp")     # 只改可编辑框
        dialog._do_remove()
        self.assertFalse(dialog.changed, "ID 框与选中行冲突时必须拒绝")
        self.assertIn("选中的是", dialog.hint.text())
        # 目标没被误删：两条都还在
        self.assertIsNotNone(ri.read_invocation(dialog.project, "otherOp"))

    def test_remove_uses_selected_row_id(self) -> None:
        """对照：ID 框与选中行一致时，移除的就是选中的那条。

        先用**未引用**的夹具（C421：样例里 `qaFaceOp` 被事件段引用，守卫会拒删）。
        """
        dialog = self.make(unreferenced())
        dialog.listbox.setCurrentRow(0)
        self.application.processEvents()
        self.assertEqual(dialog._selected_invocation_id(), "qaFaceOp")
        dialog._do_remove()
        self.assertTrue(dialog.changed, dialog.hint.text())
        dialog.accept()
        self.assertIsNone(ri.read_invocation(dialog.project, "qaFaceOp"))

    def test_remove_in_use_is_refused_and_original_kept(self) -> None:
        """C421 补充：`qaFaceOp` 在用时要拒删、定位到 `resultInvocationIds`、保原件。"""
        project = sample()
        before = json.dumps(project, sort_keys=True)
        dialog = self.make(project)
        dialog.listbox.setCurrentRow(0)
        self.application.processEvents()
        dialog._do_remove()
        self.assertFalse(dialog.changed, "被事件段引用的调用不能删")
        hint = dialog.hint.text()
        self.assertIn("resultInvocationIds", hint, "要定位到实际引用路径")
        self.assertIsNotNone(ri.read_invocation(dialog.project, "qaFaceOp"),
                             "原件必须保留")
        self.assertEqual(json.dumps(project, sort_keys=True), before)


class OkDraftTests(DialogFixture):
    """C388 `QA-M024-INV-DIALOG-OK-DRAFT01`：确定时不得丢弃未应用输入。"""

    def test_accept_with_unstaged_input_keeps_dialog_open(self) -> None:
        """原例：先暂存 face_up，再改成 face_down 后直接点确定。

        v1 直接把待处理标记清掉再确认，于是悄悄交回**旧**的 face_up。
        """
        dialog = self.make()
        dialog.listbox.setCurrentRow(0)
        self.application.processEvents()
        dialog.param_edits["facing"].setText("face_up")
        dialog._do_update()                      # 暂存 face_up
        self.assertFalse(dialog.has_pending_input())
        dialog.param_edits["facing"].setText("face_down")   # 又改了但没暂存
        dialog.mark_pending()                    # setText 不触发 textEdited，显式标记
        self.assertTrue(dialog.has_pending_input())
        dialog.accept()                          # 直接点确定
        self.assertEqual(dialog.result(), 0,
                         "有未应用输入时不得关闭对话框")
        self.assertIn("未应用", dialog.hint.text())
        self.assertFalse(dialog.apply(), "此时没有可交回的新候选")

    def test_stage_then_accept_returns_new_value(self) -> None:
        """合法对照：先点修改再确定，返回 face_down，原工程保持。"""
        project = sample()
        before = json.dumps(project, sort_keys=True)
        dialog = self.make(project)
        dialog.listbox.setCurrentRow(0)
        self.application.processEvents()
        dialog.param_edits["facing"].setText("face_down")
        dialog._do_update()
        dialog.accept()
        self.assertTrue(dialog.apply())
        record = ri.read_invocation(dialog.project, "qaFaceOp")
        self.assertEqual(_sole_value(record["parameters"], "facing"), "face_down")
        self.assertEqual(json.dumps(project, sort_keys=True), before,
                         "传入的工程对象不该被就地改动")

    def test_accept_without_pending_uses_normal_confirm(self) -> None:
        """无待应用输入时沿用原确认逻辑。"""
        dialog = self.make()
        self.assertFalse(dialog.has_pending_input())
        dialog.accept()
        self.assertNotEqual(dialog.result(), 0, "没有待处理输入时正常确认")


class PositiveCaseTests(DialogFixture):
    """C384 指定的正例：`qaFaceOp` 选 `Z.FACE` / `table` / `pawnA` / 朝向。"""

    def _fill(self, dialog, *, member="pawnB", facing="face_up",
              invocation_id="newOp"):
        dialog.id_edit.setText(invocation_id)
        dialog.receiver_box.setCurrentText("table")
        index = dialog.method_box.findText("Z.FACE")
        self.assertGreaterEqual(index, 0)
        dialog.method_box.setCurrentIndex(index)
        self.application.processEvents()
        dialog.param_edits["member"].setText(member)
        dialog.param_edits["facing"].setText(facing)

    def test_create_then_apply_returns_candidate(self) -> None:
        dialog = self.make()
        before = json.dumps(dialog.project, sort_keys=True)
        self._fill(dialog)
        dialog._do_create()
        self.assertTrue(dialog.changed, dialog.hint.text())
        self.application.processEvents()
        self.assertEqual(json.dumps(sample(), sort_keys=True), before,
                         "打开时的工程不该被就地改动")
        # C384 `QA-M024-INV-DIALOG-ACCEPT01`：**确认之前**不得交回候选
        self.assertFalse(dialog.apply(), "未点确定前 apply 必须是 False")
        self.assertEqual(json.dumps(dialog.project, sort_keys=True), before,
                         "未点确定前 project 仍是打开时那份")
        dialog.accept()                     # 走真实的确认
        self.assertTrue(dialog.apply(), "确认后才有可交回的候选")
        record = ri.read_invocation(dialog.project, "newOp")
        self.assertIsNotNone(record, "确定后要能读回新调用")
        self.assertEqual(record["methodBinding"]["methodId"], "Z.FACE")
        self.assertEqual(record["receiverBinding"]["instanceId"], "table")
        self.assertEqual(_sole_value(record["parameters"], "member"), "pawnB")
        self.assertEqual(_sole_value(record["parameters"], "facing"), "face_up")

    def test_cancel_keeps_project(self) -> None:
        """**取消保留打开时的工程**。"""
        project = sample()
        before = json.dumps(project, sort_keys=True)
        dialog = self.make(project)
        self._fill(dialog)
        dialog._do_create()
        self.assertTrue(dialog.changed)
        dialog.reject()
        self.application.processEvents()
        self.assertEqual(json.dumps(dialog.project, sort_keys=True), before,
                         "取消后交回的必须是打开时那份")
        self.assertFalse(dialog.apply())

    def test_cancel_asks_when_input_pending(self) -> None:
        """有未应用输入时取消要先确认——否则直接关会丢输入。"""
        dialog = self.make()
        # `setText` 不触发 `textEdited`（那是用户输入信号），要显式标记
        dialog.id_edit.setText("half-filled")
        dialog.mark_pending()
        self.assertTrue(dialog.has_pending_input())
        asked: list[bool] = []

        def fake_confirm():
            asked.append(True)
            return False                     # 不放弃

        dialog._confirm_discard = fake_confirm
        dialog.reject()
        self.assertTrue(asked, "必须问过再关")

    def test_cancel_clears_pending_after_discard(self) -> None:
        dialog = self.make()
        dialog.id_edit.setText("x")
        dialog.mark_pending()
        dialog._confirm_discard = lambda: True    # 确认放弃
        dialog.reject()
        self.assertFalse(dialog.has_pending_input(),
                         "放弃后不该还留着未应用输入")

    def test_clear_pending_allows_close(self) -> None:
        dialog = self.make()
        dialog.id_edit.setText("x")
        dialog.clear_pending()
        self.assertFalse(dialog.has_pending_input())


class UpdateRemoveTests(DialogFixture):
    def test_update_changes_parameters(self) -> None:
        dialog = self.make()
        dialog.listbox.setCurrentRow(0)
        self.application.processEvents()
        dialog.param_edits["facing"].setText("face_up")
        dialog._do_update()
        self.assertTrue(dialog.changed, dialog.hint.text())
        dialog.accept()                 # C384 ACCEPT01：确认后才交回候选
        record = ri.read_invocation(dialog.project, "qaFaceOp")
        self.assertEqual(_sole_value(record["parameters"], "facing"), "face_up")

    def test_remove(self) -> None:
        # C421：用未引用夹具，否则守卫正确拒删，这条就变成了在验守卫
        dialog = self.make(unreferenced())
        dialog.listbox.setCurrentRow(0)
        self.application.processEvents()
        dialog._do_remove()
        self.assertTrue(dialog.changed, dialog.hint.text())
        dialog.accept()                 # C384 ACCEPT01：确认后才交回候选
        self.assertIsNone(ri.read_invocation(dialog.project, "qaFaceOp"))

    def test_remove_without_selection_is_refused(self) -> None:
        dialog = self.make()
        dialog.id_edit.setText("")
        dialog._do_remove()
        self.assertFalse(dialog.changed)
        self.assertIn("先", dialog.hint.text())


class DiagnosticTests(DialogFixture):
    def test_create_without_id_refused(self) -> None:
        dialog = self.make()
        dialog.id_edit.setText("   ")
        dialog._do_create()
        self.assertFalse(dialog.changed)
        self.assertIn("必填", dialog.hint.text())

    def test_unknown_method_is_reported_by_model(self) -> None:
        dialog = self.make()
        self._fill_blank_method(dialog)
        dialog._do_create()
        self.assertFalse(dialog.changed)
        self.assertIn("被拒", dialog.hint.text())

    def _fill_blank_method(self, dialog) -> None:
        dialog.id_edit.setText("badOp")
        dialog.receiver_box.setCurrentText("table")
        dialog.method_box.clear()
        dialog.method_box.addItem("NO.SUCH.METHOD")
        self.application.processEvents()
        for edit in dialog.param_edits.values():
            edit.setText("")

    def test_segment_parameter_not_offered(self) -> None:
        """段内产生的参数不该出现在表单里。"""
        dialog = self.make()
        index = dialog.method_box.findText("Z.FACE")
        dialog.method_box.setCurrentIndex(index)
        self.application.processEvents()
        method = ri.find_method(ri.load_catalog(), "Z.FACE")
        for name in ri.segment_params(method):
            self.assertNotIn(name, dialog.param_edits)


class ScopeTests(DialogFixture):
    def test_dialog_is_wired_into_rules_window_after_c389_release(self) -> None:
        """C389 把规则主窗正式释放给前向，本控件**应当**已接进去。

        本用例原先（C384）断言「主窗里不出现 `InvocationDialog`」——那时主窗
        还归返修，接线属越权。C389 释放后该断言反过来：主窗必须已有入口与调用。
        行为细节在 `test_rules_window_invocation_wiring.py` 里验，这里只钉归属。
        """
        source = Path("python/native_author/rules_window.py")
        if not source.exists():
            self.skipTest("规则主窗不在本工作区")
        text = source.read_text(encoding="utf-8")
        self.assertIn("InvocationDialog", text,
                      "C389 释放后主窗应已接入对象方法对话框")
        self.assertIn("对象动作…", text, "主窗应有可见入口")
        self.assertIn("def open_invocation_dialog", text)


class MoveBindingTests(unittest.TestCase):
    """M020-BIND-C443：新建移动可选**归属事件**并加入结果段。

    两条具名：**新建移动选归属并加入结果段、重开单步** 与 **取消保留原稿**。
    """

    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self.workspace = Path(tempfile.mkdtemp(prefix="m020bind_"))

    def tearDown(self) -> None:
        for one in self.workspace.glob("*"):
            one.unlink()
        self.workspace.rmdir()

    def _dialog(self):
        from native_author import rules_assembly as ra
        from native_author.rules_invocation_dialog import InvocationDialog
        dialog = InvocationDialog(ra.load_sample_project())
        self.addCleanup(dialog.close)
        return dialog

    @staticmethod
    def _pick(box, data) -> None:
        for index in range(box.count()):
            if box.itemData(index) == data:
                box.setCurrentIndex(index)
                return
        raise AssertionError(f"下拉里没有 {data!r}")

    def test_event_box_lists_events_with_flow(self) -> None:
        dialog = self._dialog()
        labels = [dialog.event_box.itemText(index)
                  for index in range(dialog.event_box.count())]
        self.assertTrue(any("qaFace" in one for one in labels))
        self.assertTrue(any("流程" in one for one in labels),
                        "要显示所属流程")
        self.assertIsNone(dialog.current_event(), "默认不归属")

    def test_create_move_with_event_then_save_reopen_and_step(self) -> None:
        """具名 ①：新建 → 选事件 → 进结果段 → 采用保存重开 → 单步。"""
        from native_author import rules_document as rd
        from native_author import rules_event as re_
        dialog = self._dialog()
        self._pick(dialog.map_box, dialog.map_box.itemData(0))
        self._pick(dialog.source_box, "discard")
        self._pick(dialog.target_box, "table")
        dialog.id_edit.setText("mvBound")
        dialog.member_box.setCurrentText("right")
        self._pick(dialog.event_box, "qaFace")
        self.assertTrue(dialog._do_move(), dialog.move_hint.text())

        invocation = next(one for one in
                          dialog._candidate["document"]["invocations"]
                          if one["id"] == "mvBound")
        self.assertEqual(invocation["eventId"], "qaFace", "归属事件写进调用")
        self.assertEqual(invocation["flowId"], "main", "flowId 一并写进")
        self.assertEqual(invocation["parameters"]["target"],
                         {"region": "table"})
        self.assertIn("事件…", dialog.move_hint.text(),
                      "提示要指明下一步去事件页加段")

        # 沿用**已交付的事件页**把它加入结果段（原有 `qaFaceOp` 保留）
        added = re_.edit_event(dialog._candidate, "qaFace",
                               "update_segments",
                               result=["qaFaceOp", "mvBound"])
        self.assertTrue(added.ok, added.diagnostics)
        # `edit_event` 返回**新包**，要接回对话框的候选，否则保存的是旧包
        dialog._candidate = added.package
        dialog._changed = True
        dialog.accept()
        self.assertTrue(dialog.changed)

        target = self.workspace / "归属 工程.json"
        saved = rd.save_rules_project(dialog.project, target)
        self.assertTrue(saved.ok, saved.diagnostics)
        back = rd.read_rules_project(target.read_text(encoding="utf-8"))
        self.assertTrue(back.ok, back.diagnostics)
        event = next(one for one in back.package["document"]["events"]
                     if one["id"] == "qaFace")
        self.assertEqual(event["segments"]["resultInvocationIds"],
                         ["qaFaceOp", "mvBound"], "结果段里有这条调用")
        saved_invocation = next(
            one for one in back.package["document"]["invocations"]
            if one["id"] == "mvBound")
        self.assertEqual(saved_invocation["eventId"], "qaFace")

        # 真实单步：pawnA/right 从 discard 到 table
        from region_event_session import RegionEventSessionManager
        from native_author import rules_assembly as ra
        assembled = ra.assemble_project(back.package)
        self.assertTrue(assembled.ok, assembled.diagnostics)
        manager = RegionEventSessionManager()
        opened = manager.open({"package": assembled.document,
                               "planSource": "author",
                               "entries": [{"eventId": "qaFace"}],
                               "selections": []})
        self.assertTrue(opened.get("ok"),
                        opened.get("diagnostics") or opened.get("error"))
        stepped = manager.command(opened["sessionId"], "s1", "step", {})
        self.assertTrue(stepped.get("ok"), stepped.get("error"))
        self.assertEqual(
            stepped["regions"]["placements"]["right"]["region"], "table",
            "单步后 right 应在 table")
        self.assertIn("right",
                      stepped["regions"]["regions"]["table"]["members"])

    def test_existing_invocation_keeps_original_binding(self) -> None:
        """已有调用默认显示原归属：不选事件也沿用它的 `eventId`。"""
        from native_author import rules_assembly as ra
        from native_author.rules_invocation_dialog import InvocationDialog
        project = ra.load_sample_project()
        project["document"]["invocations"].append({
            "id": "mvOld", "flowId": "main", "eventId": "qaFace",
            "receiverBinding": {"instanceId": "discard", "kind": "region"},
            "methodBinding": {"methodId": "Z.TRANSFER"},
            "parameters": {"members": ["right"],
                           "target": {"region": "discard"}},
        })
        dialog = InvocationDialog(project)
        self.addCleanup(dialog.close)
        self._pick(dialog.map_box, dialog.map_box.itemData(0))
        self._pick(dialog.source_box, "discard")
        self._pick(dialog.target_box, "table")
        dialog.id_edit.setText("mvOld")
        dialog.member_box.setCurrentText("right")
        self.assertIsNone(dialog.current_event(), "作者没选")
        self.assertTrue(dialog._do_move(), dialog.move_hint.text())
        invocation = next(one for one in
                          dialog._candidate["document"]["invocations"]
                          if one["id"] == "mvOld")
        self.assertEqual(invocation["eventId"], "qaFace",
                         "沿用原归属，不悄悄丢")

    def test_cancel_keeps_original(self) -> None:
        """具名 ②：**取消保留原稿**。"""
        import json
        dialog = self._dialog()
        before = json.dumps(dialog._opened, sort_keys=True)
        self._pick(dialog.map_box, dialog.map_box.itemData(0))
        self._pick(dialog.source_box, "discard")
        self._pick(dialog.target_box, "table")
        dialog.id_edit.setText("mvCancel")
        dialog.member_box.setCurrentText("right")
        self._pick(dialog.event_box, "qaFace")
        self.assertTrue(dialog._do_move(), dialog.move_hint.text())
        dialog.reject()
        self.assertEqual(json.dumps(dialog._opened, sort_keys=True), before)
        self.assertFalse(dialog.changed)
        self.assertEqual(dialog.result(), 0)

    def test_absent_event_still_allowed_with_guidance(self) -> None:
        """允许保留**尚未绑定**的草稿，但要在提示里给出继续操作的位置。"""
        dialog = self._dialog()
        self._pick(dialog.map_box, dialog.map_box.itemData(0))
        self._pick(dialog.source_box, "discard")
        self._pick(dialog.target_box, "table")
        dialog.id_edit.setText("mvFree")
        dialog.member_box.setCurrentText("right")
        self.assertIsNone(dialog.current_event())
        self.assertTrue(dialog._do_move(), dialog.move_hint.text())
        invocation = next(one for one in
                          dialog._candidate["document"]["invocations"]
                          if one["id"] == "mvFree")
        self.assertNotIn("eventId", invocation, "没选就不写归属")
        self.assertIn("事件…", dialog.move_hint.text(),
                      "提示要指出去哪绑定")


class C450BindingTests(DialogFixture):
    """C450 `QA-M020-BIND-C450-v1`：已有归属回显、未归属提示给可执行顺序。"""

    def _fill(self, dialog, identifier: str) -> None:
        dialog.id_edit.setText(identifier)
        for box, data in ((dialog.source_box, "table"),
                          (dialog.target_box, "discard")):
            index = next((i for i in range(box.count())
                          if box.itemData(i) == data), -1)
            self.assertGreaterEqual(index, 0, f"缺 {data}")
            box.setCurrentIndex(index)
        dialog.member_box.setCurrentText("pawnA")

    def _select_event(self, dialog, data: str) -> None:
        index = next((i for i in range(dialog.event_box.count())
                      if dialog.event_box.itemData(i) == data), -1)
        self.assertGreaterEqual(index, 0, f"归属下拉缺 {data!r}")
        dialog.event_box.setCurrentIndex(index)

    def _row_of(self, dialog, identifier: str) -> int:
        for row in range(dialog.listbox.count()):
            if identifier in dialog.listbox.item(row).text():
                return row
        return -1

    def test_existing_binding_is_echoed(self) -> None:
        """点回已归属记录要显示原事件（原来停在「暂不归属」）。"""
        builder = self.make()
        self._fill(builder, "c450Existing")
        self._select_event(builder, "qaFace")
        builder.move_button.click()
        self.assertTrue(builder.changed, builder.move_hint.text())
        built = builder._candidate

        viewer = self.make(built)
        row = self._row_of(viewer, "c450Existing")
        self.assertGreaterEqual(row, 0, "列表里应能看到该记录")
        viewer.listbox.setCurrentRow(row)
        self.assertEqual(viewer.event_box.currentData(), "qaFace",
                         "已有归属要回显，不能停在暂不归属")

    def test_switch_to_unbound_clears_previous_event(self) -> None:
        """切到没有归属的记录时，上一条的归属要清掉。"""
        builder = self.make()
        self._fill(builder, "c450Bound")
        self._select_event(builder, "qaFace")
        builder.move_button.click()
        viewer = self.make(builder._candidate)
        row = self._row_of(viewer, "c450Bound")
        self.assertGreaterEqual(row, 0)
        viewer.listbox.setCurrentRow(row)
        self.assertEqual(viewer.event_box.currentData(), "qaFace")

        self._fill(viewer, "c450Unbound")
        self._select_event(viewer, "")
        viewer.move_button.click()
        self.assertTrue(viewer.changed, viewer.move_hint.text())
        viewer._refresh_list()
        row = self._row_of(viewer, "c450Unbound")
        self.assertGreaterEqual(row, 0, "应当看到刚登记的未归属记录")
        viewer.listbox.setCurrentRow(row)
        self.assertEqual(viewer.event_box.currentData(), "",
                         "切到未归属要清掉上一条归属")

    def test_defer_hint_gives_executable_order(self) -> None:
        """未归属的提示要指向**能完成**的顺序（原来只说"稍后在事件页加"）。"""
        dialog = self.make()
        defer = next((dialog.event_box.itemText(i)
                      for i in range(dialog.event_box.count())
                      if dialog.event_box.itemData(i) == ""), "")
        self.assertIn("补归属", defer, f"选项要指向补归属：{defer!r}")
        tooltip = dialog.event_box.toolTip()
        self.assertIn("登记移动", tooltip, "工具提示要给顺序")

    def test_unbound_registration_hint_mentions_order(self) -> None:
        dialog = self.make()
        self._fill(dialog, "c450Later")
        self._select_event(dialog, "")
        dialog.move_button.click()
        hint = dialog.move_hint.text()
        self.assertIn("登记移动", hint, "先在本页重新登记")
        self.assertIn("事件…", hint, "之后才去事件页")
        self.assertIn("COMPILE-004", hint, "要说明顺序反了的后果")


if __name__ == "__main__":
    unittest.main()
