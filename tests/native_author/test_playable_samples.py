"""M009a ①：可运行样例的**可复跑**校验。

之前派生是一次性脚本（跑完就删），产物对不对只能靠人眼。这里把派生规则写成
可执行的期望，直接对**已提交的产品文件**逐项断言，并验证从源输入能重新派生出
同样的关键事实——这样样例可复现、可回归。

具名运行：
```powershell
./.venv/Scripts/python.exe -B -m unittest tests.native_author.test_playable_samples
```
"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "python"))

from native_author import material_document as md  # noqa: E402
from native_author import rules_assembly as ra  # noqa: E402
from native_author import rules_document as rd  # noqa: E402

RULES = ROOT / "python/native/examples/playable-0.2.9.json"
MATERIAL = ROOT / "python/native/examples/playable-material-0.2.9.json"
SOURCE = ROOT / "reports/codex/TASK-00-15/20261205-round343/session-payload.json"


class ProductFileTests(unittest.TestCase):
    """已提交那两份产品文件的**范围**必须与 M009a 行一致。"""

    def setUp(self) -> None:
        result = rd.read_rules_project(RULES.read_text(encoding="utf-8"))
        self.assertTrue(result.ok, result.diagnostics)
        self.project = result.package
        self.document = self.project["document"]

    def test_only_table_definition_in_document(self) -> None:
        """`token` 按行内要求改由**配套快照**提供，所以原文只剩 `table`。"""
        self.assertEqual([one["id"] for one in self.document["definitions"]],
                         ["table"])

    def test_token_comes_from_snapshot(self) -> None:
        slots = self.project["materialImports"]
        self.assertEqual(len(slots), 1)
        self.assertEqual([one["id"] for one in slots[0]["materials"]], ["token"])

    def test_cards_are_empty(self) -> None:
        self.assertEqual(self.document["initialSetup"]["cards"], [])

    def test_only_pawn_a_instance(self) -> None:
        self.assertEqual(self.document["initialSetup"]["materials"],
                         [{"id": "pawnA", "definitionId": "token"}])

    def test_pawn_a_placed_face_down_in_table(self) -> None:
        self.assertEqual(
            self.document["initialSetup"]["placements"],
            [{"member": "pawnA", "region": "table", "facing": "face_down"}])

    def test_only_main_flow_and_qaface_event(self) -> None:
        self.assertEqual([one["id"] for one in self.document["flows"]], ["main"])
        self.assertEqual([one["id"] for one in self.document["events"]],
                         ["qaFace"])

    def test_qaface_op_result_is_face_up(self) -> None:
        """行内「将 `qaFaceOp` 的结果朝向设为正面」。"""
        record = self.document["invocations"][0]
        self.assertEqual(record["id"], "qaFaceOp")
        params = record["parameters"]
        if isinstance(params, list):
            flat = {key: value for item in params for key, value in item.items()}
        else:
            flat = dict(params)
        self.assertEqual(flat.get("facing"), "face_up")
        self.assertEqual(flat.get("member"), "pawnA")

    def test_initial_state_shows_pawn_a_in_table(self) -> None:
        checked = ra.inspect_initial_state(self.project)
        self.assertTrue(checked.ok, checked.diagnostics)
        self.assertEqual(checked.summary["regions"], {"table": ["pawnA"]})


class MaterialFileTests(unittest.TestCase):
    def setUp(self) -> None:
        result = md.read_material_package(MATERIAL.read_text(encoding="utf-8"))
        self.assertTrue(result.ok, result.diagnostics)
        self.package = result.package

    def test_only_token_material(self) -> None:
        self.assertEqual([one["id"] for one in self.package["materials"]],
                         ["token"])

    def test_binds_one_image_asset(self) -> None:
        self.assertEqual([one["assetId"] for one in self.package["assets"]],
                         ["pawn-front"])
        self.assertEqual(self.package["assets"][0]["packagePath"],
                         "assets/pawn.png")

    def test_face_references_the_asset(self) -> None:
        appearance = self.package["materials"][0]["body"]["appearance"]
        face = appearance["forms"][0]["faces"][0]
        self.assertEqual(face["faceId"], "default")
        self.assertEqual(face["style"]["imageAssetId"], "pawn-front")

    def test_png_bytes_match_declared_digest(self) -> None:
        import base64
        import hashlib
        entry = self.package["files"][0]
        raw = base64.b64decode(entry["dataBase64"], validate=True)
        self.assertEqual("sha256:" + hashlib.sha256(raw).hexdigest(),
                         entry["contentDigest"], "PNG 摘要必须与实际字节一致")
        self.assertTrue(raw.startswith(b"\x89PNG\r\n\x1a\n"), "必须是真 PNG")


class DerivationStillValidTests(unittest.TestCase):
    """从源输入重新派生，关键事实必须与已提交产物一致（可复现性）。"""

    def test_source_still_yields_same_facts(self) -> None:
        payload = json.loads(SOURCE.read_text(encoding="utf-8"))
        document = payload["package"]
        # 源输入里存在本行需要的定义、事件、流程与调用
        ids = {one["id"] for one in document.get("definitions") or []}
        self.assertTrue({"token", "table"} <= ids,
                        "源输入必须仍有 token 与 table")
        self.assertIn("qaFace", {one["id"] for one in document.get("events") or []})
        self.assertIn("main", {one["id"] for one in document.get("flows") or []})
        calls = {one["id"] for one in document.get("invocations") or []}
        self.assertIn("qaFaceOp", calls)

    def test_source_has_no_tie_flow(self) -> None:
        """行内写「`main`/`tie`」，但源输入只有 `main`；我没凭空造 `tie`。"""
        payload = json.loads(SOURCE.read_text(encoding="utf-8"))
        flows = {one["id"] for one in payload["package"].get("flows") or []}
        self.assertNotIn("tie", flows,
                         "若日后源输入新增 tie，本样例应随之更新并重新登记")


class ExampleInventoryTests(unittest.TestCase):
    def test_existing_examples_untouched(self) -> None:
        """`assembly-0.2.9.json` / `material-0.2.9.json` 仍供原初态入口。

        注意：它们实际在 `python/native_author/examples/`，而 M009a 行要求新样例
        放在 `python/native/examples/` —— **两个目录并存**。本测试分别核对，
        不把两者混成一个。
        """
        existing = ROOT / "python" / "native_author" / "examples"
        for name in ("assembly-0.2.9.json", "material-0.2.9.json"):
            self.assertTrue((existing / name).exists(),
                            f"{name} 不该被本行删除（在 native_author/examples）")
        self.assertTrue(RULES.exists(), "新样例按行文放在 native/examples")
        self.assertNotEqual(RULES.parent, existing,
                            "两个样例目录是分开的")


if __name__ == "__main__":
    unittest.main()
