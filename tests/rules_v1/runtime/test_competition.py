"""TASK-10 竞争裁决与支付/结果事务验收测试。"""
from __future__ import annotations

import unittest

from rules_v1.domain.errors import BusinessFailure
from rules_v1.runtime.competition import Candidate, conflicts, freeze_and_select
from rules_v1.runtime.executor import SegmentExecutor
from rules_v1.runtime.event_queue import EventQueue


class TestCompetition(unittest.TestCase):
    def _three(self):
        a = Candidate("a", depends=frozenset({"s0"}), exits=frozenset({"s1"}))
        b = Candidate("b", depends=frozenset({"s1", "s2"}), exits=frozenset())
        c = Candidate("c", depends=frozenset({"s0"}), exits=frozenset({"s2"}))
        return a, b, c

    def test_nontransitive_conflict(self):
        a, b, c = self._three()
        # 非传递：a-b 冲突、b-c 冲突、a-c 相容
        self.assertTrue(conflicts(a, b))
        self.assertTrue(conflicts(b, c))
        self.assertFalse(conflicts(a, c))
        batch = freeze_and_select([a, b, c], 10, first_pick="a")
        self.assertEqual(batch.execution_order, ("a", "c"))

    def test_losing_candidate_not_in_order(self):
        a, b, c = self._three()
        batch = freeze_and_select([a, b, c], 10, first_pick="a")
        self.assertNotIn("b", batch.execution_order)

    def test_compatible_kept(self):
        # 两个不相容候选都保留
        x = Candidate("x", depends=frozenset({"s0"}), exits=frozenset())
        y = Candidate("y", depends=frozenset({"s0"}), exits=frozenset())
        batch = freeze_and_select([x, y], 1)
        self.assertEqual(batch.execution_order, ("x", "y"))

    def test_compatible_lottery_does_not_reorder(self):
        # QA-R3-15：相容候选不参与冲突抽签，执行顺序按稳定来源顺序
        a = Candidate("a", depends=frozenset({"s0"}), exits=frozenset())
        b = Candidate("b", depends=frozenset({"s1"}), exits=frozenset())
        batch = freeze_and_select([a, b], 2, first_pick="b")
        self.assertEqual(batch.execution_order, ("a", "b"))

    def test_exit_breaks_dependency(self):
        # 正常出口 a（依赖 s0）被跳转 b（退出 s0）破坏 → a 落选
        a = Candidate("a", depends=frozenset({"s0"}), exits=frozenset(), priority=5)
        b = Candidate("b", depends=frozenset({"s1"}), exits=frozenset({"s0"}), priority=5)
        self.assertTrue(conflicts(a, b))
        batch = freeze_and_select([a, b], 2, first_pick="b")
        self.assertEqual(batch.execution_order, ("b",))


class TestSegmentExecutor(unittest.TestCase):
    def test_result_failure_keeps_payment(self):
        payer = {"gold": 10}
        payee = {"gold": 0}
        ex = SegmentExecutor()

        def payment():
            payer["gold"] -= 2
            payee["gold"] += 2

        def result(ws):
            raise BusinessFailure("BUSINESS-001", "capacity exceeded")

        with self.assertRaises(BusinessFailure):
            ex.execute(payment, result)
        # 支付已提交保留，结果未提交
        self.assertTrue(ex.payment_committed)
        self.assertFalse(ex.result_committed)
        self.assertEqual(payer["gold"], 8)
        self.assertEqual(payee["gold"], 2)

    def test_failed_result_rolls_back(self):
        # QA-R3-14：结果先写工作区再失败 → 工作区回滚，结果不发布
        ex = SegmentExecutor()
        published = {}

        def result(ws):
            ws["v"] = 1
            raise BusinessFailure("BUSINESS-001", "capacity exceeded")

        def commit(ws):
            published.update(ws)

        with self.assertRaises(BusinessFailure):
            ex.execute(lambda: None, result, commit)
        self.assertEqual(ex.workspace, {})
        self.assertEqual(published, {})

    def test_commit_failure_rolls_back_published(self):
        # QA-R3-14：commit_fn 发布后抛错 → rollback_fn 恢复已发布结果
        ex = SegmentExecutor()
        state = {"result_value": 0}

        def result(ws):
            ws["result_value"] = 1

        def commit(ws):
            state.update(ws)
            raise BusinessFailure("BUSINESS-001", "commit failed")

        def rollback():
            state["result_value"] = 0

        with self.assertRaises(BusinessFailure):
            ex.execute(lambda: None, result, commit, rollback)
        self.assertEqual(state["result_value"], 0)
        self.assertFalse(ex.result_committed)

    def test_full_commit(self):
        ex = SegmentExecutor()
        ex.execute(lambda: None, lambda ws: ws.setdefault("v", 1),
                   lambda ws: None)
        self.assertTrue(ex.payment_committed)
        self.assertTrue(ex.result_committed)


class TestEventQueue(unittest.TestCase):
    def test_current_complete_before_next(self):
        q = EventQueue(pending=["e1", "e2"])
        self.assertEqual(q.start_next(), "e1")
        with self.assertRaises(BusinessFailure):
            q.start_next()  # e1 未完成
        q.complete()
        self.assertEqual(q.start_next(), "e2")


if __name__ == "__main__":
    unittest.main()
