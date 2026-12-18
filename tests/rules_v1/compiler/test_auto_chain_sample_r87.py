"""87 / 0.2.11：用**契约自带的作者样例**走真实链路（build_package → 编译 → 导出）。

这比自造夹具可靠：样例是 B 发布的契约证据，字段名/形状由它定义。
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
from rules_v1.model.representations import export_compiled  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parents[3]
CONTRACT = ROOT / "reports/codex/workflow/20261130-87-budget-contract"


def _load(name: str) -> dict:
    return json.loads((CONTRACT / name).read_text(encoding="utf-8"))


class TestContractSampleRunsThroughTheRealPath(unittest.TestCase):
    """契约作者样例的 `autoChainStepLimit: 1` 要一路到产物。"""

    def test_sample_value_reaches_compiled_and_exported(self):
        document = _load("author-example.json")
        self.assertEqual(document["autoChainStepLimit"], 1,
                         "契约样例本身应为 1")
        catalog = json.loads(
            (ROOT / "packages/contracts/schema/rules-v1/0.2.11"
             / "method-catalog.json").read_text(encoding="utf-8"))

        package = build_package(document)
        self.assertEqual(package.autoChainStepLimit, 1,
                         "build_package 的白名单必须带上这个字段")

        compiled, diagnostics = compile_package(package, catalog, {})
        self.assertEqual(
            [(getattr(d, "code", ""), str(getattr(d, "message", ""))[:60])
             for d in diagnostics], [])
        self.assertIsNotNone(compiled)
        self.assertEqual(compiled.autoChainStepLimit, 1)
        self.assertEqual(export_compiled(compiled)["autoChainStepLimit"], 1)

    def test_compiled_payload_has_every_required_field(self):
        """0.2.11 产物必须带齐 schema 的 required 六项。"""
        document = _load("author-example.json")
        catalog = json.loads(
            (ROOT / "packages/contracts/schema/rules-v1/0.2.11"
             / "method-catalog.json").read_text(encoding="utf-8"))
        compiled, _ = compile_package(build_package(document), catalog, {})
        payload = export_compiled(compiled)
        required = ["schemaVersion", "semanticVersion", "packageId",
                    "authorDigest", "compilerVersion", "autoChainStepLimit"]
        missing = [name for name in required if name not in payload]
        self.assertEqual(missing, [], f"产物缺必填字段：{missing}")

    def test_omitting_the_field_compiles_to_one_thousand(self):
        document = _load("author-example.json")
        document.pop("autoChainStepLimit")
        catalog = json.loads(
            (ROOT / "packages/contracts/schema/rules-v1/0.2.11"
             / "method-catalog.json").read_text(encoding="utf-8"))
        package = build_package(document)
        self.assertIsNone(package.autoChainStepLimit)
        compiled, _ = compile_package(package, catalog, {})
        self.assertEqual(compiled.autoChainStepLimit, 1000)
        self.assertEqual(export_compiled(compiled)["autoChainStepLimit"], 1000)


if __name__ == "__main__":
    unittest.main()
