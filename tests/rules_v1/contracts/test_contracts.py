"""TASK-01 契约校验测试（Python 端）。

读取共享夹具 manifest 与 fixtures，用 jsonschema 校验，断言判定与 manifest 一致。
与 TypeScript 端测试读取同一 manifest/fixtures，双端判定一致。
"""
from __future__ import annotations

import json
import unittest
from pathlib import Path

from rules_v1.model import loader

_ROOT = Path(__file__).resolve().parents[1]  # tests/rules_v1


class TestVersionEntry(unittest.TestCase):
    def test_version_entry(self):
        version = loader.load_version()
        self.assertEqual(version["schemaVersion"], "0.1.9")
        self.assertEqual(version["semanticVersion"], "0.1.9")
        self.assertEqual(version["baseline"], "RB-2026-11-19-R4")
        self.assertTrue(version["frozen"])


class TestRevisionBounds(unittest.TestCase):
    """R01：I4.snapshotRevision / CompetitionBatch.snapshotRevision / I5.expectedRevision 安全整数边界。"""

    VECTORS = _ROOT.parents[1] / "reports" / "codex" / "TASK-00-10" / "20261120-round6" / "additional-contract-vectors.json"

    def test_revision_bounds(self):
        docs = loader.load_schema_docs()
        registry = loader.build_registry()
        vectors = json.loads(self.VECTORS.read_text("utf-8"))
        for v in vectors:
            schema_doc = docs[v["schema"]]
            errors = loader.validate(v["data"], schema_doc, v["ref"], registry)
            self.assertEqual(
                not errors, v["expected_valid"],
                f"{v['id']}: expected_valid={v['expected_valid']} errors={[e.message for e in errors]}",
            )


class TestMethodCatalog(unittest.TestCase):
    def test_catalog_counts(self):
        catalog = loader.load_method_catalog()
        self.assertEqual(len(catalog["methods"]), 56)
        self.assertEqual(len(catalog["queryConfigs"]), 2)
        self.assertEqual(len(catalog["composeConfigs"]), 1)

    def test_trace_matrix_obligations(self):
        trace = loader.load_trace_matrix()
        self.assertEqual(trace["obligations"]["total"], 295)
        self.assertEqual(len(trace["operations"]), 59)
        # 义务分区计数之和等于总数（逐项分区闭合）。
        total = sum(p["count"] for p in trace["obligations"]["partitions"])
        self.assertEqual(total, 295)
        # 14 项 R3 必修规则逐条映射。
        self.assertEqual(len(trace["rules"]), 14)

    def test_method_catalog_conforms_to_schema(self):
        errors = loader.validate_catalog_data()
        self.assertEqual(errors, [])


class TestContractCases(unittest.TestCase):
    REQUIRED_IDS = {
        "objectref.valid", "objectref.invalid-missing-matchid", "objectref.invalid-unknown-field",
        "objectref.invalid-kind", "typedvalue.valid-integer", "typedvalue.invalid-type",
        "diagnostic.invalid-severity", "author-package.invalid-version",
        "compiled-package.invalid-missing", "player-view.invalid-missing",
        "scenario-l0", "scenario-payment-failure",
        "scenario-three-way-conflict", "scenario-secret-dual-state",
    }

    def test_schema_dir_exists(self):
        self.assertEqual(loader.SCHEMA_DIR.name, "0.1.9")
        self.assertTrue(loader.SCHEMA_DIR.is_dir())

    def test_required_fixtures_present(self):
        # QA-T02-06：独立校验必需夹具 ID 与非空，避免清空 manifest 仍通过。
        cases = loader.load_manifest()
        ids = {c["id"] for c in cases}
        missing = self.REQUIRED_IDS - ids
        self.assertFalse(missing, f"missing required fixtures: {sorted(missing)}")
        self.assertGreaterEqual(len(cases), 20)

    def test_all_manifest_cases_match_expectation(self):
        total = len(loader.load_manifest())
        passed, failed = loader.run_contract_cases()
        self.assertEqual(len(passed), total)
        self.assertEqual(failed, [])


if __name__ == "__main__":
    unittest.main()
