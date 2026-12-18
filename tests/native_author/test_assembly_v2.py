"""M008 v2 返修回归（`EC-NEXT-N2B-ASSEMBLY-PREVIEW / 2026-12-07-v2`）。

细则：[round364/detail.md](../../../reports/codex/TASK-00-15/20261207-round364/detail.md)。

两处：
- `QA-N2B-ASSEMBLY-ASSET01`：合法带图规则要能从装配走到真实初态。
  v1 把快照 `files` 塞进游戏 document（0.2.9 顶层禁键），又在读快照前判定缺字节。
  现在字节只进 `asset_contents`，且**先收齐所有来源**再判每个声明有没有字节。
- `QA-N2B-ASSEMBLY-SOURCE01`：编译错误的原始来源位置要交回作者。
  v1 压成一条根路径 `$`；现在逐条保留 `definitionId` / `fieldPath`。

运行：.venv/Scripts/python.exe -B -m unittest discover -s tests/native_author -t .
"""
from __future__ import annotations

import copy
import json
import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "python"))
sys.path.insert(0, str(ROOT))

from native_author import material_document as md  # noqa: E402
from native_author import rules_assembly as ra  # noqa: E402
from native_author import rules_document as rd  # noqa: E402

FIXTURES = ROOT / "reports" / "codex" / "TASK-00-15" / "20261207-round364"
IMAGE_CASES = ("slot_image.json", "document_and_slot_image.json")


def _load(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def _rebuilt(snapshot: dict) -> dict:
    probe = {
        "format": "cardgame-material-package", "formatVersion": "1.0.0",
        "packageId": snapshot["packageId"], "revision": snapshot["revision"],
        "materials": snapshot["materials"], "assets": snapshot["assets"],
        "files": snapshot["files"], "dependencies": snapshot["dependencies"],
    }
    fresh = md._deep_copy(snapshot)
    fresh["contentDigest"] = md.identity_of(probe)
    return fresh


class ImageAssemblyTests(unittest.TestCase):
    """`QA-N2B-ASSEMBLY-ASSET01`：合法带图工程要能装配并初始化。"""

    def test_both_image_projects_assemble(self) -> None:
        for name in IMAGE_CASES:
            with self.subTest(case=name):
                result = ra.assemble_project(_load(name))
                self.assertTrue(result.ok, result.diagnostics)

    def test_both_image_projects_reach_real_initial_state(self) -> None:
        for name in IMAGE_CASES:
            with self.subTest(case=name):
                checked = ra.inspect_initial_state(_load(name))
                self.assertTrue(checked.ok, checked.diagnostics)
                self.assertEqual(checked.stage, "done")
                cards = {card["id"]: card["fields"]
                         for card in checked.summary["cards"]}
                self.assertEqual(cards["left"]["cost"], 3)
                self.assertEqual(cards["right"]["cost"], 3)
                self.assertIsNone(cards["right"]["home"])

    def test_game_document_never_gets_top_level_files(self) -> None:
        for name in IMAGE_CASES:
            with self.subTest(case=name):
                result = ra.assemble_project(_load(name))
                self.assertTrue(result.ok, result.diagnostics)
                self.assertNotIn("files", result.document,
                                 "0.2.9 顶层禁止 files，字节只能进 asset_contents")

    def test_declaration_stays_in_document_assets(self) -> None:
        result = ra.assemble_project(_load("slot_image.json"))
        self.assertTrue(result.ok, result.diagnostics)
        ids = [one["assetId"] for one in result.document.get("assets") or []]
        self.assertEqual(ids, ["lighthouse-front"])

    def test_lighthouse_bytes_are_identical(self) -> None:
        for name in IMAGE_CASES:
            with self.subTest(case=name):
                result = ra.assemble_project(_load(name))
                self.assertTrue(result.ok, result.diagnostics)
                raw = result.asset_contents.get("lighthouse-front")
                self.assertIsNotNone(raw, "灯塔图字节必须进 asset_contents")
                self.assertTrue(raw[:8] == b"\x89PNG\r\n\x1a\n", "必须是 PNG")
                self.assertEqual(len(raw), 3044972)

    def test_slot_only_image_case_is_not_rejected_early(self) -> None:
        """v1 的 bug：文档没有 assets 时在读槽之前就失败。"""
        project = _load("slot_image.json")
        self.assertFalse(project["document"].get("assets"),
                         "该夹具的游戏文档本身不声明素材")
        result = ra.assemble_project(project)
        self.assertTrue(result.ok, result.diagnostics)
        self.assertIn("lighthouse-front", result.asset_contents)

    def test_document_declared_asset_uses_slot_bytes(self) -> None:
        """v1 的 bug：文档声明了素材、字节只在槽里 → 必须在读完槽之后才判断。"""
        project = _load("document_and_slot_image.json")
        self.assertTrue(project["document"].get("assets"))
        # 该夹具的游戏文档**没有** files 键（不是空列表）
        self.assertFalse(project["document"].get("files"))
        result = ra.assemble_project(project)
        self.assertTrue(result.ok, result.diagnostics)
        self.assertIn("lighthouse-front", result.asset_contents)

    def test_missing_image_still_rejected(self) -> None:
        """真缺字节要拒（v3 修准输入）。

        游戏文档保留有效的图片声明 `lighthouse-front`，但没有任何来源给字节。
        输入必须先通过文件校验（无顶层 files、物料无图片绑定、供图槽为空），
        失败只能发生在装配阶段，并指向该声明的 packagePath。
        """
        bare = copy.deepcopy(_load("document_and_slot_image.json"))
        self.assertNotIn("files", bare["document"], "游戏顶层不得有 files 键")
        slot = bare["materialImports"][0]
        face = slot["materials"][0]["body"]["appearance"]["forms"][0]["faces"][0]
        face["style"] = {}                      # 合法物料：不再绑定图片
        slot["assets"] = []
        slot["files"] = []
        bare["materialImports"][0] = _rebuilt(slot)
        self.assertEqual(rd.validate_rules_project(bare), [],
                         "输入必须先通过工程文件校验")
        result = ra.assemble_project(bare)
        self.assertFalse(result.ok, "声明了素材却没有字节必须拒")
        self.assertIsNone(result.document)
        self.assertEqual(result.asset_contents, {})
        hits = [one for one in result.diagnostics
                if one.path == "$.document.assets[0].packagePath"
                and "没有任何来源提供字节" in one.message]
        self.assertTrue(hits, [str(one) for one in result.diagnostics])


class CrossSlotPathTests(unittest.TestCase):
    """`QA-N2B-ASSEMBLY-ASSET01`（v3）：同一包内路径不能被两份不同文件占用。

    输入为 C365 的四份已发布工程；冲突例两牌用不同素材 ID，两个槽的 PNG 都叫
    `assets/card.png` 但字节不同，v2 误报成功。
    """

    ROUND = ROOT / "reports" / "codex" / "TASK-00-15" / "20261208-round365"

    def _case(self, name: str) -> dict:
        return json.loads((self.ROUND / f"cross-slot-{name}.json").read_text(encoding="utf-8"))

    def test_same_path_different_bytes_is_rejected(self) -> None:
        project = self._case("conflict")
        result = ra.assemble_project(project)
        self.assertFalse(result.ok, "同一路径两份不同 PNG 必须拒")
        self.assertIsNone(result.document)
        self.assertEqual(result.asset_contents, {})
        paths = [one.path for one in result.diagnostics]
        self.assertIn("$.materialImports[1].files[0].packagePath", paths)
        text = " ".join(one.message for one in result.diagnostics)
        self.assertIn("$.materialImports[0].files[0]", text, "必须指出首个来源")
        self.assertIn("assets/card.png", text)
        self.assertIn("换一个包内路径", text, "必须给出修法")

    def test_conflict_stops_before_compile_and_initial_state(self) -> None:
        checked = ra.inspect_initial_state(self._case("conflict"))
        self.assertFalse(checked.ok)
        self.assertEqual(checked.stage, "assemble")
        self.assertEqual(checked.summary, {})
        self.assertIsNone(checked.assembled_document)

    def test_same_path_same_bytes_is_shared(self) -> None:
        result = ra.assemble_project(self._case("same-bytes"))
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(set(result.asset_contents), {"first-front", "second-front"})
        self.assertEqual(result.asset_contents["first-front"],
                         result.asset_contents["second-front"])
        self.assertTrue(result.asset_contents["first-front"][:8] == b"\x89PNG\r\n\x1a\n")

    def test_different_path_different_bytes_is_kept(self) -> None:
        result = ra.assemble_project(self._case("different-path"))
        self.assertTrue(result.ok, result.diagnostics)
        self.assertNotEqual(result.asset_contents["first-front"],
                            result.asset_contents["second-front"])

    def test_same_bytes_different_path_keeps_both_paths(self) -> None:
        result = ra.assemble_project(self._case("same-bytes-different-path"))
        self.assertTrue(result.ok, result.diagnostics)
        declared = {one["assetId"]: one["packagePath"]
                    for one in result.document["assets"]}
        self.assertEqual(declared, {"first-front": "assets/card.png",
                                    "second-front": "assets/other.png"})

    def test_no_image_sample_still_works(self) -> None:
        checked = ra.inspect_initial_state(ra.load_sample_project())
        self.assertTrue(checked.ok, checked.diagnostics)


class CompileSourceTests(unittest.TestCase):
    """`QA-N2B-ASSEMBLY-SOURCE01`：编译错误要指回作者输入。"""

    def _broken(self) -> dict:
        broken = copy.deepcopy(ra.load_sample_project())
        broken["materialImports"][0]["materials"] = []
        broken["materialImports"][0] = _rebuilt(broken["materialImports"][0])
        return broken

    def test_stage_is_compile(self) -> None:
        checked = ra.inspect_initial_state(self._broken())
        self.assertFalse(checked.ok)
        self.assertEqual(checked.stage, "compile")
        self.assertEqual(checked.summary, {}, "失败不许给成功摘要")

    def test_each_diagnostic_keeps_its_own_source(self) -> None:
        checked = ra.inspect_initial_state(self._broken())
        paths = [getattr(one, "path", "") for one in checked.diagnostics]
        self.assertEqual(len(paths), 2, f"两条悬空引用都要保留：{paths}")
        self.assertIn("$.left.initialSetup.cards[0].definitionId", paths)
        self.assertIn("$.right.initialSetup.cards[1].definitionId", paths)

    def test_not_collapsed_to_root(self) -> None:
        checked = ra.inspect_initial_state(self._broken())
        paths = [getattr(one, "path", "") for one in checked.diagnostics]
        self.assertTrue(all(one != "$" for one in paths),
                        "不许再把所有编译错误压成根路径")

    def test_code_and_message_preserved(self) -> None:
        checked = ra.inspect_initial_state(self._broken())
        text = str(checked.diagnostics[0])
        self.assertIn("COMPILE-011", text)
        self.assertIn("black", text)

    def test_author_project_untouched(self) -> None:
        broken = self._broken()
        before = json.dumps(broken, sort_keys=True)
        ra.inspect_initial_state(broken)
        self.assertEqual(json.dumps(broken, sort_keys=True), before)


if __name__ == "__main__":
    unittest.main()
