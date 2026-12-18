"""TASK-04 查询层验收测试（P1）。

覆盖定点运算、空集/完整集合、预算耗尽、稳定排序/去重/分组、直线/环地图
只读查询、牌型多解释返回结构。
"""
from __future__ import annotations

import unittest

from rules_v1.domain.errors import BusinessFailure
from rules_v1.query.expr import FixedValue, fixed_add, fixed_sub, fixed_floor, fixed_div
from rules_v1.query.pipeline import QueryPipeline, BudgetExceeded, LimitExceeded
from rules_v1.query.map import MapState
from rules_v1.query.pattern import interpret


class TestFixedExpr(unittest.TestCase):
    def test_add_same_scale(self):
        r = fixed_add(FixedValue(150, 2), FixedValue(50, 2))
        self.assertEqual(r, FixedValue(200, 2))

    def test_add_scale_mismatch(self):
        with self.assertRaises(BusinessFailure):
            fixed_add(FixedValue(150, 2), FixedValue(50, 1))

    def test_sub(self):
        r = fixed_sub(FixedValue(150, 2), FixedValue(50, 2))
        self.assertEqual(r, FixedValue(100, 2))

    def test_floor(self):
        self.assertEqual(fixed_floor(FixedValue(350, 2)), 3)  # 3.50 -> 3
        self.assertEqual(fixed_floor(FixedValue(3, 0)), 3)

    def test_div_by_zero(self):
        with self.assertRaises(BusinessFailure):
            fixed_div(FixedValue(10, 0), FixedValue(0, 0))

    def test_div_scale_mismatch(self):
        # QA-T04-01：混合精度除法拒绝
        with self.assertRaises(BusinessFailure):
            fixed_div(FixedValue(150, 2), FixedValue(20, 1))

    def test_div_same_scale(self):
        # 正对照：同精度 1.50 / 2.00 = 0.75
        self.assertEqual(fixed_div(FixedValue(150, 2), FixedValue(200, 2)),
                         FixedValue(75, 2))


class TestPipeline(unittest.TestCase):
    def _p(self, budget=1000):
        return QueryPipeline(budget=budget, source_limit=10, intermediate_limit=10)

    def test_empty_count_sum(self):
        p = self._p()
        items = p.source([])
        self.assertEqual(p.count(items), 0)
        self.assertEqual(p.sum(items, lambda x: x), 0)
        self.assertEqual(p.filter(items, lambda x: True), [])
        self.assertEqual(p.map(items, lambda x: x * 2), [])
        self.assertEqual(p.order(items, lambda x: x), [])

    def test_full_collection(self):
        p = self._p()
        items = p.source([3, 1, 2, 1])
        self.assertEqual(p.count(items), 4)
        self.assertEqual(p.sum(items, lambda x: x), 7)
        self.assertEqual(p.order(items, lambda x: x), [1, 1, 2, 3])
        self.assertEqual(p.distinct(items, lambda x: x), [3, 1, 2])

    def test_group(self):
        p = self._p()
        items = p.source(["a", "b", "a", "c"])
        groups = p.group(items, lambda x: x)
        self.assertEqual(groups["a"], ["a", "a"])
        self.assertEqual(groups["c"], ["c"])

    def test_group_full_domain_keeps_empty(self):
        p = self._p()
        items = p.source(["a", "a"])
        groups = p.group(items, lambda x: x, full_domain=["a", "b"])
        self.assertEqual(groups, {"a": ["a", "a"], "b": []})

    def test_budget_exhausted(self):
        p = QueryPipeline(budget=3, source_limit=10, intermediate_limit=10)
        with self.assertRaises(BudgetExceeded):
            p.source([1, 2, 3, 4])  # 1 节点 + 4 元素 = 5 > 3

    def test_source_limit(self):
        p = QueryPipeline(budget=1000, source_limit=2, intermediate_limit=10)
        with self.assertRaises(LimitExceeded):
            p.source([1, 2, 3])

    def test_order_comparison_budget(self):
        # QA-T04-02：排序键/比较计入预算（source 3 + order 1+2+1=7 > 6 应失败）
        p = QueryPipeline(budget=6, source_limit=10, intermediate_limit=10)
        items = p.source([2, 1])
        with self.assertRaises(BudgetExceeded):
            p.order(items, lambda x: x)

    def test_map_budget_before_work(self):
        # QA-T04-02：map 先计量后执行（预算3 四元素 map 在第3项计量时超限）
        p = QueryPipeline(budget=3, source_limit=10, intermediate_limit=10)
        calls = []
        def fn(x):
            calls.append(x)
            return x
        with self.assertRaises(BudgetExceeded):
            p.map([1, 2, 3, 4], fn)
        # 预算可支付两项：节点1 + 元素1 + 元素2 = 3，第三项前超限
        self.assertEqual(calls, [1, 2])

    def test_four_item_sort_budget(self):
        # QA-T04-02：source([3,1,4,2]) 稳定归并 5 次比较，总成本 15；预算 13 应失败
        p = QueryPipeline(budget=13, source_limit=10, intermediate_limit=10)
        items = p.source([3, 1, 4, 2])
        with self.assertRaises(BudgetExceeded):
            p.order(items, lambda x: x)

    def test_stable_descending(self):
        # QA-R4-01：降序同键保持原顺序 [(2,a),(2,c),(1,b),(1,d)]
        p = QueryPipeline(budget=100, source_limit=100, intermediate_limit=100)
        items = p.source([(2, "a"), (1, "b"), (2, "c"), (1, "d")])
        out = p.order(items, lambda x: x[0], reverse=True)
        self.assertEqual(out, [(2, "a"), (2, "c"), (1, "b"), (1, "d")])


class TestMap(unittest.TestCase):
    def test_line_neighbor_ends(self):
        m = MapState("m1", ("a", "b", "c"), is_ring=False)
        self.assertEqual(m.neighbor("a", "next"), "b")
        self.assertEqual(m.neighbor("a", "prev"), None)
        self.assertEqual(m.neighbor("c", "next"), None)
        self.assertEqual(m.neighbor("c", "prev"), "b")

    def test_ring_neighbor_wraps(self):
        m = MapState("m1", ("a", "b", "c"), is_ring=True)
        self.assertEqual(m.neighbor("a", "prev"), "c")
        self.assertEqual(m.neighbor("c", "next"), "a")

    def test_distance_line_and_ring(self):
        line = MapState("l", ("a", "b", "c", "d"), is_ring=False)
        self.assertEqual(line.distance("a", "d"), 3)
        ring = MapState("r", ("a", "b", "c", "d"), is_ring=True)
        self.assertEqual(ring.distance("a", "d"), 1)  # 环上最短

    def test_path(self):
        line = MapState("l", ("a", "b", "c"), is_ring=False)
        self.assertEqual(line.path("a", "c"), ["a", "b", "c"])
        self.assertEqual(line.path("c", "a"), ["c", "b", "a"])
        ring = MapState("r", ("a", "b", "c"), is_ring=True)
        self.assertEqual(ring.path("a", "c"), ["a", "c"])  # 环短方向

    def test_unknown_location(self):
        m = MapState("m1", ("a", "b"))
        with self.assertRaises(BusinessFailure):
            m.neighbor("z", "next")

    def test_walk_repeated_visits(self):
        # QA-T04-03：八地点环从 7 正向 11 步，保留重复访问
        m = MapState("r", tuple(str(i) for i in range(1, 9)), is_ring=True)
        self.assertEqual(m.walk("7", "next", 11),
                         ["8", "1", "2", "3", "4", "5", "6", "7", "8", "1", "2"])

    def test_directed_distance(self):
        # QA-T04-03：四地点环 a→d 正向距离 3
        m = MapState("r", ("a", "b", "c", "d"), is_ring=True)
        self.assertEqual(m.distance("a", "d", direction="next"), 3)
        self.assertEqual(m.distance("a", "d"), 1)  # 最短

    def test_walk_invalid_direction(self):
        # QA-R3-02：walk 非法方向应拒绝
        m = MapState("r", tuple(str(i) for i in range(1, 9)), is_ring=True)
        with self.assertRaises(BusinessFailure):
            m.walk("7", "sideways", 1)


class TestPattern(unittest.TestCase):
    def test_multiple_interpretations(self):
        result = interpret(hand=["c1", "c2", "c3"], pattern_id="triple",
                           matches=[["c1", "c2", "c3"], ["c1", "c2"]],
                           scores=[10, 5], comparator="rank")
        self.assertEqual(len(result), 2)
        self.assertEqual(result[0].pattern_id, "triple")
        self.assertEqual(result[0].matches, ("c1", "c2", "c3"))
        self.assertEqual(result[0].score, 10)
        self.assertEqual(result[1].comparator, "rank")

    def test_length_mismatch_is_rejected(self):
        """R15 边界：matches 与 scores 数量不一致必须报错，不能静默丢弃后面的解释。"""
        with self.assertRaises(BusinessFailure):
            interpret(hand=["c1", "c2"], pattern_id="pair",
                      matches=[["c1", "c2"], ["c1"]], scores=[10], comparator="rank")

    def test_match_member_outside_hand_is_rejected(self):
        with self.assertRaises(BusinessFailure):
            interpret(hand=["c1", "c2"], pattern_id="pair",
                      matches=[["c1", "c9"]], scores=[10], comparator="rank")

    def test_duplicate_member_inside_match_is_rejected(self):
        with self.assertRaises(BusinessFailure):
            interpret(hand=["c1", "c1"], pattern_id="pair",
                      matches=[["c1", "c1"]], scores=[10], comparator="rank")

    def test_empty_match_and_blank_pattern_are_rejected(self):
        with self.assertRaises(BusinessFailure):
            interpret(hand=["c1"], pattern_id="single", matches=[[]], scores=[1], comparator="rank")
        with self.assertRaises(BusinessFailure):
            interpret(hand=["c1"], pattern_id="", matches=[["c1"]], scores=[1], comparator="rank")
if __name__ == "__main__":
    unittest.main()
