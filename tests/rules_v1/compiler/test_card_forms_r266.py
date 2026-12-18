"""90：`cardForms` 编译校验与 `cardIndex.formRules` / `initialForm` 产出。

依据：
- 0.2.9 `author-package.schema.json` `$defs.CardFormRules`；
- 0.2.9 `compiled-package.schema.json` L238 `cardIndex.formRules`、
  L225 `cardIndex.instances[instanceId].initialForm`；
- R266 工单：按 `(from,to)` 判重，同一起点可去不同目标。
"""
from __future__ import annotations

import unittest
from dataclasses import replace

from rules_v1.compiler.compile import compile_package
from rules_v1.model.representations import AuthorPackage, Definition


def _appearance(*form_ids: str) -> dict:
    return {
        "version": "1.0.0",
        "forms": [{"formId": fid, "faces": [{"faceId": "front",
                                             "style": {"text": fid}}]}
                  for fid in form_ids],
    }


def _card_definition(card_forms=None, attrs=None, forms=("plain", "strong")):
    body: dict = {"materialKind": "card"}
    body["appearance"] = _appearance(*forms)
    body["cardAttributes"] = attrs if attrs is not None else {
        # R267-1 的契约例子：rank 范围 0—10，8 应通过。
        "rank": {"type": "integer", "default": 3,
                 "integerMin": 0, "integerMax": 10,
                 "writes": {"T.FORM": ["set"]}},
    }
    if card_forms is not None:
        body["cardForms"] = card_forms
    return Definition("material", "card_t", body=body)


def _pkg(definition, cards=None):
    return AuthorPackage(
        schemaVersion="0.2.9",
        semanticVersion="0.2.9",
        packageId="p1",
        revision=1,
        definitions=[definition],
        flows=[{"id": "main", "states": ["s1", "s2"]}],
        events=[],
        invocations=[],
        queries=[],
        initialSetup={
            "cards": cards if cards is not None else [
                {"id": "left", "definitionId": "card_t"},
                {"id": "right", "definitionId": "card_t"},
            ],
            "players": [], "regions": [],
        },
    )


def _catalog() -> dict:
    return {"schemaVersion": "0.2.9", "version": "0.2.9",
            "methods": [], "queryConfigs": [], "composeConfigs": []}


def _compile(definition, cards=None):
    return compile_package(_pkg(definition, cards), _catalog(), {})


class TestCardFormsCompiled(unittest.TestCase):
    def test_valid_card_forms_produce_form_rules(self):
        definition = _card_definition({
            "initial": "plain",
            "transitions": [{"from": "plain", "to": "strong",
                             "set": {"rank": 8}}],
        })
        compiled, diags = _compile(definition)
        self.assertEqual([d.code for d in diags if d.code == "COMPILE-012"], [])
        rules = compiled.cardIndex["formRules"]["card_t"]
        self.assertEqual(rules["initial"], "plain")
        self.assertEqual(rules["transitions"],
                         [{"from": "plain", "to": "strong",
                           "set": {"rank": 8}}])

    def test_instances_get_initial_form_from_definition(self):
        definition = _card_definition({"initial": "plain", "transitions": []})
        compiled, diags = _compile(definition)
        self.assertEqual([d.code for d in diags if d.code == "COMPILE-012"], [])
        for card_id in ("left", "right"):
            self.assertEqual(
                compiled.cardIndex["instances"][card_id]["initialForm"], "plain")

    def test_instance_explicit_initial_form_wins(self):
        definition = _card_definition({"initial": "plain", "transitions": []})
        compiled, diags = _compile(definition, cards=[
            {"id": "left", "definitionId": "card_t", "initialForm": "strong"},
            {"id": "right", "definitionId": "card_t"},
        ])
        self.assertEqual([d.code for d in diags if d.code == "COMPILE-012"], [])
        self.assertEqual(
            compiled.cardIndex["instances"]["left"]["initialForm"], "strong")
        self.assertEqual(
            compiled.cardIndex["instances"]["right"]["initialForm"], "plain")

    def test_same_from_to_different_targets_allowed(self):
        """同一起点可以去不同目标（按 (from,to) 判重）。"""
        definition = _card_definition({
            "initial": "plain",
            "transitions": [{"from": "plain", "to": "strong"},
                            {"from": "strong", "to": "plain"}],
        }, forms=("plain", "strong"))
        _, diags = _compile(definition)
        self.assertEqual([d.code for d in diags if d.code == "COMPILE-012"], [])


class TestCardFormsRejected(unittest.TestCase):
    def test_unknown_initial_form(self):
        definition = _card_definition({"initial": "ghost", "transitions": []})
        _, diags = _compile(definition)
        self.assertTrue(any(d.code == "COMPILE-012" for d in diags))

    def test_unknown_transition_target(self):
        definition = _card_definition({
            "initial": "plain",
            "transitions": [{"from": "plain", "to": "ghost"}],
        })
        _, diags = _compile(definition)
        self.assertTrue(any(d.code == "COMPILE-012" for d in diags))

    def test_duplicate_pair_rejected(self):
        definition = _card_definition({
            "initial": "plain",
            "transitions": [{"from": "plain", "to": "strong"},
                            {"from": "plain", "to": "strong"}],
        })
        _, diags = _compile(definition)
        self.assertTrue(any(d.code == "COMPILE-012" for d in diags))

    def test_set_undeclared_field_rejected(self):
        definition = _card_definition({
            "initial": "plain",
            "transitions": [{"from": "plain", "to": "strong",
                             "set": {"ghost": 8}}],
        })
        _, diags = _compile(definition)
        self.assertTrue(any(d.code == "COMPILE-012" for d in diags))

    def test_set_without_form_write_grant_rejected(self):
        definition = _card_definition({
            "initial": "plain",
            "transitions": [{"from": "plain", "to": "strong",
                             "set": {"rank": 8}}],
        }, attrs={"rank": {"type": "integer", "default": 3,
                           "integerMin": 0, "integerMax": 10,
                           "writes": {"H.WRITE": ["set"]}}})
        _, diags = _compile(definition)
        self.assertTrue(any(d.code == "COMPILE-012" for d in diags))

    def test_instance_initial_form_not_in_definition(self):
        definition = _card_definition({"initial": "plain", "transitions": []},
                                      forms=("plain", "strong"))
        _, diags = _compile(definition, cards=[
            {"id": "left", "definitionId": "card_t", "initialForm": "ghost"},
        ])
        self.assertTrue(any(d.code == "COMPILE-012" for d in diags))


if __name__ == "__main__":
    unittest.main()
