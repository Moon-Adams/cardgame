"""R267-1：允许面 `face_up`/`face_down` 在编译与运行共用；`sideways` 拒绝且状态原样。"""
from __future__ import annotations

import unittest

from rules_v1.domain import match as match_domain
from rules_v1.domain.errors import BusinessFailure
from rules_v1.model.instance import MatchState
from rules_v1.runtime import wiring
from rules_v1.runtime.region_method_plan import plan_card_flip


def _board():
    state = MatchState(match_id="m", package_ref="pkg", semantic_version="0.2.9")
    state = match_domain.create_region(state, "board", "board")
    state = match_domain.insert_unplaced(state, "left", "board", facing="face_up")
    state = match_domain.insert_unplaced(state, "right", "board", facing="face_up")
    return state


class TestSharedFacingWhitelist(unittest.TestCase):
    def test_whitelist_is_exactly_two_values(self):
        self.assertEqual(tuple(wiring.CARD_FACINGS), ("face_up", "face_down"))

    def test_is_card_facing_receives_both_allowed(self):
        for value in ("face_up", "face_down"):
            self.assertTrue(wiring.is_card_facing(value))

    def test_is_card_facing_rejects_others(self):
        for value in ("sideways", "", None, 1, True, "FACE_UP"):
            self.assertFalse(wiring.is_card_facing(value), value)

    def test_plan_rejects_sideways_and_preserves_state(self):
        state = _board()
        before = (dict(state.placements), dict(state.regions))
        with self.assertRaises(BusinessFailure):
            plan_card_flip(state, "left", {"facing": "sideways"})
        self.assertEqual((dict(state.placements), dict(state.regions)), before)

    def test_plan_accepts_both_allowed_facings(self):
        for facing in wiring.CARD_FACINGS:
            state = _board()
            out = plan_card_flip(state, "left", {"facing": facing})
            self.assertEqual(out.placements["left"].facing, facing)


if __name__ == "__main__":
    unittest.main()
