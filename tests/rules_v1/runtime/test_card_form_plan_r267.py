"""90：`plan_card_form` 的局部规划测试（T.FORM 纯候选计算）。

依据 0.2.9 `T.FORM`：`directWrites` = `material.currentForm` + `material.fields`，
即只改**目标实例**的形态与获准字段；当前形态从**本段候选**取。
"""
from __future__ import annotations

import unittest

from rules_v1.domain.errors import BusinessFailure
from rules_v1.model.instance import MatchState
from rules_v1.runtime.region_method_plan import plan_card_form

RULES = {
    "card_t": {
        "initial": "plain",
        "transitions": [
            {"from": "plain", "to": "strong", "set": {"rank": 8}},
            {"from": "strong", "to": "plain"},
        ],
    },
}


def _state(forms=None, values=None) -> MatchState:
    return MatchState(
        match_id="m", package_ref="pkg", semantic_version="0.2.9",
        cardValues=values if values is not None else {
            "left": {"rank": 3},
            "right": {"rank": 5},
        },
        cardForms=forms if forms is not None else {
            "left": "plain", "right": "plain",
        },
    )


class TestPlanCardForm(unittest.TestCase):
    def test_transition_sets_form_and_granted_field(self):
        out = plan_card_form(_state(), RULES, "card_t", "left", {"form": "strong"})
        self.assertEqual(out.cardForms["left"], "strong")
        self.assertEqual(out.cardValues["left"]["rank"], 8)

    def test_only_target_instance_changes(self):
        out = plan_card_form(_state(), RULES, "card_t", "left", {"form": "strong"})
        # 另一张牌的形态与点数都不动
        self.assertEqual(out.cardForms["right"], "plain")
        self.assertEqual(out.cardValues["right"]["rank"], 5)

    def test_transition_without_set_keeps_fields(self):
        state = _state(forms={"left": "strong", "right": "plain"},
                       values={"left": {"rank": 8}, "right": {"rank": 5}})
        out = plan_card_form(state, RULES, "card_t", "left", {"form": "plain"})
        self.assertEqual(out.cardForms["left"], "plain")
        self.assertEqual(out.cardValues["left"]["rank"], 8)

    def test_pure_function_does_not_mutate_input(self):
        state = _state()
        plan_card_form(state, RULES, "card_t", "left", {"form": "strong"})
        self.assertEqual(state.cardForms["left"], "plain")
        self.assertEqual(state.cardValues["left"]["rank"], 3)


class TestPlanCardFormRejected(unittest.TestCase):
    def test_missing_transition_rejected(self):
        with self.assertRaises(BusinessFailure):
            plan_card_form(_state(), RULES, "card_t", "left", {"form": "plain"})

    def test_unknown_target_form_rejected(self):
        with self.assertRaises(BusinessFailure):
            plan_card_form(_state(), RULES, "card_t", "left", {"form": "ghost"})

    def test_instance_without_current_form_rejected(self):
        state = _state(forms={})
        with self.assertRaises(BusinessFailure):
            plan_card_form(state, RULES, "card_t", "left", {"form": "strong"})

    def test_definition_without_rules_rejected(self):
        with self.assertRaises(BusinessFailure):
            plan_card_form(_state(), RULES, "other_t", "left", {"form": "strong"})

    def test_missing_form_parameter_rejected(self):
        with self.assertRaises(BusinessFailure):
            plan_card_form(_state(), RULES, "card_t", "left", {})


if __name__ == "__main__":
    unittest.main()
