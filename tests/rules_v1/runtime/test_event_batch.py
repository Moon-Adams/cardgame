"""事件批次：资格在快照上冻结，不因前一事件写值而重判。

对应能力 02 §4：
> 「同批资格和条件在批次快照上固定……已经获选的资格不会因为前一事件写值
> 而被悄悄重判。」

这条测试正是 round33 REVIEW 指出我 round41 **没有执行**的场景。
"""
from __future__ import annotations

import unittest

from rules_v1.domain.errors import BusinessFailure
from rules_v1.runtime.event_batch import run_batch, select_events


def events(*specs):
    """`specs` 形如 (id, priority)。"""
    return [{"id": name, "priority": priority} for name, priority in specs]


class TestSelectionFreezesEligibility(unittest.TestCase):
    def test_selection_keeps_input_order_not_priority(self):
        """R36-04 第 4 条：priority 解决**竞争**，不给相容事件排序。

        按 priority 排会把「先定义先执行」打乱——实测 earlier(9)/later(1)
        曾被排成 later、earlier。竞争由 `freeze_and_select` 负责。
        """
        selected = select_events(events(("b", 2), ("a", 1)), lambda e: True)
        self.assertEqual([item.event_id for item in selected], ["b", "a"])

    def test_equal_priority_keeps_declaration_order(self):
        """sorted 是稳定的：同优先级不能乱序，否则不可复现。"""
        selected = select_events(
            events(("first", 1), ("second", 1), ("third", 1)), lambda e: True)
        self.assertEqual([item.event_id for item in selected],
                         ["first", "second", "third"])

    def test_missing_priority_does_not_reorder(self):
        """缺优先级也不改变顺序——顺序只由定义顺序决定。"""
        batch = [{"id": "no_priority"}, {"id": "p1", "priority": 1},
                 {"id": "also_none"}]
        selected = select_events(batch, lambda e: True)
        self.assertEqual([item.event_id for item in selected],
                         ["no_priority", "p1", "also_none"])

    def test_ineligible_events_are_dropped(self):
        selected = select_events(events(("a", 1), ("b", 2)),
                                 lambda e: e["id"] != "b")
        self.assertEqual([item.event_id for item in selected], ["a"])

    def test_events_without_id_are_skipped(self):
        selected = select_events([{"priority": 1}, {"id": "ok", "priority": 2}],
                                 lambda e: True)
        self.assertEqual([item.event_id for item in selected], ["ok"])


class TestEligibilityIsNotReevaluated(unittest.TestCase):
    """核心：**前一事件写值后，另一获选事件的资格仍冻结**。

    这正是 round41 没有执行的场景（需要批次语义，不是单出口判定）。
    """

    def test_later_event_stays_selected_after_earlier_write(self):
        state = {"flag": True}
        # 资格判定读 state["flag"]
        selected = select_events(
            events(("first", 1), ("second", 2)),
            lambda e: state["flag"])
        self.assertEqual(len(selected), 2)

        seen = []

        def execute(payload):
            seen.append(payload["id"])
            # 第一个事件把 flag 改成 False：若实现会重判，第二个就会被跳过
            state["flag"] = False

        result = run_batch(selected, execute)
        self.assertEqual(seen, ["first", "second"],
                         "第二个事件不应因前一事件写值而被重判")
        self.assertEqual(result.executed, ("first", "second"))

    def test_snapshot_decides_the_whole_batch(self):
        """资格来自快照：批次成员在判定时就已经固定。"""
        snapshot = {"allow": True}
        selected = select_events(events(("a", 1), ("b", 1)),
                                 lambda e: snapshot["allow"])
        snapshot["allow"] = False        # 判定之后改快照不影响已选成员
        result = run_batch(selected, lambda payload: None)
        self.assertEqual(result.executed, ("a", "b"))


class TestFailuresDoNotAbort(unittest.TestCase):
    def test_a_failing_event_is_recorded_and_later_ones_still_run(self):
        selected = select_events(events(("bad", 1), ("good", 2)), lambda e: True)

        def execute(payload):
            if payload["id"] == "bad":
                raise BusinessFailure("BUSINESS-001", "method precondition failed")

        result = run_batch(selected, execute)
        self.assertEqual(result.executed, ("good",))
        self.assertEqual(len(result.failures), 1)
        self.assertEqual(result.failures[0][0], "bad")
        self.assertFalse(result.ok)

    def test_all_success_has_no_failures(self):
        selected = select_events(events(("a", 1)), lambda e: True)
        result = run_batch(selected, lambda payload: None)
        self.assertTrue(result.ok)
        self.assertEqual(result.failures, ())


if __name__ == "__main__":
    unittest.main()
