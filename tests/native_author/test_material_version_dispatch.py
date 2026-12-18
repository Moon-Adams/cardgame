"""M029 第 1 项后半：物料包读写与摘要按 `formatVersion` 分派。

契约依据：`native-author/1.1.0/README.md`「文件与版本选择」「字号和摘要」，
以及已发布校验器 `1.1.0/validate.py` 与对照值 `1.1.0/examples/vectors.json`。

要点：
- `1.1.0` 按**十进制词法**读，校验用**已发布**的 1.1.0 校验器，再转成可无损往返的值；
- `1.0.0` 一行不改：仍拒小数、仍用原摘要算法、原样例原 SHA。
"""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "python"))

from native_author import decimal_numbers as dn  # noqa: E402
from native_author import material_document as md  # noqa: E402
from native_author import rules_document as rd  # noqa: E402

BASE = ROOT / "packages" / "contracts" / "schema" / "native-author" / "1.1.0" / "examples"


def vectors() -> dict:
    return json.loads((BASE / "vectors.json").read_text(encoding="utf-8"))


def raw(name: str) -> str:
    return (BASE / name).read_text(encoding="utf-8")


class NewVersionReadTests(unittest.TestCase):
    def test_reads_decimal_font_size(self) -> None:
        result = md.read_material_package(raw("material.json"))
        self.assertTrue(result.ok, result.diagnostics)
        style = (result.package["materials"][0]["body"]["appearance"]
                 ["forms"][0]["faces"][0]["style"])
        self.assertEqual(style["fontSize"], 12.5)
        self.assertIsInstance(style["fontSize"], float,
                              "内存里应是可无损往返的 JSON 值")

    def test_digest_matches_published_vector(self) -> None:
        result = md.read_material_package(raw("material.json"))
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(md.identity_of(result.package),
                         vectors()["materialContentDigest"])

    def test_spellings_share_one_digest(self) -> None:
        expected = vectors()["materialContentDigest"]
        for spelling in vectors()["validSpellings"]:
            text = raw("material.json").replace("12.5", spelling, 1)
            result = md.read_material_package(text)
            self.assertTrue(result.ok, (spelling, result.diagnostics))
            self.assertEqual(md.identity_of(result.package), expected, spelling)

    def test_cannot_round_trip_rejected_with_field(self) -> None:
        text = raw("material.json").replace("12.5", "0.10000000000000001", 1)
        result = md.read_material_package(text)
        self.assertFalse(result.ok)
        self.assertIn("style.fontSize", str(result.diagnostics[0]))

    def test_zero_font_size_rejected(self) -> None:
        text = raw("material.json").replace("12.5", "0", 1)
        self.assertFalse(md.read_material_package(text).ok)

    def test_decimal_outside_font_size_rejected(self) -> None:
        text = raw("material.json").replace(
            '"cost": {"default": 3, "type": "integer"}',
            '"cost": {"default": 1.0, "type": "integer"}', 1)
        if text == raw("material.json"):
            self.skipTest("样例里没有预期的 cost 写法")
        self.assertFalse(md.read_material_package(text).ok)


class NewVersionSaveTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = Path(tempfile.mkdtemp(prefix="m029_"))

    def tearDown(self) -> None:
        shutil.rmtree(self.directory, ignore_errors=True)

    def test_save_round_trip_keeps_digest_and_bytes(self) -> None:
        result = md.read_material_package(raw("material.json"))
        self.assertTrue(result.ok, result.diagnostics)
        target = self.directory / "写回 物料.json"
        saved = md.save_material_package(result.package, target)
        self.assertTrue(saved.ok, saved.diagnostics)
        text = target.read_text(encoding="utf-8")
        self.assertIn("12.5", text)
        back = md.read_material_package(text)
        self.assertTrue(back.ok, back.diagnostics)
        self.assertEqual(md.identity_of(back.package),
                         vectors()["materialContentDigest"])

    def test_save_rejects_bad_font_size(self) -> None:
        result = md.read_material_package(raw("material.json"))
        self.assertTrue(result.ok, result.diagnostics)
        broken = json.loads(json.dumps(result.package))
        (broken["materials"][0]["body"]["appearance"]["forms"][0]["faces"][0]
         ["style"])["fontSize"] = 0
        target = self.directory / "坏.fontSize.json"
        saved = md.save_material_package(broken, target)
        self.assertFalse(saved.ok)
        self.assertFalse(target.exists(), "校验不过不许写盘")


class IntegerControlTests(unittest.TestCase):
    """1.0.0 的整数字号路径必须一行不改。"""

    def test_integer_control_reads_and_keeps_digest(self) -> None:
        result = md.read_material_package(raw("integer-1.0.0.json"))
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(md.identity_of(result.package),
                         vectors()["integerControlContentDigest"])

    def test_1_0_0_still_rejects_decimal(self) -> None:
        text = raw("material.json").replace('"1.1.0"', '"1.0.0"', 1)
        result = md.read_material_package(text)
        self.assertFalse(result.ok, "1.0.0 声明下 12.5 必须照旧被拒")
        self.assertIn("不接受小数", str(result.diagnostics[0]))

    def test_1_0_0_same_image_integer_12_digest(self) -> None:
        """同一张图只改字号为 12 的 1.1.0 摘要也要对（新算法）。"""
        result = md.read_material_package(raw("material.json"))
        self.assertTrue(result.ok, result.diagnostics)
        package = json.loads(json.dumps(result.package))

        def walk(node):
            if isinstance(node, dict):
                if "fontSize" in node:
                    node["fontSize"] = 12
                for one in node.values():
                    walk(one)
            elif isinstance(node, list):
                for one in node:
                    walk(one)

        walk(package)
        self.assertEqual(md.identity_of(package),
                         vectors()["sameImageWithInteger12ContentDigest"])


class DispatchTests(unittest.TestCase):
    def test_only_new_version_takes_new_path(self) -> None:
        self.assertEqual(md.NEW_FORMAT_VERSION, "1.1.0")
        result = md.read_material_package(raw("integer-1.0.0.json"))
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(result.package["formatVersion"], "1.0.0",
                         "整数对照仍是 1.0.0，不走新路径")

    def test_snapshot_digest_matches_vector(self) -> None:
        """规则工程里快照的摘要同样按 1.1.0 规则，可被 C 逐项核对。"""
        document = dn.read_json(raw("rules-snapshot.json"))
        slot = document["materialImports"][0]
        payload = {key: slot[key]
                   for key in ("materials", "assets", "files", "dependencies")}
        self.assertEqual(dn.material_content_digest(payload),
                         vectors()["snapshotContentDigest"])


class DispatchRegressionTests(unittest.TestCase):
    """C372 `QA-M029-KIND01` / `DOC01` / `SNAPSHOT01` 的三处返修。"""

    def setUp(self) -> None:
        self.directory = Path(tempfile.mkdtemp(prefix="m029fix_"))

    def tearDown(self) -> None:
        shutil.rmtree(self.directory, ignore_errors=True)

    # ── KIND01：两种 1.1.0 文件不得在错误窗口打开 ──────────────────────
    def test_rules_window_refuses_material_package(self) -> None:
        result = rd.read_rules_project(raw("material.json"))
        self.assertFalse(result.ok, "规则窗口不许打开物料包")
        self.assertIn("cardgame-rules-project", str(result.diagnostics[0]))

    def test_material_window_refuses_rules_project(self) -> None:
        result = md.read_material_package(raw("rules-inline.json"))
        self.assertFalse(result.ok, "物料窗口不许打开规则工程")
        self.assertIn("cardgame-material-package", str(result.diagnostics[0]))

    def test_correct_directions_still_read(self) -> None:
        self.assertTrue(md.read_material_package(raw("material.json")).ok)
        self.assertTrue(rd.read_rules_project(raw("rules-inline.json")).ok)

    def test_wrong_kind_save_keeps_disk(self) -> None:
        """把**物料包内容**交给规则保存入口：必须拒且保目标原字节。"""
        target = self.directory / "target.json"
        sentinel = '{"format": "cardgame-material-package", "keep": true}'
        target.write_text(sentinel, encoding="utf-8")
        package = json.loads(raw("material.json"))
        saved = rd.save_rules_project(package, target)
        self.assertFalse(saved.ok, "物料包不许经规则保存入口写入")
        self.assertEqual(target.read_text(encoding="utf-8"), sentinel,
                         "失败时目标原字节不变")

    # ── DOC01：1.1.0 也要跑内层作者校验 ────────────────────────────────
    def test_inner_bogus_version_rejected(self) -> None:
        project = json.loads(raw("rules-inline.json"))
        project["document"]["schemaVersion"] = "bogus"
        result = rd.read_rules_project(json.dumps(project, ensure_ascii=False))
        self.assertFalse(result.ok, "内层作者版本不合法必须拒")

    def test_inner_bad_flows_rejected(self) -> None:
        project = json.loads(raw("rules-inline.json"))
        project["document"]["flows"] = "bad"
        result = rd.read_rules_project(json.dumps(project, ensure_ascii=False))
        self.assertFalse(result.ok, "flows 不是数组必须拒")
        self.assertIn("flows", str(result.diagnostics[0]))

    # ── SNAPSHOT01：同版导入按 1.1.0 校验 ──────────────────────────────
    def test_same_version_snapshot_import_keeps_decimal_and_digest(self) -> None:
        project = rd.read_rules_project(raw("rules-inline.json"))
        self.assertTrue(project.ok, project.diagnostics)
        empty = dict(project.package)
        empty["materialImports"] = []
        outcome = rd.import_material_snapshot(empty, raw("material.json"))
        self.assertEqual(outcome.status, "imported", outcome.diagnostics)
        self.assertEqual(outcome.snapshot["contentDigest"],
                         vectors()["snapshotContentDigest"],
                         "摘要必须是冻结值")
        style = (outcome.snapshot["materials"][0]["body"]["appearance"]
                 ["forms"][0]["faces"][0]["style"])
        self.assertEqual(float(style["fontSize"]), 12.5, "字号 12.5 必须保留")


class RulesProjectDispatchTests(unittest.TestCase):
    """规则工程的 1.1.0 读写分派（M029 第 1 项后半，`rules_document`）。"""

    def setUp(self) -> None:
        self.directory = Path(tempfile.mkdtemp(prefix="m029rules_"))

    def tearDown(self) -> None:
        shutil.rmtree(self.directory, ignore_errors=True)

    def test_rules_snapshot_reads_with_vector_digest(self) -> None:
        result = rd.read_rules_project(raw("rules-snapshot.json"))
        self.assertTrue(result.ok, result.diagnostics)
        snapshot = result.package["materialImports"][0]
        self.assertEqual(snapshot["contentDigest"],
                         vectors()["snapshotContentDigest"])

    def test_asset_only_snapshot_reads_with_vector_digest(self) -> None:
        result = rd.read_rules_project(raw("rules-inline.json"))
        self.assertTrue(result.ok, result.diagnostics)
        snapshot = result.package["materialImports"][0]
        self.assertEqual(snapshot["contentDigest"],
                         vectors()["assetOnlyContentDigest"])

    def test_font_size_is_decimal_after_read(self) -> None:
        result = rd.read_rules_project(raw("rules-snapshot.json"))
        self.assertTrue(result.ok, result.diagnostics)
        slot = result.package["materialImports"][0]
        style = (slot["materials"][0]["body"]["appearance"]
                 ["forms"][0]["faces"][0]["style"])
        self.assertEqual(style["fontSize"], 12.5)

    def test_save_and_reopen_keeps_digest(self) -> None:
        result = rd.read_rules_project(raw("rules-snapshot.json"))
        self.assertTrue(result.ok, result.diagnostics)
        target = self.directory / "写回 工程.json"
        saved = rd.save_rules_project(result.package, target)
        self.assertTrue(saved.ok, saved.diagnostics)
        text = target.read_text(encoding="utf-8")
        self.assertIn("12.5", text)
        back = rd.read_rules_project(text)
        self.assertTrue(back.ok, back.diagnostics)
        self.assertEqual(back.package["materialImports"][0]["contentDigest"],
                         vectors()["snapshotContentDigest"])

    def test_1_0_0_declaration_still_rejects_decimal(self) -> None:
        text = raw("rules-snapshot.json").replace('"1.1.0"', '"1.0.0"', 1)
        result = rd.read_rules_project(text)
        self.assertFalse(result.ok, "1.0.0 声明下字号 12.5 必须照旧被拒")

    def test_duplicate_key_rejected(self) -> None:
        """重复键不许悄悄取末值（样例是压缩格式，注意冒号后无空格）。"""
        compact = '"formatVersion":"1.1.0"'
        self.assertIn(compact, raw("rules-snapshot.json"),
                      "样例格式变了，这条用例要跟着改")
        broken = raw("rules-snapshot.json").replace(
            compact, compact + ',' + compact, 1)
        self.assertFalse(rd.read_rules_project(broken).ok)

    def test_snapshot_digest_mismatch_rejected(self) -> None:
        """把快照摘要改坏 → 已发布校验器应拒（这是它负责的约定之一）。"""
        document = json.loads(raw("rules-snapshot.json"))
        document["materialImports"][0]["contentDigest"] = "sha256:deadbeef"
        self.assertFalse(rd.read_rules_project(
            json.dumps(document, ensure_ascii=False)).ok)


if __name__ == "__main__":
    unittest.main()
