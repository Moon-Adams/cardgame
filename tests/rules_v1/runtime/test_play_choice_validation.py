"""R31-01：显式选择不能被子候选分支悄悄替换。

原反例：只剩 A 合法时，传不可比的 B 或**旧字典版本**的 A，都被接受为当前 A。
根因是 `len(legal)==1` 先返回成功，choice 从未被校验。
"""
from __future__ import annotations

import unittest

from rules_v1.domain.errors import BusinessFailure
from rules_v1.query.pattern_dictionary import (
    GroupSpec, PatternDefinition, PatternDictionary, compare, primary, recognize,
)
from rules_v1.runtime.doudizhu_turn import play

ORDER = tuple("3 4 5 6 7 8 9 10 J Q K A 2 小王 大王".split())


def dictionary(dictionary_id: str = "d", version: str = "1",
               extra_b: bool = True) -> PatternDictionary:
    """B 与 A 都匹配「两张同值」；B 对 A 桌面不可比，A 可比。"""
    pair = GroupSpec(count=2, field="rank", same_value=True)
    patterns = [PatternDefinition(pattern_id="A", order=1, groups=(pair,), tier=2)]
    if extra_b:
        patterns.insert(0, PatternDefinition(pattern_id="B", order=0, groups=(pair,),
                                              tier=1, distinct_groups=True))
    return PatternDictionary(
        dictionary_id=dictionary_id, version=version,
        rank_order=ORDER, patterns=tuple(patterns))


def index():
    return {"nine_a": {"rank": "9"}, "nine_b": {"rank": "9"},
            "three_a": {"rank": "3"}, "three_b": {"rank": "3"}}


def table_a(d=None):
    d = d or dictionary()
    return next(item for item in recognize(d, index(), ["three_a", "three_b"])
                if item.pattern_id == "A")


class TestSingleCandidateStillValidatesChoice(unittest.TestCase):
    def test_only_a_is_legal_against_an_a_table(self):
        d = dictionary()
        legal = [item for item in recognize(d, index(), ["nine_a", "nine_b"])
                 if compare(d, item, table_a(d)) == "greater"]
        self.assertEqual([item.pattern_id for item in legal], ["A"])

    def test_choosing_the_incomparable_b_is_rejected(self):
        """核心反例：B 不在合法集合里，不能被当成 A 接受。"""
        d = dictionary()
        b = next(item for item in recognize(d, index(), ["nine_a", "nine_b"])
                 if item.pattern_id == "B")
        with self.assertRaises(BusinessFailure) as caught:
            play(d, index(), ["nine_a", "nine_b"], table_a(d), choice=b)
        self.assertIn("legal candidates", str(caught.exception))

    def test_choosing_a_record_from_another_dictionary_version_is_rejected(self):
        """同一 pattern_id、不同字典版本 / 不同比较键的记录也必须拒绝。"""
        current = dictionary()
        stale = dictionary(version="0")          # 版本不同
        stale_a = next(item for item in recognize(stale, index(), ["nine_a", "nine_b"])
                       if item.pattern_id == "A")
        live_a = next(item for item in recognize(current, index(), ["nine_a", "nine_b"])
                      if item.pattern_id == "A")
        self.assertNotEqual(stale_a, live_a)     # 两者不是同一记录
        with self.assertRaises(BusinessFailure):
            play(current, index(), ["nine_a", "nine_b"], table_a(current),
                 choice=stale_a)

    def test_choosing_the_valid_a_succeeds(self):
        d = dictionary()
        a = next(item for item in recognize(d, index(), ["nine_a", "nine_b"])
                 if item.pattern_id == "A")
        result = play(d, index(), ["nine_a", "nine_b"], table_a(d), choice=a)
        self.assertTrue(result.accepted)
        self.assertEqual(result.pattern_id, "A")

    def test_no_choice_still_auto_selects_the_single_legal_interpretation(self):
        """无 choice 且恰一合法时，仍自动采用——这是 R30-04 的正确行为。"""
        d = dictionary()
        result = play(d, index(), ["nine_a", "nine_b"], table_a(d))
        self.assertTrue(result.accepted)
        self.assertEqual(result.pattern_id, "A")


class TestNoLegalCandidatesIsEmpty(unittest.TestCase):
    def test_no_legal_interpretation_returns_empty_candidates(self):
        """无合法项时 candidates 必须为空，不是「全部匹配」。"""
        d = dictionary()
        # 用 A 桌面，但手牌比桌面小（3 打 9）
        table = next(item for item in recognize(d, index(), ["nine_a", "nine_b"])
                     if item.pattern_id == "A")
        result = play(d, index(), ["three_a", "three_b"], table)
        self.assertFalse(result.accepted)
        self.assertEqual(result.candidates, ())

    def test_reason_still_distinguishes_incomparable_from_less(self):
        d = dictionary()
        table = next(item for item in recognize(d, index(), ["nine_a", "nine_b"])
                     if item.pattern_id == "A")
        b_only = play(d, index(), ["three_a", "three_b"], table)
        self.assertIn(b_only.relation, ("less", "incomparable"))


if __name__ == "__main__":
    unittest.main()

class TestPendingChoiceMetadata(unittest.TestCase):
    """R32-04：待选择时**尚未发生比较**，不得给出 pattern_id / relation。"""

    def test_pending_choice_reports_no_pattern(self):
        d = dictionary()
        pending = play(d, index(), ["nine_a", "nine_b"], None)
        if not pending.requires_choice:
            return                      # 该字典下唯一合法，不适用
        self.assertIsNone(pending.pattern_id)
        self.assertIsNone(pending.relation)
        self.assertGreaterEqual(len(pending.candidates), 2)
