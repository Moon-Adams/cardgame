"""M010 旧工程导入与工程说明回归（模型层）。

行内验收：从范围内的旧网页工程**显式另存**原生文件，原文件 SHA、规则版本与带图素材保真；
**修改名称说明标签后重开**，失败及取消保持现工程。

契约依据（网页端 `projectFile.ts` / `projectMetadataForm.ts` + 真实旧样例）：
- 旧信封 `{format:"cardgame-project", formatVersion:"1.0.0", document, files}`，
  **`files` 在信封层**；`document.assets` 是声明。
- `metadata` 可缺省；本片只改 `name`/`description`/`tags`，**保 `author`/`rulesVersion`**；
  `packageId`/`revision`/`schemaVersion`/`semanticVersion` **只读**。
- `tags` 只接受字符串数组（成员原样保留，不做强制转换）。

页接线（规则窗打开菜单与项目说明）须该文件写权，本文件不测窗口。
"""
from __future__ import annotations

import copy
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "python"))

from native_author import legacy_project as lp  # noqa: E402
from native_author import rules_document as rd  # noqa: E402

LEGACY = (ROOT / "reports" / "codex" / "workflow" / "20261207-m029-font-size"
          / "legacy" / "lighthouse-12.5.cardgame-project.json")


def sample_text() -> str:
    return LEGACY.read_text(encoding="utf-8")


def integer_text() -> str:
    """把 12.5 换成 12 的**整数对照**：这是「范围内」的旧工程，
    可以无损导入并在原生入口重新打开（小数专项属 M029）。"""
    raw = LEGACY.read_text(encoding="utf-8")
    return raw.replace('"fontSize": 12.5', '"fontSize": 12')


class MetadataReadTests(unittest.TestCase):
    def test_read_is_readonly_and_fills_defaults(self) -> None:
        project = rd.new_rules_project()
        before = json.dumps(project, sort_keys=True)
        got = lp.read_metadata(project)
        self.assertEqual(set(got), {"name", "description", "tags"})
        self.assertIsInstance(got["tags"], list)
        self.assertEqual(json.dumps(project, sort_keys=True), before,
                         "读取不许写回")

    def test_read_missing_metadata(self) -> None:
        project = rd.new_rules_project()
        project["document"].pop("metadata", None)
        self.assertEqual(lp.read_metadata(project),
                         {"name": "", "description": "", "tags": []})


class MetadataEditTests(unittest.TestCase):
    def setUp(self) -> None:
        self.project = rd.new_rules_project()

    def test_edit_all_three(self) -> None:
        result = lp.edit_metadata(self.project, name="我的工程",
                                  description="说明", tags=["a", "b"])
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(lp.read_metadata(result.package),
                         {"name": "我的工程", "description": "说明",
                          "tags": ["a", "b"]})

    def test_identity_and_version_untouched(self) -> None:
        result = lp.edit_metadata(self.project, name="新名字")
        self.assertTrue(result.ok, result.diagnostics)
        for key in ("packageId", "revision", "schemaVersion", "semanticVersion"):
            self.assertEqual(result.package["document"].get(key),
                             self.project["document"].get(key),
                             f"{key} 不许因说明编辑而变")

    def test_author_and_rules_version_preserved(self) -> None:
        project = copy.deepcopy(self.project)
        project["document"]["metadata"] = {"author": "某人",
                                           "rulesVersion": "R4",
                                           "name": "旧"}
        result = lp.edit_metadata(project, name="新")
        self.assertTrue(result.ok, result.diagnostics)
        metadata = result.package["document"]["metadata"]
        self.assertEqual(metadata.get("author"), "某人")
        self.assertEqual(metadata.get("rulesVersion"), "R4")
        self.assertEqual(metadata.get("name"), "新")

    def test_none_means_leave_alone(self) -> None:
        result = lp.edit_metadata(self.project, description="只改这个")
        self.assertTrue(result.ok, result.diagnostics)
        metadata = result.package["document"]["metadata"]
        self.assertEqual(metadata.get("description"), "只改这个")
        self.assertEqual(metadata.get("name"),
                         self.project["document"]["metadata"].get("name"),
                         "没传的项必须保持原值（含原有 name）")

    def test_empty_tags_legal(self) -> None:
        result = lp.edit_metadata(self.project, tags=[])
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(lp.read_metadata(result.package)["tags"], [])

    def test_tags_members_kept_verbatim(self) -> None:
        result = lp.edit_metadata(self.project, tags=[" A ", "", "B"])
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(lp.read_metadata(result.package)["tags"],
                         [" A ", "", "B"], "成员原样保留：不 trim、不丢空串")

    def test_tags_not_array_rejected(self) -> None:
        result = lp.edit_metadata(self.project, tags="a,b")
        self.assertFalse(result.ok)
        self.assertIn("字符串数组", str(result.diagnostics[0]))

    def test_tags_with_non_string_rejected(self) -> None:
        result = lp.edit_metadata(self.project, tags=["a", 1])
        self.assertFalse(result.ok)
        self.assertIn("只接受字符串", str(result.diagnostics[0]))

    def test_name_not_string_rejected(self) -> None:
        self.assertFalse(lp.edit_metadata(self.project, name=123).ok)

    def test_input_not_mutated(self) -> None:
        before = json.dumps(self.project, sort_keys=True)
        lp.edit_metadata(self.project, name="x")
        self.assertEqual(json.dumps(self.project, sort_keys=True), before)


class ImportLegacyTests(unittest.TestCase):
    def test_decimal_legacy_sample_is_refused_with_m029_pointer(self) -> None:
        """带 ontSize: 12.5 的旧工程**不产出候选**。

        它能过 alidate_rules_project，但原生入口 
ead_rules_project
        按 1.0.0 的数值边界拒（小数属 M029）。交一个作者打不开的文件是坏事，
        所以这里如实拒绝并指向 M029。
        """
        result = lp.import_legacy(sample_text())
        self.assertFalse(result["ok"])
        self.assertIsNone(result["project"])
        joined = " ".join(str(one) for one in result["diagnostics"])
        self.assertIn("fontSize", joined)
        self.assertIn("M029", joined)

    def test_document_preserved_verbatim(self) -> None:
        legacy = json.loads(integer_text())
        result = lp.import_legacy(integer_text())
        self.assertTrue(result["ok"], result["diagnostics"])
        self.assertEqual(
            json.dumps(result["project"]["document"], sort_keys=True),
            json.dumps(legacy["document"], sort_keys=True),
            "document 必须原样保留（含它的 assets 声明）")

    def test_asset_bytes_travel_in_an_asset_only_snapshot(self) -> None:
        result = lp.import_legacy(integer_text())
        self.assertTrue(result["ok"], result["diagnostics"])
        imports = result["project"]["materialImports"]
        self.assertEqual(len(imports), 1)
        self.assertEqual(imports[0]["materials"], [], "只带素材的快照，不带定义")
        self.assertTrue(imports[0]["files"])
        self.assertTrue(imports[0]["assets"])

    def test_imported_project_passes_rules_validation(self) -> None:
        result = lp.import_legacy(integer_text())
        self.assertTrue(result["ok"], result["diagnostics"])
        self.assertEqual(rd.validate_rules_project(result["project"]), [])

    def test_wrong_format_rejected(self) -> None:
        legacy = json.loads(integer_text())
        legacy["format"] = "other"
        result = lp.import_legacy(json.dumps(legacy))
        self.assertFalse(result["ok"])
        self.assertIsNone(result["project"])
        self.assertIn("只支持旧网页", str(result["diagnostics"][0]))

    def test_wrong_version_rejected_without_upgrade(self) -> None:
        legacy = json.loads(integer_text())
        legacy["formatVersion"] = "2.0.0"
        result = lp.import_legacy(json.dumps(legacy))
        self.assertFalse(result["ok"])
        self.assertIn("不自动升级", str(result["diagnostics"][0]))

    def test_bad_digest_rejected(self) -> None:
        legacy = json.loads(integer_text())
        legacy["files"][0]["contentDigest"] = "sha256:deadbeef"
        result = lp.import_legacy(json.dumps(legacy))
        self.assertFalse(result["ok"])
        self.assertIn("摘要不符", str(result["diagnostics"][0]))

    def test_bad_base64_rejected(self) -> None:
        legacy = json.loads(integer_text())
        legacy["files"][0]["dataBase64"] = "!!!not-base64!!!"
        result = lp.import_legacy(json.dumps(legacy))
        self.assertFalse(result["ok"])
        self.assertIn("base64", str(result["diagnostics"][0]))

    def test_not_json_rejected(self) -> None:
        self.assertFalse(lp.import_legacy("not json")["ok"])

    def test_empty_rejected(self) -> None:
        self.assertFalse(lp.import_legacy("")["ok"])

    def test_missing_document_rejected(self) -> None:
        legacy = json.loads(integer_text())
        legacy.pop("document")
        result = lp.import_legacy(json.dumps(legacy))
        self.assertFalse(result["ok"])
        self.assertIn("document", str(result["diagnostics"][0]))


class SaveReopenTests(unittest.TestCase):
    def test_metadata_survives_export_and_reopen(self) -> None:
        project = rd.new_rules_project()
        edited = lp.edit_metadata(project, name="重开后仍在",
                                  description="说明文字", tags=["x", "y"])
        self.assertTrue(edited.ok, edited.diagnostics)
        directory = Path(tempfile.mkdtemp(prefix="legacy_"))
        try:
            target = directory / "旧工程 另存.json"
            saved = rd.save_rules_project(edited.package, target)
            self.assertTrue(saved.ok, saved.diagnostics)
            back = rd.read_rules_project(target.read_text(encoding="utf-8"))
            self.assertTrue(back.ok, back.diagnostics)
            self.assertEqual(lp.read_metadata(back.package),
                             {"name": "重开后仍在", "description": "说明文字",
                              "tags": ["x", "y"]})
        finally:
            shutil.rmtree(directory, ignore_errors=True)

    def test_imported_project_saves_and_reopens(self) -> None:
        result = lp.import_legacy(integer_text())
        self.assertTrue(result["ok"], result["diagnostics"])
        # 另存为原生文件后重开，仍能读到同一素材声明与快照
        text = json.dumps(result["project"], ensure_ascii=False)
        back = rd.read_rules_project(text)
        self.assertTrue(back.ok, back.diagnostics)
        self.assertEqual(len(back.package["materialImports"]), 1)
        self.assertEqual(
            [one["assetId"] for one in back.package["document"]["assets"]],
            ["lighthouse-front"])


if __name__ == "__main__":
    unittest.main()
