"""契约元数据、有类型值与诊断的契约形状测试。

这三个模块此前没有任何测试引用（收口盘点工具 `tools/status_inventory.py --check` 发现）。它们本身是
常量与不可变数据类，但**版本号与冻结目录一致性**是后续所有证据的前提，因此单独固定：

- `_meta` 的机器契约版本与冻结目录一致，且 0.1.0—0.1.9 目录都在；
- `model.value` 的类型集合与 `TypedValue`/`ValueTypeDecl` 的不可变形状；
- `model.diagnostic` 的严重级集合与默认值。
"""
from __future__ import annotations

import dataclasses
import unittest
from pathlib import Path

import rules_v1._meta as meta
from rules_v1.model.diagnostic import SEVERITIES, Diagnostic
from rules_v1.model.identity import DefinitionRef, ObjectRef, SourceRef
from rules_v1.model.value import VALUE_TYPES, TypedValue, ValueTypeDecl

FROZEN_VERSIONS = tuple(f"0.1.{n}" for n in range(10))


class TestMachineMeta(unittest.TestCase):
    def test_versions_agree(self):
        self.assertEqual(meta.MACHINE_VERSION, "0.1.9")
        self.assertEqual(meta.SCHEMA_VERSION, meta.MACHINE_VERSION)
        self.assertEqual(meta.SEMANTIC_VERSION, meta.MACHINE_VERSION)

    def test_frozen_contract_directories_exist(self):
        self.assertTrue(meta.SCHEMA_ROOT.is_dir(), meta.SCHEMA_ROOT)
        present = {path.name for path in meta.SCHEMA_ROOT.iterdir() if path.is_dir()}
        missing = [version for version in FROZEN_VERSIONS if version not in present]
        self.assertEqual(missing, [], f"missing frozen versions: {missing}")

    def test_schema_root_lives_under_project_root(self):
        self.assertIn(meta.ROOT, meta.SCHEMA_ROOT.parents)


class TestValueModel(unittest.TestCase):
    def test_value_types_are_the_declared_set(self):
        self.assertEqual(VALUE_TYPES,
                         frozenset({"bool", "integer", "fixed", "text", "enum",
                                    "ref", "bounded_set"}))

    def test_typed_value_is_immutable_and_keeps_scale(self):
        value = TypedValue("fixed", 2500, scale=100)
        self.assertEqual((value.type, value.value, value.scale), ("fixed", 2500, 100))
        with self.assertRaises(dataclasses.FrozenInstanceError):
            value.scale = 1  # type: ignore[misc]

    def test_value_type_decl_defaults(self):
        decl = ValueTypeDecl("integer")
        self.assertIsNone(decl.unit)
        self.assertEqual(decl.enumValues, ())
        self.assertIsNone(decl.integerMax)
        enum_decl = ValueTypeDecl("enum", enumValues=("a", "b"))
        self.assertEqual(enum_decl.enumValues, ("a", "b"))


class TestDiagnostic(unittest.TestCase):
    def test_severities(self):
        self.assertEqual(SEVERITIES, frozenset({"info", "warning", "error"}))

    def test_diagnostic_defaults_and_attachments(self):
        plain = Diagnostic("E-001", "error", "boom")
        self.assertIsNone(plain.source)
        self.assertEqual(plain.relatedRefs, ())
        source = SourceRef("F1", "parameters[0].members", "/x")
        related = DefinitionRef("event", "E1")
        attached = Diagnostic("E-002", "warning", "hmm", source=source,
                              relatedRefs=(related,))
        self.assertEqual(attached.source, source)
        self.assertEqual(attached.relatedRefs, (related,))

    def test_diagnostic_is_immutable(self):
        diag = Diagnostic("E-003", "info", "ok")
        with self.assertRaises(dataclasses.FrozenInstanceError):
            diag.code = "E-004"  # type: ignore[misc]


if __name__ == "__main__":
    unittest.main()
