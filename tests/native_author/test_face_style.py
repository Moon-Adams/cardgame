"""N2 卡面样式（六字段）模型测试。

覆盖细则第 1 步的接口与拒绝门，以及第 3 步的 `QA-N2A-FACE-SELECTION01` 行为
（下拉重绘保原目标）：

- `read_face_style` / `set_face_style`：精确目标、显式 patch、明确清除键；
- 六字段语义：`text` 多行/空串合法且不 trim；颜色保大小写；`fontSize` 只收**正安全整数**
  （零/负/小数/非有限具名拒，不取整）；`shape` 两值；`imageAssetId` 必须已声明且可解码；
- 失败**原子**：旧包与旧原文不变；未知 style 键、其他面、其他 form、body 扩展原样保留；
- 清除 `imageAssetId` **不删除**素材与其他面的引用。

运行：.venv/Scripts/python.exe -B -m unittest discover -s tests/native_author -t .
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "python"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from native_author import material_document as md  # noqa: E402

# 真实**合法** PNG（1×1，CRC 对、可解码）。
# 注意：**不要**用首交那张 70 字节的图 —— 它被 C 证明是坏图（IDAT CRC 不符、zlib 解压失败）。
# 这里直接读取本仓库里已验证过的那份：
_TINY_PNG_PATH = ROOT / "reports/deepseek/native-n1/samples/tiny-valid.png"
_TINY_PNG = _TINY_PNG_PATH.read_bytes()


def _package_with_two_faces() -> dict:
    package = md.empty_material_package("face-pack")
    package = md.add_card_material(package, "card").package
    package = md.add_form(package, "card", "front").package
    package = md.add_face(package, "card", "front", "default").package
    package = md.add_face(package, "card", "front", "alt").package
    package = md.add_form(package, "card", "back").package
    package = md.add_face(package, "card", "back", "default").package
    return package


def _package_with_asset() -> dict:
    package = _package_with_two_faces()
    digest = "sha256:" + hashlib.sha256(_TINY_PNG).hexdigest()
    package["files"] = [{
        "packagePath": "assets/tiny.png", "mediaType": "image/png",
        "contentDigest": digest, "dataBase64": base64.b64encode(_TINY_PNG).decode("ascii")}]
    package["assets"] = [{
        "assetId": "tiny", "packagePath": "assets/tiny.png",
        "mediaType": "image/png", "contentDigest": digest}]
    return package


class ReadStyleTests(unittest.TestCase):
    def test_reads_empty_style(self) -> None:
        style, problems = md.read_face_style(_package_with_two_faces(),
                                             "card", "front", "default")
        self.assertEqual(problems, [])
        self.assertEqual(style, {}, "空 style 读出来是空对象，不是填默认值")

    def test_missing_targets(self) -> None:
        package = _package_with_two_faces()
        for args, label in (
            (("nope", "front", "default"), "物料"),
            (("card", "nope", "default"), "形态"),
            (("card", "front", "nope"), "牌面"),
        ):
            with self.subTest(label=label):
                style, problems = md.read_face_style(package, *args)
                self.assertIsNone(style)
                self.assertTrue(problems)


class SetStyleTests(unittest.TestCase):
    def setUp(self) -> None:
        self.package = _package_with_two_faces()

    def test_sets_six_fields(self) -> None:
        result = md.set_face_style(self.package, "card", "front", "default", {
            "text": "第一行\n第二行", "color": "#AbCdEf",
            "backgroundColor": "#012345", "fontSize": 24, "shape": "ellipse"})
        self.assertTrue(result.ok, result.diagnostics)
        style = result.detail["style"]
        self.assertEqual(style["text"], "第一行\n第二行", "多行文字原样保留")
        self.assertEqual(style["color"], "#AbCdEf", "颜色大小写原样保留")
        self.assertEqual(style["fontSize"], 24)
        self.assertEqual(style["shape"], "ellipse")

    def test_empty_text_is_value_not_removal(self) -> None:
        result = md.set_face_style(self.package, "card", "front", "default",
                                   {"text": ""})
        self.assertTrue(result.ok, result.diagnostics)
        self.assertIn("text", result.detail["style"], "空串是合法文字，键要保留")
        self.assertEqual(result.detail["style"]["text"], "")

    def test_remove_is_explicit_and_keeps_others(self) -> None:
        with_style = md.set_face_style(self.package, "card", "front", "default",
                                       {"text": "x", "shape": "ellipse"})
        removed = md.set_face_style(with_style.package, "card", "front", "default",
                                    {}, ["text"])
        self.assertTrue(removed.ok, removed.diagnostics)
        self.assertNotIn("text", removed.detail["style"], "清除=删键，不写 null")
        self.assertEqual(removed.detail["style"]["shape"], "ellipse", "其他字段保留")

    def test_rejects_bad_values(self) -> None:
        cases = (
            ({"color": "red"}, "颜色缺 #"),
            ({"color": "#ABCD"}, "颜色长度"),
            ({"backgroundColor": "#GGGGGG"}, "非十六进制"),
            ({"fontSize": 0}, "字号 0"),
            ({"fontSize": -2}, "负字号"),
            ({"fontSize": 12.5}, "小数字号"),
            ({"shape": "circle"}, "非法形状"),
            ({"bogus": 1}, "未知字段"),
        )
        for patch, label in cases:
            with self.subTest(label=label):
                result = md.set_face_style(self.package, "card", "front", "default", patch)
                self.assertFalse(result.ok, f"{label} 应被拒绝")
                self.assertIsNone(result.package)

    def test_fractional_font_size_names_the_contract(self) -> None:
        result = md.set_face_style(self.package, "card", "front", "default",
                                   {"fontSize": 12.5})
        self.assertFalse(result.ok)
        self.assertIn("native-author/1.0.0", result.diagnostics[0].message)
        self.assertIn("不取整", result.diagnostics[0].message)

    def test_cannot_set_and_remove_same_key(self) -> None:
        result = md.set_face_style(self.package, "card", "front", "default",
                                   {"text": "x"}, ["text"])
        self.assertFalse(result.ok)

    def test_failure_is_atomic(self) -> None:
        before = json.dumps(self.package, sort_keys=True)
        result = md.set_face_style(self.package, "card", "front", "default",
                                   {"text": "ok", "color": "bad"})
        self.assertFalse(result.ok)
        self.assertEqual(json.dumps(self.package, sort_keys=True), before)

    def test_keeps_unknown_style_keys_and_other_faces(self) -> None:
        package = json.loads(json.dumps(self.package))
        style = package["materials"][0]["body"]["appearance"]["forms"][0]["faces"][0]["style"]
        style["x-unknown"] = "保留"
        style["shape"] = "rectangle"
        package["materials"][0]["body"]["appearance"]["forms"][0]["faces"][1]["style"] = {
            "text": "另一面"}
        result = md.set_face_style(package, "card", "front", "default",
                                   {"text": "新"})
        self.assertTrue(result.ok, result.diagnostics)
        new_style = result.detail["style"]
        self.assertEqual(new_style["x-unknown"], "保留", "未知 style 键原样保留")
        self.assertEqual(new_style["shape"], "rectangle", "未触碰字段保留")
        other = (md.find_material(result.package, "card")["body"]["appearance"]
                 ["forms"][0]["faces"][1])["style"]
        self.assertEqual(other, {"text": "另一面"}, "其他牌面不动")

    def test_keeps_body_extensions(self) -> None:
        package = json.loads(json.dumps(self.package))
        package["materials"][0]["body"]["x-author"] = "扩展"
        result = md.set_face_style(package, "card", "front", "default",
                                   {"text": "t"})
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(result.package["materials"][0]["body"]["x-author"], "扩展")


class ImageStyleTests(unittest.TestCase):
    def test_sets_declared_asset(self) -> None:
        package = _package_with_asset()
        result = md.set_face_style(package, "card", "front", "default",
                                   {"imageAssetId": "tiny"})
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(result.detail["style"]["imageAssetId"], "tiny")

    def test_rejects_undeclared_asset(self) -> None:
        result = md.set_face_style(_package_with_asset(), "card", "front", "default",
                                   {"imageAssetId": "ghost"})
        self.assertFalse(result.ok)
        self.assertIn("未声明", result.diagnostics[0].message)

    def test_rejects_undecodable_asset(self) -> None:
        package = _package_with_asset()
        # 真正破坏内容：保留 PNG 签名，改坏 IDAT 里的压缩数据（zlib 会报错）。
        # 只用"截掉最后几字节"不够 —— Qt 能容忍缺 IEND，仍会解码成功。
        broken = bytearray(_TINY_PNG)
        idat = broken.find(b"IDAT")
        self.assertGreater(idat, 0, "测试前提：这份 PNG 必须有 IDAT")
        for offset in range(idat + 8, min(idat + 16, len(broken))):
            broken[offset] ^= 0xFF
        broken = bytes(broken)
        digest = "sha256:" + hashlib.sha256(broken).hexdigest()
        package["files"][0]["dataBase64"] = base64.b64encode(broken).decode("ascii")
        package["files"][0]["contentDigest"] = digest
        package["assets"][0]["contentDigest"] = digest
        result = md.set_face_style(package, "card", "front", "default",
                                   {"imageAssetId": "tiny"})
        self.assertFalse(result.ok, "签名对但内容坏的图必须被真实解码拒绝")

    def test_clearing_reference_keeps_asset(self) -> None:
        package = _package_with_asset()
        with_image = md.set_face_style(package, "card", "front", "default",
                                       {"imageAssetId": "tiny"})
        cleared = md.set_face_style(with_image.package, "card", "front", "default",
                                    {}, ["imageAssetId"])
        self.assertTrue(cleared.ok, cleared.diagnostics)
        self.assertNotIn("imageAssetId", cleared.detail["style"])
        self.assertEqual(len(cleared.package["assets"]), 1, "清除引用不删素材")
        self.assertEqual(len(cleared.package["files"]), 1)
        self.assertEqual(
            hashlib.sha256(md.image_bytes_of(cleared.package, "tiny")).hexdigest(),
            hashlib.sha256(_TINY_PNG).hexdigest(), "素材原字节不变")

    def test_two_faces_can_share_one_asset(self) -> None:
        package = _package_with_asset()
        first = md.set_face_style(package, "card", "front", "default",
                                  {"imageAssetId": "tiny"})
        second = md.set_face_style(first.package, "card", "front", "alt",
                                   {"imageAssetId": "tiny"})
        cleared = md.set_face_style(second.package, "card", "front", "alt",
                                    {}, ["imageAssetId"])
        self.assertTrue(cleared.ok, cleared.diagnostics)
        remaining = md.read_face_style(cleared.package, "card", "front", "default")[0]
        self.assertEqual(remaining.get("imageAssetId"), "tiny",
                         "清除一面不影响另一面的引用")


class FaceSelectionTests(unittest.TestCase):
    """C347 `QA-N2A-FACE-SELECTION01`：重绘不得把选中目标回退到首项。"""

    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        from PySide6.QtWidgets import QInputDialog, QMessageBox
        self.answers: list[tuple[str, bool]] = []
        self.original = {"text": QInputDialog.getText,
                         "question": QMessageBox.question}
        QInputDialog.getText = staticmethod(
            lambda *a, **k: self.answers.pop(0) if self.answers else ("", False))
        # **必须脚本化模态确认**：否则关闭窗口时的"有未保存修改"会真弹 QMessageBox 卡死
        QMessageBox.question = staticmethod(
            lambda *a, **k: QMessageBox.StandardButton.No)
        from native_author.material_window import MaterialWindow
        self.window = MaterialWindow()
        self.window.applied = _package_with_two_faces()
        self.window.current_material_id = "card"
        self.window._refresh_all()

    def tearDown(self) -> None:
        from PySide6.QtWidgets import QInputDialog, QMessageBox
        self.window._unsaved_changes = False
        self.window._discard_confirmed = True
        self.window.close()
        QInputDialog.getText = self.original["text"]
        QMessageBox.question = self.original["question"]

    def test_add_form_selects_new_form(self) -> None:
        self.answers.append(("extra_form", True))
        self.window.add_form_dialog()
        self.assertEqual(self.window.form_combo.currentText(), "extra_form")

    def test_add_face_selects_new_face(self) -> None:
        self.answers.append(("front2", True))
        self.window.add_form_dialog()
        self.window._refresh_face_combo()
        self.answers.append(("deep", True))
        self.window.add_face_dialog()
        self.assertEqual(self.window.form_combo.currentText(), "front2")
        self.assertEqual(self.window.face_combo.currentText(), "deep")

    def test_redraw_keeps_target(self) -> None:
        """重绘（应用/保存后都会发生）必须保住 extra_form / extra_face。"""
        self.answers.extend([("extra_form", True), ("extra_face", True)])
        self.window.add_form_dialog()
        self.window.add_face_dialog()
        before = (self.window.form_combo.currentText(),
                  self.window.face_combo.currentText())
        self.window._refresh_detail()
        after = (self.window.form_combo.currentText(),
                 self.window.face_combo.currentText())
        self.assertEqual(before, after, "重绘后目标必须保持，不能回退首项")
        self.window._refresh_detail_keeping_draft()
        self.assertEqual((self.window.form_combo.currentText(),
                          self.window.face_combo.currentText()), before)

    def test_second_continuous_edit_keeps_target(self) -> None:
        """连续第二次编辑仍是同一目标（C347 的具体要求）。"""
        self.answers.extend([("v4_form", True), ("v4_face", True)])
        self.window.add_form_dialog()
        self.window.add_face_dialog()
        target = (self.window.form_combo.currentText(),
                  self.window.face_combo.currentText())
        self.window.face_text_edit.setPlainText("第一次")
        self.assertTrue(self.window.apply_face_style(), self.window.status_label.text())
        self.assertEqual((self.window.form_combo.currentText(),
                          self.window.face_combo.currentText()), target)
        self.window.face_text_edit.setPlainText("第二次")
        self.assertTrue(self.window.apply_face_style(), self.window.status_label.text())
        self.assertEqual((self.window.form_combo.currentText(),
                          self.window.face_combo.currentText()), target)
        style = (md.find_material(self.window.applied, "card")["body"]["appearance"]
                 ["forms"][-1]["faces"][-1])["style"]
        self.assertEqual(style["text"], "第二次")

    def test_text_draft_counts_as_pending(self) -> None:
        self.window.face_text_edit.setPlainText("草稿")
        self.assertTrue(self.window.pending_state()["unapplied"],
                        "牌面文字草稿也算未应用输入")

    def test_apply_style_updates_only_target(self) -> None:
        self.window.select_face("front", "alt")
        self.window.face_text_edit.setPlainText("只改 alt")
        self.assertTrue(self.window.apply_face_style())
        default_style, _ = md.read_face_style(self.window.applied, "card", "front", "default")
        alt_style, _ = md.read_face_style(self.window.applied, "card", "front", "alt")
        self.assertEqual(alt_style.get("text"), "只改 alt")
        self.assertNotIn("text", default_style or {}, "另一面不受影响")

    def test_font_size_fraction_rejected_in_window(self) -> None:
        self.window.face_font_size_edit.setText("12.5")
        self.window.face_text_edit.setPlainText("x")
        self.assertFalse(self.window.apply_face_style())
        self.assertIn("native-author/1.0.0", self.window.status_label.text())


if __name__ == "__main__":
    unittest.main()
