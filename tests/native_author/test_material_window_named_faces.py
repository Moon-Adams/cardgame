"""M029 第 3–4 项：物料窗口的命名面操作与字号输入。

覆盖：
- 命名面「改显示名 / 复制面 / 删除面」三个真实按钮；
- 改显示名**保持三个稳定 ID**；复制**整面深拷贝、共用同一图片 ID**；
  删除被元素引用或最后一个面时被拒并给出原因；
- **字号输入**：1.0.0 只收整数（输入 12.5 被拒并提示显式升级）；
  1.1.0 收 12.5，作者数值原样保存，**不在输入时取整/换算像素**。

具名运行：
```powershell
./.venv/Scripts/python.exe -B -m unittest tests.native_author.test_material_window_named_faces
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
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from native_author import material_document as md  # noqa: E402


def package(version: str = "1.0.0") -> dict:
    """一张卡、一个形态、两个面；没有图片（本项不测字节）。"""
    surface = md.empty_material_package("m029-pack")
    surface = md.add_card_material(surface, "qa_card").package
    surface = md.add_form(surface, "qa_card", "qa_form").package
    surface = md.add_face(surface, "qa_card", "qa_form", "qa_face").package
    surface = md.add_face(surface, "qa_card", "qa_form", "qa_spare").package
    surface["formatVersion"] = version
    return surface


class WindowFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        from PySide6.QtWidgets import QFileDialog, QInputDialog, QMessageBox
        self.original = {
            "text": QInputDialog.getText,
            "question": QMessageBox.question,
            "open": QFileDialog.getOpenFileName,
            "save": QFileDialog.getSaveFileName,
        }
        self.texts: list[tuple[str, bool]] = []
        self.asked: list[str] = []
        QInputDialog.getText = staticmethod(
            lambda *a, **k: (self.texts.pop(0) if self.texts else ("", False)))
        QMessageBox.question = staticmethod(
            lambda *a, **k: QMessageBox.StandardButton.Discard)
        QFileDialog.getOpenFileName = staticmethod(lambda *a, **k: ("", ""))
        QFileDialog.getSaveFileName = staticmethod(lambda *a, **k: ("", ""))
        self.directory = Path(tempfile.mkdtemp(prefix="m029win_"))
        self.window = None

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

    def open_with(self, surface: dict) -> None:
        from native_author.material_window import MaterialWindow
        self.window = MaterialWindow()
        self.window.applied = surface
        self.window.current_material_id = "qa_card"
        self.window._refresh_all()
        self.window.select_face("qa_form", "qa_face")

    def faces(self) -> list[dict]:
        from native_author import layout_assets
        return layout_assets.read_named_faces(self.window.applied, "qa_card")

    def face_ids(self) -> list[str]:
        return [one["faceId"] for one in self.faces()]


class ButtonTests(WindowFixture):
    def test_buttons_visible(self) -> None:
        from PySide6.QtWidgets import QPushButton
        self.open_with(package())
        texts = [one.text() for one in self.window.findChildren(QPushButton)]
        for expected in ("改显示名", "复制面…", "删除面"):
            self.assertIn(expected, texts, "必须是真实可见按钮")


class RenameTests(WindowFixture):
    def test_two_face_names_follow_selection_and_reopen(self):
        self.open_with(package())
        w = self.window
        w.face_display_name_edit.setText("正面图案")
        w.face_rename_button.click()
        w.select_face("qa_form", "qa_spare")
        self.assertEqual(w.face_display_name_edit.text(), "")
        w.face_display_name_edit.setText("备用图案")
        w.face_rename_button.click()
        w.path = self.directory / "双面.json"
        self.assertTrue(w.save_project(), w.status_label.text())
        self.assertTrue(w.open_project(w.path))
        for key, expected in (("qa_face", "正面图案"), ("qa_spare", "备用图案")):
            w.select_face("qa_form", key)
            self.assertEqual(w.face_display_name_edit.text(), expected)
            self.assertIn(expected, w.preview_hint.text())


    def test_rename_keeps_three_stable_ids(self) -> None:
        self.open_with(package())
        self.window.face_display_name_edit.setText("灯塔正面")
        self.assertTrue(self.window.rename_current_face(),
                        self.window.face_operations_label.text())
        faces = {one["faceId"]: one for one in self.faces()}
        self.assertEqual(faces["qa_face"]["shownAs"], "灯塔正面")
        self.assertEqual(self.window.applied["materials"][0]["id"], "qa_card")
        self.assertIn("qa_form", [one["formId"] for one in self.faces()])

    def test_blank_name_reverts_to_face_id(self) -> None:
        self.open_with(package())
        self.window.face_display_name_edit.setText("临时名")
        self.assertTrue(self.window.rename_current_face())
        self.window.face_display_name_edit.setText("")
        self.assertTrue(self.window.rename_current_face())
        self.assertEqual(self.faces()[0]["shownAs"], "qa_face")


class CopyTests(WindowFixture):
    def test_copy_creates_new_face(self) -> None:
        self.open_with(package())
        self.texts.append(("qa_copy", True))
        self.assertTrue(self.window.copy_current_face(),
                        self.window.face_operations_label.text())
        self.assertEqual(sorted(self.face_ids()),
                         ["qa_copy", "qa_face", "qa_spare"])

    def test_duplicate_id_refused(self) -> None:
        self.open_with(package())
        before = json.dumps(self.window.applied, sort_keys=True)
        self.texts.append(("qa_face", True))
        self.assertFalse(self.window.copy_current_face())
        self.assertEqual(json.dumps(self.window.applied, sort_keys=True), before)
        self.assertIn("已有命名面", self.window.face_operations_label.text())

    def test_cancel_keeps_project(self) -> None:
        self.open_with(package())
        before = json.dumps(self.window.applied, sort_keys=True)
        self.texts.append(("", False))
        self.assertFalse(self.window.copy_current_face())
        self.assertEqual(json.dumps(self.window.applied, sort_keys=True), before)


class RemoveTests(WindowFixture):
    def test_remove_spare(self) -> None:
        self.open_with(package())
        self.window.select_face("qa_form", "qa_spare")
        self.assertTrue(self.window.remove_current_face(),
                        self.window.face_operations_label.text())
        self.assertEqual(self.face_ids(), ["qa_face"])

    def test_remove_referenced_refused(self) -> None:
        surface = package()
        surface["presentation"] = {"elements": [
            {"binding": {"appearance": {"definitionRef": {"id": "qa_card"},
                                        "formId": "qa_form",
                                        "faceId": "qa_spare"}}}]}
        self.open_with(surface)
        self.window.select_face("qa_form", "qa_spare")
        self.assertFalse(self.window.remove_current_face())
        self.assertIn("qa_spare", self.window.face_operations_label.text())
        self.assertEqual(len(self.face_ids()), 2, "被引用时不许删")


class FontSizeTests(WindowFixture):
    def test_1_0_0_rejects_decimal_and_offers_upgrade(self) -> None:
        self.open_with(package("1.0.0"))
        value, problem = self.window._parse_font_size_text("12.5")
        self.assertIsNone(value)
        self.assertIsNotNone(problem)
        self.assertIn("1.1.0", str(problem))

    def test_1_0_0_accepts_integer(self) -> None:
        self.open_with(package("1.0.0"))
        value, problem = self.window._parse_font_size_text("12")
        self.assertEqual((value, problem), (12, None))

    def test_1_1_0_accepts_decimal_and_keeps_author_value(self) -> None:
        self.open_with(package("1.1.0"))
        value, problem = self.window._parse_font_size_text("12.5")
        self.assertIsNone(problem)
        self.assertEqual(value, 12.5, "作者数值原样保留，不在输入时换算像素")

    def test_1_1_0_applies_decimal_through_model(self) -> None:
        """C373 `QA-M029-FONT01`：预览与应用共用的模型入口必须接受 12.5。

        v1 的 `set_face_style` 只收整数且走旧整包校验，于是窗口解析出 12.5 后
        在应用阶段仍被拒，`已应用字号` 停在 11。
        """
        surface = package("1.1.0")
        self.open_with(surface)
        self.window.select_face("qa_form", "qa_face")
        result = md.set_face_style(
            self.window.applied, "qa_card", "qa_form", "qa_face",
            {"fontSize": 12.5})
        self.assertTrue(result.ok, result.diagnostics)
        style = self._style_of(result.package)
        self.assertEqual(style.get("fontSize"), 12.5, "12.5 必须落地")

    def test_1_0_0_model_still_rejects_decimal(self) -> None:
        surface = package("1.0.0")
        self.open_with(surface)
        self.window.select_face("qa_form", "qa_face")
        result = md.set_face_style(
            self.window.applied, "qa_card", "qa_form", "qa_face",
            {"fontSize": 12.5})
        self.assertFalse(result.ok, "1.0.0 仍只收整数")
        self.assertIn("1.0.0", str(result.diagnostics[0]))

    def _style_of(self, project: dict) -> dict:
        for material in project.get("materials") or []:
            body = material.get("body") or {}
            for form in ((body.get("appearance") or {}).get("forms") or []):
                for face in form.get("faces") or []:
                    if face.get("faceId") == "qa_face":
                        return face.get("style") or {}
        return {}


class CancelAndRefreshTests(WindowFixture):
    """C373 `QA-M029-DRAFT01` / `QA-M029-FACEUI01`。"""

    def test_cancelled_guard_keeps_applied_and_draft(self) -> None:
        """`_guard_face_draft` 返回字符串，`"cancelled"` 是真值。

        v1 用 `if not ...` 判断，作者选「取消」后仍然改名，并还原字号框。
        """
        self.open_with(package("1.0.0"))
        self.window.select_face("qa_form", "qa_face")
        self.window.face_font_size_edit.setText("0.10000000000000001")
        before = json.dumps(self.window.applied, sort_keys=True)
        original = self.window._guard_face_draft
        self.window._guard_face_draft = lambda action: "cancelled"
        try:
            self.window.face_display_name_edit.setText("改过的名字")
            self.assertFalse(self.window.rename_current_face(),
                             "取消后不许改名")
        finally:
            self.window._guard_face_draft = original
        self.assertEqual(json.dumps(self.window.applied, sort_keys=True), before,
                         "取消后 applied 不变")
        self.assertIn("取消", self.window.face_operations_label.text())

    def test_copy_refreshes_dropdown_immediately(self) -> None:
        """复制出的新面必须立刻出现在下拉里，不用保存重开。"""
        self.open_with(package("1.1.0"))
        self.window.select_face("qa_form", "qa_face")
        self.texts.append(("echo", True))
        self.assertTrue(self.window.copy_current_face(),
                        self.window.face_operations_label.text())
        self.assertIn("echo", self._combo_items(), "新面要立刻可选")

    def test_remove_refreshes_dropdown_to_valid_face(self) -> None:
        """删除后下拉不能停在已不存在的面上。"""
        self.open_with(package("1.1.0"))
        self.window.select_face("qa_form", "qa_spare")
        self.assertTrue(self.window.remove_current_face(),
                        self.window.face_operations_label.text())
        self.assertNotIn("qa_spare", self._combo_items())
        current = self.window._current_selection()[1]
        self.assertIn(current, self._combo_items(), "当前选择必须仍然合法")

    def _combo_items(self) -> list[str]:
        return [self.window.face_combo.itemText(index)
                for index in range(self.window.face_combo.count())]

    def test_edit_after_delete_binds_to_remaining_face(self) -> None:
        """C379：删掉 `echo` 后直接给 `default` 输 14.25、应用，值必须落到 default。

        下拉是静默刷新的，`_on_face_changed` 不会跑；不同步的话编辑目标仍绑在
        已删面上，输入会落到不存在的目标。
        """
        self.open_with(package("1.1.0"))
        self.window.select_face("qa_form", "qa_face")
        self.texts.append(("echo", True))
        self.assertTrue(self.window.copy_current_face(),
                        self.window.face_operations_label.text())
        self.window.select_face("qa_form", "echo")
        self.assertTrue(self.window.remove_current_face(),
                        self.window.face_operations_label.text())
        self.assertNotIn("echo", self._combo_items())
        current = self.window._current_selection()[1]
        self.assertIn(current, self._combo_items(), "刷新后当前选择必须合法")
        self.assertEqual(self.window._bound_face_target()[2], current,
                         "编辑目标要与当前有效面一致")
        self.window.face_font_size_edit.setText("14.25")
        self.assertTrue(self.window.apply_face_style(),
                        self.window.status_label.text())
        style = self._style_of_face(current)
        self.assertEqual(style.get("fontSize"), 14.25, "14.25 必须落到剩余的面")

    def _style_of_face(self, face_id: str) -> dict:
        for material in self.window.applied.get("materials") or []:
            body = material.get("body") or {}
            for form in ((body.get("appearance") or {}).get("forms") or []):
                for face in form.get("faces") or []:
                    if face.get("faceId") == face_id:
                        return face.get("style") or {}
        return {}

    def test_1_1_0_accepts_other_spellings(self) -> None:
        self.open_with(package("1.1.0"))
        for text in ("12.50", "1.25e1"):
            value, problem = self.window._parse_font_size_text(text)
            self.assertIsNone(problem, text)
            self.assertEqual(value, 12.5, text)

    def test_1_1_0_rejects_unroundtrippable(self) -> None:
        self.open_with(package("1.1.0"))
        value, problem = self.window._parse_font_size_text("0.10000000000000001")
        self.assertIsNone(value)
        self.assertIsNotNone(problem)

    def test_1_1_0_rejects_zero(self) -> None:
        self.open_with(package("1.1.0"))
        self.assertIsNotNone(self.window._parse_font_size_text("0")[1])

    def test_blank_text_reports(self) -> None:
        self.open_with(package("1.1.0"))
        self.assertIsNotNone(self.window._parse_font_size_text("   ")[1])


if __name__ == "__main__":
    unittest.main()
