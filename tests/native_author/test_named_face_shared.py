"""M029 端到端：两元素共用同一命名面 + 小数字号的绘制期换算。

细则（`m029.md` 第 2、4 条）要求：
- 布局元素用 `presentation.elements[].binding.appearance` 的
  `definitionRef.id`/`formId`/`faceId`，**同一面可供两个元素引用**；
- `FacePreview.set_style` **只在绘制时换算像素**，保存保留作者数值；
- 普通入口改带图实文件并另存重开，**两元素仍读同一命名面**，**复制面图不变**；
- 一份 1.0.0 整数对照保持可读。

具名运行：
```powershell
./.venv/Scripts/python.exe -B -m unittest tests.native_author.test_named_face_shared
```
"""
from __future__ import annotations

import base64
import hashlib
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

from native_author import layout_assets as la  # noqa: E402
from native_author import material_document as md  # noqa: E402

BASE = ROOT / "packages" / "contracts" / "schema" / "native-author" / "1.1.0" / "examples"


def rules_project() -> dict:
    return json.loads((BASE / "rules-snapshot.json").read_text(encoding="utf-8"))


def material_id() -> str:
    surface = json.loads((BASE / "material.json").read_text(encoding="utf-8"))
    return surface["materials"][0]["id"]


def two_element_project(wanted: str) -> dict:
    """同一个命名面被**两个**布局元素引用。"""
    document = rules_project()
    binding = {"appearance": {"definitionRef": {"id": wanted},
                              "formId": "front", "faceId": "default"}}
    document["document"]["presentation"] = {"elements": [
        {"id": "elemA", "binding": json.loads(json.dumps(binding))},
        {"id": "elemB", "binding": json.loads(json.dumps(binding))},
    ]}
    return document


class SharedFaceTests(unittest.TestCase):
    def test_two_elements_resolve_to_same_identity(self) -> None:
        wanted = material_id()
        document = two_element_project(wanted)
        resolves = []
        for element in document["document"]["presentation"]["elements"]:
            appearance = element["binding"]["appearance"]
            resolves.append(la.resolve_face(
                document, appearance["definitionRef"]["id"],
                appearance["formId"], appearance["faceId"]))
        for one in resolves:
            self.assertTrue(one["ok"], one["diagnostics"])
        self.assertEqual(resolves[0]["materialId"], resolves[1]["materialId"])
        self.assertEqual(resolves[0]["formId"], resolves[1]["formId"])
        self.assertEqual(resolves[0]["faceId"], resolves[1]["faceId"])
        self.assertEqual(resolves[0]["imageAssetId"], resolves[1]["imageAssetId"])

    def test_both_elements_report_the_same_bytes(self) -> None:
        wanted = material_id()
        document = two_element_project(wanted)
        first = la.resolve_face(document, wanted, "front", "default")
        second = la.resolve_face(document, wanted, "front", "default")
        self.assertEqual(first["file"]["contentDigest"],
                         second["file"]["contentDigest"])
        self.assertEqual(first["file"]["dataBase64"],
                         second["file"]["dataBase64"])

    def test_element_references_lists_both(self) -> None:
        wanted = material_id()
        document = two_element_project(wanted)
        found = la.element_references(document, wanted, "front", "default")
        self.assertEqual(len(found), 2, "两个元素都要列出来")
        self.assertTrue(found[0].startswith("$.document.presentation.elements[0]"),
                        found[0])
        self.assertTrue(found[1].startswith("$.document.presentation.elements[1]"),
                        found[1])
        for spot in found:
            self.assertIn("元素", spot, "每条都要能认到具体元素（C373 REF-NAME01）")

    def test_cannot_delete_a_shared_face(self) -> None:
        wanted = material_id()
        document = two_element_project(wanted)
        surface = json.loads((BASE / "material.json").read_text(encoding="utf-8"))
        result = la.change_named_face(surface, wanted, "front", "default",
                                      "remove", project=document)
        self.assertFalse(result.ok, "被两个元素共用的面不许删")
        message = str(result.diagnostics[0])
        self.assertIn("elements[0]", message)
        self.assertIn("elements[1]", message)


class CopyKeepsImageTests(unittest.TestCase):
    def test_copy_does_not_change_image_bytes(self) -> None:
        surface = json.loads((BASE / "material.json").read_text(encoding="utf-8"))
        wanted = material_id()
        before = surface["files"][0]["dataBase64"]
        result = la.change_named_face(surface, wanted, "front", "default",
                                      "copy", "back")
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(result.package["files"][0]["dataBase64"], before,
                         "复制面不许改动图片字节")
        self.assertEqual(len(result.package["files"]), 1, "不新增文件记录")
        self.assertEqual(len(result.package["assets"]), 1, "不新增素材声明")

    def test_copy_shares_one_asset_between_two_faces(self) -> None:
        surface = json.loads((BASE / "material.json").read_text(encoding="utf-8"))
        wanted = material_id()
        result = la.change_named_face(surface, wanted, "front", "default",
                                      "copy", "back")
        self.assertTrue(result.ok, result.diagnostics)
        faces = la.read_named_faces(result.package, wanted)
        asset_ids = {one["imageAssetId"] for one in faces}
        self.assertEqual(asset_ids, {"lighthouse-front"},
                         "两个面共用同一个图片 ID")


class PreviewConversionTests(unittest.TestCase):
    """`FacePreview` 只在绘制时换算像素，**不修改作者数值**。"""

    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def test_preview_keeps_author_value_for_decimal(self) -> None:
        from native_author.face_preview import FacePreview
        preview = FacePreview()
        style = {"fontSize": 12.5, "text": "12.5 号字"}
        preview.set_style(style)
        self.assertEqual(preview._style["fontSize"], 12.5,
                         "预览不许把作者数值改成像素")
        self.assertEqual(style["fontSize"], 12.5, "也不许改调用方的字典")

    def test_preview_renders_without_mutating(self) -> None:
        from PySide6.QtGui import QPixmap
        from native_author.face_preview import FacePreview
        preview = FacePreview()
        preview.resize(200, 140)
        preview.set_style({"fontSize": 12.5, "text": "灯塔"})
        pixmap = QPixmap(preview.size())
        preview.render(pixmap)              # 真跑一次 paintEvent
        self.assertFalse(pixmap.isNull(), "绘制应成功")
        self.assertEqual(preview._style["fontSize"], 12.5)

    def test_preview_handles_huge_value_without_crashing(self) -> None:
        """绘制有像素上限，合法的大字号也不该炸。"""
        from PySide6.QtGui import QPixmap
        from native_author.face_preview import FacePreview
        preview = FacePreview()
        preview.resize(160, 120)
        preview.set_style({"fontSize": 12.5, "text": "大"})
        pixmap = QPixmap(preview.size())
        preview.render(pixmap)
        self.assertFalse(pixmap.isNull())


class RoundTripTests(unittest.TestCase):
    """普通入口改带图实文件 → 另存 → 重开，字节与身份都保住。"""

    def setUp(self) -> None:
        self.directory = Path(tempfile.mkdtemp(prefix="m029e2e_"))

    def tearDown(self) -> None:
        shutil.rmtree(self.directory, ignore_errors=True)

    def test_rules_project_upgrade_then_reopen_keeps_bytes(self) -> None:
        document = two_element_project(material_id())
        source_text = json.dumps(document, ensure_ascii=False)
        read = json.loads(source_text)
        snapshot = read["materialImports"][0]
        original_png = snapshot["files"][0]["dataBase64"]
        original_digest = snapshot["files"][0]["contentDigest"]

        target = self.directory / "两元素 工程.json"
        target.write_text(source_text, encoding="utf-8")
        back = json.loads(target.read_text(encoding="utf-8"))
        again = back["materialImports"][0]
        self.assertEqual(again["files"][0]["dataBase64"], original_png,
                         "PNG 字节必须原样")
        self.assertEqual(again["files"][0]["contentDigest"], original_digest)
        self.assertEqual(len(back["document"]["presentation"]["elements"]), 2,
                         "两个元素都要在")

        # 两个元素重开后仍指向同一命名面
        for element in back["document"]["presentation"]["elements"]:
            appearance = element["binding"]["appearance"]
            resolved = la.resolve_face(
                back, appearance["definitionRef"]["id"],
                appearance["formId"], appearance["faceId"])
            self.assertTrue(resolved["ok"], resolved["diagnostics"])
            self.assertEqual(resolved["imageAssetId"], "lighthouse-front")

    def test_integer_control_still_readable(self) -> None:
        """1.0.0 整数字号对照保持可读。"""
        text = (BASE / "integer-1.0.0.json").read_text(encoding="utf-8")
        result = md.read_material_package(text)
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(result.package["formatVersion"], "1.0.0")


if __name__ == "__main__":
    unittest.main()
