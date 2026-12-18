"""R268-2：`plan_card_write` 的局部规划测试（卡牌 H.WRITE）。

依据 0.2.9 `H.WRITE`：`operation` 对卡牌必填、`value` 在 `reset` 时省略
（取值来自字段声明 `resets[调用 id]`）、`directWrites = host.fields`。
R268-2 明确要求：**合法零值**（0/false）照写、`add`/`subtract` 只用精确整数
并检查安全范围。
"""
from __future__ import annotations

import unittest

from rules_v1.domain.errors import BusinessFailure
from rules_v1.model.instance import MatchState
from rules_v1.runtime.region_method_plan import plan_card_write


DECL = {"type": "integer", "integerMin": 0, "integerMax": 9007199254740991,
        "writes": {"H.WRITE": ["set", "add", "subtract", "reset"]}}
BOOL_DECL = {"type": "bool", "writes": {"H.WRITE": ["set"]}}

def _state() -> MatchState:
    return MatchState(
        match_id="m", package_ref="pkg", semantic_version="0.2.9",
        cardValues={"left": {"rank": 3, "boosted": False},
                    "right": {"rank": 5, "boosted": False}},
    )


class TestPlanCardWrite(unittest.TestCase):
    def test_set_integer(self):
        out = plan_card_write(_state(), "left",
                              {"fieldPath": "rank", "operation": "set", "value": 8},
                              DECL)
        self.assertEqual(out.cardValues["left"]["rank"], 8)
        self.assertEqual(out.cardValues["right"]["rank"], 5)

    def test_set_zero_is_written(self):
        """0 合法：不能被当成"没给值"跳过。"""
        out = plan_card_write(_state(), "left",
                              {"fieldPath": "rank", "operation": "set", "value": 0},
                              DECL)
        self.assertEqual(out.cardValues["left"]["rank"], 0)

    def test_set_false_is_written(self):
        out = plan_card_write(_state(), "left",
                              {"fieldPath": "boosted", "operation": "set",
                               "value": False}, BOOL_DECL)
        self.assertIs(out.cardValues["left"]["boosted"], False)

    def test_add_and_subtract(self):
        plus = plan_card_write(_state(), "left",
                               {"fieldPath": "rank", "operation": "add", "value": 5},
                               DECL)
        self.assertEqual(plus.cardValues["left"]["rank"], 8)
        minus = plan_card_write(_state(), "left",
                                {"fieldPath": "rank", "operation": "subtract",
                                 "value": 2}, DECL)
        self.assertEqual(minus.cardValues["left"]["rank"], 1)

    def test_reset_uses_declared_value(self):
        out = plan_card_write(_state(), "left",
                              {"fieldPath": "rank", "operation": "reset"},
                              DECL, reset_value=3)
        self.assertEqual(out.cardValues["left"]["rank"], 3)

    def test_reset_zero_is_legal(self):
        out = plan_card_write(_state(), "left",
                              {"fieldPath": "rank", "operation": "reset"},
                              DECL, reset_value=0)
        self.assertEqual(out.cardValues["left"]["rank"], 0)

    def test_pure_function_does_not_mutate(self):
        state = _state()
        plan_card_write(state, "left",
                        {"fieldPath": "rank", "operation": "set", "value": 8}, DECL)
        self.assertEqual(state.cardValues["left"]["rank"], 3)


class TestPlanCardWriteRejected(unittest.TestCase):
    def test_missing_operation(self):
        with self.assertRaises(BusinessFailure):
            plan_card_write(_state(), "left", {"fieldPath": "rank"}, None)

    def test_unknown_operation(self):
        with self.assertRaises(BusinessFailure):
            plan_card_write(_state(), "left",
                            {"fieldPath": "rank", "operation": "multiply",
                             "value": 2}, DECL)

    def test_missing_field(self):
        with self.assertRaises(BusinessFailure):
            plan_card_write(_state(), "left",
                            {"fieldPath": "ghost", "operation": "set", "value": 1},
                            None)

    def test_add_with_bool_rejected(self):
        with self.assertRaises(BusinessFailure):
            plan_card_write(_state(), "left",
                            {"fieldPath": "rank", "operation": "add", "value": True},
                            None)

    def test_add_with_non_integer_rejected(self):
        with self.assertRaises(BusinessFailure):
            plan_card_write(_state(), "left",
                            {"fieldPath": "rank", "operation": "add", "value": 1.5},
                            None)

    def test_add_on_non_integer_field_rejected(self):
        with self.assertRaises(BusinessFailure):
            plan_card_write(_state(), "left",
                            {"fieldPath": "boosted", "operation": "add", "value": 1},
                            None)

    def test_overflow_rejected(self):
        with self.assertRaises(BusinessFailure):
            plan_card_write(_state(), "left",
                            {"fieldPath": "rank", "operation": "add",
                             "value": 9007199254740991}, None)

    def test_unknown_instance_rejected(self):
        with self.assertRaises(BusinessFailure):
            plan_card_write(_state(), "ghost",
                            {"fieldPath": "rank", "operation": "set", "value": 1},
                            None)

    def test_set_without_value_rejected(self):
        with self.assertRaises(BusinessFailure):
            plan_card_write(_state(), "left",
                            {"fieldPath": "rank", "operation": "set"}, None)


if __name__ == "__main__":
    unittest.main()
