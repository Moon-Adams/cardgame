"""R213-ARBITRATION01 校正后的裁决测试。

C 点出的三处错预期，这里全部改写成**正确语义**：

1. **「同键多个候选」≠「一个候选多个玩家」** —— 前者是**争同一末次额度**
   （稳定序先到者获选，后者被判 over_quota），后者才要求**联合全成**；
2. 候选**没有**额度键 = **不限次**（不是 rejected）；
3. 获选项要把**直接冲突邻居从全部剩余层**移除（非传递），
   所以高优先级选中会把低优先级的邻居标成 `outranked`（不是 `over_quota`）。
"""

from __future__ import annotations

import sys
import unittest
from dataclasses import dataclass

sys.path.insert(0, "python")
sys.path.insert(0, "tools")

from rules_v1.runtime import region_arbitration as arb  # noqa: E402


@dataclass
class FakeCandidate:
    candidate_id: str
    order: int
    priority: float
    depends: tuple[str, ...]
    exits: tuple[str, ...]
    event_id: str = "ev1"

    @property
    def key(self):
        return (f"rec-{self.order}", self.event_id,
                self.depends[0] if self.depends else "")


@dataclass
class FakeCheckpoint:
    checkpoint_id: str
    candidates: tuple


class CountingRng:
    """确定性随机源：记录**被调用几次**（用来证明"不耗随机"）。"""

    def __init__(self, values=None):
        self.calls = 0
        self._values = list(values or [])

    def randbelow(self, bound):
        self.calls += 1
        if self._values:
            return self._values.pop(0) % bound
        return self.calls % bound


def snapshot(used=None):
    return arb.QuotaSnapshot(used=used or {})


def key_of(event_id="ev1", period="match", instance="m1", owner=""):
    return arb.QuotaKey(event_id=event_id, period_kind=period,
                        period_instance=instance, owner_id=owner)


def run(candidates, *, keys=None, keys_many=None, maxes=None, rng=None,
        used=None):
    return arb.prepare_region_arbitration(
        FakeCheckpoint("ck-1", tuple(candidates)), snapshot(used),
        rng or CountingRng(),
        quota_keys=keys or {},
        quota_keys_by_candidate=keys_many or {},
        quota_maxes=maxes or {})


def statuses(plan):
    return {one.candidate_id: one.status for one in plan.items}


class NoKeyMeansUnlimitedTest(unittest.TestCase):
    """**没有额度键 = 不限次**（PLAN 86：不限次无需额度键或账目）。"""

    def test_no_key_is_picked_not_rejected(self):
        one = FakeCandidate("a", 0, 1, ("x#1",), ("x#1",))
        plan = run([one], keys={}, maxes={})
        self.assertEqual(statuses(plan)["a"], arb.PICKED)
        self.assertEqual(plan.diagnostics, ())
        # 不限次不该产生额度增量
        self.assertEqual(plan.quota_delta, ())

    def test_unlimited_does_not_consume_quota(self):
        one = FakeCandidate("a", 0, 1, ("x#1",), ("x#1",))
        plan = run([one], keys={}, maxes={})
        self.assertEqual(plan.quota_delta, ())


class CrossLayerNeighborTest(unittest.TestCase):
    """获选项把**直接冲突邻居从全部剩余层**移除（非传递）。"""

    def test_high_priority_winner_outranks_lower_neighbor(self):
        """高优先级获选 → 低优先级的**直接邻居**是 `outranked`（不是 over_quota）。"""
        low = FakeCandidate("low", 1, 1, ("main#1",), ("main#1",))
        high = FakeCandidate("high", 0, 5, ("main#1",), ("main#1",))
        plan = run([low, high],
                   keys={"low": key_of(), "high": key_of()},
                   maxes={"low": 1, "high": 1})
        got = statuses(plan)
        self.assertEqual(got["high"], arb.PICKED)
        # **跨层移除**：low 是 high 的直接邻居 → outranked
        self.assertEqual(got["low"], arb.OUTRANKED)

    def test_non_neighbor_in_lower_layer_survives(self):
        """低优先级但**不相邻**的候选不受牵连（非传递）。"""
        low = FakeCandidate("low", 1, 1, ("other#1",), ("other#1",))
        high = FakeCandidate("high", 0, 5, ("main#1",), ("main#1",))
        plan = run([low, high],
                   keys={"low": key_of(instance="m2"),
                         "high": key_of(instance="m1")},
                   maxes={"low": 1, "high": 1})
        got = statuses(plan)
        self.assertEqual(got["high"], arb.PICKED)
        self.assertEqual(got["low"], arb.PICKED)

    def test_non_transitive_chain(self):
        """A↔B↔C 链：A 获选 → 只淘汰 B（直接邻居），C 保留。"""
        a = FakeCandidate("a", 0, 1, ("i1",), ("i1",))
        b = FakeCandidate("b", 1, 1, ("i1", "i2"), ("i1", "i2"))
        c = FakeCandidate("c", 2, 1, ("i2",), ("i2",))
        rng = CountingRng(values=[0, 5, 9])       # a 拿到最小 → 被抽中
        plan = run([a, b, c],
                   keys={k: key_of() for k in ("a", "b", "c")},
                   maxes={k: 5 for k in ("a", "b", "c")}, rng=rng)
        got = statuses(plan)
        self.assertEqual(got["a"], arb.PICKED)
        # b 与 a 直接相邻 → 淘汰；c 与 a 不相邻 → 可获选
        self.assertEqual(got["b"], arb.OUTRANKED)
        self.assertEqual(got["c"], arb.PICKED)


class SameKeyCompetitionTest(unittest.TestCase):
    """**同键多个候选争同一末次额度** → 稳定序先到者获选。

    C 指出我原测试把这种情况写成了"一个候选多个玩家"（错预期）。
    """

    def test_last_slot_goes_to_stable_order_first(self):
        # 两种候选**不相邻**（不同实例）但**同一额度键**、max=1
        first = FakeCandidate("first", 0, 1, ("a#1",), ("a#1",))
        second = FakeCandidate("second", 1, 1, ("b#1",), ("b#1",))
        plan = run([first, second],
                   keys={"first": key_of(), "second": key_of()},
                   maxes={"first": 1, "second": 1})
        got = statuses(plan)
        # 稳定序（order 小）先到 → 获选；后到者 over_quota（不是"联合不扣"）
        self.assertEqual(got["first"], arb.PICKED)
        self.assertEqual(got["second"], arb.OVER_QUOTA)

    def test_no_draw_when_no_conflict_edge(self):
        """同键但**不相邻** → 没有冲突边 → **不耗随机**。"""
        first = FakeCandidate("first", 0, 1, ("a#1",), ("a#1",))
        second = FakeCandidate("second", 1, 1, ("b#1",), ("b#1",))
        rng = CountingRng()
        run([first, second],
            keys={"first": key_of(), "second": key_of()},
            maxes={"first": 1, "second": 1}, rng=rng)
        self.assertEqual(rng.calls, 0)


class MultiPlayerJointTest(unittest.TestCase):
    """**单候选多玩家**才要求联合全成。"""

    def _two_players(self, max_value, used=None):
        one = FakeCandidate("a", 0, 1, ("x#1",), ("x#1",))
        return run([one],
                   keys_many={"a": (key_of(owner="p1"),
                                    key_of(owner="p2"))},
                   maxes={"a": max_value}, used=used)

    def test_both_keys_enough_picks(self):
        plan = self._two_players(2)
        self.assertEqual(statuses(plan)["a"], arb.PICKED)
        self.assertEqual(len(plan.quota_delta), 2)

    def test_one_key_short_rejects_whole_candidate_without_charge(self):
        """**任一键不足 → 只淘汰这个候选、不扣任何键**。"""
        used = {("ev1", "match", "m1", "p2"): 1}      # p2 已用满
        plan = self._two_players(1, used=used)
        self.assertEqual(statuses(plan)["a"], arb.OVER_QUOTA)
        # **一个键都没扣**
        self.assertEqual(plan.quota_delta, ())

    def test_duplicate_players_are_deduped(self):
        """同一玩家出现两次 → **去重**成一个键（不算两个额度）。"""
        one = FakeCandidate("a", 0, 1, ("x#1",), ("x#1",))
        plan = run([one],
                   keys_many={"a": (key_of(owner="p1"),
                                    key_of(owner="p1"))},
                   maxes={"a": 1})
        self.assertEqual(statuses(plan)["a"], arb.PICKED)
        self.assertEqual(len(plan.quota_delta), 1)


class FractionalPriorityTest(unittest.TestCase):
    """**保留完整有限数字优先级**（`int()` 截断会把 2.5 与 2 并层）。"""

    def test_fractional_priority_is_a_separate_layer(self):
        lower = FakeCandidate("lower", 1, 2, ("main#1",), ("main#1",))
        higher = FakeCandidate("higher", 0, 2.5, ("other#1",), ("other#1",))
        plan = run([lower, higher],
                   keys={"lower": key_of(instance="m1"),
                         "higher": key_of(instance="m2")},
                   maxes={"lower": 1, "higher": 1})
        # 两者不相邻、不同键 → 都获选；关键是**没被并成同一层**
        self.assertEqual({one.status for one in plan.items}, {arb.PICKED})

    def test_fractional_beats_integer(self):
        """2.5 比 2 高一层 → 冲突时 2.5 先获选。"""
        low = FakeCandidate("low", 0, 2, ("main#1",), ("main#1",))
        high = FakeCandidate("high", 1, 2.5, ("main#1",), ("main#1",))
        plan = run([low, high],
                   keys={"low": key_of(), "high": key_of()},
                   maxes={"low": 1, "high": 1})
        got = statuses(plan)
        self.assertEqual(got["high"], arb.PICKED)
        self.assertEqual(got["low"], arb.OUTRANKED)


class DrawRecordTest(unittest.TestCase):
    """抽签记录逐轮保存**实际参与集合**，并与每项标记一致。"""

    def test_participants_match_items(self):
        a = FakeCandidate("a", 0, 1, ("i1",), ("i1",))
        b = FakeCandidate("b", 1, 1, ("i1",), ("i1",))
        rng = CountingRng(values=[0, 7])
        plan = run([a, b],
                   keys={"a": key_of(), "b": key_of()},
                   maxes={"a": 5, "b": 5}, rng=rng)
        self.assertGreater(len(plan.draw_participants), 0)
        self.assertGreater(len(plan.draw_result), 0)
        drew = {one.candidate_id for one in plan.items if one.drew}
        self.assertEqual(drew, set(plan.draw_participants))
        winner = plan.draw_result[0]
        self.assertEqual(statuses(plan)[winner], arb.PICKED)

    def test_no_conflict_means_no_draw(self):
        a = FakeCandidate("a", 0, 1, ("x#1",), ("x#1",))
        b = FakeCandidate("b", 1, 1, ("y#1",), ("y#1",))
        rng = CountingRng()
        plan = run([a, b],
                   keys={"a": key_of(), "b": key_of()},
                   maxes={"a": 5, "b": 5}, rng=rng)
        self.assertEqual(rng.calls, 0)
        self.assertEqual(plan.draw_participants, ())


class OrderTest(unittest.TestCase):
    def test_queue_order_follows_frozen_order(self):
        ones = [FakeCandidate(f"c{index}", index, 1,
                              (f"i{index}",), (f"i{index}",))
                for index in range(3)]
        plan = run(ones,
                   keys={one.candidate_id: key_of(owner=one.candidate_id)
                         for one in ones},
                   maxes={one.candidate_id: 9 for one in ones})
        self.assertEqual(len(plan.queue_order), 3)
        orders = [one.order for one in plan.picked]
        self.assertEqual(orders, sorted(orders))


class DeterminismTest(unittest.TestCase):
    def test_same_inputs_same_fingerprint(self):
        a = FakeCandidate("a", 0, 1, ("i1",), ("i1",))
        b = FakeCandidate("b", 1, 1, ("i1",), ("i1",))
        kwargs = dict(keys={k: key_of() for k in ("a", "b")},
                      maxes={k: 5 for k in ("a", "b")})
        p1 = run([a, b], rng=CountingRng(values=[1, 2]), **kwargs)
        p2 = run([a, b], rng=CountingRng(values=[1, 2]), **kwargs)
        self.assertEqual(arb.plan_fingerprint(p1), arb.plan_fingerprint(p2))


class LedgerTest(unittest.TestCase):
    """**R214-ARBITRATION01**：账目 before/after 必须取自**扣减前后**。"""

    def test_before_is_captured_before_the_deduction(self):
        """已有 1、再占一次 → 必须显示 **1 → 2**（原来错成 2 → 2）。"""
        one = FakeCandidate("a", 0, 1, ("x#1",), ("x#1",))
        used = {("ev1", "match", "m1", ""): 1}
        plan = run([one], keys={"a": key_of()}, maxes={"a": 5}, used=used)
        item = plan.items[0]
        self.assertEqual(item.status, arb.PICKED)
        self.assertEqual(item.quota_used_before, 1,
                         "before 必须是**扣减前**的值")
        self.assertEqual(item.quota_used_after, 2)
        self.assertEqual(plan.quota_delta[0][1], 1)

    def test_zero_before_for_fresh_key(self):
        one = FakeCandidate("a", 0, 1, ("x#1",), ("x#1",))
        plan = run([one], keys={"a": key_of()}, maxes={"a": 3})
        item = plan.items[0]
        self.assertEqual(item.quota_used_before, 0)
        self.assertEqual(item.quota_used_after, 1)

    def test_over_quota_keeps_before_equal_after(self):
        """被淘汰的项**不扣键** → before == after。"""
        one = FakeCandidate("a", 0, 1, ("x#1",), ("x#1",))
        used = {("ev1", "match", "m1", ""): 3}
        plan = run([one], keys={"a": key_of()}, maxes={"a": 3}, used=used)
        item = plan.items[0]
        self.assertEqual(item.status, arb.OVER_QUOTA)
        self.assertEqual(item.quota_used_before, item.quota_used_after)
        self.assertEqual(plan.quota_delta, ())


class ZeroQuotaNoDrawTest(unittest.TestCase):
    """**R214**：零额度项与另一项冲突时，后者直接获选、**不耗随机**。"""

    def test_zero_quota_conflict_does_not_draw(self):
        # a 的额度已满（max=0）；它和 b 冲突
        a = FakeCandidate("a", 0, 1, ("main#1",), ("main#1",))
        b = FakeCandidate("b", 1, 1, ("main#1",), ("main#1",))
        rng = CountingRng()
        plan = run([a, b],
                   keys={"a": key_of(), "b": key_of()},
                   maxes={"a": 0, "b": 5}, rng=rng)
        got = statuses(plan)
        self.assertEqual(got["a"], arb.OVER_QUOTA)
        self.assertEqual(got["b"], arb.PICKED)
        # **超限项先剔除，再算冲突端点** → 只剩 b，不抽签
        self.assertEqual(rng.calls, 0, "超限剔完只剩一项，不该抽签")
        self.assertEqual(plan.draw_participants, ())


class DrawRoundRecordTest(unittest.TestCase):
    """**R216**：抽签记录必须**逐轮**可核对（参与集 + 结果）。"""

    def test_multi_round_records_are_separated(self):
        """两轮都有冲突 → `draw_rounds` 要有**两条**，各自的参与集不混。

        原来的扁平 `draw_participants` 在多轮时把两轮的人拼在一起，
        看不出哪一轮的参与集合 —— 这是 C 要订正的记录方式。
        """
        # 第 1 轮：a、b 冲突；第 2 轮：c、d 冲突
        a = FakeCandidate("a", 0, 5, ("i1",), ("i1",))
        b = FakeCandidate("b", 1, 5, ("i1",), ("i1",))
        c = FakeCandidate("c", 2, 1, ("i2",), ("i2",))
        d = FakeCandidate("d", 3, 1, ("i2",), ("i2",))
        rng = CountingRng(values=[0, 5, 0, 5])
        plan = run([a, b, c, d],
                   keys={k: key_of(owner=k) for k in ("a", "b", "c", "d")},
                   maxes={k: 9 for k in ("a", "b", "c", "d")}, rng=rng)
        self.assertEqual(len(plan.draw_rounds), 2, "两轮冲突应记两条")
        first, second = plan.draw_rounds
        self.assertEqual(set(first[0]), {"a", "b"}, "第 1 轮只该有 a、b")
        self.assertIn(first[1], {"a", "b"})
        self.assertEqual(set(second[0]), {"c", "d"}, "第 2 轮只该有 c、d")
        self.assertIn(second[1], {"c", "d"})
        # 每轮的 winner 必须属于该轮的参与集
        for names, winner in plan.draw_rounds:
            self.assertIn(winner, names)

    def test_json_exposes_draw_rounds(self):
        a = FakeCandidate("a", 0, 1, ("i1",), ("i1",))
        b = FakeCandidate("b", 1, 1, ("i1",), ("i1",))
        rng = CountingRng(values=[0, 9])
        plan = run([a, b],
                   keys={k: key_of(owner=k) for k in ("a", "b")},
                   maxes={k: 9 for k in ("a", "b")}, rng=rng)
        payload = arb.plan_to_json(plan)
        self.assertEqual(len(payload["drawRounds"]), 1)
        one = payload["drawRounds"][0]
        self.assertEqual(set(one["participants"]), {"a", "b"})
        self.assertIn(one["winner"], one["participants"])

    def test_no_conflict_has_no_rounds(self):
        a = FakeCandidate("a", 0, 1, ("x1",), ("x1",))
        b = FakeCandidate("b", 1, 1, ("y1",), ("y1",))
        plan = run([a, b],
                   keys={k: key_of(owner=k) for k in ("a", "b")},
                   maxes={k: 9 for k in ("a", "b")})
        self.assertEqual(plan.draw_rounds, ())
        self.assertEqual(arb.plan_to_json(plan)["drawRounds"], [])

    def test_quota_exhausted_after_participating_stays_marked(self):
        """**R220**：首轮参加抽签、**后轮因共享额度耗尽**出局的项，也必须标成已参与。

        C 报的就是这条：预剔超限那条分支原来没带 `drew`，默认 False。
        """
        # 第 1 轮：a、b 同层冲突（a 赢），共享额度 max=1 因此被 a 占满
        a = FakeCandidate("a", 0, 5, ("i1",), ("i1",))
        b = FakeCandidate("b", 1, 5, ("i1",), ("i1",))
        # c 在**更低层**、与 a/b 都不相邻，但用**同一个额度键** → 第 2 轮因额度耗尽出局
        c = FakeCandidate("c", 2, 1, ("i9",), ("i9",))
        shared = key_of(owner="")
        rng = CountingRng(values=[0, 5, 9])
        plan = run([a, b, c],
                   keys={"a": shared, "b": shared, "c": shared},
                   maxes={"a": 1, "b": 1, "c": 1}, rng=rng)
        got = {one.candidate_id: one for one in plan.items}
        # 前提：这一轮真的抽了签（a 与 b 冲突）
        self.assertEqual(len(plan.draw_rounds), 1, "应有一轮抽签")
        participants = set(plan.draw_rounds[0][0])
        self.assertEqual(participants, {"a", "b"}, "第 1 轮参与集应是 a、b")
        # c 因共享额度耗尽出局，但它**没参加**抽签 → 不该被标参与
        self.assertEqual(got["c"].status, arb.OVER_QUOTA)
        self.assertFalse(got["c"].drew, "c 没参加抽签，不该标成已参与")
        # a、b 都参加过 → 都必须是 drew=True（b 虽被淘汰）
        self.assertTrue(got["a"].drew)
        self.assertTrue(got["b"].drew, "b 参加了首轮抽签，必须标已参与")
        # 参与集与 drew 标记**完全一致**
        drew_ids = {one.candidate_id for one in plan.items if one.drew}
        self.assertEqual(drew_ids, participants)

    def test_earlier_participant_stays_marked(self):
        """**R218**：参加过首轮抽签的项，即使后来靠稳定序获选，也必须标成**已参与**。

        C 报的就是这条：C 参加了首轮，却被标成"未参与"。
        根因是 `rank_of` 在"无冲突边"的那一轮被重置成空。
        """
        # 第 1 轮：a、b 在同一层、互相冲突 → 抽签，a 赢
        a = FakeCandidate("a", 0, 5, ("i1",), ("i1",))
        b = FakeCandidate("b", 1, 5, ("i1",), ("i1",))
        # c 与 a 冲突（所以首轮会进端点），但优先级更低
        # 让 c 也进第 1 轮端点：c 与 b 冲突
        c = FakeCandidate("c", 2, 5, ("i2",), ("i2",))
        rng = CountingRng(values=[0, 5, 9])
        plan = run([a, b, c],
                   keys={k: key_of(owner=k) for k in ("a", "b", "c")},
                   maxes={k: 9 for k in ("a", "b", "c")}, rng=rng)
        drew_ids = {one.candidate_id for one in plan.items if one.drew}
        # **所有**出现在 draw_rounds 参与集里的项，都必须 drew=True
        participants: set[str] = set()
        for names, _winner in plan.draw_rounds:
            participants.update(names)
        self.assertTrue(participants, "前提：这一轮应有抽签")
        self.assertEqual(
            drew_ids, participants,
            f"参与集 {sorted(participants)} 与 drew 标记 {sorted(drew_ids)} 必须一致")


class JsonTest(unittest.TestCase):
    def test_public_json_shape(self):
        one = FakeCandidate("a", 0, 1, ("x#1",), ("x#1",))
        plan = run([one], keys={"a": key_of()}, maxes={"a": 3})
        payload = arb.plan_to_json(plan)
        self.assertEqual(payload["protocolVersion"], "region-arbitration/1")
        item = payload["items"][0]
        self.assertEqual(item["status"], "picked")
        self.assertNotIn("plan", item)
        self.assertEqual(payload["quotaDelta"][0]["amount"], 1)


if __name__ == "__main__":
    unittest.main()
