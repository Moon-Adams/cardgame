"""卡面 v3 返修回归：C352 的 DRAFT01 三个具体缺陷。

- **成功提交后基线同步**：apply_current / save / export 成功后，`collect` 不得再报旧 patch；
  改回原值必须重新产生 patch 并真实写入（A→B 保存后再改回 A）。
- **明确放弃与工程替换重置**：`reload_current`（总放弃）必须真的放弃牌面；
  `_discard_face_draft` 只放弃牌面；换工程（含**同 ID**）清旧绑定；
  取消打开/非法目标保当前草稿。
- **程序重绘不触发重复确认**：点"应用牌面样式"零个切换确认；
  新增形态/牌面**先问后改**，取消不留半步模型。

运行：.venv/Scripts/python.exe -B -m unittest discover -s tests/native_author -t .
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
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from native_author import material_document as md  # noqa: E402


def _package(text: str = "A") -> dict:
    package = md.empty_material_package("sync")
    package = md.add_card_material(package, "c").package
    package = md.add_form(package, "c", "f1").package
    package = md.add_face(package, "c", "f1", "a").package
    package = md.add_face(package, "c", "f1", "b").package
    package = md.set_face_style(package, "c", "f1", "a", {"text": text}).package
    return package


class WindowFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        from PySide6.QtWidgets import QInputDialog, QMessageBox
        self.asked: list[str] = []
        self.answers: list[int] = []
        self.texts: list[tuple[str, bool]] = []
        self.saves: list[str] = []
        self.original = {"text": QInputDialog.getText,
                         "question": QMessageBox.question,
                         "save": __import__("PySide6.QtWidgets",
                                            fromlist=["QFileDialog"]).QFileDialog
                         .getSaveFileName}
        from PySide6.QtWidgets import QFileDialog
        QInputDialog.getText = staticmethod(
            lambda *a, **k: self.texts.pop(0) if self.texts else ("", False))
        QFileDialog.getSaveFileName = staticmethod(
            lambda *a, **k: (self.saves.pop(0) if self.saves else "", ""))
        QMessageBox.question = staticmethod(self._ask)
        self.window = None
        self.directory = Path(tempfile.mkdtemp(prefix="n2_face_v3_"))

    def _ask(self, *_args, **_kwargs):
        from PySide6.QtWidgets import QMessageBox
        self.asked.append(str(_args[1]) if len(_args) > 1 else "?")
        if self.answers:
            return self.answers.pop(0)
        return QMessageBox.StandardButton.No

    def tearDown(self) -> None:
        from PySide6.QtWidgets import QFileDialog, QInputDialog, QMessageBox
        if self.window is not None:
            self.window._unsaved_changes = False
            self.window.close()
        QInputDialog.getText = self.original["text"]
        QMessageBox.question = self.original["question"]
        QFileDialog.getSaveFileName = self.original["save"]
        shutil.rmtree(self.directory, ignore_errors=True)

    def open_with(self, package: dict, material_id: str = "c") -> None:
        from native_author.material_window import MaterialWindow
        self.window = MaterialWindow()
        self.window.applied = package
        self.window.current_material_id = material_id
        self.window._refresh_all()
        self.window.select_face("f1", "a")


class BaselineSyncTests(WindowFixture):
    """第 1 步：成功提交后基线必须前进。"""

    def test_apply_face_style_syncs_baseline(self) -> None:
        self.open_with(_package("A"))
        self.window.face_text_edit.setPlainText("B")
        self.assertTrue(self.window.apply_face_style(), self.window.status_label.text())
        self.assertEqual(self.window._face_bound_style.get("text"), "B")
        self.assertFalse(self.window._has_unapplied_face_style(),
                         "应用成功后草稿应为空")

    def test_apply_current_syncs_baseline(self) -> None:
        """主窗"应用"也提交牌面草稿 → 基线跟进，不再报旧 patch。"""
        self.open_with(_package("A"))
        self.window.face_text_edit.setPlainText("B")
        self.assertTrue(self.window.apply_current(), self.window.status_label.text())
        applied, _ = md.read_face_style(self.window.applied, "c", "f1", "a")
        self.assertEqual(applied.get("text"), "B")
        patch, remove_keys, _ = self.window.collect_face_style_edits()
        self.assertEqual(patch, {}, "应用成功后不得再报旧 patch")
        self.assertEqual(remove_keys, [])

    def test_save_then_change_back_really_saves_A(self) -> None:
        """C352/B 原例：A→B 保存，再改回 A 保存，磁盘必须是 A。"""
        target = self.directory / "同步.json"
        self.open_with(_package("A"))
        self.window.path = target
        self.window.face_text_edit.setPlainText("B")
        self.saves.append(str(target))
        self.assertTrue(self.window.save_project(), self.window.status_label.text())
        disk_b, _ = md.read_face_style(
            md.read_material_package(target.read_text(encoding="utf-8")).package,
            "c", "f1", "a")
        self.assertEqual(disk_b.get("text"), "B", "第一次保存应为 B")
        # 现在改回 A
        self.window.face_text_edit.setPlainText("A")
        patch, _, _ = self.window.collect_face_style_edits()
        self.assertEqual(patch, {"text": "A"},
                         "改回原值必须重新产生 patch（不能因为基线过时被判无改动）")
        self.saves.append(str(target))
        self.assertTrue(self.window.save_project(), self.window.status_label.text())
        disk_a, _ = md.read_face_style(
            md.read_material_package(target.read_text(encoding="utf-8")).package,
            "c", "f1", "a")
        self.assertEqual(disk_a.get("text"), "A", "第二次保存必须真的写 A")

    def test_save_leaves_no_pending(self) -> None:
        target = self.directory / "无残留.json"
        self.open_with(_package("A"))
        self.window.path = target
        self.window.face_text_edit.setPlainText("B")
        self.saves.append(str(target))
        self.assertTrue(self.window.save_project())
        self.assertFalse(self.window.pending_state()["any"],
                         "保存成功后不应再有未应用/未保存")

    def test_export_syncs_baseline(self) -> None:
        export_target = self.directory / "导出.json"
        self.open_with(_package("A"))
        self.window.face_text_edit.setPlainText("B")
        self.saves.append(str(export_target))
        exported = self.window.export_package_dialog()
        self.assertTrue(exported, self.window.status_label.text())
        patch, _, _ = self.window.collect_face_style_edits()
        self.assertEqual(patch, {}, "导出成功后基线应跟进")

    def test_cancel_save_keeps_old_baseline(self) -> None:
        self.open_with(_package("A"))
        self.window.face_text_edit.setPlainText("B")
        result = self.window.prepare_current_candidate()
        self.assertTrue(result.ok)
        # 没保存成功 → 基线必须还是 A
        self.assertEqual(self.window._face_bound_style.get("text"), "A")
        self.assertTrue(self.window._has_unapplied_face_style())


class DiscardAndProjectTests(WindowFixture):
    """第 2 步：总放弃与工程替换。"""

    def test_reload_current_really_discards_face(self) -> None:
        self.open_with(_package("A"))
        self.window.face_text_edit.setPlainText("草稿")
        self.window.reload_current()
        self.assertEqual(self.window.face_text_edit.toPlainText(), "A",
                         "总放弃必须真的把牌面恢复到已应用值")
        self.assertFalse(self.window._has_unapplied_face_style())

    def test_discard_face_keeps_integer(self) -> None:
        package = _package("A")
        with_cost = md.add_integer_field(package, "c", "cost", "3")
        self.assertTrue(with_cost.ok, with_cost.diagnostics)
        self.open_with(with_cost.package)
        self.window.integer_edits["cost"].setText("99")
        self.window.face_text_edit.setPlainText("草稿")
        self.window._discard_face_draft()
        self.assertEqual(self.window.face_text_edit.toPlainText(), "A")
        self.assertEqual(self.window.integer_edits["cost"].text(), "99",
                         "局部放弃不得吞整数")

    def test_project_switch_clears_binding(self) -> None:
        """同 ID 的新包也是新寿命：旧原文不能残留。

        换工程后允许**自动绑定新包的真实值**（那是加载，不是旧草稿复活），
        但绝不能还是 A 包的未应用原文。
        """
        self.open_with(_package("A包文字"))
        target = self.directory / "B.json"
        self.assertTrue(md.save_material_package(_package("B包文字"), target).ok)
        self.window.face_text_edit.setPlainText("A包未应用")
        self.assertTrue(self.window.open_project(target), self.window.status_label.text())
        self.assertNotEqual(self.window.face_text_edit.toPlainText(), "A包未应用",
                            "旧工程未应用原文必须被清掉")
        self.window.select_face("f1", "a")
        self.assertEqual(self.window.face_text_edit.toPlainText(), "B包文字",
                         "换工程后必须是 B 包的内容")
        self.assertFalse(self.window._has_unapplied_face_style(),
                         "换工程后不能残留草稿")

    def test_cancelled_open_keeps_draft(self) -> None:
        from PySide6.QtWidgets import QMessageBox
        self.open_with(_package("A"))
        target = self.directory / "other.json"
        self.assertTrue(md.save_material_package(_package("B"), target).ok)
        self.window.face_text_edit.setPlainText("保留我")
        self.answers.append(QMessageBox.StandardButton.Cancel)
        opened = self.window.open_project(target)
        self.assertFalse(opened)
        self.assertEqual(self.window.face_text_edit.toPlainText(), "保留我",
                         "取消打开必须保当前草稿")


class RedrawAndAtomicTests(WindowFixture):
    """第 3 步：程序重绘不重复确认；新增先问后改。"""

    def test_apply_face_style_asks_nothing(self) -> None:
        self.open_with(_package("A"))
        self.window.face_text_edit.setPlainText("B")
        self.asked.clear()
        self.assertTrue(self.window.apply_face_style())
        self.assertEqual(self.asked, [],
                         "点应用不该弹出任何切换确认（程序重绘不是作者切换）")

    def test_apply_current_asks_nothing(self) -> None:
        self.open_with(_package("A"))
        self.window.face_text_edit.setPlainText("B")
        self.asked.clear()
        self.assertTrue(self.window.apply_current())
        self.assertEqual(self.asked, [], "主窗应用同样不该弹切换确认")

    def test_real_switch_still_asks_once(self) -> None:
        self.open_with(_package("A"))
        self.window.face_text_edit.setPlainText("草稿")
        self.asked.clear()
        self.answers.append(-1)          # 任意非 Yes/No → 走取消分支
        from PySide6.QtWidgets import QMessageBox
        self.answers[-1] = QMessageBox.StandardButton.Cancel
        self.window._on_face_changed("b")
        self.assertEqual(len(self.asked), 1, "真实切换应只问一次")

    def test_new_face_cancel_is_atomic(self) -> None:
        from PySide6.QtWidgets import QMessageBox
        self.open_with(_package("A"))
        self.window.face_text_edit.setPlainText("BEFORE_NEW_FACE")
        self.texts.append(("cancel_face", True))
        self.answers.append(QMessageBox.StandardButton.Cancel)
        self.asked.clear()
        before = [one["faceId"] for one in
                  md.find_material(self.window.applied, "c")["body"]["appearance"]
                  ["forms"][0]["faces"]]
        self.window.add_face_dialog()
        after = [one["faceId"] for one in
                 md.find_material(self.window.applied, "c")["body"]["appearance"]
                 ["forms"][0]["faces"]]
        self.assertEqual(before, after, "取消后模型里不能多出一个面")
        self.assertEqual(len(self.asked), 1, "只问一次")
        self.assertEqual(self.window.face_text_edit.toPlainText(), "BEFORE_NEW_FACE",
                         "原文必须保留")
        self.assertFalse(self.window._unsaved_changes, "取消不得置脏")

    def test_new_form_cancel_is_atomic(self) -> None:
        from PySide6.QtWidgets import QMessageBox
        self.open_with(_package("A"))
        self.window.face_text_edit.setPlainText("DRAFT")
        self.texts.append(("cancel_form", True))
        self.answers.append(QMessageBox.StandardButton.Cancel)
        before = [one["formId"] for one in
                  md.find_material(self.window.applied, "c")["body"]["appearance"]
                  ["forms"]]
        self.window.add_form_dialog()
        after = [one["formId"] for one in
                 md.find_material(self.window.applied, "c")["body"]["appearance"]
                 ["forms"]]
        self.assertEqual(before, after)
        self.assertEqual(self.window.face_text_edit.toPlainText(), "DRAFT")

    def test_new_face_without_draft_applies_directly(self) -> None:
        """没有草稿时不该问，直接新增（不能变成"每次新增都拦一下"）。"""
        self.open_with(_package("A"))
        self.texts.append(("fresh_face", True))
        self.asked.clear()
        self.window.add_face_dialog()
        self.assertEqual(self.asked, [])
        faces = [one["faceId"] for one in
                 md.find_material(self.window.applied, "c")["body"]["appearance"]
                 ["forms"][0]["faces"]]
        self.assertIn("fresh_face", faces)
        self.assertEqual(self.window.face_combo.currentText(), "fresh_face")


if __name__ == "__main__":
    unittest.main()
