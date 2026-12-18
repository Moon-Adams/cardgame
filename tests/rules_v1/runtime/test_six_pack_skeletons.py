"""六包骨架草案的守卫：只允许引用冻结目录里真实存在的方法/查询/组合 ID。

`reports/deepseek/six-pack-skeletons.md` 是 B 的流程草案，若里面写了不存在的方法 ID
（例如笔误 `T.MOVEE`），A/E 按它去写规则包会直接撞墙。本测试把文中所有形如 `X.NAME`
的大写 ID 抽出来，要求每个都出现在 0.1.9 的 method-catalog 里（方法、查询、组合三类之一）。
"""
from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SKELETONS = ROOT / "reports" / "deepseek" / "six-pack-skeletons.md"
CATALOG = ROOT / "packages" / "contracts" / "schema" / "rules-v1" / "0.1.9" / "method-catalog.json"
ID_PATTERN = re.compile(r"`([A-Z]\.[A-Z_]+)`")


def _catalog_ids() -> set[str]:
    data = json.loads(CATALOG.read_text(encoding="utf-8"))
    ids = {m["methodId"] for m in data.get("methods", [])}
    for key in ("queryConfigs", "composeConfigs"):
        for item in data.get(key, []):
            for field in ("queryId", "composeId", "id"):
                value = item.get(field)
                if isinstance(value, str):
                    ids.add(value)
    return ids


class TestSixPackSkeletons(unittest.TestCase):
    def test_all_referenced_ids_exist(self):
        catalog = _catalog_ids()
        text = SKELETONS.read_text(encoding="utf-8")
        referenced = sorted(set(ID_PATTERN.findall(text)))
        self.assertTrue(referenced, "骨架里没有任何方法 ID？")
        missing = [name for name in referenced if name not in catalog]
        self.assertEqual(missing, [], f"骨架引用了目录中不存在的 ID: {missing}")

    def test_catalog_has_method_count(self):
        data = json.loads(CATALOG.read_text(encoding="utf-8"))
        self.assertEqual(len(data["methods"]), 56)
        self.assertEqual(len(data.get("queryConfigs", [])), 2)
        self.assertEqual(len(data.get("composeConfigs", [])), 1)

    def test_skeleton_covers_six_packages(self):
        text = SKELETONS.read_text(encoding="utf-8")
        for package in ("17A", "17B", "17C", "17D", "17E", "17F"):
            self.assertIn(f"## {package}", text, package)


if __name__ == "__main__":
    unittest.main()
