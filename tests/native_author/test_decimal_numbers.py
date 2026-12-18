"""M029 第 1 项基础：1.1.0 十进制词法与字号约定。

**依据条文**（契约派生，不是我的猜测）：
- `packages/contracts/schema/native-author/1.1.0/README.md`「字号和摘要」；
- 参考实现 `1.1.0/validate.py` 的 `read_json` / `font_number` / `canonical_text` / `identity`；
- 对照值 `1.1.0/examples/vectors.json`（**权威期望摘要**，我按它逐字节核）。

具名运行：
```powershell
./.venv/Scripts/python.exe -B -m unittest tests.native_author.test_decimal_numbers
```
"""
from __future__ import annotations

import json
import sys
import unittest
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "python"))

from native_author import decimal_numbers as dn  # noqa: E402

BASE = ROOT / "packages" / "contracts" / "schema" / "native-author" / "1.1.0" / "examples"


def vectors() -> dict:
    return json.loads((BASE / "vectors.json").read_text(encoding="utf-8"))


def raw(name: str) -> str:
    return (BASE / name).read_text(encoding="utf-8")


def slot_of(document: dict) -> dict:
    """从规则工程里取第一个快照，拼成算摘要需要的包形。"""
    slot = document["materialImports"][0]
    return {key: slot[key]
            for key in ("materials", "assets", "files", "dependencies")}


class ReferenceDigestTests(unittest.TestCase):
    """**最硬的证据**：我算出的摘要必须与已发布的对照值逐字节相同。"""

    def test_material_package_digest(self) -> None:
        package = dn.read_json(raw("material.json"))
        self.assertEqual(dn.material_content_digest(package),
                         vectors()["materialContentDigest"])

    def test_integer_control_digest(self) -> None:
        package = dn.read_json(raw("integer-1.0.0.json"))
        self.assertEqual(dn.material_content_digest(package),
                         vectors()["integerControlContentDigest"])

    def test_same_image_with_integer_12_digest(self) -> None:
        """同一张灯塔图，只把字号从 12.5 改成 12 → 另一个已发布摘要。"""
        package = dn.read_json(raw("material.json"))

        def walk(node):
            if isinstance(node, dict):
                if "fontSize" in node:
                    node["fontSize"] = 12
                for one in node.values():
                    walk(one)
            elif isinstance(node, list):
                for one in node:
                    walk(one)

        walk(package)
        self.assertEqual(dn.material_content_digest(package),
                         vectors()["sameImageWithInteger12ContentDigest"])

    def test_snapshot_digest(self) -> None:
        document = dn.read_json(raw("rules-snapshot.json"))
        self.assertEqual(dn.material_content_digest(slot_of(document)),
                         vectors()["snapshotContentDigest"])


class SpellingTests(unittest.TestCase):
    """`12.5` / `12.50` / `1.25e1` 三种拼写 → 同一个规范文本与同一个摘要。"""

    def test_all_valid_spellings_share_one_digest(self) -> None:
        expected = vectors()["materialContentDigest"]
        for spelling in vectors()["validSpellings"]:
            text = raw("material.json").replace("12.5", spelling, 1)
            package = dn.read_json(text)
            self.assertEqual(dn.material_content_digest(package), expected,
                             f"{spelling} 应规范成同一摘要")

    def test_canonical_token_is_12_5(self) -> None:
        self.assertEqual(vectors()["canonicalToken"], "12.5")
        for spelling in vectors()["validSpellings"]:
            package = dn.read_json(
                raw("material.json").replace("12.5", spelling, 1))
            found = dn.font_paths(package["materials"], ("materials",))
            self.assertEqual(len(found), 1)
            path = next(iter(found))
            node = package
            for step in path:
                node = node[step]
            token = dn.canonical_text(node, found, path)
            self.assertEqual(token, "12.5")


class RejectionTests(unittest.TestCase):
    """不可往返 / 越界 / 非字号位置的小数都要**报原字段**。"""

    def _expect_reject(self, spelling: str, needle: str) -> str:
        package = dn.read_json(raw("material.json").replace("12.5", spelling, 1))
        with self.assertRaises(dn.DecimalLexemeError) as caught:
            dn.material_content_digest(package)
        message = str(caught.exception)
        self.assertIn(needle, message)
        return message

    def test_cannot_round_trip(self) -> None:
        message = self._expect_reject("0.10000000000000001", "往返")
        self.assertIn("style.fontSize", message, "必须报告原字段路径")

    def test_underflow_becomes_zero(self) -> None:
        self._expect_reject("1e-400", "往返")

    def test_zero_and_negative_out_of_range(self) -> None:
        self._expect_reject("0", "范围")
        self._expect_reject("-3", "范围")

    def test_decimal_outside_font_size_rejected(self) -> None:
        package = dn.read_json(raw("material.json"))
        package["materials"][0]["body"]["cardAttributes"]["cost"]["default"] = \
            Decimal("1.0")
        with self.assertRaises(dn.DecimalLexemeError) as caught:
            dn.material_content_digest(package)
        self.assertIn("fontSize", str(caught.exception),
                      "消息里要说明只有字号位置接受小数")

    def test_duplicate_key_rejected(self) -> None:
        with self.assertRaises(dn.DecimalLexemeError):
            dn.read_json('{"a": 1, "a": 2}')

    def test_non_standard_constant_rejected(self) -> None:
        with self.assertRaises(dn.DecimalLexemeError):
            dn.read_json('{"a": NaN}')


class LexemePreservationTests(unittest.TestCase):
    def test_parse_float_stays_decimal(self) -> None:
        got = dn.read_json('{"v": 0.1}')
        self.assertIsInstance(got["v"], Decimal)

    def test_integer_stays_integer(self) -> None:
        got = dn.read_json('{"v": 12}')
        self.assertIsInstance(got["v"], int)


class FontPathTests(unittest.TestCase):
    """只有 material 定义、appearance 1.0.0、命名面才产生字号路径。"""

    def _paths(self, definitions) -> set:
        return dn.font_paths(definitions, ("materials",))

    def test_ignores_non_material_kind(self) -> None:
        definitions = [{"kind": "region", "id": "r",
                        "body": {"appearance": {"version": "1.0.0", "forms": [
                            {"formId": "f", "faces": [
                                {"faceId": "a", "style": {"fontSize": 12}}]}]}}}]
        self.assertEqual(self._paths(definitions), set())

    def test_ignores_other_appearance_version(self) -> None:
        definitions = [{"kind": "material", "id": "m",
                        "body": {"appearance": {"version": "2.0.0", "forms": [
                            {"formId": "f", "faces": [
                                {"faceId": "a", "style": {"fontSize": 12}}]}]}}}]
        self.assertEqual(self._paths(definitions), set())

    def test_requires_named_ids(self) -> None:
        definitions = [{"kind": "material", "id": "m",
                        "body": {"appearance": {"version": "1.0.0", "forms": [
                            {"formId": " ", "faces": [
                                {"faceId": "a", "style": {"fontSize": 12}}]}]}}}]
        self.assertEqual(self._paths(definitions), set())

    def test_three_carriers_use_same_locator(self) -> None:
        """物料包 / 快照 / 规则原文三种载体都用同一套定位。"""
        for name in ("material.json", "rules-snapshot.json", "rules-inline.json"):
            document = dn.read_json(raw(name))
            if "materials" in document:
                definitions = document["materials"]
                prefix = ("materials",)
            else:
                definitions = (document["materialImports"][0]["materials"]
                               or document["document"]["definitions"])
                prefix = (("materialImports", 0, "materials")
                          if document["materialImports"][0]["materials"]
                          else ("document", "definitions"))
            found = dn.font_paths(definitions, prefix)
            self.assertTrue(found, f"{name} 应能找到字号路径")


if __name__ == "__main__":
    unittest.main()
