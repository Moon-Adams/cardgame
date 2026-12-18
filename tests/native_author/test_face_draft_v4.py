"""卡面 v4 返修回归：C353 的三个编辑入口缺陷。

- **新增面/形态在退门后重建候选**：旧面文字 A→B 后新增并选"应用"，
  旧面必须**真的**是 B（旧 trial 不得把刚确认的文字覆盖回 A）；
- **制牌入口当次提交当次同步**：进入制牌表选"应用"后即使取消表，
  绑定基线也已是 B，改回 A 必须重新产生 patch；
- **导图取消无提交**：同目标导入时取消文件/取消 ID 都不动 applied / 绑定 / 原文，
  也**不**先弹"导入图片前确认"；成功只把新 assetId 放进图片草稿；
- **总放弃零切换确认**：`reload_current` 全程屏蔽切换信号（计数式嵌套）。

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

TINY = ROOT / "reports/deepseek/native-n1/samples/tiny-valid.png"


def _package(text: str = "A") -> dict:
    package = md.empty_material_package("v4")
    package = md.add_card_material(package, "qa_card").package
    package = md.add_form(package, "qa_card", "qa_form").package
    package = md.add_face(package, "qa_card", "qa_form", "qa_face").package
    package = md.add_face(package, "qa_card", "qa_form", "qa_second").package
    package = md.set_face_style(package, "qa_card", "qa_form", "qa_face",
                                {"text": text}).package
    return package


def _style(package: dict, form: str = "qa_form", face: str = "qa_face") -> dict:
    style, _ = md.read_face_style(package, "qa_card", form, face)
    return style or {}


class WindowFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        from PySide6.QtWidgets import QFileDialog, QInputDialog, QMessageBox
        self.asked: list[str] = []
        self.answers: list[int] = []
        self.texts: list[tuple[str, bool]] = []
        self.files: list[str] = []
        self.saves: list[str] = []
        self.original = {
            "text": QInputDialog.getText,
            "question": QMessageBox.question,
            "open": QFileDialog.getOpenFileName,
            "save": QFileDialog.getSaveFileName,
        }
        QInputDialog.getText = staticmethod(
            lambda *a, **k: self.texts.pop(0) if self.texts else ("", False))
        QFileDialog.getOpenFileName = staticmethod(
            lambda *a, **k: (self.files.pop(0) if self.files else "", ""))
        QFileDialog.getSaveFileName = staticmethod(
            lambda *a, **k: (self.saves.pop(0) if self.saves else "", ""))
        QMessageBox.question = staticmethod(self._ask)
        self.window = None
        self.directory = Path(tempfile.mkdtemp(prefix="n2_face_v4_"))

    def _ask(self, *args, **_kwargs):
        from PySide6.QtWidgets import QMessageBox
        self.asked.append(str(args[1]) if len(args) > 1 else "?")
        if self.answers:
            return self.answers.pop(0)
        return QMessageBox.StandardButton.Cancel

    def tearDown(self) -> None:
        from PySide6.QtWidgets import QFileDialog, QInputDialog, QMessageBox
        if self.window is not None:
            self.window._unsaved_changes = False
            self.window.close()
        QInputDialog.getText = self.original["text"]
        QMessageBox.question = self.original["question"]
        QFileDialog.getOpenFileName = self.original["open"]
        QFileDialog.getSaveFileName = self.original["save"]
        shutil.rmtree(self.directory, ignore_errors=True)

    def open_with(self, package: dict) -> None:
        from native_author.material_window import MaterialWindow
        self.window = MaterialWindow()
        self.window.applied = package
        self.window.current_material_id = "qa_card"
        self.window._refresh_all()
        self.window.select_face("qa_form", "qa_face")


class NewTargetAfterGuardTests(WindowFixture):
    """第 1 步：退门后必须基于**此刻**的 applied 重建候选。"""

    def test_new_face_keeps_confirmed_text(self) -> None:
        """C353 原例一：旧面 A→B，新增面选「应用」，旧面必须是 B。"""
        from PySide6.QtWidgets import QMessageBox
        self.open_with(_package("A"))
        self.window.face_text_edit.setPlainText("BEFORE_NEW_FACE")
        self.texts.append(("new_applied_face", True))
        self.answers.append(QMessageBox.StandardButton.Yes)
        self.asked.clear()
        self.window.add_face_dialog()
        self.assertEqual(_style(self.window.applied).get("text"), "BEFORE_NEW_FACE",
                         "旧 trial 不得把刚确认的文字覆盖回 A")
        faces = [one["faceId"] for one in
                 md.find_material(self.window.applied, "qa_card")["body"]["appearance"]
                 ["forms"][0]["faces"]]
        self.assertIn("new_applied_face", faces)
        self.assertEqual(len(self.asked), 1, "只问一次")
        self.assertEqual(self.window.face_combo.currentText(), "new_applied_face")

    def test_new_form_keeps_confirmed_text(self) -> None:
        from PySide6.QtWidgets import QMessageBox
        self.open_with(_package("A"))
        self.window.face_text_edit.setPlainText("BEFORE_NEW_FORM")
        self.texts.append(("new_applied_form", True))
        self.answers.append(QMessageBox.StandardButton.Yes)
        self.window.add_form_dialog()
        self.assertEqual(_style(self.window.applied).get("text"), "BEFORE_NEW_FORM")
        forms = [one["formId"] for one in
                 md.find_material(self.window.applied, "qa_card")["body"]["appearance"]
                 ["forms"]]
        self.assertIn("new_applied_form", forms)

    def test_new_face_discard_keeps_original(self) -> None:
        from PySide6.QtWidgets import QMessageBox
        self.open_with(_package("A"))
        self.window.face_text_edit.setPlainText("DISCARD_ME")
        self.texts.append(("discard_face", True))
        self.answers.append(QMessageBox.StandardButton.No)   # 放弃
        self.window.add_face_dialog()
        self.assertEqual(_style(self.window.applied).get("text"), "A",
                         "选放弃时旧面保持 A")

    def test_new_face_cancel_is_atomic(self) -> None:
        from PySide6.QtWidgets import QMessageBox
        self.open_with(_package("A"))
        self.window.face_text_edit.setPlainText("BEFORE")
        self.texts.append(("cancel_face", True))
        self.answers.append(QMessageBox.StandardButton.Cancel)
        before = [one["faceId"] for one in
                  md.find_material(self.window.applied, "qa_card")["body"]["appearance"]
                  ["forms"][0]["faces"]]
        self.window.add_face_dialog()
        after = [one["faceId"] for one in
                 md.find_material(self.window.applied, "qa_card")["body"]["appearance"]
                 ["forms"][0]["faces"]]
        self.assertEqual(before, after)
        self.assertEqual(self.window.face_text_edit.toPlainText(), "BEFORE")
        self.assertEqual(_style(self.window.applied).get("text"), "A")

    def test_duplicate_new_face_rejected_without_touching_text(self) -> None:
        self.open_with(_package("A"))
        self.window.face_text_edit.setPlainText("KEEP")
        self.texts.append(("qa_second", True))       # 已存在的面
        self.asked.clear()
        self.window.add_face_dialog()
        self.assertEqual(self.asked, [], "非法重名不该先弹确认")
        self.assertEqual(self.window.face_text_edit.toPlainText(), "KEEP")
        self.assertEqual(_style(self.window.applied).get("text"), "A")

    def test_trial_and_commit_both_survive_reopen(self) -> None:
        """保存重开后两值（旧面新文字 + 新面）都在。"""
        from PySide6.QtWidgets import QMessageBox
        target = self.directory / "两值.json"
        self.open_with(_package("A"))
        self.window.face_text_edit.setPlainText("KEPT_TEXT")
        self.texts.append(("extra_face", True))
        self.answers.append(QMessageBox.StandardButton.Yes)
        self.window.add_face_dialog()
        self.window.path = target
        self.saves.append(str(target))
        self.assertTrue(self.window.save_project(), self.window.status_label.text())
        back = md.read_material_package(target.read_text(encoding="utf-8"))
        self.assertTrue(back.ok, back.diagnostics)
        self.assertEqual(_style(back.package).get("text"), "KEPT_TEXT")
        faces = [one["faceId"] for one in
                 md.find_material(back.package, "qa_card")["body"]["appearance"]
                 ["forms"][0]["faces"]]
        self.assertIn("extra_face", faces)


class CardTableEntryTests(WindowFixture):
    """第 2 步：进入制牌表前的"应用"也是一次提交。"""

    def test_apply_before_card_table_syncs_baseline(self) -> None:
        """C353 第 2 条：选应用 → 取消制牌表 → 绑定已是 B，改回 A 有 patch。"""
        from PySide6.QtWidgets import QMessageBox
        import native_author.card_table_dialog as ctd
        self.open_with(_package("A"))
        self.window.face_text_edit.setPlainText("B")
        self.answers.append(QMessageBox.StandardButton.Yes)   # 应用（不写盘）
        original_exec = ctd.CardTableDialog.exec
        ctd.CardTableDialog.exec = lambda self: 0             # 表直接取消
        try:
            self.window.open_card_table()
        finally:
            ctd.CardTableDialog.exec = original_exec
        self.assertEqual(_style(self.window.applied).get("text"), "B")
        self.assertEqual(self.window._face_bound_style.get("text"), "B",
                         "进入制牌表前的应用必须同步绑定基线")
        self.assertFalse(self.window._has_unapplied_face_style(),
                         "该提交点之后不该还有牌面草稿")
        self.window.face_text_edit.setPlainText("A")
        patch, _, _ = self.window.collect_face_style_edits()
        self.assertEqual(patch, {"text": "A"}, "改回 A 必须重新产生 patch")


class ImportOrderTests(WindowFixture):
    """第 3 步：导图先选文件，取消不提交。"""

    def test_cancel_file_keeps_applied_and_text(self) -> None:
        """C353 原例二：取消文件 → applied 不变、原文保留、**不先问应用**。"""
        self.open_with(_package("A"))
        self.window.select_face("qa_form", "qa_second")
        self.window.face_text_edit.setPlainText("UNAPPLIED_IMPORT")
        before = json.dumps(self.window.applied, sort_keys=True)
        self.asked.clear()
        self.files.append("")                    # 取消文件选择
        result = self.window.import_image_dialog()
        self.assertFalse(result)
        self.assertEqual(self.asked, [], "同目标导图不该先弹离开确认")
        self.assertEqual(json.dumps(self.window.applied, sort_keys=True), before,
                         "取消文件不得改动模型")
        self.assertEqual(self.window.face_text_edit.toPlainText(),
                         "UNAPPLIED_IMPORT")

    def test_cancel_asset_id_keeps_everything(self) -> None:
        self.open_with(_package("A"))
        self.window.select_face("qa_form", "qa_second")
        self.window.face_text_edit.setPlainText("KEEP_TEXT")
        before = json.dumps(self.window.applied, sort_keys=True)
        self.files.append(str(TINY))
        self.texts.append(("", False))           # 取消 ID 输入
        result = self.window.import_image_dialog()
        self.assertFalse(result)
        self.assertEqual(json.dumps(self.window.applied, sort_keys=True), before)
        self.assertEqual(self.window.face_text_edit.toPlainText(), "KEEP_TEXT")

    def test_successful_import_only_touches_image_draft(self) -> None:
        """成功入库只把新 assetId 放进图片草稿；文字/意图/整数原文保留。"""
        package = _package("A")
        with_cost = md.add_integer_field(package, "qa_card", "cost", "3")
        self.assertTrue(with_cost.ok, with_cost.diagnostics)
        # 让"清除"有东西可清：基线里先给该面一个 color
        seeded = md.set_face_style(with_cost.package, "qa_card", "qa_form", "qa_second",
                                   {"color": "#123456", "text": "S"})
        self.assertTrue(seeded.ok, seeded.diagnostics)
        self.open_with(seeded.package)
        self.window.select_face("qa_form", "qa_second")
        self.window.face_text_edit.setPlainText("LOCAL_TEXT")
        self.window.set_face_field_intent("color", "clear")
        self.window.integer_edits["cost"].setText("99")
        self.files.append(str(TINY))
        self.texts.append(("fresh-img", True))
        self.assertTrue(self.window.import_image_dialog(),
                        self.window.status_label.text())
        # 素材真的入库了
        self.assertIn("fresh-img", [str(one.get("assetId"))
                                    for one in self.window.applied["assets"]])
        # 但牌面**引用**还没落
        self.assertNotIn("imageAssetId", _style(self.window.applied, "qa_form",
                                                "qa_second"))
        # 原文与意图都在
        self.assertEqual(self.window.face_text_edit.toPlainText(), "LOCAL_TEXT")
        self.assertEqual(self.window._face_field_intent("color"), "clear")
        self.assertEqual(self.window.integer_edits["cost"].text(), "99")
        self.assertEqual(self.window.face_asset_combo.currentText(), "fresh-img")
        self.assertEqual(self.window._face_field_intent("imageAssetId"), "set")
        patch, remove_keys, diagnostics = self.window.collect_face_style_edits()
        self.assertEqual(diagnostics, [])
        self.assertEqual(patch.get("text"), "LOCAL_TEXT")
        self.assertEqual(patch.get("imageAssetId"), "fresh-img")
        self.assertIn("color", remove_keys)

    def test_import_then_apply_then_reopen(self) -> None:
        target = self.directory / "导图.json"
        self.open_with(_package("A"))
        self.window.select_face("qa_form", "qa_second")
        self.window.face_text_edit.setPlainText("AFTER_IMPORT")
        self.files.append(str(TINY))
        self.texts.append(("img-x", True))
        self.assertTrue(self.window.import_image_dialog())
        self.assertTrue(self.window.apply_face_style(), self.window.status_label.text())
        self.window.path = target
        self.saves.append(str(target))
        self.assertTrue(self.window.save_project())
        back = md.read_material_package(target.read_text(encoding="utf-8"))
        style = _style(back.package, "qa_form", "qa_second")
        self.assertEqual(style.get("text"), "AFTER_IMPORT")
        self.assertEqual(style.get("imageAssetId"), "img-x")


class DiscardSignalTests(WindowFixture):
    """第 4 步：总放弃零切换确认。"""

    def test_reload_current_asks_nothing(self) -> None:
        self.open_with(_package("A"))
        self.window.face_text_edit.setPlainText("DISCARD_ME")
        self.asked.clear()
        self.window.reload_current()
        self.assertEqual(self.asked, [], "总放弃不该弹出切换确认")
        self.assertEqual(_style(self.window.applied).get("text"), "A")
        self.assertEqual(self.window.face_text_edit.toPlainText(), "A")

    def test_reload_current_discards_integers_too(self) -> None:
        package = _package("A")
        with_cost = md.add_integer_field(package, "qa_card", "cost", "3")
        self.open_with(with_cost.package)
        self.window.integer_edits["cost"].setText("99")
        self.window.face_text_edit.setPlainText("DISCARD_ME")
        self.asked.clear()
        self.window.reload_current()
        self.assertEqual(self.asked, [])
        self.assertEqual(self.window.integer_edits["cost"].text(), "3",
                         "总放弃要连整数一起放弃")

    def test_real_switch_still_asks(self) -> None:
        """计数式屏蔽不得把真实作者切换也关掉。"""
        self.open_with(_package("A"))
        self.window.face_text_edit.setPlainText("DRAFT")
        self.asked.clear()
        self.window._on_face_changed("qa_second")
        self.assertEqual(len(self.asked), 1, "真实切换仍要问一次")

    def test_block_is_reentrant(self) -> None:
        """嵌套屏蔽不会因为内层 unblock 就把外层解掉。"""
        self.open_with(_package("A"))
        self.window._block_face_switches()
        self.window._block_face_switches()
        self.window._unblock_face_switches()
        self.assertTrue(self.window.form_combo.signalsBlocked(),
                        "内层解除不能把外层一起解掉")
        self.window._unblock_face_switches()
        self.assertFalse(self.window.form_combo.signalsBlocked())


if __name__ == "__main__":
    unittest.main()
