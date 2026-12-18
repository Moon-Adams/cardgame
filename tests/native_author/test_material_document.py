"""N2a 物料文件模型的自动化测试（离屏，无需真实窗口）。

覆盖计划要求的关键门：
- 读取：重复键、非有限值、分数、超界整数、非法路径、宽松 base64、坏图、未知顶层键；
- 身份：内容摘要必须等于正式 `validate.py` 的 `identity()`；
- 图片：**真实解码**才入库，原字节与 SHA 一致，坏图拒绝且不改旧模型；
- 保存：验证失败/写盘失败都保旧文件；成功后可重开；
- 编辑：整数严格（拒 bool/空/小数/超界）、只读类型不可写、重复 ID 拒绝；
- 保留：未知 body 字段、null、缺键原样。

运行：.venv/Scripts/python.exe -B -m unittest discover -s tests/native_author -t .
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "python"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from native_author import material_document as md  # noqa: E402

LIGHTHOUSE = ROOT / "reports/codex/workflow/20261206-n1-review/lighthouse.png"
BROKEN = ROOT / "reports/deepseek/native-n1/samples/asset-hero-front.png"
N1_SAMPLE = ROOT / "reports/deepseek/native-n1/samples/material-package.candidate.json"


def _package_with_image() -> dict:
    """建一个含真实灯塔图片的最小物料包。"""
    package = md.empty_material_package("test-pack")
    result = md.import_image(package, "lh", str(LIGHTHOUSE))
    assert result.ok, result.diagnostics
    return result.package


class ReadTests(unittest.TestCase):
    def test_rules_file_explains_which_file_to_pick(self):
        for version in ("1.0.0", "1.1.0"):
            result = md.read_material_package(json.dumps(dict(
                format="cardgame-rules-project", formatVersion=version, document={})))
            self.assertFalse(result.ok)
            self.assertEqual(result.diagnostics[0].path, "$.format")
            self.assertIn("规则工程", result.diagnostics[0].message)
            self.assertIn("物料包", result.diagnostics[0].message)

    def test_reads_published_n1_sample(self) -> None:
        result = md.read_material_package(N1_SAMPLE.read_text(encoding="utf-8"))
        self.assertTrue(result.ok, [str(one) for one in result.diagnostics])
        self.assertEqual(result.package["packageId"], "deck-core")

    def test_rejects_duplicate_json_key(self) -> None:
        text = '{"format": "cardgame-material-package", "formatVersion": "1.0.0",' \
               ' "packageId": "a", "packageId": "b", "revision": 0,' \
               ' "materials": [], "assets": [], "files": [],' \
               ' "dependencies": {"methods": [], "markers": [], "events": [], "definitions": []}}'
        result = md.read_material_package(text)
        self.assertFalse(result.ok)
        self.assertIn("duplicate JSON key", str(result.diagnostics[0]))

    def test_rejects_fractional_number(self) -> None:
        text = N1_SAMPLE.read_text(encoding="utf-8").replace('"default": 3', '"default": 3.0')
        result = md.read_material_package(text)
        self.assertFalse(result.ok, "1.0/3.0 这类小数必须拒绝，不能静默转整数")

    def test_rejects_unsafe_path(self) -> None:
        package = _package_with_image()
        bad = json.loads(json.dumps(package))
        bad["files"][0]["packagePath"] = "../escape.png"
        bad["assets"][0]["packagePath"] = "../escape.png"
        result = md.read_material_package(json.dumps(bad))
        self.assertFalse(result.ok)

    def test_rejects_lenient_base64(self) -> None:
        package = _package_with_image()
        bad = json.loads(json.dumps(package))
        bad["files"][0]["dataBase64"] = bad["files"][0]["dataBase64"] + "!!!!"
        result = md.read_material_package(json.dumps(bad))
        self.assertFalse(result.ok)

    def test_rejects_digest_mismatch(self) -> None:
        package = _package_with_image()
        bad = json.loads(json.dumps(package))
        bad["files"][0]["contentDigest"] = "sha256:" + "0" * 64
        result = md.read_material_package(json.dumps(bad))
        self.assertFalse(result.ok)

    def test_rejects_unknown_top_level_key(self) -> None:
        package = _package_with_image()
        bad = json.loads(json.dumps(package))
        bad["surprise"] = 1
        result = md.read_material_package(json.dumps(bad))
        self.assertFalse(result.ok)

    def test_keeps_unknown_body_field_and_null(self) -> None:
        package = _package_with_image()
        package["materials"].append({
            "id": "card", "kind": "material",
            "body": {"x-note": "保留", "cardAttributes": {
                "cost": {"type": "integer", "default": 1},
                "home": {"type": "ref", "refKind": "location",
                         "nullable": True, "default": None}}},
        })
        result = md.read_material_package(json.dumps(package))
        self.assertTrue(result.ok, [str(one) for one in result.diagnostics])
        body = result.package["materials"][0]["body"]
        self.assertEqual(body["x-note"], "保留")
        self.assertIsNone(body["cardAttributes"]["home"]["default"])
        self.assertTrue(body["cardAttributes"]["home"]["nullable"])


class IdentityTests(unittest.TestCase):
    def test_matches_official_contract(self) -> None:
        package = _package_with_image()
        self.assertEqual(md.identity_of(package), md.contract().identity(package))

    def test_changes_with_file_digest(self) -> None:
        package = _package_with_image()
        before = md.identity_of(package)
        other = json.loads(json.dumps(package))
        other["files"][0]["contentDigest"] = "sha256:" + "1" * 64
        other["assets"][0]["contentDigest"] = "sha256:" + "1" * 64
        self.assertNotEqual(before, md.identity_of(other))


class ImageTests(unittest.TestCase):
    def test_import_keeps_original_bytes(self) -> None:
        package = _package_with_image()
        stored = md.image_bytes_of(package, "lh")
        self.assertEqual(hashlib.sha256(stored).hexdigest(),
                         hashlib.sha256(LIGHTHOUSE.read_bytes()).hexdigest())

    def test_broken_image_rejected_by_real_decoder(self) -> None:
        package = md.empty_material_package("p")
        result = md.import_image(package, "bad", str(BROKEN))
        self.assertFalse(result.ok)
        self.assertIn("无法解码", result.diagnostics[0].message)
        self.assertEqual(len(package["assets"]), 0, "失败不得污染旧模型")
        self.assertEqual(len(package["files"]), 0)

    def test_rejects_duplicate_asset_id(self) -> None:
        package = _package_with_image()
        result = md.import_image(package, "lh", str(LIGHTHOUSE))
        self.assertFalse(result.ok)
        self.assertIn("已存在", result.diagnostics[0].message)


class IntegerEditTests(unittest.TestCase):
    def setUp(self) -> None:
        self.package = _package_with_image()
        self.package["materials"].append({
            "id": "card", "kind": "material",
            "body": {"cardAttributes": {
                "cost": {"type": "integer", "default": 3},
                "home": {"type": "ref", "refKind": "location",
                         "nullable": True, "default": None}}},
        })

    def test_sets_integer(self) -> None:
        result = md.set_integer_default(self.package, "card", "cost", "7")
        self.assertTrue(result.ok)
        self.assertEqual(result.package["materials"][0]
                         ["body"]["cardAttributes"]["cost"]["default"], 7)

    def test_rejects_non_integer_inputs(self) -> None:
        for text in ("true", "false", "", "1.5", "abc", "1e3", "  "):
            with self.subTest(text=text):
                result = md.set_integer_default(self.package, "card", "cost", text)
                self.assertFalse(result.ok, f"{text!r} 应被拒绝")

    def test_rejects_out_of_range(self) -> None:
        result = md.set_integer_default(self.package, "card", "cost", "9007199254740992")
        self.assertFalse(result.ok)

    def test_refuses_readonly_type(self) -> None:
        result = md.set_integer_default(self.package, "card", "home", "1")
        self.assertFalse(result.ok)
        self.assertIn("不是整数字段", result.diagnostics[0].message)

    def test_readonly_listing(self) -> None:
        self.assertEqual(md.integer_fields(self.package, "card"), ["cost"])
        self.assertEqual([name for name, _ in md.readonly_fields(self.package, "card")],
                         ["home"])

    def test_duplicate_material_id(self) -> None:
        result = md.add_card_material(self.package, "card")
        self.assertFalse(result.ok)
        self.assertIn("已存在", result.diagnostics[0].message)


class AddIntegerFieldTests(unittest.TestCase):
    """QA-N2A-FIELD01：新增整数字段必须有独立入口，且严格/原子。"""

    def setUp(self) -> None:
        package = md.empty_material_package("add-field")
        added = md.add_card_material(package, "card")
        assert added.ok, added.diagnostics
        self.package = added.package

    def test_adds_integer_field(self) -> None:
        result = md.add_integer_field(self.package, "card", "cost", "3")
        self.assertTrue(result.ok, result.diagnostics)
        attributes = result.package["materials"][0]["body"]["cardAttributes"]
        self.assertEqual(attributes["cost"], {"type": "integer", "default": 3})
        self.assertEqual(md.integer_fields(result.package, "card"), ["cost"])

    def test_rejects_duplicate_field(self) -> None:
        first = md.add_integer_field(self.package, "card", "cost", "1")
        self.assertTrue(first.ok)
        again = md.add_integer_field(first.package, "card", "cost", "2")
        self.assertFalse(again.ok)
        self.assertIn("已存在", again.diagnostics[0].message)

    def test_rejects_bad_names(self) -> None:
        for name in ("", "  ", "1abc", "a b", "a-b", "字段"):
            with self.subTest(name=name):
                result = md.add_integer_field(self.package, "card", name, "1")
                self.assertFalse(result.ok, f"{name!r} 应被拒绝")

    def test_rejects_non_integer_default(self) -> None:
        for text in ("true", "", "1.5", "abc", "1e3", "9007199254740992"):
            with self.subTest(text=text):
                result = md.add_integer_field(self.package, "card", "cost", text)
                self.assertFalse(result.ok, f"{text!r} 应被拒绝")

    def test_failure_is_atomic_and_keeps_other_fields(self) -> None:
        first = md.add_integer_field(self.package, "card", "hp", "5")
        self.assertTrue(first.ok)
        failed = md.add_integer_field(first.package, "card", "hp", "9")
        self.assertFalse(failed.ok)
        # 旧模型未被改动
        attributes = first.package["materials"][0]["body"]["cardAttributes"]
        self.assertEqual(attributes["hp"]["default"], 5)
        self.assertEqual(failed.package, None)

    def test_does_not_touch_other_declarations(self) -> None:
        package = json.loads(json.dumps(self.package))
        package["materials"][0]["body"]["cardAttributes"]["home"] = {
            "type": "ref", "refKind": "location", "nullable": True, "default": None}
        result = md.add_integer_field(package, "card", "cost", "2")
        self.assertTrue(result.ok)
        attributes = result.package["materials"][0]["body"]["cardAttributes"]
        self.assertEqual(attributes["home"],
                         {"type": "ref", "refKind": "location",
                          "nullable": True, "default": None})

    def test_rejects_missing_material(self) -> None:
        result = md.add_integer_field(self.package, "nope", "cost", "1")
        self.assertFalse(result.ok)


class FaceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.package = _package_with_image()
        added = md.add_card_material(self.package, "card")
        assert added.ok
        self.package = added.package

    def test_forms_and_faces_unique(self) -> None:
        first = md.add_form(self.package, "card", "front")
        self.assertTrue(first.ok)
        again = md.add_form(first.package, "card", "front")
        self.assertFalse(again.ok)
        face = md.add_face(first.package, "card", "front", "default")
        self.assertTrue(face.ok)
        duplicate = md.add_face(face.package, "card", "front", "default")
        self.assertFalse(duplicate.ok)

    def test_bind_requires_declared_asset(self) -> None:
        with_form = md.add_form(self.package, "card", "front")
        with_face = md.add_face(with_form.package, "card", "front", "default")
        missing = md.bind_face_image(with_face.package, "card", "front", "default", "nope")
        self.assertFalse(missing.ok)
        good = md.bind_face_image(with_face.package, "card", "front", "default", "lh")
        self.assertTrue(good.ok)
        forms = good.package["materials"][0]["body"]["appearance"]["forms"]
        self.assertEqual(forms[0]["faces"][0]["style"]["imageAssetId"], "lh")


class SaveTests(unittest.TestCase):
    def test_roundtrip_chinese_path(self) -> None:
        package = _package_with_image()
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        target = directory / "中文 目录" / "物料 工程.json"
        target.parent.mkdir(parents=True, exist_ok=True)
        saved = md.save_material_package(package, target)
        self.assertTrue(saved.ok, saved.diagnostics)
        reopened = md.read_material_package(target.read_text(encoding="utf-8"))
        self.assertTrue(reopened.ok)
        self.assertEqual(hashlib.sha256(md.image_bytes_of(reopened.package, "lh")).hexdigest(),
                         hashlib.sha256(LIGHTHOUSE.read_bytes()).hexdigest())

    def test_write_failure_keeps_old_file(self) -> None:
        package = _package_with_image()
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        target = directory / "keep.json"
        self.assertTrue(md.save_material_package(package, target).ok)
        before = target.read_bytes()
        failed = md.save_material_package(package, target,
                                          writer=lambda path, text: (False, "模拟失败"))
        self.assertFalse(failed.ok)
        self.assertEqual(target.read_bytes(), before)

    def test_invalid_model_not_written(self) -> None:
        package = _package_with_image()
        package["files"][0]["contentDigest"] = "sha256:" + "2" * 64
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        target = directory / "never.json"
        result = md.save_material_package(package, target)
        self.assertFalse(result.ok)
        self.assertFalse(target.exists(), "校验失败不得创建文件")

    def test_write_does_not_add_trailing_garbage(self) -> None:
        package = _package_with_image()
        text = md.write_material_package(package)
        self.assertTrue(text.endswith("\n"))
        self.assertEqual(json.loads(text)["packageId"], package["packageId"])


if __name__ == "__main__":
    unittest.main()
