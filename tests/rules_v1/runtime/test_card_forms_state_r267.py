"""R267-2（选项 A）：`MatchState.cardForms` 由编译实例的 `initialForm` 初始化。

- 有形态的实例出现在表里，值就是 `initialForm`；
- 没有形态的实例**不出现**；
- 旧包/未传 `card_index` → 空表，行为不变。
"""
from __future__ import annotations

import unittest

from rules_v1.model.representations import AuthorPackage, Definition
from rules_v1.runtime.init import initialize_card_forms, initialize_match


def _package() -> AuthorPackage:
    return AuthorPackage(
        schemaVersion="0.2.9", semanticVersion="0.2.9",
        packageId="pkg", revision=1,
        definitions=[
            Definition("material", "card_t", body={
                "materialKind": "card",
                "appearance": {"version": "1.0.0", "forms": [
                    {"formId": "plain", "faces": [{"faceId": "f",
                                                   "style": {"text": "p"}}]},
                    {"formId": "strong", "faces": [{"faceId": "f",
                                                    "style": {"text": "s"}}]},
                ]},
                "cardAttributes": {"rank": {"type": "integer", "default": 3}},
                "cardForms": {"initial": "plain", "transitions": [
                    {"from": "plain", "to": "strong", "set": {"rank": 8}},
                ]},
            }),
        ],
        flows=[{"id": "main", "states": ["s1"]}],
        events=[], invocations=[], queries=[],
        initialSetup={
            "cards": [{"id": "left", "definitionId": "card_t"},
                      {"id": "right", "definitionId": "card_t",
                       "initialForm": "strong"}],
            "players": [], "regions": [],
        },
    )


def _card_index() -> dict:
    return {
        "definitions": {"card_t": {"rank": {"type": "integer", "default": 3}}},
        "instances": {
            "left": {"definitionId": "card_t", "initialValues": {"rank": 3},
                     "initialForm": "plain"},
            "right": {"definitionId": "card_t", "initialValues": {"rank": 3},
                      "initialForm": "strong"},
        },
        "formRules": {"card_t": {"initial": "plain", "transitions": []}},
    }


class TestCardFormsInitialized(unittest.TestCase):
    def test_instances_carry_initial_form(self):
        result = initialize_match(_package(), card_index=_card_index())
        self.assertEqual(dict(result.state.cardForms),
                         {"left": "plain", "right": "strong"})

    def test_instance_without_form_is_omitted(self):
        index = _card_index()
        del index["instances"]["left"]["initialForm"]
        forms = initialize_card_forms(type("C", (), {"cardIndex": index})())
        self.assertNotIn("left", forms)
        self.assertEqual(forms["right"], "strong")

    def test_old_package_gets_empty_table(self):
        result = initialize_match(_package())
        self.assertEqual(dict(result.state.cardForms), {})

    def test_no_card_index_gives_empty_table(self):
        self.assertEqual(initialize_card_forms(object()), {})

    def test_two_matches_do_not_share_form_table(self):
        a = initialize_match(_package(), card_index=_card_index())
        b = initialize_match(_package(), card_index=_card_index())
        self.assertIsNot(a.state.cardForms, b.state.cardForms)


if __name__ == "__main__":
    unittest.main()
