"""17C 出牌回合：合法出牌与比大小。

关键：`compare` 是**四值**结果，`incomparable` 不等于 less，
也不能用 `not(relation == "greater")` 之外的方式推断。
"""
from __future__ import annotations

import unittest

from rules_v1.domain.errors import BusinessFailure
from rules_v1.query.pattern_dictionary import (
    GroupSpec, PatternDefinition, PatternDictionary, SequenceSpec, primary, recognize,
)
from rules_v1.runtime.doudizhu_turn import play

ORDER = tuple("3 4 5 6 7 8 9 10 J Q K A 2 小王 大王".split())


def dictionary() -> PatternDictionary:
    return PatternDictionary(
        dictionary_id="d", version="1", rank_order=ORDER,
        patterns=(
            PatternDefinition(
                pattern_id="single",
                sequence=SequenceSpec(length=1, field="rank", step=1),
                tier=1),
        ),
    )


def index():
    return {card: {"rank": card} for card in ORDER}


def table_of(card: str):
    d = dictionary()
    return primary(d, recognize(d, index(), [card]))


class TestLeading(unittest.TestCase):
    def test_any_declared_pattern_leads(self):
        result = play(dictionary(), index(), ["7"])
        self.assertTrue(result.accepted)
        self.assertEqual(result.pattern_id, "single")

    def test_empty_play_is_rejected(self):
        self.assertFalse(play(dictionary(), index(), []).accepted)

    def test_illegal_shape_is_rejected(self):
        result = play(dictionary(), index(), ["5", "6"])
        self.assertFalse(result.accepted)
        self.assertIn("declared pattern", result.reason)


class TestBeating(unittest.TestCase):
    def test_higher_single_beats_lower(self):
        result = play(dictionary(), index(), ["9"], table_of("5"))
        self.assertTrue(result.accepted)
        self.assertEqual(result.relation, "greater")

    def test_lower_single_does_not_beat(self):
        result = play(dictionary(), index(), ["3"], table_of("5"))
        self.assertFalse(result.accepted)
        self.assertEqual(result.relation, "less")

    def test_equal_does_not_beat(self):
        result = play(dictionary(), index(), ["5"], table_of("5"))
        self.assertFalse(result.accepted)
        self.assertEqual(result.relation, "equal")

    def test_ace_beats_king(self):
        self.assertTrue(play(dictionary(), index(), ["A"], table_of("K")).accepted)

    def test_two_beats_ace(self):
        self.assertTrue(play(dictionary(), index(), ["2"], table_of("A")).accepted)

    def test_joker_beats_two(self):
        self.assertTrue(play(dictionary(), index(), ["小王"], table_of("2")).accepted)


class TestIncomparableIsItsOwnOutcome(unittest.TestCase):
    """`incomparable` 是第三种状态：跨牌型且字典未声明压制。它不是「小」。"""

    def _dictionary(self) -> PatternDictionary:
        return PatternDictionary(
            dictionary_id="d", version="1", rank_order=ORDER,
            patterns=(
                PatternDefinition(
                    pattern_id="single",
                    sequence=SequenceSpec(length=1, field="rank", step=1),
                    tier=1),
                PatternDefinition(
                    pattern_id="pair",
                    groups=(GroupSpec(count=2, field="rank", same_value=True),),
                    tier=2),
            ),
        )

    def _index(self):
        return {"a": {"rank": "5"}, "b": {"rank": "5"}, "c": {"rank": "9"}}

    def test_single_against_pair_is_incomparable(self):
        d = self._dictionary()
        idx = self._index()
        table = primary(d, recognize(d, idx, ["a", "b"]))
        self.assertEqual(table.pattern_id, "pair")
        result = play(d, idx, ["c"], table)
        self.assertFalse(result.accepted)
        self.assertEqual(result.relation, "incomparable")

    def test_incomparable_is_not_reported_as_less(self):
        """四值结果不能被压成「大/小」两态。"""
        d = self._dictionary()
        idx = self._index()
        table = primary(d, recognize(d, idx, ["a", "b"]))
        result = play(d, idx, ["c"], table)
        self.assertNotEqual(result.relation, "less")
        self.assertNotEqual(result.relation, "greater")

    def test_incomparable_reason_names_suppression(self):
        d = self._dictionary()
        idx = self._index()
        table = primary(d, recognize(d, idx, ["a", "b"]))
        result = play(d, idx, ["c"], table)
        self.assertIn("no suppression", result.reason)


class TestGuards(unittest.TestCase):
    def test_unknown_card_is_an_error(self):
        with self.assertRaises(BusinessFailure):
            play(dictionary(), index(), ["不存在的牌"])

    def test_duplicate_card_in_play_is_rejected(self):
        result = play(dictionary(), index(), ["5", "5"])
        self.assertFalse(result.accepted)
        self.assertIn("duplicate", result.reason)


if __name__ == "__main__":
    unittest.main()
