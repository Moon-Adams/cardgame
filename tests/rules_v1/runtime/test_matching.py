"""TASK-17D 后续验收：通用匹配判定（组合形式，不含牌面规则）。

覆盖：all/any 两种组合、单值与多值、缺失属性不命中（不因缺字段放行）、空规则/空值/未知模式拒绝、
不可变与便捷构造。未覆盖：牌面语义与优先级（属 A）。
"""
from __future__ import annotations

import dataclasses
import unittest

from rules_v1.domain.errors import BusinessFailure
from rules_v1.runtime.matching import MatchRule, MatchSpec, matches, rule, spec


class TestMatchRule(unittest.TestCase):
    def test_empty_field_or_values_rejected(self):
        with self.assertRaises(BusinessFailure):
            MatchRule(field="", values=("red",))
        with self.assertRaises(BusinessFailure):
            MatchRule(field="color", values=())

    def test_rule_is_immutable(self):
        item = rule("color", "red")
        with self.assertRaises(dataclasses.FrozenInstanceError):
            item.field = "number"  # type: ignore[misc]


class TestMatchSpec(unittest.TestCase):
    def test_unknown_mode_and_empty_rules_rejected(self):
        with self.assertRaises(BusinessFailure):
            MatchSpec(rules=(rule("color", "red"),), mode="most")
        with self.assertRaises(BusinessFailure):
            MatchSpec(rules=(), mode="all")

    def test_with_mode_returns_new_object(self):
        base = spec(rule("color", "red"))
        changed = base.with_mode("any")
        self.assertEqual(base.mode, "all")
        self.assertEqual(changed.mode, "any")


class TestMatches(unittest.TestCase):
    def test_all_requires_every_rule(self):
        subject = {"color": "red", "number": 7}
        self.assertTrue(matches(subject, spec(rule("color", "red"), rule("number", 7))))
        self.assertFalse(matches(subject, spec(rule("color", "red"), rule("number", 8))))

    def test_any_requires_one_rule(self):
        subject = {"color": "red", "number": 7}
        choice = spec(rule("color", "blue"), rule("number", 7), mode="any")
        self.assertTrue(matches(subject, choice))
        self.assertFalse(matches(subject, spec(rule("color", "blue"), mode="any")))

    def test_multi_value_rule(self):
        subject = {"action": "skip"}
        self.assertTrue(matches(subject, spec(rule("action", "skip", "reverse"))))
        self.assertFalse(matches(subject, spec(rule("action", "draw-two"))))

    def test_missing_attribute_never_matches(self):
        subject = {"color": "red"}
        self.assertFalse(matches(subject, spec(rule("number", 7))))
        self.assertFalse(matches(subject, spec(rule("number", 7), mode="any")))
        self.assertFalse(matches(subject, spec(rule("color", "red"), rule("number", 7))))
        self.assertTrue(matches(subject, spec(rule("color", "red"), rule("number", 7),
                                             mode="any")))

    def test_missing_field_does_not_silently_pass_in_any_mode(self):
        # any 模式其它规则命中时整体为真，但缺失字段本身不计为命中
        subject = {"color": "red"}
        only_missing = spec(rule("number", 7), mode="any")
        self.assertFalse(matches(subject, only_missing))

    def test_order_of_rules_does_not_matter(self):
        subject = {"color": "red", "number": 7}
        first = spec(rule("color", "red"), rule("number", 7))
        second = spec(rule("number", 7), rule("color", "red"))
        self.assertEqual(matches(subject, first), matches(subject, second))


if __name__ == "__main__":
    unittest.main()
