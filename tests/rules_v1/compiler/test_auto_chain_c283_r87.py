"""C283 两条 + 显式 null 的回归固定（QA-EC87-BUDGET01 / QA-EC87-MATERIAL01）。

- 显式 `null` 不许被当成缺省（0.2.11 与旧版都要报错）；
- `export_compiled` **不修补**预算（C283：「导出器另有一处补 1000」）；
- `materialIndex` 在 0.2.11 上必须与 0.2.9 一致（C283：「改用 0.2.11 后无诊断
  却没有 materialIndex」）。
"""
import json
import pathlib
import sys
import unittest

sys.path.insert(0, "python")
sys.path.insert(0, "tools")
sys.stdout.reconfigure(encoding="utf-8")

from compile_run_driver import build_package  # noqa: E402
from rules_v1.compiler.compile import compile_package  # noqa: E402
from rules_v1.model.representations import (  # noqa: E402
    CompiledPackage, export_compiled)

ROOT = pathlib.Path(__file__).resolve().parents[3]
BUDGET_SAMPLE = ROOT / "reports/codex/workflow/20261130-87-budget-contract/author-example.json"
MATERIAL_SAMPLE = ROOT / ("reports/codex/TASK-00-15/20261129-round255"
                          "/material-author-example.json")


def _catalog(version: str) -> dict:
    path = (ROOT / "packages/contracts/schema/rules-v1" / version
            / "method-catalog.json")
    return json.loads(path.read_text(encoding="utf-8"))


def _compile(document: dict, version: str):
    return compile_package(build_package(document), _catalog(version), {})


class TestExplicitNullRejectedOnEveryVersion(unittest.TestCase):
    """QA-EC87-BUDGET01：显式 null 在两个版本都必须报错。"""

    def _sample(self, version: str) -> dict:
        document = json.loads(BUDGET_SAMPLE.read_text(encoding="utf-8"))
        document["schemaVersion"] = version
        document["semanticVersion"] = version
        document["autoChainStepLimit"] = None
        return document

    def test_null_on_0_2_11_is_rejected(self):
        compiled, diagnostics = _compile(self._sample("0.2.11"), "0.2.11")
        self.assertIsNone(compiled, "显式 null 不该编出包")
        self.assertIn("null", str(getattr(diagnostics[0], "message", "")))

    def test_null_on_0_2_9_is_rejected(self):
        compiled, diagnostics = _compile(self._sample("0.2.9"), "0.2.9")
        self.assertIsNone(compiled, "0.2.9 显式 null 不许静默接受")
        self.assertTrue(diagnostics)

    def test_omitted_on_0_2_9_stays_unchanged(self):
        """旧版**省略**该键时行为不变：不报错、产物里也没有这个键。"""
        document = json.loads(BUDGET_SAMPLE.read_text(encoding="utf-8"))
        document["schemaVersion"] = "0.2.9"
        document["semanticVersion"] = "0.2.9"
        document.pop("autoChainStepLimit")
        compiled, diagnostics = _compile(document, "0.2.9")
        self.assertEqual(diagnostics, [])
        self.assertNotIn("autoChainStepLimit", export_compiled(compiled))


class TestExporterDoesNotRepair(unittest.TestCase):
    """`export_compiled` 原值导出，不补缺省。"""

    def _compiled(self, limit):
        return CompiledPackage(
            schemaVersion="0.2.11", semanticVersion="0.2.11",
            packageId="p", authorDigest="sha256-x", compilerVersion="c",
            autoChainStepLimit=limit)

    def test_valid_value_is_written_verbatim(self):
        self.assertEqual(
            export_compiled(self._compiled(7))["autoChainStepLimit"], 7)

    def test_no_valid_value_is_not_papered_over_with_1000(self):
        """没有被补过的产物**不许**在导出时变成 1000（那会掩盖真问题）。"""
        for empty in (None, True, "9", 1.5):
            payload = export_compiled(self._compiled(empty))
            self.assertNotEqual(
                payload["autoChainStepLimit"], 1000,
                f"导出器不该把 {empty!r} 修补成 1000")
            self.assertIsNone(payload["autoChainStepLimit"])


class TestMaterialIndexOn0211(unittest.TestCase):
    """QA-EC87-MATERIAL01：0.2.11 继承 0.2.9 的物料索引。"""

    def _run(self, version: str):
        document = json.loads(MATERIAL_SAMPLE.read_text(encoding="utf-8"))
        document["schemaVersion"] = version
        document["semanticVersion"] = version
        compiled, diagnostics = _compile(document, version)
        self.assertEqual(
            [(getattr(d, "code", ""), str(getattr(d, "message", ""))[:60])
             for d in diagnostics], [],
            f"{version} 不该有诊断")
        return export_compiled(compiled)

    def test_0211_has_the_same_material_index_as_029(self):
        old = self._run("0.2.9").get("materialIndex")
        new = self._run("0.2.11").get("materialIndex")
        self.assertIsNotNone(old, "0.2.9 样本应带 materialIndex")
        self.assertIsNotNone(new, "0.2.11 也必须带 materialIndex（不许静默丢）")
        self.assertEqual(sorted((old.get("instances") or {})),
                         sorted((new.get("instances") or {})))

    def test_material_targets_are_preserved(self):
        instances = self._run("0.2.11")["materialIndex"]["instances"]
        # 实例表的值是**定义 id 字符串**（`boardA -> route`），不是对象。
        self.assertEqual(instances["boardA"], "route")
        self.assertEqual(instances["boardB"], "route")
        self.assertEqual(instances["boat"], "ship")


if __name__ == "__main__":
    unittest.main()
