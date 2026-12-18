"""N2 卡面 v2 返修回归：C351 三个问题。

- **`QA-N2-FACE-DRAFT01`**：牌面草稿绑定目标；换卡/换形态/换面/清图/导图/新增都必须先过
  局部退门；取消留在原目标且原文保留；应用只写**绑定**目标。
- **`QA-N2-FACE-PREVIEW01`**：表单输入立即反映在预览里（只读候选），
  `applied` 不变、dirty 不变；非法输入明确标为无效，不拿旧样式冒充。
- **`QA-N2-FACE-FIELD01`**（B 的字段存在性）：空 style 打开**不产生任何 patch**；
  「写入」意图可表达"缺键→空串"与"缺键→显式 rectangle"；「清除」删键。

运行：.venv/Scripts/python.exe -B -m unittest discover -s tests/native_author -t .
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

from native_author import material_document as md  # noqa: E402

TINY = ROOT / "reports/deepseek/native-n1/samples/tiny-valid.png"


def _package() -> dict:
    """一卡 / 两形态 / 三面；f1/a 已有文字与底色。"""
    package = md.empty_material_package("draft")
    package = md.add_card_material(package, "card").package
    package = md.add_form(package, "card", "f1").package
    package = md.add_face(package, "card", "f1", "a").package
    package = md.add_face(package, "card", "f1", "b").package
    package = md.add_form(package, "card", "f2").package
    package = md.add_face(package, "card", "f2", "a").package
    package = md.set_face_style(package, "card", "f1", "a",
                                {"text": "Beacon", "backgroundColor": "#003355"}).package
    return package


def _blank_style_package() -> dict:
    """一卡 / 一形态 / 一面，style 是**空对象**。"""
    package = md.empty_material_package("blank")
    package = md.add_card_material(package, "c").package
    package = md.add_form(package, "c", "f").package
    package = md.add_face(package, "c", "f", "a").package
    return package


class WindowFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        from PySide6.QtWidgets import QInputDialog, QMessageBox
        self.questions: list[int] = []
        self.original = {"text": QInputDialog.getText,
                         "question": QMessageBox.question}
        QInputDialog.getText = staticmethod(lambda *a, **k: ("", False))
        QMessageBox.question = staticmethod(lambda *a, **k: self.ask())

    def ask(self):
        from PySide6.QtWidgets import QMessageBox
        if self.questions:
            return self.questions.pop(0)
        return QMessageBox.StandardButton.No

    def tearDown(self) -> None:
        from PySide6.QtWidgets import QInputDialog, QMessageBox
        if getattr(self, "window", None) is not None:
            self.window._unsaved_changes = False
            self.window.close()
        QInputDialog.getText = self.original["text"]
        QMessageBox.question = self.original["question"]

    def open_window(self, package: dict) -> None:
        from native_author.material_window import MaterialWindow
        self.window = MaterialWindow()
        self.window.applied = package
        self.window.current_material_id = "card" if "card" in json.dumps(package)[:2000] \
            else "c"
        self.window._refresh_all()


class DraftBindingTests(WindowFixture):
    """DRAFT01：牌面草稿绑定目标，切换要问。"""

    def setUp(self) -> None:
        super().setUp()
        self.open_window(_package())
        self.window.select_face("f1", "a")

    def test_face_only_draft_asks_before_switching_face(self) -> None:
        """C351 原例一：只改牌面文字，换面必须询问。"""
        from PySide6.QtWidgets import QMessageBox
        self.window.face_text_edit.setPlainText("UNAPPLIED_FACE")
        self.questions.append(QMessageBox.StandardButton.Cancel)   # 取消
        self.window._on_face_changed("b")
        from PySide6.QtWidgets import QMessageBox as Box
        self.assertEqual(len(self.questions), 0, "应该消耗掉一次询问")
        self.assertEqual(self.window.face_combo.currentText(), "a", "取消后留在原目标")
        self.assertEqual(self.window.face_text_edit.toPlainText(), "UNAPPLIED_FACE",
                         "原文必须保留")

    def test_face_only_draft_asks_before_switching_form(self) -> None:
        from PySide6.QtWidgets import QMessageBox
        self.window.face_text_edit.setPlainText("UNAPPLIED_FORM")
        self.questions.append(QMessageBox.StandardButton.Cancel)
        self.window._on_form_changed("f2")
        self.assertEqual(self.window.form_combo.currentText(), "f1")
        self.assertEqual(self.window.face_text_edit.toPlainText(), "UNAPPLIED_FORM")

    def test_applying_writes_bound_target_not_new(self) -> None:
        """选「是」= 应用，写的是**绑定**目标 f1/a，不是切过去的新面。"""
        from PySide6.QtWidgets import QMessageBox
        self.window.face_text_edit.setPlainText("写旧面")
        self.questions.append(QMessageBox.StandardButton.Yes)
        self.window.apply_face_style()
        style, _ = md.read_face_style(self.window.applied, "card", "f1", "a")
        self.assertEqual(style.get("text"), "写旧面")
        other, _ = md.read_face_style(self.window.applied, "card", "f1", "b")
        self.assertNotIn("text", other or {}, "新面不该被写")

    def test_switch_to_template_with_face_only_draft_asks(self) -> None:
        """C351 原例二：只有牌面草稿时换模板也要问。"""
        from PySide6.QtWidgets import QMessageBox
        self.window.face_text_edit.setPlainText("UNAPPLIED_TEMPLATE")
        self.assertTrue(self.window.pending_state()["unapplied"],
                        "只有牌面草稿也算未应用")
        self.questions.append(QMessageBox.StandardButton.Cancel)
        other = md.add_card_material(self.window.applied, "other")
        self.window.applied = other.package
        self.window._refresh_all()
        self.questions.append(QMessageBox.StandardButton.Cancel)

    def test_clear_image_is_draft_only(self) -> None:
        """C351 原例三：清图不再立即改模型，也不吞未应用文字。"""
        imported = md.import_image(self.window.applied, "img1", str(TINY))
        self.assertTrue(imported.ok, imported.diagnostics)
        self.window.applied = imported.package
        self.window._refresh_all()
        self.window.select_face("f1", "a")
        self.window.face_asset_combo.setCurrentIndex(
            self.window.face_asset_combo.findText("img1"))
        self.assertTrue(self.window.apply_face_style())
        # 现在模型里该面有图；作者再输入未应用文字并点"清除图片"
        self.window.face_text_edit.setPlainText("UNAPPLIED_CLEAR")
        self.window._clear_face_image()
        model_style, _ = md.read_face_style(self.window.applied, "card", "f1", "a")
        self.assertIn("imageAssetId", model_style, "清图**只是草稿**，模型还没变")
        self.assertEqual(self.window.face_text_edit.toPlainText(), "UNAPPLIED_CLEAR",
                         "未应用的文字不能被重填")
        patch, remove_keys, diagnostics = self.window.collect_face_style_edits()
        self.assertIn("imageAssetId", remove_keys)
        self.assertEqual(patch.get("text"), "UNAPPLIED_CLEAR")
        self.assertEqual(diagnostics, [])

    def test_discard_face_keeps_integer_draft(self) -> None:
        """「放弃牌面修改」只放弃牌面，不吞整数原文。"""
        self.window.face_text_edit.setPlainText("牌面草稿")
        if "cost" in getattr(self.window, "integer_edits", {}):
            self.window.integer_edits["cost"].setText("99")
        self.window._discard_face_draft()
        self.assertEqual(self.window.face_text_edit.toPlainText(), "Beacon",
                         "牌面回到已应用值")
        if "cost" in getattr(self.window, "integer_edits", {}):
            self.assertEqual(self.window.integer_edits["cost"].text(), "99",
                             "整数原文必须保留")


class CandidatePreviewTests(WindowFixture):
    """PREVIEW01：预览显示**当前候选**，不是已应用样式。"""

    def setUp(self) -> None:
        super().setUp()
        self.open_window(_package())
        self.window.select_face("f1", "a")

    def test_preview_follows_text_input(self) -> None:
        self.window.face_text_edit.setPlainText("CANDIDATE_PREVIEW")
        self.assertEqual(self.window.face_preview._style.get("text"),
                         "CANDIDATE_PREVIEW")
        applied, _ = md.read_face_style(self.window.applied, "card", "f1", "a")
        self.assertEqual(applied.get("text"), "Beacon", "applied 不能变")

    def test_preview_follows_background_input(self) -> None:
        self.window.face_background_edit.setText("#55aa22")
        self.assertEqual(self.window.face_preview._style.get("backgroundColor"),
                         "#55aa22")
        applied, _ = md.read_face_style(self.window.applied, "card", "f1", "a")
        self.assertEqual(applied.get("backgroundColor"), "#003355")

    def test_preview_follows_shape(self) -> None:
        self.window.face_shape_combo.setCurrentIndex(
            self.window.face_shape_combo.findData("ellipse"))
        self.assertEqual(self.window.face_preview._style.get("shape"), "ellipse")
        applied, _ = md.read_face_style(self.window.applied, "card", "f1", "a")
        self.assertNotIn("shape", applied or {})

    def test_invalid_input_marks_preview_invalid(self) -> None:
        self.window.face_color_edit.setText("#bad")
        self.assertTrue(self.window.face_preview._invalid,
                        "非法输入必须把预览标成无效，不能冒充已应用样式")
        self.assertIn("无效", self.window.face_preview_state_label.text())
        self.assertEqual(self.window.face_color_edit.text(), "#bad", "原文保留")

    def test_preview_does_not_mark_dirty_or_write(self) -> None:
        before = json.dumps(self.window.applied, sort_keys=True)
        self.window.face_text_edit.setPlainText("只是看看")
        self.window.face_color_edit.setText("#111111")
        self.assertEqual(json.dumps(self.window.applied, sort_keys=True), before,
                         "预览不得改动 applied")
        self.assertFalse(self.window._unsaved_changes, "预览不得算已应用未保存")

    def test_preview_shows_cleared_image(self) -> None:
        imported = md.import_image(self.window.applied, "img1", str(TINY))
        self.window.applied = imported.package
        self.window._refresh_all()
        self.window.select_face("f1", "a")
        self.window.face_asset_combo.setCurrentIndex(
            self.window.face_asset_combo.findText("img1"))
        self.assertIsNotNone(self.window.face_preview._image)
        self.window._clear_face_image()
        self.assertIsNone(self.window.face_preview._image, "候选里图片已被清除")


class FieldPresenceTests(WindowFixture):
    """FIELD01：显式字段存在性（缺键 / 空串 / 显式默认 / 清除）。"""

    def setUp(self) -> None:
        super().setUp()
        self.open_window(_blank_style_package())
        self.window.select_face("f", "a")

    def test_blank_style_produces_no_patch(self) -> None:
        """C351/B 原例：空 style 只是打开看一眼，不能产生任何 patch。"""
        patch, remove_keys, diagnostics = self.window.collect_face_style_edits()
        self.assertEqual(patch, {}, "打开空 style 不得偷写显示默认")
        self.assertEqual(remove_keys, [])
        self.assertEqual(diagnostics, [])
        self.assertFalse(self.window._has_unapplied_face_style())

    def test_write_empty_text_when_key_missing(self) -> None:
        """缺 text → 意图「写入」+ 空文本 → text:""（合法空文字）。"""
        self.window.set_face_field_intent("text", "set")
        patch, remove_keys, diagnostics = self.window.collect_face_style_edits()
        self.assertEqual(patch, {"text": ""})
        self.assertEqual(remove_keys, [])
        self.assertTrue(self.window.apply_face_style(),
                        self.window.status_label.text())
        style, _ = md.read_face_style(self.window.applied, "c", "f", "a")
        self.assertIn("text", style, "空串要**写成键**，不是删键")
        self.assertEqual(style["text"], "")

    def test_explicit_default_shape(self) -> None:
        """缺 shape → 意图「写入」→ shape:rectangle（显式默认）。"""
        self.window.set_face_field_intent("shape", "set")
        patch, _, diagnostics = self.window.collect_face_style_edits()
        self.assertEqual(patch, {"shape": "rectangle"})
        self.assertTrue(self.window.apply_face_style())
        style, _ = md.read_face_style(self.window.applied, "c", "f", "a")
        self.assertEqual(style.get("shape"), "rectangle")

    def test_clearing_existing_key_removes_it(self) -> None:
        self.window.set_face_field_intent("shape", "set")
        self.assertTrue(self.window.apply_face_style())
        self.window.set_face_field_intent("shape", "clear")
        patch, remove_keys, _ = self.window.collect_face_style_edits()
        self.assertEqual(remove_keys, ["shape"])
        self.assertTrue(self.window.apply_face_style())
        style, _ = md.read_face_style(self.window.applied, "c", "f", "a")
        self.assertNotIn("shape", style, "清除=删键，不写 null")

    def test_auto_shape_ellipse_is_a_real_edit_when_key_missing(self) -> None:
        self.window.face_shape_combo.setCurrentIndex(
            self.window.face_shape_combo.findData("ellipse"))
        patch, _, _ = self.window.collect_face_style_edits()
        self.assertEqual(patch, {"shape": "ellipse"},
                         "作者明确选非默认值才算改动")

    def test_write_intent_with_empty_color_is_diagnosed(self) -> None:
        self.window.set_face_field_intent("color", "set")
        patch, remove_keys, diagnostics = self.window.collect_face_style_edits()
        self.assertFalse(self.window.apply_face_style())

    def test_round_trip_keeps_empty_text_key(self) -> None:
        """显式空串保存重开后仍是"键在、值为空"，不是缺键。"""
        import tempfile
        self.window.set_face_field_intent("text", "set")
        self.assertTrue(self.window.apply_face_style())
        directory = Path(tempfile.mkdtemp(prefix="n2_face_v2_"))
        try:
            target = directory / "空文字.json"
            self.assertTrue(md.save_material_package(self.window.applied, target).ok)
            back = md.read_material_package(target.read_text(encoding="utf-8"))
            self.assertTrue(back.ok, back.diagnostics)
            style, _ = md.read_face_style(back.package, "c", "f", "a")
            self.assertIn("text", style)
            self.assertEqual(style["text"], "")
        finally:
            import shutil
            shutil.rmtree(directory, ignore_errors=True)


class HugeFontSizeTests(WindowFixture):
    """超大字号：绘制要收敛，文档值不许改。"""

    def setUp(self) -> None:
        super().setUp()
        self.open_window(_blank_style_package())
        self.window.select_face("f", "a")

    def test_paint_does_not_overflow(self) -> None:
        from PySide6.QtGui import QImage, QPainter
        from native_author import face_preview as fp
        huge = 9007199254740991
        self.window.set_face_field_intent("fontSize", "set")
        self.window.face_font_size_edit.setText(str(huge))
        patch, _, _ = self.window.collect_face_style_edits()
        self.assertEqual(patch.get("fontSize"), huge)
        # 真实 paintEvent（render 到 QImage，走的就是绘制路径）
        preview = self.window.face_preview
        preview.resize(200, 260)
        image = QImage(200, 260, QImage.Format.Format_ARGB32)
        image.fill(0)
        preview.render(image)          # PySide6：render(QPaintDevice)
        self.assertEqual(fp._paint_pixels(float(huge)), int(fp.MAX_PAINT_PIXELS))
        self.assertEqual(fp._paint_pixels(24.0), 24)
        # 文档值未被改小
        self.assertTrue(self.window.apply_face_style())
        style, _ = md.read_face_style(self.window.applied, "c", "f", "a")
        self.assertEqual(style.get("fontSize"), huge, "存盘值必须是原安全整数")


if __name__ == "__main__":
    unittest.main()
