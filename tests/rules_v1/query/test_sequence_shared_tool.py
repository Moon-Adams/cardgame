"""EC-03：牌型字典的连续判断与判定工具共用同一实现。"""
from __future__ import annotations

import unittest

from rules_v1.query import pattern_dictionary as module
from rules_v1.query.pattern_dictionary import (
    PatternDefinition, PatternDictionary, SequenceSpec, recognize,
)
from rules_v1.query.predicates import consecutive

ORDER = tuple("3 4 5 6 7 8 9 10 J Q K A 2 小王 大王".split())


def dictionary(step: int = 1):
    return PatternDictionary(
        dictionary_id="d", version="1", rank_order=ORDER,
        patterns=(
            PatternDefinition(
                pattern_id="straight",
                sequence=SequenceSpec(length=5, field="rank", step=step,
                                      allowed=ORDER[:12]),
                tier=1,
            ),
        ),
    )


def matches(values, step: int = 1):
    index = {f"c{i}": {"rank": value} for i, value in enumerate(values)}
    return tuple(m.pattern_id for m in recognize(dictionary(step), index, list(index)))


class TestSequenceUsesSharedTool(unittest.TestCase):
    """EC-03：成员连续与组键连续必须走**同一个基础工具**，不再各写一份差循环。"""

    def test_dictionary_imports_the_shared_tool(self):
        self.assertIs(module.consecutive, consecutive)

    def test_ordered_is_recognised(self):
        self.assertEqual(matches(("3", "4", "5", "6", "7")), ("straight",))

    def test_gap_is_rejected(self):
        self.assertEqual(matches(("3", "4", "5", "6", "8")), ())

    def test_shuffled_input_still_matches(self):
        self.assertEqual(matches(("7", "3", "5", "4", "6")), ("straight",))

    def test_duplicate_is_rejected(self):
        self.assertEqual(matches(("3", "3", "4", "5", "6")), ())

    def test_allowed_range_excludes_two_and_jokers(self):
        self.assertEqual(matches(("10", "J", "Q", "K", "A")), ("straight",))
        self.assertEqual(matches(("J", "Q", "K", "A", "2")), ())

    def test_wrong_length_is_rejected(self):
        self.assertEqual(matches(("3", "4", "5", "6")), ())

    def test_behaviour_matches_the_tool_directly(self):
        """对偶性质：字典判定为连续 ⇔ 工具判定为连续。"""
        samples = [
            ("3", "4", "5", "6", "7"),
            ("3", "4", "5", "6", "8"),
            ("3", "3", "4", "5", "6"),
            ("10", "J", "Q", "K", "A"),
        ]
        for values in samples:
            with self.subTest(values=values):
                by_tool = consecutive(values, ORDER, 1)
                by_dictionary = bool(matches(values))
                self.assertEqual(by_tool, by_dictionary)

    def test_unknown_value_is_an_error_not_a_mismatch(self):
        """未知取值是**错误**，不能悄悄当作"不连续"。"""
        index = {f"c{i}": {"rank": value}
                 for i, value in enumerate(("3", "4", "5", "6", "unknown"))}
        with self.assertRaises(Exception):
            recognize(dictionary(), index, list(index))


if __name__ == "__main__":
    unittest.main()
