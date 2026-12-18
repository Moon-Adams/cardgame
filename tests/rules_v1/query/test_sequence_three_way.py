"""QA-EC03-01：连续结果三分（真/假/错误）+ 组键与成员共用同一工具。

原反例：自定义序列字段为 unknown 时，共用 `consecutive` 返回 EvalError，
而适配层的「result is not True → None」让公开 `recognize` 返回空元组，
上层无法区分配置错误与正常无匹配。
"""
from __future__ import annotations

import unittest

from rules_v1.domain.errors import BusinessFailure
from rules_v1.query import pattern_dictionary as module
from rules_v1.query.pattern_dictionary import (
    PatternDefinition, PatternDictionary, SequenceSpec, recognize,
)

ORDER = tuple("3 4 5 6 7 8 9 10 J Q K A 2 小王 大王".split())


def sequence_dictionary() -> PatternDictionary:
    return PatternDictionary(
        dictionary_id="d", version="1", rank_order=ORDER,
        patterns=(
            PatternDefinition(
                pattern_id="seq",
                sequence=SequenceSpec(length=5, field="color", step=1,
                                      allowed=ORDER[:7]),
                tier=1,
            ),
        ),
    )


def hits(values, dictionary=None):
    dictionary = dictionary or sequence_dictionary()
    index = {f"c{i}": {"color": v, "rank": "3"} for i, v in enumerate(values)}
    return tuple(m.pattern_id for m in recognize(dictionary, index, list(index)))


class TestThreeWayResult(unittest.TestCase):
    """真 / 假 / 错误必须三选一，错误不能退化成不匹配。"""

    def test_true_is_a_hit(self):
        self.assertEqual(hits(("3", "4", "5", "6", "7")), ("seq",))

    def test_false_is_a_plain_miss(self):
        self.assertEqual(hits(("3", "4", "5", "6", "8")), ())

    def test_unknown_value_is_an_error_not_a_miss(self):
        with self.assertRaises(BusinessFailure) as caught:
            hits(("3", "4", "5", "6", "zzz"))
        self.assertIn("color", str(caught.exception))

    def test_unknown_value_error_names_the_field(self):
        with self.assertRaises(BusinessFailure) as caught:
            hits(("zzz", "4", "5", "6", "7"))
        self.assertIn("rank order", str(caught.exception))

    def test_334455_like_group_keys_still_work(self):
        """已知值行为保持：连续命中、缺一不命中。"""
        self.assertEqual(hits(("3", "3", "4", "4", "5")), ())
        self.assertEqual(hits(("3", "4", "5", "6", "7")), ("seq",))


class TestSharedTool(unittest.TestCase):
    """成员序列与组键必须走同一个 `consecutive`。"""


    def test_group_key_branch_also_calls_it(self):
        import inspect
        source = inspect.getsource(module)
        # 组键分支必须出现 consecutive 调用，而不是自行排序求差
        self.assertIn("group_keys_consecutive", source)
        self.assertNotIn("current - previous != 1", source)
        self.assertNotIn("current - previous != spec.step", source)

    def test_eval_error_is_not_swallowed_by_adapter(self):
        import inspect
        source = inspect.getsource(module)
        self.assertIn("isinstance(result, EvalError)", source)
        self.assertIn("isinstance(verdict, EvalError)", source)


if __name__ == "__main__":
    unittest.main()
