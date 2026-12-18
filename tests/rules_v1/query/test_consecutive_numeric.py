"""EC-NEXT-07 独立准备：`consecutive_numeric` 纯函数语义。

对应 07-1 决定（`consecutive-interface-decision.md`）与 QUEUE 的边界要求：
- **数值差**语义（不是序位差）：`[3,5,7]` step=1 → False、step=2 → True；
- 排序不影响真值（乱序输入同结论）；
- 原值重复 → False（不去重后冒充）；
- 缺口 → False；空/单项 → True；
- `bool` 载荷 → **错误**（`int` 子类必须显式排除）；
- `step` 非正整数 → **错误**；
- **未注册到 `_HANDLERS`**：未发布不开放。
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "python"))

from rules_v1.query import predicates                     # noqa: E402
from rules_v1.query.predicates import (                    # noqa: E402
    EvalError,
    consecutive,
    consecutive_numeric,
)


def expect_error(result: object) -> EvalError:
    assert isinstance(result, EvalError), f"应为 EvalError，实际 {result!r}"
    return result


class NumericConsecutiveTest(unittest.TestCase):
    """数值模式的纯函数语义。"""

    # ---------- 与序位模式的关键区别 ----------

    def test_step1_on_3_5_7_is_false_because_numeric_gap_is_2(self) -> None:
        """数值差 2 → step=1 为 False（序位模式在同一输入下为 True）。"""
        self.assertFalse(consecutive_numeric((3, 5, 7), 1))

    def test_step2_on_3_5_7_is_true(self) -> None:
        """数值差 2 → step=2 为 True（序位模式在同 step 下为 False）。"""
        self.assertTrue(consecutive_numeric((3, 5, 7), 2))

    def test_ordinal_mode_gives_opposite_result_on_same_input(self) -> None:
        """对照：同一 values/step，序位模式结论相反——证明两模式确实不同。"""
        values = (3, 5, 7)
        order = (3, 5, 7)
        self.assertTrue(consecutive(values, order, 1))
        self.assertFalse(consecutive_numeric(values, 1))
        self.assertFalse(consecutive(values, order, 2))
        self.assertTrue(consecutive_numeric(values, 2))

    # ---------- 主例 ----------

    def test_consecutive_run_is_true(self) -> None:
        self.assertTrue(consecutive_numeric((3, 4, 5), 1))

    def test_unordered_input_still_true(self) -> None:
        """排序用副本，乱序输入同结论。"""
        self.assertTrue(consecutive_numeric((5, 3, 4), 1))
        self.assertTrue(consecutive_numeric((4, 3, 5), 1))

    def test_step_applies_to_sorted_difference(self) -> None:
        self.assertTrue(consecutive_numeric((10, 20, 30), 10))
        self.assertFalse(consecutive_numeric((10, 20, 30), 5))

    # ---------- 重复 / 缺口 ----------

    def test_duplicates_are_false(self) -> None:
        """原值必须互异；不去重后冒充连续。"""
        self.assertFalse(consecutive_numeric((3, 3, 4), 1))
        self.assertFalse(consecutive_numeric((3, 4, 4), 1))

    def test_gap_is_false(self) -> None:
        self.assertFalse(consecutive_numeric((3, 4, 7), 1))

    # ---------- 空 / 单项 ----------

    def test_empty_is_true(self) -> None:
        self.assertTrue(consecutive_numeric((), 1))

    def test_single_item_is_true(self) -> None:
        self.assertTrue(consecutive_numeric((7,), 1))
        self.assertTrue(consecutive_numeric((7,), 99))

    # ---------- 类型边界 ----------

    def test_bool_payload_is_error(self) -> None:
        """`bool` 是 `int` 子类，必须显式排除。"""
        for bad in [(True,), (True, False), (1, True), (0, False)]:
            with self.subTest(values=bad):
                expect_error(consecutive_numeric(bad, 1))

    def test_non_integer_payload_is_error(self) -> None:
        for bad in [(3.0,), ("3",), (None,), (3, 4.5)]:
            with self.subTest(values=bad):
                expect_error(consecutive_numeric(bad, 1))

    def test_step_must_be_positive_integer(self) -> None:
        for bad in (0, -1, -5):
            with self.subTest(step=bad):
                expect_error(consecutive_numeric((3, 4), bad))

    def test_step_bool_is_error(self) -> None:
        expect_error(consecutive_numeric((3, 4), True))

    def test_step_non_integer_is_error(self) -> None:
        expect_error(consecutive_numeric((3, 4), 1.0))

    def test_non_collection_values_is_error(self) -> None:
        expect_error(consecutive_numeric(3, 1))          # type: ignore[arg-type]


class HandlerDiagnosticsTest(unittest.TestCase):
    """round82 建议 ①：内部 handler **不提前 tuple(values)**。

    先转 `tuple` 会让 `None` 在转换处抛 `TypeError`，绕过纯函数已有的
    「expects a collection of values」诊断。入口尚未注册，但注册前必须修正。
    """

    def test_none_payload_returns_diagnostic_not_typeerror(self) -> None:
        result = predicates._consecutive_numeric_handler((None, 1))
        expect_error(result)
        self.assertIn("collection", str(result))

    def test_handler_forwards_sequences_unchanged(self) -> None:
        self.assertTrue(predicates._consecutive_numeric_handler(((3, 4, 5), 1)))
        self.assertTrue(predicates._consecutive_numeric_handler(([3, 4, 5], 1)))

    def test_handler_reports_arity(self) -> None:
        expect_error(predicates._consecutive_numeric_handler(((3, 4),)))
        expect_error(predicates._consecutive_numeric_handler(((3, 4), 1, 2)))


class RegistrationBoundaryTest(unittest.TestCase):
    """未发布不开放：纯函数存在，但不进运行端分派表。"""

    def test_function_exists(self) -> None:
        self.assertTrue(hasattr(predicates, "consecutive_numeric"))

    def test_registered_in_handlers(self) -> None:
        """07-3 起已注册：0.2.1 目录声明它，且运行端能分派。

        旧包 0.2.0 的"不开放"改由**目录**保证（编译期 unknown tool），
        不再靠"没注册 handler"。
        """
        self.assertIn("consecutive_numeric", predicates._HANDLERS)

    def test_internal_handler_exists_for_future_wiring(self) -> None:
        self.assertTrue(hasattr(predicates, "_consecutive_numeric_handler"))

    def test_old_consecutive_still_registered(self) -> None:
        """既有序位模式保持可用，不受本批影响。"""
        self.assertIn("consecutive", predicates._HANDLERS)

    def test_old_consecutive_semantics_unchanged(self) -> None:
        self.assertTrue(consecutive((3, 5, 7), (3, 5, 7), 1))
        self.assertFalse(consecutive((3, 5, 7), (3, 5, 7), 2))

    def test_evaluate_dispatches_new_tool(self) -> None:
        """07-3 起 `evaluate` 能分派到新工具（数值语义）。"""
        self.assertTrue(
            predicates.evaluate("consecutive_numeric", ((3, 4, 5), 1)))
        self.assertTrue(
            predicates.evaluate("consecutive_numeric", ((3, 5, 7), 2)))
        self.assertFalse(
            predicates.evaluate("consecutive_numeric", ((3, 5, 7), 1)))


if __name__ == "__main__":
    unittest.main()
