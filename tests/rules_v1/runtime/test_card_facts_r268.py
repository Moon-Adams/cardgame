"""R268-1：段提交记录 `card_facing_set` / `card_form_set`，含实例与前后值；
结果段失败时不产生这些事实（撤回同段动作）。"""
from __future__ import annotations

import unittest

from rules_v1.domain import match as match_domain
from rules_v1.model.instance import MatchState
from rules_v1.model.representations import CompiledPackage
from rules_v1.runtime import region_segment_execution as segments
from rules_v1.runtime.match_runtime import MatchRuntime

CARD_INDEX = {
    "definitions": {"card_t": {"rank": {"type": "integer", "integerMin": 0,
                                        "integerMax": 10}}},
    "instances": {
        "left": {"definitionId": "card_t", "initialValues": {"rank": 3},
                 "initialForm": "plain"},
        "right": {"definitionId": "card_t", "initialValues": {"rank": 5},
                  "initialForm": "plain"},
    },
    "formRules": {"card_t": {
        "initial": "plain",
        "transitions": [{"from": "plain", "to": "strong", "set": {"rank": 8}}],
    }},
}

BINDINGS = (
    {"id": "flip1", "flowId": "main", "eventId": "e1",
     "receiverBinding": {"instanceId": "left", "kind": "material"},
     "methodBinding": {"methodId": "T.CARD_FLIP"},
     "parameters": {"facing": "face_down"}},
    {"id": "form1", "flowId": "main", "eventId": "e1",
     "receiverBinding": {"instanceId": "left", "kind": "material"},
     "methodBinding": {"methodId": "T.FORM"},
     "parameters": {"form": "strong"}},
)


def _runtime() -> MatchRuntime:
    compiled = CompiledPackage(
        schemaVersion="0.2.9", semanticVersion="0.2.9", packageId="pkg",
        authorDigest="d", compilerVersion="t", methodBindings=BINDINGS,
        flowIndex={"main": {"id": "main", "states": ["s1", "s2"]}},
        eventIndex={"e1": {"id": "e1", "binding": {"state": "s1"},
                           "control": {"transition": "s2"}}},
        cardIndex=CARD_INDEX,
    )
    state = MatchState(match_id="m", package_ref="pkg",
                       semantic_version="0.2.9", lifecycle="active",
                       players=("p1",),
                       cardValues={"left": {"rank": 3}, "right": {"rank": 5}},
                       cardForms={"left": "plain", "right": "plain"})
    state = match_domain.create_region(state, "board", "board")
    state = match_domain.insert_unplaced(state, "left", "board", facing="face_up")
    state = match_domain.insert_unplaced(state, "right", "board", facing="face_up")
    return MatchRuntime(state=state, compiled=compiled)


def _call(method_id, receiver, **params):
    return segments.RegionMethodCall(method_id, receiver, params)


def _by_kind(facts, kind):
    return [f for f in facts if f.get("kind") == kind]


class TestCardFacts(unittest.TestCase):
    def test_flip_fact_has_instance_and_before_after(self):
        rt = _runtime()
        result = segments.execute_region_segments(
            rt, [_call("T.CARD_FLIP", "left", facing="face_down")], [])
        facts = _by_kind(result.facts, "card_facing_set")
        self.assertEqual(len(facts), 1)
        fact = facts[0]
        self.assertEqual(fact["instance"], "left")
        self.assertEqual(fact["beforeFacing"], "face_up")
        self.assertEqual(fact["afterFacing"], "face_down")
        self.assertEqual(fact["region"], "board")

    def test_same_facing_records_equal_before_after(self):
        """同面请求也如实记录（契约：如实给相同前后值）。"""
        rt = _runtime()
        result = segments.execute_region_segments(
            rt, [_call("T.CARD_FLIP", "left", facing="face_up")], [])
        fact = _by_kind(result.facts, "card_facing_set")[0]
        self.assertEqual(fact["beforeFacing"], "face_up")
        self.assertEqual(fact["afterFacing"], "face_up")

    def test_form_fact_has_form_and_values(self):
        rt = _runtime()
        result = segments.execute_region_segments(
            rt, [], [_call("T.FORM", "left", form="strong")])
        facts = _by_kind(result.facts, "card_form_set")
        self.assertEqual(len(facts), 1)
        fact = facts[0]
        self.assertEqual(fact["instance"], "left")
        self.assertEqual(fact["beforeForm"], "plain")
        self.assertEqual(fact["afterForm"], "strong")
        self.assertEqual(fact["beforeValues"], {"rank": 3})
        self.assertEqual(fact["afterValues"], {"rank": 8})

    def test_result_failure_produces_no_card_facts(self):
        """结果段失败 → 没有 card_form_set（撤回同段动作），且已付事实仍在。"""
        rt = _runtime()
        result = segments.execute_region_segments(
            rt,
            [_call("T.CARD_FLIP", "left", facing="face_down")],
            [_call("T.FORM", "right", form="ghost")],
        )
        self.assertEqual(result.status, "result_error")
        self.assertEqual(_by_kind(result.facts, "card_form_set"), [])
        # 支付段的翻面事实保留（已付）
        self.assertEqual(len(_by_kind(result.facts, "card_facing_set")), 1)

    def test_right_card_never_appears_in_facts(self):
        rt = _runtime()
        result = segments.execute_region_segments(
            rt,
            [_call("T.CARD_FLIP", "left", facing="face_down")],
            [_call("T.FORM", "left", form="strong")],
        )
        for fact in result.facts:
            if fact.get("kind") in ("card_facing_set", "card_form_set"):
                self.assertEqual(fact["instance"], "left")


if __name__ == "__main__":
    unittest.main()
