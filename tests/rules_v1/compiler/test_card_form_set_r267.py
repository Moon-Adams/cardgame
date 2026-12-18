"""R267-1：`cardForms.transitions[].set` 的值按声明类型与值域核。

按交接原文：`rank` 范围 0—10 时 **8 通过**，**`false` 与 `11` 都须报到
`transitions[i].set.rank`**。
"""
from __future__ import annotations

import unittest

from rules_v1.compiler.compile import compile_package
from rules_v1.model.representations import AuthorPackage, Definition


def _package(rank_value) -> AuthorPackage:
    return AuthorPackage(
        schemaVersion="0.2.9", semanticVersion="0.2.9",
        packageId="p1", revision=1,
        definitions=[
            Definition("material", "card_t", body={
                "materialKind": "card",
                "appearance": {"version": "1.0.0", "forms": [
                    {"formId": "plain", "faces": [{"faceId": "f",
                                                   "style": {"text": "p"}}]},
                    {"formId": "strong", "faces": [{"faceId": "f",
                                                    "style": {"text": "s"}}]},
                ]},
                "cardAttributes": {
                    "rank": {"type": "integer", "default": 3,
                             "integerMin": 0, "integerMax": 10,
                             "writes": {"T.FORM": ["set"]}},
                },
                "cardForms": {"initial": "plain", "transitions": [
                    {"from": "plain", "to": "strong", "set": {"rank": rank_value}},
                ]},
            }),
        ],
        flows=[{"id": "main", "states": ["s1"]}],
        events=[], invocations=[], queries=[],
        initialSetup={"cards": [{"id": "left", "definitionId": "card_t"}],
                      "players": [], "regions": []},
    )


def _catalog() -> dict:
    return {"schemaVersion": "0.2.9", "version": "0.2.9",
            "methods": [], "queryConfigs": [], "composeConfigs": []}


def _codes(rank_value):
    _, diags = compile_package(_package(rank_value), _catalog(), {})
    return [d for d in diags if d.code == "COMPILE-012"]


class TestFormSetValues(unittest.TestCase):
    def test_value_in_range_passes(self):
        self.assertEqual(_codes(8), [])

    def test_bool_false_is_reported_at_set_rank(self):
        bad = _codes(False)
        self.assertTrue(bad, "false 必须被报到")
        self.assertIn("transitions[0].set.rank", bad[0].message)

    def test_out_of_range_eleven_is_reported_at_set_rank(self):
        bad = _codes(11)
        self.assertTrue(bad, "11 必须被报到")
        self.assertIn("transitions[0].set.rank", bad[0].message)

    def test_zero_is_a_legal_value(self):
        """0 是合法值，不能因为"假值"被跳过或误拒。"""
        self.assertEqual(_codes(0), [])


if __name__ == "__main__":
    unittest.main()
