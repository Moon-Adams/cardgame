"""TASK-00 装载与契约校验冒烟测试。

覆盖：
1. rules_v1 包可从 python/ 导入根装载，版本与契约根正确（正例）。
2. JSON Schema Draft 2020-12 校验对合法夹具通过（正例）。
3. 对有意构造的类型错误和未知字段夹具检出错误（反例，要求错误实现被拒绝）。

测试发现的命令与 PYTHONPATH 见 tools/rules_v1_checks.py 的 tests 切片。
"""
from __future__ import annotations

import json
import unittest
from pathlib import Path

from jsonschema import Draft202012Validator

import rules_v1

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def _load(name: str):
    return json.loads((FIXTURES / name).read_text("utf-8"))


class TestModuleLoading(unittest.TestCase):
    def test_import_and_version(self):
        self.assertEqual(rules_v1.MACHINE_VERSION, "0.1.9")
        self.assertEqual(rules_v1.SCHEMA_VERSION, "0.1.9")
        self.assertTrue(rules_v1.SCHEMA_ROOT.is_dir(), rules_v1.SCHEMA_ROOT)


class TestSchemaSmoke(unittest.TestCase):
    def setUp(self):
        self.schema = _load("demo-value.schema.json")

    def test_valid_fixture_has_no_errors(self):
        errors = list(Draft202012Validator(self.schema).iter_errors(
            _load("demo-value.valid.json")))
        self.assertEqual(errors, [])

    def test_invalid_fixture_detects_type_error_and_unknown_field(self):
        errors = list(Draft202012Validator(self.schema).iter_errors(
            _load("demo-value.invalid.json")))
        located = {(error.validator, error.json_path) for error in errors}
        # value 类型错误（integer 分支要求整数，夹具给了字符串）。
        self.assertIn(("type", "$.value"), located)
        # 未知字段 bogus 被 additionalProperties:false 拒绝（jsonschema 报在父对象 $ 上）。
        self.assertIn(("additionalProperties", "$"), located)


if __name__ == "__main__":
    unittest.main()
