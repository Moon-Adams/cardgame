"""89 · `cardChoice` 的三条引用控制（PLAN 第 1 条）。

- 参与者映射键**恰等** `participantRefs`（多一个/少一个各有诊断）；
- 区域**确实存在**且是 region；
- `inputField` 非空；形状不外扩（`additionalProperties:false`）。

每条都要落在**作者实际写的那个字段**上（`field_path`），否则作者不知道改哪儿。
"""
from __future__ import annotations

import copy
import json
import pathlib
import sys
import unittest

sys.path.insert(0, "python")
sys.path.insert(0, "tools")
sys.stdout.reconfigure(encoding="utf-8")

from compile_run_driver import build_package  # noqa: E402
from rules_v1.compiler.compile import compile_package  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parents[3]
SAMPLE = (ROOT / "reports/codex/workflow/20261201-r314-probe-and-88"
          / "author-example.json")
CATALOG = ROOT / "packages/contracts/schema/rules-v1/0.2.11/method-catalog.json"


def _compile(document: dict):
    return compile_package(
        build_package(document),
        json.loads(CATALOG.read_text(encoding="utf-8")), {})


def _paths(diagnostics) -> list[str]:
    """取每条诊断定位到的**作者字段路径**。

    `Diagnostic.source` 是 `SourceRef`，字段名是 **camelCase `fieldPath`**
    （不是 `field_path`）—— 我第一次就写错了，拿到空列表还以为"没有定位"。
    """
    out: list[str] = []
    for one in diagnostics:
        source = getattr(one, "source", None)
        field = (getattr(source, "fieldPath", None)
                 or getattr(source, "field_path", None))
        if isinstance(field, str):
            out.append(field)
    return out


def _document(**choice) -> dict:
    document = json.loads(SAMPLE.read_text(encoding="utf-8"))
    block = document["flows"][0]["inputRounds"][0]["cardChoice"]
    block.update(choice)
    return document


class TestCardChoiceReferences(unittest.TestCase):

    def test_sample_is_clean(self):
        compiled, diagnostics = _compile(
            json.loads(SAMPLE.read_text(encoding="utf-8")))
        self.assertIsNotNone(compiled,
                            [getattr(d, "message", "") for d in diagnostics])
        self.assertEqual([getattr(d, "code", "") for d in diagnostics], [])

    def test_participant_keys_must_match_exactly(self):
        """键**多一个**要报，并指到那个键。"""
        document = _document()
        document["flows"][0]["inputRounds"][0]["cardChoice"][
            "regionByPlayer"]["p3"] = "tableA"
        compiled, diagnostics = _compile(document)
        self.assertIsNone(compiled)
        self.assertTrue(
            any("非本轮参与者 p3" in str(getattr(d, "message", ""))
                for d in diagnostics),
            [getattr(d, "message", "") for d in diagnostics])
        self.assertTrue(
            any(one.endswith("regionByPlayer.p3") for one in _paths(diagnostics)),
            f"诊断要落在作者写错的键上：{_paths(diagnostics)}")

    def test_missing_participant_is_reported(self):
        """键**少一个**也要报（有人永远选不了牌）。"""
        document = _document()
        del document["flows"][0]["inputRounds"][0]["cardChoice"][
            "regionByPlayer"]["p2"]
        compiled, diagnostics = _compile(document)
        self.assertIsNone(compiled)
        self.assertTrue(
            any("缺参与者 p2" in str(getattr(d, "message", ""))
                for d in diagnostics),
            [getattr(d, "message", "") for d in diagnostics])

    def test_unknown_region_is_reported(self):
        document = _document()
        document["flows"][0]["inputRounds"][0]["cardChoice"][
            "regionByPlayer"]["p2"] = "noSuchRegion"
        compiled, diagnostics = _compile(document)
        self.assertIsNone(compiled)
        self.assertTrue(
            any("不是已定义的区域" in str(getattr(d, "message", ""))
                for d in diagnostics),
            [getattr(d, "message", "") for d in diagnostics])
        self.assertTrue(
            any(one.endswith("regionByPlayer.p2") for one in _paths(diagnostics)),
            f"诊断要落在出错的那个参与者上：{_paths(diagnostics)}")

    def test_empty_input_field_is_reported(self):
        document = _document(inputField="")
        compiled, diagnostics = _compile(document)
        self.assertIsNone(compiled)
        self.assertTrue(
            any(one.endswith("cardChoice.inputField")
                for one in _paths(diagnostics)),
            f"诊断要落在 inputField 上：{_paths(diagnostics)}")

    def test_unknown_key_is_rejected(self):
        document = _document()
        document["flows"][0]["inputRounds"][0]["cardChoice"]["extra"] = 1
        compiled, diagnostics = _compile(document)
        self.assertIsNone(compiled)
        self.assertTrue(
            any("不接受字段 extra" in str(getattr(d, "message", ""))
                for d in diagnostics),
            [getattr(d, "message", "") for d in diagnostics])

    def test_missing_card_choice_keeps_old_behaviour(self):
        """**省略** `cardChoice` = 不是选牌轮，既有行为一字不变。"""
        document = json.loads(SAMPLE.read_text(encoding="utf-8"))
        del document["flows"][0]["inputRounds"][0]["cardChoice"]
        compiled, diagnostics = _compile(document)
        self.assertIsNotNone(
            compiled, [getattr(d, "message", "") for d in diagnostics])


if __name__ == "__main__":
    unittest.main()
