"""Scalar arithmetic and aggregation through the production predicate dispatcher."""
import unittest

from rules_v1.query.predicates import EvalError, evaluate
from rules_v1.query.typed_operations import SAFE_INTEGER_MAX, TYPED_HANDLERS


class TypedOperationTests(unittest.TestCase):
    def test_exact_signed_integer_operations(self):
        for name, inputs, expected in (
                ("add", (2, -3), -1),
                ("sub", (-4, -7), 3),
                ("mul", (-3, 2), -6),
                ("div", (7, 3), 2),
                ("div", (-7, 3), -3),
                ("div", (7, -3), -3),
                ("div", (-7, -3), 2)):
            with self.subTest(tool=name, inputs=inputs):
                self.assertEqual(evaluate(name, inputs), expected)

    def test_sum_keeps_duplicates_and_uses_zero_for_an_explicit_empty_collection(self):
        self.assertEqual(evaluate("sum", ([],)), 0)
        self.assertEqual(evaluate("sum", ([2, 2, -1],)), 3)
        self.assertEqual(evaluate("sum", ([SAFE_INTEGER_MAX, 1, -1],)), SAFE_INTEGER_MAX)

    def test_domain_failures_are_located_and_do_not_become_values(self):
        for name, inputs, reason in (
                ("div", (4, 0), "division by zero"),
                ("add", (True, 1), "a must be an integer"),
                ("sub", (1, 2.5), "b must be an integer"),
                ("add", (SAFE_INTEGER_MAX + 1, -1), "a is outside"),
                ("mul", (SAFE_INTEGER_MAX, 2), "result is outside"),
                ("sum", ([SAFE_INTEGER_MAX, 1],), "result is outside"),
                ("sum", ([4, False],), "values[1] must be an integer"),
                ("sum", (None,), "integer collection"),
                ("sum", (), "expected one argument"),
                ("div", (3,), "expected two arguments")):
            with self.subTest(tool=name, inputs=inputs):
                result = evaluate(name, inputs)
                self.assertIsInstance(result, EvalError)
                self.assertEqual(result.tool, name)
                self.assertIn(reason, result.reason)

    def test_if_has_no_eager_handler(self):
        self.assertNotIn("if", TYPED_HANDLERS)

