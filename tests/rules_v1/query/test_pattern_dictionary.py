"""牌型字典识别与比较（PDX01/PDX02）验收。

**说明：** 下面用到的牌型表是**测试夹具**，用来验证机制；它不是斗地主规则包的正式数值
（正式牌型表由 A 在规则包内提供）。夹具刻意保持最小：单张/对子/三张/炸弹/顺子。
"""
from __future__ import annotations

import unittest

from rules_v1.domain.errors import BusinessFailure
from rules_v1.query.pattern_dictionary import (
    EQUAL, GREATER, INCOMPARABLE, LESS,
    GroupSpec, PatternDefinition, PatternDictionary, SequenceSpec,
    compare, primary, recognize,
)

RANKS = ("3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K", "A", "2")


def fixture_dictionary() -> PatternDictionary:
    """最小夹具字典（不是斗地主正式规则）。"""
    return PatternDictionary(
        dictionary_id="fixture-climb",
        version="0.0.1",
        rank_order=RANKS,
        patterns=(
            PatternDefinition("single", order=0, tier=1,
                              groups=(GroupSpec(1),)),
            PatternDefinition("pair", order=1, tier=2,
                              groups=(GroupSpec(2),)),
            PatternDefinition("triple", order=2, tier=3,
                              groups=(GroupSpec(3),)),
            PatternDefinition("bomb", order=3, tier=4,
                              groups=(GroupSpec(4),)),
            PatternDefinition("straight", order=4, tier=5,
                              sequence=SequenceSpec(5)),
        ),
    )


def index_of(**pairs: str) -> dict[str, dict[str, object]]:
    return {name: {"rank": rank} for name, rank in pairs.items()}


class TestRecognition(unittest.TestCase):
    def test_single_pair_triple_bomb(self):
        dictionary = fixture_dictionary()
        self.assertEqual([m.pattern_id for m in recognize(dictionary, index_of(a="7"), ["a"])],
                         ["single"])
        self.assertEqual([m.pattern_id for m in recognize(dictionary, index_of(a="7", b="7"),
                                                         ["a", "b"])],
                         ["pair"])
        self.assertEqual([m.pattern_id for m in recognize(dictionary, index_of(a="7", b="7", c="7"),
                                                         ["a", "b", "c"])],
                         ["triple"])
        self.assertEqual([m.pattern_id for m in recognize(
            dictionary, index_of(a="7", b="7", c="7", d="7"), ["a", "b", "c", "d"])],
            ["bomb"])

    def test_straight_requires_consecutive_distinct(self):
        dictionary = fixture_dictionary()
        consecutive = index_of(a="3", b="4", c="5", d="6", e="7")
        self.assertEqual([m.pattern_id for m in recognize(dictionary, consecutive,
                                                         list(consecutive))],
                         ["straight"])
        broken = index_of(a="3", b="4", c="5", d="6", e="8")
        self.assertEqual(recognize(dictionary, broken, list(broken)), ())
        repeated = index_of(a="3", b="3", c="5", d="6", e="7")
        self.assertEqual(recognize(dictionary, repeated, list(repeated)), ())

    def test_unmatched_returns_empty(self):
        dictionary = fixture_dictionary()
        mixed = index_of(a="3", b="9")
        self.assertEqual(recognize(dictionary, mixed, ["a", "b"]), ())

    def test_all_interpretations_returned_not_just_first(self):
        """同一输入可被多个牌型解释时全部返回（规则书：多种分解全部返回）。"""
        dictionary = PatternDictionary(
            dictionary_id="multi", version="0.0.1", rank_order=RANKS,
            patterns=(
                PatternDefinition("any-two", order=0, groups=(GroupSpec(1), GroupSpec(1))),
                PatternDefinition("pair", order=1, groups=(GroupSpec(2),)),
            ),
        )
        matches = recognize(dictionary, index_of(a="7", b="7"), ["a", "b"])
        self.assertEqual([m.pattern_id for m in matches], ["any-two", "pair"])
        self.assertEqual(primary(dictionary, matches).pattern_id, "any-two")

    def test_distinct_groups_separates_combo_from_bomb(self):
        dictionary = PatternDictionary(
            dictionary_id="combo", version="0.0.1", rank_order=RANKS,
            patterns=(
                PatternDefinition("triple-plus-single", order=0,
                                  groups=(GroupSpec(3), GroupSpec(1)),
                                  distinct_groups=True),
            ),
        )
        combo = index_of(a="7", b="7", c="7", d="9")
        self.assertEqual(len(recognize(dictionary, combo, ["a", "b", "c", "d"])), 1)
        same = index_of(a="7", b="7", c="7", d="7")
        self.assertEqual(recognize(dictionary, same, ["a", "b", "c", "d"]), ())

    def test_duplicate_input_member_rejected(self):
        dictionary = fixture_dictionary()
        with self.assertRaises(BusinessFailure):
            recognize(dictionary, index_of(a="7"), ["a", "a"])

    def test_empty_input_rejected(self):
        with self.assertRaises(BusinessFailure):
            recognize(fixture_dictionary(), {}, [])

    def test_unknown_member_and_missing_field_rejected(self):
        dictionary = fixture_dictionary()
        with self.assertRaises(BusinessFailure):
            recognize(dictionary, {}, ["ghost"])
        with self.assertRaises(BusinessFailure):
            recognize(dictionary, {"a": {}}, ["a"])


class TestComparison(unittest.TestCase):
    def _match(self, dictionary, cards):
        matches = recognize(dictionary, cards, list(cards))
        self.assertTrue(matches, f"expected a match for {cards}")
        return matches[0]

    def test_same_pattern_compares_by_rank(self):
        dictionary = fixture_dictionary()
        low = self._match(dictionary, index_of(a="7", b="7"))
        high = self._match(dictionary, index_of(c="9", d="9"))
        self.assertEqual(compare(dictionary, high, low), GREATER)
        self.assertEqual(compare(dictionary, low, high), LESS)
        self.assertEqual(compare(dictionary, low, low), EQUAL)

    def test_different_pattern_is_incomparable_by_default(self):
        """规则书例：三张组合与对子返回不可比较。"""
        dictionary = fixture_dictionary()
        pair = self._match(dictionary, index_of(a="7", b="7"))
        triple = self._match(dictionary, index_of(c="7", d="7", e="7"))
        self.assertEqual(compare(dictionary, triple, pair), INCOMPARABLE)
        self.assertEqual(compare(dictionary, pair, triple), INCOMPARABLE)

    def test_declared_suppression_makes_cross_pattern_comparable(self):
        dictionary = PatternDictionary(
            dictionary_id="with-bomb", version="0.0.1", rank_order=RANKS,
            patterns=(
                PatternDefinition("pair", order=0, groups=(GroupSpec(2),)),
                PatternDefinition("bomb", order=1, groups=(GroupSpec(4),)),
            ),
            suppressions=frozenset({("bomb", "pair")}),
        )
        pair = self._match(dictionary, index_of(a="2", b="2"))
        bomb = self._match(dictionary, index_of(c="3", d="3", e="3", f="3"))
        self.assertEqual(compare(dictionary, bomb, pair), GREATER)
        self.assertEqual(compare(dictionary, pair, bomb), LESS)

    def test_cross_tier_mode_compares_by_tier(self):
        dictionary = PatternDictionary(
            dictionary_id="tiered", version="0.0.1", rank_order=RANKS,
            cross_tier_compare=True,
            patterns=(
                PatternDefinition("pair", order=0, tier=2, groups=(GroupSpec(2),)),
                PatternDefinition("bomb", order=1, tier=4, groups=(GroupSpec(4),)),
            ),
        )
        pair = self._match(dictionary, index_of(a="2", b="2"))
        bomb = self._match(dictionary, index_of(c="3", d="3", e="3", f="3"))
        self.assertEqual(compare(dictionary, bomb, pair), GREATER)

    def test_unknown_pattern_rejected_in_comparison(self):
        dictionary = fixture_dictionary()
        other = PatternDictionary(
            dictionary_id="other", version="0.0.1", rank_order=RANKS,
            patterns=(PatternDefinition("alien", order=0, groups=(GroupSpec(1),)),),
        )
        alien = recognize(other, index_of(a="7"), ["a"])[0]
        with self.assertRaises(BusinessFailure):
            compare(dictionary, alien, alien)


class TestDictionaryValidation(unittest.TestCase):
    def test_pattern_needs_exactly_one_of_groups_or_sequence(self):
        with self.assertRaises(BusinessFailure):
            PatternDefinition("bad")
        with self.assertRaises(BusinessFailure):
            PatternDefinition("bad", groups=(GroupSpec(1),), sequence=SequenceSpec(2))

    def test_duplicate_pattern_ids_rejected(self):
        with self.assertRaises(BusinessFailure):
            PatternDictionary(dictionary_id="d", version="0", rank_order=RANKS,
                              patterns=(PatternDefinition("p", groups=(GroupSpec(1),)),
                                        PatternDefinition("p", groups=(GroupSpec(2),))))

    def test_suppression_target_must_exist(self):
        with self.assertRaises(BusinessFailure):
            PatternDictionary(dictionary_id="d", version="0", rank_order=RANKS,
                              patterns=(PatternDefinition("p", groups=(GroupSpec(1),)),),
                              suppressions=frozenset({("p", "ghost")}))

    def test_rank_outside_order_is_rejected(self):
        dictionary = fixture_dictionary()
        with self.assertRaises(BusinessFailure):
            recognize(dictionary, {"a": {"rank": "joker"}}, ["a"])


class TestOrderIndependence(unittest.TestCase):
    """比较键必须与输入顺序无关——否则同一手牌换个顺序就会得出不同比较结果。"""

    def test_sequence_keys_use_highest_rank(self):
        dictionary = fixture_dictionary()
        cards = index_of(a="3", b="4", c="5", d="6", e="7")
        first = recognize(dictionary, cards, ["a", "b", "c", "d", "e"])[0]
        second = recognize(dictionary, cards, ["e", "d", "c", "b", "a"])[0]
        self.assertEqual(first.compare_keys, second.compare_keys)
        self.assertEqual(first.compare_keys, (("rank", "7"),))

    def test_sequence_self_comparison_is_equal_regardless_of_order(self):
        dictionary = fixture_dictionary()
        cards = index_of(a="3", b="4", c="5", d="6", e="7")
        first = recognize(dictionary, cards, ["a", "b", "c", "d", "e"])[0]
        second = recognize(dictionary, cards, ["e", "a", "d", "b", "c"])[0]
        self.assertEqual(compare(dictionary, first, second), EQUAL)

    def test_pair_keys_are_order_independent(self):
        dictionary = fixture_dictionary()
        cards = index_of(a="9", b="9")
        self.assertEqual(recognize(dictionary, cards, ["a", "b"])[0].compare_keys,
                         recognize(dictionary, cards, ["b", "a"])[0].compare_keys)

    def test_combo_key_uses_dominant_group_not_first_member(self):
        """三带一应比三张那张，不是随便第一个成员（可能是单张那张）。"""
        dictionary = PatternDictionary(
            dictionary_id="combo", version="0.0.1", rank_order=RANKS,
            patterns=(
                PatternDefinition("triple-plus-single", order=0,
                                  groups=(GroupSpec(3), GroupSpec(1)),
                                  distinct_groups=True),
            ),
        )
        cards = index_of(a="9", b="9", c="9", k="K")
        # 单张 K 排在首位，主组仍应是三张的 9
        match = recognize(dictionary, cards, ["k", "a", "b", "c"])[0]
        self.assertEqual(match.compare_keys, (("rank", "9"),))


class TestGroupVariants(unittest.TestCase):
    def test_same_value_false_accepts_mixed_group(self):
        """同组不要求同值时，任意两张都成组（用于「任意对」这类配置）。"""
        dictionary = PatternDictionary(
            dictionary_id="mixed", version="0.0.1", rank_order=RANKS,
            patterns=(
                PatternDefinition("any-two", order=0,
                                  groups=(GroupSpec(2, same_value=False),)),
            ),
        )
        cards = index_of(a="3", b="K")
        matches = recognize(dictionary, cards, ["a", "b"])
        self.assertEqual([m.pattern_id for m in matches], ["any-two"])

    def test_same_value_true_rejects_mixed_group(self):
        dictionary = PatternDictionary(
            dictionary_id="same", version="0.0.1", rank_order=RANKS,
            patterns=(PatternDefinition("pair", order=0, groups=(GroupSpec(2),)),),
        )
        cards = index_of(a="3", b="K")
        self.assertEqual(recognize(dictionary, cards, ["a", "b"]), ())
class TestConfiguredKeyRule(unittest.TestCase):
    """E03：比较键的取值规则由配置决定，不是硬编码。"""

    def _dictionary(self, key_rule: str) -> PatternDictionary:
        return PatternDictionary(
            dictionary_id="kr", version="1", rank_order=RANKS,
            patterns=(
                PatternDefinition("triple-plus-single", order=0,
                                  groups=(GroupSpec(3), GroupSpec(1)),
                                  distinct_groups=True, key_rule=key_rule),
            ),
        )

    def test_dominant_uses_the_larger_group(self):
        cards = index_of(a="9", b="9", c="9", k="K")
        match = recognize(self._dictionary("dominant"), cards, ["k", "a", "b", "c"])[0]
        self.assertEqual(match.compare_keys, (("rank", "9"),))

    def test_max_uses_highest_card(self):
        cards = index_of(a="9", b="9", c="9", k="K")
        match = recognize(self._dictionary("max"), cards, ["a", "b", "c", "k"])[0]
        self.assertEqual(match.compare_keys, (("rank", "K"),))

    def test_min_uses_lowest_card(self):
        cards = index_of(a="9", b="9", c="9", k="K")
        match = recognize(self._dictionary("min"), cards, ["a", "b", "c", "k"])[0]
        self.assertEqual(match.compare_keys, (("rank", "9"),))

    def test_unknown_key_rule_rejected(self):
        with self.assertRaises(BusinessFailure):
            PatternDefinition("p", groups=(GroupSpec(1),), key_rule="median")


class TestDictionaryIdentity(unittest.TestCase):
    """E07：比较只允许在同一字典同一版本内。"""

    def _match(self, dictionary, cards):
        return recognize(dictionary, cards, list(cards))[0]

    def test_cross_version_comparison_rejected(self):
        v1 = PatternDictionary(dictionary_id="d", version="1", rank_order=RANKS,
                               patterns=(PatternDefinition("pair", order=0,
                                                           groups=(GroupSpec(2),)),))
        v2 = PatternDictionary(dictionary_id="d", version="2", rank_order=RANKS,
                               patterns=(PatternDefinition("pair", order=0,
                                                           groups=(GroupSpec(2),)),))
        older = self._match(v1, index_of(a="7", b="7"))
        with self.assertRaises(BusinessFailure):
            compare(v2, older, older)

    def test_cross_dictionary_comparison_rejected(self):
        first = PatternDictionary(dictionary_id="d1", version="1", rank_order=RANKS,
                                  patterns=(PatternDefinition("pair", order=0,
                                                              groups=(GroupSpec(2),)),))
        second = PatternDictionary(dictionary_id="d2", version="1", rank_order=RANKS,
                                   patterns=(PatternDefinition("pair", order=0,
                                                               groups=(GroupSpec(2),)),))
        match = self._match(first, index_of(a="7", b="7"))
        with self.assertRaises(BusinessFailure):
            compare(second, match, match)

    def test_match_records_its_identity(self):
        dictionary = fixture_dictionary()
        match = self._match(dictionary, index_of(a="7"))
        self.assertEqual(match.dictionary_id, "fixture-climb")
        self.assertEqual(match.dictionary_version, "0.0.1")

class TestWildcardDisabled(unittest.TestCase):
    """R17-03：通配本版**未支持**，显式启用必须明确拒绝（不是静默无效）。"""

    def test_pattern_enabling_wildcard_is_rejected(self):
        with self.assertRaises(BusinessFailure) as caught:
            PatternDefinition("wild-pair", order=0, groups=(GroupSpec(2),),
                              allow_wild=True)
        self.assertIn("not supported", str(caught.exception))

    def test_dictionary_declaring_wildcard_field_is_rejected(self):
        with self.assertRaises(BusinessFailure) as caught:
            PatternDictionary(dictionary_id="w", version="1", rank_order=RANKS,
                              wildcard_field="rank", wildcard_values=("7", "9"),
                              patterns=(PatternDefinition("pair", order=0,
                                                          groups=(GroupSpec(2),)),))
        self.assertIn("not supported", str(caught.exception))

    def test_dictionary_declaring_wildcard_values_is_rejected(self):
        with self.assertRaises(BusinessFailure):
            PatternDictionary(dictionary_id="w", version="1", rank_order=RANKS,
                              wildcard_values=("7",),
                              patterns=(PatternDefinition("pair", order=0,
                                                          groups=(GroupSpec(2),)),))

    def test_ordinary_patterns_still_work(self):
        """关闭通配不影响普通牌型。"""
        dictionary = fixture_dictionary()
        self.assertEqual(len(recognize(dictionary, index_of(a="7", b="7"), ["a", "b"])), 1)
        self.assertEqual(len(recognize(dictionary, index_of(a="7"), ["a"])), 1)


class TestAllDecompositions(unittest.TestCase):
    """R17-01：枚举**全部**合法分组，不首次命中即返回。"""

    def test_four_same_rank_two_pairs_has_three_decompositions(self):
        dictionary = PatternDictionary(
            dictionary_id="two-pairs", version="1", rank_order=RANKS,
            patterns=(
                PatternDefinition("two-pairs", order=0,
                                  groups=(GroupSpec(2), GroupSpec(2))),
            ),
        )
        cards = index_of(a="7", b="7", c="7", d="7")
        matches = recognize(dictionary, cards, ["a", "b", "c", "d"])
        pairs = sorted(tuple(sorted(match.groups)) for match in matches)
        self.assertEqual(pairs,
                         sorted([(("a", "b"), ("c", "d")),
                                 (("a", "c"), ("b", "d")),
                                 (("a", "d"), ("b", "c"))]))

    def test_mixed_plus_same_pair_found_under_either_input_order(self):
        dictionary = PatternDictionary(
            dictionary_id="any-plus-pair", version="1", rank_order=RANKS,
            patterns=(
                PatternDefinition("any-two-plus-pair", order=0,
                                  groups=(GroupSpec(2, same_value=False), GroupSpec(2))),
            ),
        )
        cards = index_of(a="3", b="3", c="4", d="5")
        first = recognize(dictionary, cards, ["a", "b", "c", "d"])
        second = recognize(dictionary, cards, ["c", "d", "a", "b"])
        self.assertEqual(len(first), 1, [m.groups for m in first])
        self.assertEqual(len(second), 1, [m.groups for m in second])
        self.assertEqual(first[0].groups[1], ("a", "b"))     # 同值二张是 a/b
        self.assertEqual(sorted(first[0].groups[0]), ["c", "d"])

    def test_only_same_value_pairings_are_accepted(self):
        """7,8,8,7 只有 {a,d}|{b,c} 一种合法分解——其余配对都含不同值，必须排除。"""
        dictionary = PatternDictionary(
            dictionary_id="two-pairs", version="1", rank_order=RANKS,
            patterns=(PatternDefinition("two-pairs", order=0,
                                       groups=(GroupSpec(2), GroupSpec(2))),),
        )
        cards = index_of(a="7", b="8", c="8", d="7")
        matches = recognize(dictionary, cards, ["a", "b", "c", "d"])
        self.assertEqual(len(matches), 1)
        self.assertEqual(sorted(tuple(sorted(g)) for g in matches[0].groups),
                         [("a", "d"), ("b", "c")])

    def test_no_partial_cover(self):
        dictionary = PatternDictionary(
            dictionary_id="p", version="1", rank_order=RANKS,
            patterns=(PatternDefinition("pair", order=0, groups=(GroupSpec(2),)),),
        )
        cards = index_of(a="7", b="7", c="9")
        self.assertEqual(recognize(dictionary, cards, ["a", "b", "c"]), ())


class TestContentDeterminedKey(unittest.TestCase):
    """R17-02：比较键由内容决定，混合组换序不得改变键。"""

    def _dictionary(self) -> PatternDictionary:
        return PatternDictionary(
            dictionary_id="mixed", version="1", rank_order=RANKS,
            patterns=(PatternDefinition("any-two", order=0,
                                       groups=(GroupSpec(2, same_value=False),)),),
        )

    def test_mixed_group_key_is_order_independent(self):
        cards = index_of(a="3", b="K")
        first = recognize(self._dictionary(), cards, ["a", "b"])[0]
        second = recognize(self._dictionary(), cards, ["b", "a"])[0]
        self.assertEqual(first.compare_keys, second.compare_keys)
        self.assertEqual(first.compare_keys, (("rank", "K"),))   # 组内最大键
        self.assertEqual(compare(self._dictionary(), first, second), EQUAL)

    def test_compare_field_without_declared_order_is_rejected(self):
        """按某字段比较就必须有该字段的次序；本模块只有一个 rank_order，
        所以 compare_fields 里的字段必须都在 rank_fields 内，否则构造期拒绝。"""
        with self.assertRaises(BusinessFailure) as caught:
            PatternDictionary(
                dictionary_id="two-fields", version="1",
                rank_order=RANKS, rank_fields=("rank",),
                patterns=(PatternDefinition(
                    "pair", order=0, groups=(GroupSpec(2),),
                    compare_fields=("rank", "suit")),),
            )
        self.assertIn("without declared order", str(caught.exception))

    def test_compare_fields_within_declared_order_accepted(self):
        dictionary = PatternDictionary(
            dictionary_id="ok-order", version="1",
            rank_order=RANKS, rank_fields=("rank",),
            patterns=(PatternDefinition("pair", order=0, groups=(GroupSpec(2),),
                                        compare_fields=("rank",)),),
        )
        match = recognize(dictionary, index_of(a="9", b="9"), ["a", "b"])[0]
        self.assertEqual(match.compare_keys, (("rank", "9"),))
    def test_mixed_fields_with_distinct_groups_rejected(self):
        """组规格字段不同时 distinct_groups 语义含糊，明确拒绝而不是取第一组字段。"""
        with self.assertRaises(BusinessFailure) as caught:
            PatternDefinition("mix", groups=(GroupSpec(2, field="rank"),
                                             GroupSpec(2, field="suit")),
                              distinct_groups=True)
        self.assertIn("shared field", str(caught.exception))

    def test_same_field_with_distinct_groups_allowed(self):
        pattern = PatternDefinition("ok", groups=(GroupSpec(3), GroupSpec(1)),
                                    distinct_groups=True)
        self.assertTrue(pattern.distinct_groups)
class TestDistinctGroupsValueUniqueness(unittest.TestCase):
    """R18-01：distinct_groups 只在"每组关键值由规格保证唯一"时有定义。

    多值组（count>1 且 same_value=False）没有唯一组值，原实现取 `group[0]`
    会随排列改变结果（a3/b4/c4 换序得 3 条 vs 1 条），故构造期明确拒绝。
    """

    def test_multivalue_group_with_distinct_is_rejected(self):
        with self.assertRaises(BusinessFailure) as caught:
            PatternDefinition("bad", groups=(GroupSpec(2, same_value=False),
                                             GroupSpec(2)),
                              distinct_groups=True)
        self.assertIn("unique group value", str(caught.exception))

    def test_mixed_group_without_distinct_still_works(self):
        dictionary = PatternDictionary(
            dictionary_id="mix", version="1", rank_order=RANKS,
            patterns=(PatternDefinition("mix", order=0,
                                        groups=(GroupSpec(2, same_value=False),
                                                GroupSpec(2))),),
        )
        cards = index_of(a="3", b="4", c="4", d="5")
        matches = recognize(dictionary, cards, ["a", "b", "c", "d"])
        self.assertEqual(len(matches), 1)
        self.assertEqual(sorted(matches[0].groups[0]), ["a", "d"])

    def test_pair_plus_single_with_distinct_is_order_independent(self):
        """(2)+(1)+distinct 是受支持配置：结果不随输入排列改变。"""
        dictionary = PatternDictionary(
            dictionary_id="tp", version="1", rank_order=RANKS,
            patterns=(PatternDefinition("tp", order=0,
                                        groups=(GroupSpec(2), GroupSpec(1)),
                                        distinct_groups=True),),
        )
        cards = index_of(a="3", b="3", c="4")
        first = recognize(dictionary, cards, ["a", "b", "c"])
        second = recognize(dictionary, cards, ["c", "b", "a"])
        self.assertEqual(len(first), 1)
        self.assertEqual(len(second), 1)
        self.assertEqual(first[0].groups[1], ("c",))       # 单张是不同值的 c
        self.assertEqual(second[0].groups[1], ("c",))

    def test_pair_plus_single_with_distinct_rejects_same_rank_triple(self):
        dictionary = PatternDictionary(
            dictionary_id="tp", version="1", rank_order=RANKS,
            patterns=(PatternDefinition("tp", order=0,
                                        groups=(GroupSpec(2), GroupSpec(1)),
                                        distinct_groups=True),),
        )
        cards = index_of(a="3", b="3", c="3")
        self.assertEqual(recognize(dictionary, cards, ["a", "b", "c"]), ())
class TestAllowedValueSet(unittest.TestCase):
    """第二小片所需机制：组/序列可限定允许取值集。

    没有它，"顺子"会吃进 J-Q-K-A-2，"王炸"会吃进任意两张。
    """

    def test_group_allowed_set_is_enforced(self):
        dictionary = PatternDictionary(
            dictionary_id="kb", version="1", rank_order=RANKS + ("小王", "大王"),
            patterns=(PatternDefinition("kingbomb", order=0,
                                        groups=(GroupSpec(2, same_value=False,
                                                          allowed=("小王", "大王")),)),),
        )
        good = {"a": {"rank": "小王"}, "b": {"rank": "大王"}}
        self.assertEqual(len(recognize(dictionary, good, ["a", "b"])), 1)
        bad = {"a": {"rank": "小王"}, "b": {"rank": "3"}}
        self.assertEqual(recognize(dictionary, bad, ["a", "b"]), ())

    def test_sequence_allowed_set_excludes_two_and_jokers(self):
        order = RANKS + ("2", "小王", "大王")
        non_joker = tuple(r for r in order if r not in ("2", "小王", "大王"))
        dictionary = PatternDictionary(
            dictionary_id="st", version="1", rank_order=order,
            patterns=(PatternDefinition("straight5", order=0,
                                        sequence=SequenceSpec(5, allowed=non_joker)),),
        )
        ok = {name: {"rank": rank} for name, rank in
              zip("abcde", ("10", "J", "Q", "K", "A"))}
        self.assertEqual(len(recognize(dictionary, ok, list(ok))), 1)
        with_two = {name: {"rank": rank} for name, rank in
                    zip("abcde", ("J", "Q", "K", "A", "2"))}
        self.assertEqual(recognize(dictionary, with_two, list(with_two)), ())

    def test_empty_allowed_means_unrestricted(self):
        dictionary = PatternDictionary(
            dictionary_id="any", version="1", rank_order=RANKS,
            patterns=(PatternDefinition("pair", order=0, groups=(GroupSpec(2),)),),
        )
        cards = index_of(a="3", b="3")
        self.assertEqual(len(recognize(dictionary, cards, ["a", "b"])), 1)
class TestGroupKeysConsecutive(unittest.TestCase):
    """连对/飞机所需机制：各组关键值必须互不相同且连续。

    仅有"n 个同值对"不足——那样 334477（不连续）与 333344（对子点数重复）
    都会被错误接受。
    """

    def _dictionary(self, pairs: int = 3) -> PatternDictionary:
        return PatternDictionary(
            dictionary_id="pc", version="1", rank_order=RANKS,
            patterns=(PatternDefinition(
                f"pairchain{pairs}", order=0,
                groups=tuple(GroupSpec(2) for _ in range(pairs)),
                group_keys_consecutive=True),),
        )

    def test_consecutive_pairs_match(self):
        cards = index_of(a="3", b="3", c="4", d="4", e="5", f="5")
        self.assertEqual(len(recognize(self._dictionary(), cards, list(cards))), 1)

    def test_non_consecutive_pairs_rejected(self):
        cards = index_of(a="3", b="3", c="4", d="4", e="7", f="7")
        self.assertEqual(recognize(self._dictionary(), cards, list(cards)), ())

    def test_repeated_pair_rank_rejected(self):
        cards = index_of(a="3", b="3", c="3", d="3", e="4", f="4")
        self.assertEqual(recognize(self._dictionary(), cards, list(cards)), ())

    def test_consecutive_at_top_of_order(self):
        cards = index_of(a="Q", b="Q", c="K", d="K", e="A", f="A")
        self.assertEqual(len(recognize(self._dictionary(), cards, list(cards))), 1)

    def test_requires_groups(self):
        with self.assertRaises(BusinessFailure):
            PatternDefinition("bad", sequence=SequenceSpec(3),
                              group_keys_consecutive=True)

    def test_single_group_with_flag_is_vacuously_true(self):
        """§2.3：consecutive 对零项/一项为 true；单组前提平凡成立，故允许而非拒绝。"""
        pattern = PatternDefinition("one", groups=(GroupSpec(3),),
                                    group_keys_consecutive=True)
        dictionary = PatternDictionary(
            dictionary_id="one", version="1", rank_order=RANKS,
            patterns=(pattern,))
        cards = index_of(a="7", b="7", c="7")
        self.assertEqual(len(recognize(dictionary, cards, list(cards))), 1)
class TestGroupSpecIdentityAndSharedPremise(unittest.TestCase):
    """QA-T15-04 两处根因（round21 / EC-02b—c）。

    1. 完整规格标识必须含 `allowed`，否则不同角色的合法分配被合并（丢解）。
    2. `group_keys_consecutive` 与 `distinct_groups` 共用"唯一组键"前提，
       没有唯一组键的混合组必须在构造期拒绝，不得隐式读 group[0]。
    """

    def test_different_allowed_roles_are_both_kept(self):
        dictionary = PatternDictionary(
            dictionary_id="roles", version="1", rank_order=RANKS,
            patterns=(PatternDefinition(
                "two-one", order=0,
                groups=(GroupSpec(1, allowed=("3", "4")),
                        GroupSpec(1, allowed=("3", "4", "5")))),),
        )
        cards = index_of(a="3", b="4")
        for order in (["a", "b"], ["b", "a"]):
            self.assertEqual(len(recognize(dictionary, cards, order)), 2,
                             f"两种角色分配都必须保留：{order}")

    def test_identical_spec_pairs_still_three_partitions(self):
        dictionary = PatternDictionary(
            dictionary_id="pairs", version="1", rank_order=RANKS,
            patterns=(PatternDefinition("pp", order=0,
                                        groups=(GroupSpec(2), GroupSpec(2))),),
        )
        cards = index_of(a="7", b="7", c="7", d="7")
        self.assertEqual(len(recognize(dictionary, cards, ["a", "b", "c", "d"])), 3)

    def test_mixed_group_with_consecutive_is_rejected(self):
        with self.assertRaises(BusinessFailure) as caught:
            PatternDefinition(
                "mixed", groups=(GroupSpec(2, same_value=False), GroupSpec(1)),
                group_keys_consecutive=True)
        self.assertIn("unique group value", str(caught.exception))

    def test_mixed_group_without_key_condition_is_allowed(self):
        pattern = PatternDefinition(
            "mixed", groups=(GroupSpec(2, same_value=False), GroupSpec(1)))
        self.assertFalse(pattern.distinct_groups)
        self.assertFalse(pattern.group_keys_consecutive)

    def test_consecutive_rejects_repeated_group_keys(self):
        dictionary = PatternDictionary(
            dictionary_id="dup", version="1", rank_order=RANKS,
            patterns=(PatternDefinition(
                "dup", order=0,
                groups=(GroupSpec(2), GroupSpec(2)),
                group_keys_consecutive=True),),
        )
        cards = index_of(a="3", b="3", c="3", d="3")
        self.assertEqual(recognize(dictionary, cards, list(cards)), ())
if __name__ == "__main__":
    unittest.main()
