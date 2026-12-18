"""M024 规则主窗首次接线回归（C389 派给前向）。

行内要点（逐条对应 C389 的验收要求）：

1. 普通规则工程窗口里有**可见的「对象方法…」入口**，打开时传入**当前已采用**工程；
2. **取消 / 无改动 / 尚有未应用输入**时保留原工程（不标脏、不采用）；
3. 确认且 `apply()` 为真才采用候选，然后**标脏、重绘**；
4. 采用后**收回过期的装配/试玩结果**：初态文字清空，试玩与导出按钮回到禁用
   ——改了 `qaFace` 的 `facing` 就不该继续用上一次的「装配通过」结论；
5. 用真实 `qaFaceOp` 从窗口改 `face_up` 后：**保存重开**保留调用 ID、绑定与参数，
   再装配、交给生产 `RegionEventSessionManager.open` 编译开局、执行一次 `step`，
   观察 `pawnA` 朝向由 `face_down` 转为 `face_up`（沿 C378 正例）。

具名运行：
```powershell
./.venv/Scripts/python.exe -B -m unittest tests.native_author.test_rules_window_invocation_wiring
```
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "python"))
sys.path.insert(0, str(ROOT / "tools"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from native_author import rules_assembly as ra      # noqa: E402
from native_author import rules_document as rd      # noqa: E402
from native_author import rules_invocation as ri    # noqa: E402


def sample_project() -> dict:
    """随产品的 0.2.9 装配样例（真实 `qaFaceOp` 就在里面）。"""
    return ra.load_sample_project()


def facing_after_step(package: dict) -> tuple[str, str]:
    """装配 → 生产 open 编译开局 → 一次 step；返回 (step 前, step 后) 的朝向。"""
    from region_event_session import RegionEventSessionManager

    assembled = ra.assemble_project(package)
    if not assembled.ok or assembled.document is None:
        raise AssertionError(f"装配失败：{assembled.diagnostics[:3]}")
    manager = RegionEventSessionManager()
    opened = manager.open({
        "package": assembled.document, "planSource": "author",
        "entries": [{"eventId": "qaFace"}], "selections": [],
    })
    if not opened.get("ok"):
        raise AssertionError(
            f"open 失败：{opened.get('diagnostics') or opened.get('error')}")
    before = opened["regions"]["placements"]["pawnA"]["facing"]
    stepped = manager.command(opened["sessionId"], "s1", "step", {})
    if not stepped.get("ok"):
        raise AssertionError(f"step 失败：{stepped.get('error')}")
    after = stepped["regions"]["placements"]["pawnA"]["facing"]
    return before, after


class WindowFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        from PySide6.QtWidgets import QDialog
        self._exec = QDialog.exec
        self.directory = Path(tempfile.mkdtemp(prefix="m024wire_"))
        self.windows = []
        self.dialogs = []

    def tearDown(self) -> None:
        from PySide6.QtWidgets import QDialog
        for window in self.windows:
            try:
                window._unsaved_changes = False
                window._discard_confirmed = True
                window.close()
            except Exception:
                pass
        QDialog.exec = self._exec
        shutil.rmtree(self.directory, ignore_errors=True)

    def open_window(self):
        from native_author.rules_window import RulesWindow
        window = RulesWindow()
        self.windows.append(window)
        window.show()
        self.application.processEvents()
        return window

    def window_with_project(self):
        window = self.open_window()
        window.applied = sample_project()
        window._mark_unsaved()
        window._refresh_all()
        self.application.processEvents()
        return window

    def stub_invocation_dialog(self, *, accept: bool, mutate=None):
        """把 `exec` 脚本化，但**走真实的 accept()/reject()`**。

        只有真实 ``accept()`` 才会把 ``result()`` 置为 Accepted，也就才让
        ``dialog.project`` 露出候选、``apply()`` 返回真——这条链本身也是本次受验
        的契约（C384 ACCEPT01），不能在 stub 里绕过。
        """

        def run(dialog):
            self.dialogs.append(dialog)
            if mutate is not None:
                mutate(dialog)
            if accept:
                dialog._pending = False
                dialog.accept()
            else:
                dialog._pending = False
                dialog.reject()
            return 1 if accept else 0

        from PySide6.QtWidgets import QDialog
        QDialog.exec = run

    @staticmethod
    def set_facing(dialog, value: str) -> None:
        """沿**模型**改 qaFaceOp 的参数，并标记改动（等同作者点「按所选内容修改」）。"""
        result = ri.edit_invocation(
            dialog._candidate, "qaFaceOp", "table", "Z.FACE",
            {"member": "pawnA", "facing": value}, operation="update")
        if not result.ok:
            raise AssertionError(f"改参数失败：{result.diagnostics[:3]}")
        dialog._candidate = result.package
        dialog._changed = True


class EntryTests(WindowFixture):
    def test_button_visible(self) -> None:
        from PySide6.QtWidgets import QPushButton
        window = self.open_window()
        texts = [one.text() for one in window.findChildren(QPushButton)]
        self.assertIn("对象动作…", texts, "必须是正式入口里的可见按钮")
        self.assertIsNotNone(window.invocation_button.parent())
        self.assertTrue(window.invocation_button.isVisible())

    def test_no_project_refused(self) -> None:
        window = self.open_window()
        self.assertFalse(window.open_invocation_dialog())
        self.assertIn("先新建或打开", window.status_label.text())


class AdoptTests(WindowFixture):
    def test_creates_dialog_with_current_project(self) -> None:
        window = self.window_with_project()
        self.stub_invocation_dialog(accept=True)
        window.open_invocation_dialog()
        self.assertTrue(self.dialogs, "必须真的打开 InvocationDialog")
        ids = [one["invocationId"]
               for one in ri.read_invocations(self.dialogs[0].project)]
        self.assertIn("qaFaceOp", ids, "以**当前已采用**工程构造")

    def test_cancel_keeps_project(self) -> None:
        window = self.window_with_project()
        before = json.dumps(window.applied, sort_keys=True)
        dirty_before = window._unsaved_changes
        self.stub_invocation_dialog(accept=False,
                                    mutate=lambda d: self.set_facing(d, "face_up"))
        self.assertFalse(window.open_invocation_dialog())
        self.assertEqual(json.dumps(window.applied, sort_keys=True), before)
        self.assertEqual(window._unsaved_changes, dirty_before, "取消不该改脏标记")
        self.assertIn("未改动", window.status_label.text())

    def test_confirm_without_change_keeps_project(self) -> None:
        """点确定但没真改 → `apply()` 为假，不采用、不标脏。"""
        window = self.window_with_project()
        before = json.dumps(window.applied, sort_keys=True)
        window._mark_clean()
        self.stub_invocation_dialog(accept=True)
        self.assertFalse(window.open_invocation_dialog())
        self.assertEqual(json.dumps(window.applied, sort_keys=True), before)
        self.assertFalse(window._unsaved_changes)

    def test_pending_input_blocks_confirm(self) -> None:
        """尚有未应用输入时点确定不关（C388 OK-DRAFT01）；窗口也就拿不到候选。"""
        window = self.window_with_project()
        before = json.dumps(window.applied, sort_keys=True)

        def leave_pending(dialog):
            self.set_facing(dialog, "face_up")
            dialog.mark_pending()      # 表单里还有没暂存的输入

        def run(dialog):
            self.dialogs.append(dialog)
            leave_pending(dialog)
            dialog.accept()            # 真实 accept：有待应用输入就**留在对话框**
            return 0                   # exec 按取消返回

        from PySide6.QtWidgets import QDialog
        QDialog.exec = run
        self.assertFalse(window.open_invocation_dialog())
        self.assertEqual(json.dumps(window.applied, sort_keys=True), before,
                         "还有未应用输入时不得采用候选")

    def test_adopt_marks_dirty_and_repaints(self) -> None:
        window = self.window_with_project()
        window._mark_clean()
        self.stub_invocation_dialog(
            accept=True, mutate=lambda d: self.set_facing(d, "face_up"))
        self.assertTrue(window.open_invocation_dialog(), window.status_label.text())
        self.assertTrue(window._unsaved_changes, "采用后必须标脏")
        record = ri.read_invocation(window.applied, "qaFaceOp")
        self.assertEqual(record["parameters"], [{"member": "pawnA"}, {"facing": "face_up"}])
        self.assertIn("已采用为草稿", window.status_label.text())
        # 重绘：详情树里能看到新参数（不是留着旧值）
        self.assertIn("face_up", window.raw_view.toPlainText())

    def test_adopt_retracts_stale_assembly_and_gates_buttons(self) -> None:
        """改了调用参数 → 上一次「装配通过」结论过期，下游按钮回到禁用。"""
        window = self.window_with_project()
        # 先造一个"装配通过"的既成事实
        self.assertTrue(window.run_assembly_check(), window.status_label.text())
        self.assertTrue(window.playtest_button.isEnabled())
        self.assertTrue(window.export_button.isEnabled())

        self.stub_invocation_dialog(
            accept=True, mutate=lambda d: self.set_facing(d, "face_up"))
        self.assertTrue(window.open_invocation_dialog(), window.status_label.text())
        self.assertEqual(window.assembly_view.toPlainText(), "",
                         "过期的初态结果必须清空")
        self.assertIn("重新点", window.assembly_label.text())
        self.assertFalse(window.playtest_button.isEnabled(),
                         "装配结论过期后不得继续试玩")
        self.assertFalse(window.export_button.isEnabled(),
                         "装配结论过期后不得继续导出")


class SaveReopenTests(WindowFixture):
    def test_edited_invocation_survives_save_and_reopen(self) -> None:
        window = self.window_with_project()
        self.stub_invocation_dialog(
            accept=True, mutate=lambda d: self.set_facing(d, "face_up"))
        self.assertTrue(window.open_invocation_dialog(), window.status_label.text())

        target = self.directory / "对象方法 工程.json"
        saved = rd.save_rules_project(window.applied, target)
        self.assertTrue(saved.ok, saved.diagnostics)
        back = rd.read_rules_project(target.read_text(encoding="utf-8"))
        self.assertTrue(back.ok, back.diagnostics)

        record = ri.read_invocation(back.package, "qaFaceOp")
        self.assertEqual(record["id"], "qaFaceOp", "调用 ID 保留")
        self.assertEqual(record["receiverBinding"]["instanceId"], "table", "绑定保留")
        self.assertEqual(record["methodBinding"]["methodId"], "Z.FACE")
        self.assertEqual(record["parameters"],
                         [{"member": "pawnA"}, {"facing": "face_up"}])
        self.assertEqual(record["flowId"], "main")
        self.assertEqual(record["eventId"], "qaFace")

    def test_edited_invocation_compiles_and_flips_pawna_facing(self) -> None:
        """沿 C378 正例：窗口改 face_up → 生产编译开局 → step → 朝向真的翻转。"""
        window = self.window_with_project()
        # 基线：原样例是 face_down
        before, _ = facing_after_step(sample_project())
        self.assertEqual(before, "face_down", "原样例朝向基线")

        self.stub_invocation_dialog(
            accept=True, mutate=lambda d: self.set_facing(d, "face_up"))
        self.assertTrue(window.open_invocation_dialog(), window.status_label.text())

        before, after = facing_after_step(window.applied)
        self.assertEqual(before, "face_down", "本次开局前仍是 face_down")
        self.assertEqual(after, "face_up",
                         "执行 qaFace 后 pawnA 朝向应为 face_up")


if __name__ == "__main__":
    unittest.main()
