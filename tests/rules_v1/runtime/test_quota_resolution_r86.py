"""86 第 2 步：从冻结检查点解析**真实额度键**并做纯裁决。

C 的口径（PLAN 第 2 步）：

- 沿 `freeze_region_checkpoint` 已存的检查点、**来源实例**、revision 与各候选
  `plan`，算真实作用域额度键；
- 把 `QuotaSnapshot`、键和会话随机源副本交 `prepare_region_arbitration`；
- **缺来源给出定位原因**；
- 已验纯冲突算法**直接复用**（本测试不重测算法本身，只测解析与接线）。
"""
from __future__ import annotations

import sys
import unittest

sys.path.insert(0, "python")
sys.path.insert(0, "tools")
sys.stdout.reconfigure(encoding="utf-8")

from rules_v1.runtime import quota_resolution as quota  # noqa: E402
from rules_v1.runtime.region_checkpoint import (  # noqa: E402
    RegionCheckpoint, RegionFrozenCandidate)


class _Source:
    """固定随机源（纯算法按 `draw_source` 抽签）。"""

    def __init__(self, order: list[int]) -> None:
        self.order = list(order)
        self.calls = 0

    def randbelow(self, n: int) -> int:  # noqa: D401 - 协议方法
        value = self.order[self.calls % len(self.order)]
        self.calls += 1
        return value % n


def _candidate(candidate_id: str, event_id: str, *, order: int = 0,
               flow_id: str = "main", source_instance: str = "main#1",
               priority: int = 1) -> RegionFrozenCandidate:
    return RegionFrozenCandidate(
        candidate_id=candidate_id,
        key=(f"rec-{candidate_id}", event_id, source_instance),
        order=order, flow_id=flow_id, source_state="s1",
        source_instance=source_instance, priority=priority,
        depends=(), exits=(), condition=None, plan=None)


def _checkpoint(candidates: list[RegionFrozenCandidate],
                flow_states: tuple[tuple[str, str], ...] = (("main", "s1"),),
                ) -> RegionCheckpoint:
    return RegionCheckpoint(
        protocol_version="region-arbitration/1", checkpoint_id="cp-1", seq=1,
        session_id="rs-1", match_id="rm-1", author_digest="d",
        revision=3, flow_states=flow_states, flow_instances=(("main", "main#1"),),
        record_order=(), entries=(), candidates=tuple(candidates))


EVENT_INDEX = {
    "e1": {"id": "e1", "quota": {"max": 1, "period": "match", "owner": "actor"}},
    "e2": {"id": "e2", "quota": {"max": 2, "period": "state"}},
    "free": {"id": "free"},                      # 不限次（没有 quota 字段）
}


class TestResolveKey(unittest.TestCase):
    def test_shared_match_quota_max_one(self):
        """max=1 的共享本实状态额度：period=match、共享（owner_id 空）。

        **C279**：`owner` 省略才是共享；`e1` 写了 `owner: "actor"`，
        所以必须给真实玩家来源（这里给 `p1`）。
        """
        ck = _checkpoint([_candidate("a", "e1")])
        results, problems = quota.resolve_quotas(
            checkpoint=ck, event_index=EVENT_INDEX, match_id="rm-1",
            owner_of=lambda one: ("p1",))
        self.assertEqual(problems, ())
        self.assertEqual(len(results), 1)
        one = results[0]
        self.assertEqual(one.maximum, 1)
        self.assertEqual(one.key.period_kind, "match")
        self.assertEqual(one.key.period_instance, "rm-1")
        self.assertEqual(one.key.owner_id, "p1",
                         "owner: actor 必须有真实玩家，不能是共享空键")
        self.assertEqual(one.key.event_id, "e1")

    def test_state_quota_uses_captured_instance(self):
        """**R277-1**：`period: state` 用**捕获的实例**，不用状态名。

        C277 明确：不能用 `s1` 作为实状态身份 —— 那会把 `main#1` 与 `main#2`
        算成同一个键。
        """
        ck = _checkpoint([_candidate("b", "e2", source_instance="main#1")],
                         flow_states=(("main", "s7"),))
        results, _ = quota.resolve_quotas(
            checkpoint=ck, event_index=EVENT_INDEX, match_id="rm-1")
        self.assertEqual(results[0].key.period_kind, "state")
        self.assertEqual(results[0].key.period_instance, "main#1")
        self.assertEqual(results[0].maximum, 2)

    def test_flow_quota_uses_real_instance(self):
        """`period: flow` 的实例是候选的**真实流程实例**（如 `main#3`）。"""
        ck = _checkpoint([_candidate("c", "e9", source_instance="main#3")])
        index = {"e9": {"id": "e9",
                        "quota": {"max": 1, "period": "flow"}}}
        results, _ = quota.resolve_quotas(
            checkpoint=ck, event_index=index, match_id="rm-1")
        # **R277-1**：流程期用**寿命**（流程 id），不用每次跳转都变的 main#3
        self.assertEqual(results[0].key.period_instance, "main")

    def test_no_quota_means_unbounded(self):
        """省略 `quota` = **不限次**（不是 0，也没有额度键）。"""
        ck = _checkpoint([_candidate("d", "free")])
        results, problems = quota.resolve_quotas(
            checkpoint=ck, event_index=EVENT_INDEX, match_id="rm-1")
        self.assertEqual(problems, ())
        # 仍然**解析**了（记录"已核、不限次"），但没有额度键与上限
        self.assertEqual(len(results), 1)
        self.assertIsNone(results[0].key)
        self.assertIsNone(results[0].maximum)
        self.assertEqual(quota.keys_by_candidate(results), {})


class TestLocateProblems(unittest.TestCase):
    def test_missing_source_instance_is_located(self):
        """候选没有真实实例 → **定位原因**（不猜一个值）。"""
        ck = _checkpoint([_candidate("e", "e2", source_instance="")],
                         flow_states=())
        results, problems = quota.resolve_quotas(
            checkpoint=ck, event_index=EVENT_INDEX, match_id="rm-1")
        self.assertEqual(results, [])
        self.assertEqual(len(problems), 1)
        self.assertIn("e", problems[0])
        self.assertIn("缺少真实实例", problems[0])

    def test_bad_max_is_located(self):
        ck = _checkpoint([_candidate("f", "bad")])
        index = {"bad": {"id": "bad", "quota": {"max": -1,
                                                "period": "match"}}}
        results, problems = quota.resolve_quotas(
            checkpoint=ck, event_index=index, match_id="rm-1")
        self.assertEqual(results, [])
        self.assertIn("非负整数", problems[0])


class TestArbitrateWiring(unittest.TestCase):
    def test_over_quota_when_already_used_once(self):
        """max=1 且已用 1 → 该候选 `over_quota`，额度键与上限都带上。"""
        ck = _checkpoint([_candidate("g", "e1")])
        results, _ = quota.resolve_quotas(
            checkpoint=ck, event_index=EVENT_INDEX, match_id="rm-1",
            owner_of=lambda one: ("p1",))
        key = results[0].key
        used = {(key.event_id, key.period_kind, key.period_instance,
                 key.owner_id): 1}
        plan = quota.arbitrate(checkpoint=ck, resolutions=results, used=used,
                               draw_source=_Source([0]))
        self.assertEqual(len(plan.items), 1)
        self.assertEqual(plan.items[0].status, "over_quota")
        self.assertEqual(plan.items[0].quota_max, 1)
        self.assertEqual(plan.items[0].quota_used_before, 1)
        # 超额不记账
        self.assertEqual(quota.consumed_by(plan, results), {})

    def test_picked_consumes_exactly_one(self):
        """有票时获选，且**只记账 1**（重试不得重复扣）。"""
        ck = _checkpoint([_candidate("h", "e1")])
        results, _ = quota.resolve_quotas(
            checkpoint=ck, event_index=EVENT_INDEX, match_id="rm-1",
            owner_of=lambda one: ("p1",))
        plan = quota.arbitrate(checkpoint=ck, resolutions=results, used={},
                               draw_source=_Source([0]))
        self.assertEqual(plan.items[0].status, "picked")
        self.assertEqual(plan.queue_order, ("h",))
        delta = quota.consumed_by(plan, results)
        self.assertEqual(sum(delta.values()), 1)



class TestDefaultQuotaR277(unittest.TestCase):
    """C277 点名的两条判据。"""

    def test_default_max_only_is_accepted(self):
        """`{max: 1}`（只有 max）**符合 schema**，必须能解析，不能报缺来源。"""
        index = {"e": {"id": "e", "binding": {"state": "s1"},
                       "quota": {"max": 1}}}
        ck = _checkpoint([_candidate("k1", "e", source_instance="main#1")])
        results, problems = quota.resolve_quotas(
            checkpoint=ck, event_index=index, match_id="rm-1")
        self.assertEqual(problems, (), f"缺省额度不该被拒：{problems}")
        self.assertEqual(len(results), 1)
        one = results[0]
        self.assertEqual(one.maximum, 1)
        # 状态事件省略 period → 默认 state，实例取**捕获的** main#1
        self.assertEqual(one.key.period_kind, "state")
        self.assertEqual(one.key.period_instance, "main#1")
        self.assertEqual(one.key.owner_id, "")

    def test_global_event_defaults_to_match(self):
        """没有 binding 的**全局事件**省略 period → 默认 match。"""
        index = {"g": {"id": "g", "quota": {"max": 2}}}
        ck = _checkpoint([_candidate("k2", "g", source_instance="main#1")])
        results, problems = quota.resolve_quotas(
            checkpoint=ck, event_index=index, match_id="rm-1")
        self.assertEqual(problems, ())
        self.assertEqual(results[0].key.period_kind, "match")
        self.assertEqual(results[0].key.period_instance, "rm-1")

    def test_same_state_two_instances_give_two_keys(self):
        """同一状态 `s1` 上的 `main#1` 与 `main#2` → **两个不同额度键**。

        这是 C277 的原例：不能用 `s1` 当实状态身份，否则两代实例会共用一份额度。
        """
        index = {"e": {"id": "e", "binding": {"state": "s1"},
                       "quota": {"max": 1, "period": "state"}}}
        ck1 = _checkpoint([_candidate("c1", "e", source_instance="main#1")],
                          flow_states=(("main", "s1"),))
        ck2 = _checkpoint([_candidate("c2", "e", source_instance="main#2")],
                          flow_states=(("main", "s1"),))
        r1, _ = quota.resolve_quotas(checkpoint=ck1, event_index=index,
                                     match_id="rm-1")
        r2, _ = quota.resolve_quotas(checkpoint=ck2, event_index=index,
                                     match_id="rm-1")
        self.assertEqual(r1[0].key.period_instance, "main#1")
        self.assertEqual(r2[0].key.period_instance, "main#2")
        self.assertNotEqual(r1[0].key, r2[0].key,
                            "两代实例必须是两个键，不能共用额度")

    def test_flow_period_is_lifetime_not_instance(self):
        """`period: flow` 用**寿命**（流程 id），不是每次跳转都变的实例。"""
        index = {"e": {"id": "e", "binding": {"state": "s1"},
                       "quota": {"max": 3, "period": "flow"}}}
        ck = _checkpoint([_candidate("c3", "e", source_instance="main#7")])
        results, _ = quota.resolve_quotas(checkpoint=ck, event_index=index,
                                          match_id="rm-1")
        self.assertEqual(results[0].key.period_kind, "flow")
        self.assertEqual(results[0].key.period_instance, "main",
                         "流程寿命不能是 main#7 这种每跳一次就变的实例")



class TestOwnerNeedsSourceR280(unittest.TestCase):
    """C279：「仅将 owner 改为 actor，缺少玩家来源却扣共享空键」。"""

    def test_actor_without_player_is_rejected(self):
        index = {"e": {"id": "e", "binding": {"state": "s1"},
                       "quota": {"max": 1, "owner": "actor"}}}
        ck = _checkpoint([_candidate("o1", "e", source_instance="main#1")])
        results, problems = quota.resolve_quotas(
            checkpoint=ck, event_index=index, match_id="rm-1")
        # **不给 owner_of** → 没有真实来源
        self.assertEqual(results, [])
        self.assertEqual(len(problems), 1)
        self.assertIn("actor", problems[0])
        self.assertIn("玩家", problems[0])

    def test_actor_with_player_is_accepted(self):
        index = {"e": {"id": "e", "binding": {"state": "s1"},
                       "quota": {"max": 1, "owner": "actor"}}}
        ck = _checkpoint([_candidate("o2", "e", source_instance="main#1")])
        results, problems = quota.resolve_quotas(
            checkpoint=ck, event_index=index, match_id="rm-1",
            owner_of=lambda one: ("p1",))
        self.assertEqual(problems, ())
        self.assertEqual(results[0].key.owner_id, "p1")

    def test_players_expr_keeps_all_owners(self):
        """`playersExpr`（联合玩家）要保留**全部**真实键。

        **C280** 指出旧断言只看首键（`assertIn(key.owner_id, ("p1","p2"))`），
        所以"只返回 p1"也能过。这里改查**完整键集**。
        """
        index = {"e": {"id": "e", "binding": {"state": "s1"},
                       "quota": {"max": 2,
                                 "owner": {"playersExpr": "q1"}}}}
        ck = _checkpoint([_candidate("o3", "e", source_instance="main#1")])
        results, problems = quota.resolve_quotas(
            checkpoint=ck, event_index=index, match_id="rm-1",
            owner_of=lambda one: ("p1", "p2"))
        self.assertEqual(problems, ())
        self.assertEqual(len(results), 1)
        owners = sorted(key.owner_id for key in results[0].keys)
        self.assertEqual(owners, ["p1", "p2"],
                         f"联合玩家要保留全部键，实际 {owners}")

    def test_duplicate_player_counts_once(self):
        """`p1/p2/p1` → 去重后恰两人各一格。"""
        index = {"e": {"id": "e", "binding": {"state": "s1"},
                       "quota": {"max": 2,
                                 "owner": {"playersExpr": "q1"}}}}
        ck = _checkpoint([_candidate("o5", "e", source_instance="main#1")])
        results, problems = quota.resolve_quotas(
            checkpoint=ck, event_index=index, match_id="rm-1",
            owner_of=lambda one: ("p1", "p2", "p1"))
        self.assertEqual(problems, ())
        owners = sorted(key.owner_id for key in results[0].keys)
        self.assertEqual(owners, ["p1", "p2"], f"重复玩家只算一次，实际 {owners}")

    def test_multi_key_candidate_occupies_all_slots(self):
        """获选时**每一个**键都记账（两人各扣一次，不是只扣首键）。"""
        index = {"e": {"id": "e", "binding": {"state": "s1"},
                       "quota": {"max": 2,
                                 "owner": {"playersExpr": "q1"}}}}
        ck = _checkpoint([_candidate("o6", "e", source_instance="main#1")])
        results, _ = quota.resolve_quotas(
            checkpoint=ck, event_index=index, match_id="rm-1",
            owner_of=lambda one: ("p1", "p2"))
        plan = quota.arbitrate(checkpoint=ck, resolutions=results, used={},
                               draw_source=_Source([0]))
        self.assertEqual(plan.items[0].status, "picked")
        delta = quota.consumed_by(plan, results)
        self.assertEqual(len(delta), 2,
                         f"两个玩家应各占一格，实际 {sorted(delta)}")
        self.assertEqual(sorted(slot[3] for slot in delta), ["p1", "p2"])
        self.assertEqual(sorted(delta.values()), [1, 1])

    def test_any_exhausted_key_blocks_the_pair(self):
        """任一玩家用尽 → 两人都不扣、候选不获选。"""
        index = {"e": {"id": "e", "binding": {"state": "s1"},
                       "quota": {"max": 1,
                                 "owner": {"playersExpr": "q1"}}}}
        ck = _checkpoint([_candidate("o7", "e", source_instance="main#1")])
        results, _ = quota.resolve_quotas(
            checkpoint=ck, event_index=index, match_id="rm-1",
            owner_of=lambda one: ("p1", "p2"))
        second = results[0].keys[1]
        used = {(second.event_id, second.period_kind, second.period_instance,
                 second.owner_id): 1}
        plan = quota.arbitrate(checkpoint=ck, resolutions=results, used=used,
                               draw_source=_Source([0]))
        self.assertEqual(plan.items[0].status, "over_quota",
                         f"任一用尽就不该获选，实际 {plan.items[0].status}")
        self.assertEqual(quota.consumed_by(plan, results), {})

    def test_shared_quota_still_needs_no_owner(self):
        """省略 `owner` 才是共享额度，不需要玩家来源。"""
        index = {"e": {"id": "e", "binding": {"state": "s1"},
                       "quota": {"max": 1}}}
        ck = _checkpoint([_candidate("o4", "e", source_instance="main#1")])
        results, problems = quota.resolve_quotas(
            checkpoint=ck, event_index=index, match_id="rm-1")
        self.assertEqual(problems, ())
        self.assertEqual(results[0].key.owner_id, "")



class TestMaxZeroR288(unittest.TestCase):
    """`max: 0` = **一次都不许**。

    C280 实测「max=0 的真实回执为 over_quota，明细 DOM 含已用 0/0、queued 为空」。
    这一条此前**没有任何测试**——`0` 很容易被当成"未设置"而放行。
    """

    def test_max_zero_is_resolved_not_treated_as_unbounded(self):
        index = {"z": {"id": "z", "binding": {"state": "s1"},
                       "quota": {"max": 0}}}
        ck = _checkpoint([_candidate("z1", "z", source_instance="main#1")])
        results, problems = quota.resolve_quotas(
            checkpoint=ck, event_index=index, match_id="rm-1")
        self.assertEqual(problems, ())
        self.assertEqual(len(results), 1)
        # 关键 0 不是"未设置"：必须有键、上限就是 0
        self.assertIsNotNone(results[0].key, "max=0 仍要有额度键")
        self.assertEqual(results[0].maximum, 0)

    def test_max_zero_is_over_quota_on_first_arbitration(self):
        index = {"z": {"id": "z", "binding": {"state": "s1"},
                       "quota": {"max": 0}}}
        ck = _checkpoint([_candidate("z1", "z", source_instance="main#1")])
        results, _ = quota.resolve_quotas(
            checkpoint=ck, event_index=index, match_id="rm-1")
        plan = quota.arbitrate(checkpoint=ck, resolutions=results, used={},
                               draw_source=_Source([0]))
        self.assertEqual(len(plan.items), 1)
        item = plan.items[0]
        self.assertEqual(item.status, "over_quota")
        self.assertEqual(item.quota_max, 0)
        self.assertEqual(item.quota_used_before, 0)
        # 不获选 → 不入队、不记账
        self.assertEqual(plan.queue_order, ())
        self.assertEqual(quota.consumed_by(plan, results), {})

    def test_max_zero_negative_is_rejected(self):
        """负数是**非法**（不是"不许"），要给定位原因。"""
        index = {"n": {"id": "n", "binding": {"state": "s1"},
                       "quota": {"max": -1}}}
        ck = _checkpoint([_candidate("n1", "n", source_instance="main#1")])
        results, problems = quota.resolve_quotas(
            checkpoint=ck, event_index=index, match_id="rm-1")
        self.assertEqual(results, [])
        self.assertEqual(len(problems), 1)
        self.assertIn("非负整数", problems[0])


if __name__ == "__main__":
    unittest.main()
