"""87 / 0.2.11：PLAN v2 第 1 条点名的两处 —— 摘要区分与「缺键 vs 显式 null」。

这两条是我上一轮实现里的**真缺陷**：
- `_author_digest` 不含预算 → 预算 1 与 2 的工程摘要相同（无法区分输入）；
- 显式 `null` 被当成"省略" → 编成 1000，而契约要求**按字段报错**。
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
CATALOG = ROOT / "packages/contracts/schema/rules-v1/0.2.11/method-catalog.json"


def _doc():
    return json.loads((CONTRACT / "author-example.json").read_text(encoding="utf-8"))


def _catalog():
    return json.loads(CATALOG.read_text(encoding="utf-8"))


def _compile(document):
    return compile_package(build_package(document), _catalog(), {})


class TestDigestDistinguishesBudget(unittest.TestCase):
    """不同有效预算 = 不同输入，摘要必须不同。"""

    def test_different_limits_have_different_digests(self):
        digests = {}
        for label, value in (("1", 1), ("2", 2), ("7", 7)):
            document = _doc()
            document["autoChainStepLimit"] = value
            compiled, _ = _compile(document)
            self.assertIsNotNone(compiled)
            digests[label] = compiled.authorDigest
        self.assertEqual(len(set(digests.values())), len(digests),
                         f"预算不同却摘要相同：{digests}")

    def test_omitted_differs_from_explicit_values(self):
        document = _doc()
        document.pop("autoChainStepLimit")
        omitted, _ = _compile(document)
        document = _doc()
        document["autoChainStepLimit"] = 1
        explicit, _ = _compile(document)
        self.assertNotEqual(omitted.authorDigest, explicit.authorDigest,
                            "省略（有效 1000）与显式 1 是不同输入")

    def test_omitted_matches_explicit_default(self):
        """省略与显式 1000 **语义相同** → 摘要也应相同。"""
        document = _doc()
        document.pop("autoChainStepLimit")
        omitted, _ = _compile(document)
        document = _doc()
        document["autoChainStepLimit"] = 1000
        explicit, _ = _compile(document)
        self.assertEqual(omitted.authorDigest, explicit.authorDigest,
                         "省略与显式 1000 不该是两份不同的输入")


class TestExplicitNullIsNotOmitted(unittest.TestCase):
    """显式 `null` 与缺键是两回事：前者报错，后者用缺省。"""

    def test_explicit_null_is_rejected(self):
        document = _doc()
        document["autoChainStepLimit"] = None
        compiled, diagnostics = _compile(document)
        self.assertIsNone(compiled, "显式 null 不该编出包")
        message = str(getattr(diagnostics[0], "message", ""))
        self.assertIn("null", message)
        # 提示要说清"省略才是缺省"，否则作者不知道该怎么办
        self.assertIn("1000", message)

    def test_missing_key_uses_default(self):
        document = _doc()
        document.pop("autoChainStepLimit")
        compiled, diagnostics = _compile(document)
        self.assertEqual(diagnostics, [])
        self.assertEqual(compiled.autoChainStepLimit, 1000)


class TestExporterDoesNotRepairBadBudget(unittest.TestCase):
    """导出器**不负责修补**错误预算（PLAN 明说）。"""

    def test_exporter_writes_the_compiled_value_verbatim(self):
        document = _doc()
        document["autoChainStepLimit"] = 3
        compiled, _ = _compile(document)
        self.assertEqual(export_compiled(compiled)["autoChainStepLimit"], 3)


if __name__ == "__main__":
    unittest.main()
