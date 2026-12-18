"""90：`plan_card_flip` 的局部规划测试（PLAN-4「先验局部规划」）。

依据：
- 0.2.7 `T.CARD_FLIP`：接收者是**卡牌实例**；`runtimeWrites` 为
  `placement.facing` 与 `region.facingVersion`；`directWrites` 为空。
- `reports/codex/workflow/20261128-card-flip-contract/implementation.md` 第 3、4 条：
  翻面读牌**实际所在区域**；未放置则拒绝且本段状态原样；只翻目标牌，
  其他牌与点数原样。
"""
from __future__ import annotations

import unittest
from dataclasses import replace

from rules_v1.domain import match as md
from rules_v1.domain.errors import BusinessFailure
from rules_v1.model.instance import MatchState
from rules_v1.runtime.region_method_plan import plan_card_flip


def _match() -> MatchState:
    return MatchState(match_id="m1", package_ref="pkg", semantic_version="1.0.0")


def _two_cards_in_board():
    """两张同区域牌：left、right，均在 B 区。"""
    m = md.create_region(_match(), "B", "board")
    m = md.insert_unplaced(m, "left", "B", facing="face_up")
    m = md.insert_unplaced(m, "right", "B", facing="face_up")
    return m


class TestCardFlipPlanned(unittest.TestCase):
    def test_flip_only_target_card(self):
        m = _two_cards_in_board()
        version_before = m.regions["B"].facing_version
        out = plan_card_flip(m, "left", {"facing": "face_down"})
        # 目标牌朝向改变
        self.assertEqual(out.placements["left"].facing, "face_down")
        # 另一张牌原样
        self.assertEqual(out.placements["right"].facing, "face_up")
        # 区域 facing_version 递增（T.CARD_FLIP 的 runtimeWrites）
        self.assertEqual(out.regions["B"].facing_version, version_before + 1)
        # 成员集合与 membership_revision 不变（directWrites 为空）
        self.assertEqual(out.regions["B"].members, m.regions["B"].members)
        self.assertEqual(out.placements["left"].membership_revision,
                         m.placements["left"].membership_revision)

    def test_returns_new_state_without_mutating_input(self):
        m = _two_cards_in_board()
        before_facing = m.placements["left"].facing
        before_version = m.regions["B"].facing_version
        plan_card_flip(m, "left", {"facing": "face_down"})
        # 纯函数：原 state 不被改动
        self.assertEqual(m.placements["left"].facing, before_facing)
        self.assertEqual(m.regions["B"].facing_version, before_version)

    def test_flip_uses_actual_region_after_move(self):
        """牌被移到另一合法区域后，从**新区域**翻；旧区域版本不动。"""
        m = _two_cards_in_board()
        m = md.create_region(m, "D", "discard")
        m = md.transfer_members(m, "B", "D", ["left"])
        old_version = m.regions["B"].facing_version
        new_version = m.regions["D"].facing_version
        out = plan_card_flip(m, "left", {"facing": "face_down"})
        self.assertEqual(out.placements["left"].facing, "face_down")
        self.assertEqual(out.regions["D"].facing_version, new_version + 1)
        self.assertEqual(out.regions["B"].facing_version, old_version)
        self.assertNotIn("left", out.regions["B"].members)

    def test_same_facing_still_records_and_bumps_version(self):
        """同面请求也如实记录（契约：同面请求的记录如实给相同前后值）。"""
        m = _two_cards_in_board()
        version_before = m.regions["B"].facing_version
        out = plan_card_flip(m, "left", {"facing": "face_up"})
        self.assertEqual(out.placements["left"].facing, "face_up")
        self.assertEqual(out.regions["B"].facing_version, version_before + 1)


class TestCardFlipRejected(unittest.TestCase):
    def test_unplaced_card_rejected_with_state_unchanged(self):
        m = _two_cards_in_board()
        before = (dict(m.placements), dict(m.regions))
        with self.assertRaises(BusinessFailure):
            plan_card_flip(m, "ghost", {"facing": "face_down"})
        self.assertEqual((dict(m.placements), dict(m.regions)), before)

    def test_empty_receiver_rejected(self):
        m = _two_cards_in_board()
        with self.assertRaises(BusinessFailure):
            plan_card_flip(m, "", {"facing": "face_down"})

    def test_missing_facing_rejected(self):
        m = _two_cards_in_board()
        with self.assertRaises(BusinessFailure):
            plan_card_flip(m, "left", {})
        with self.assertRaises(BusinessFailure):
            plan_card_flip(m, "left", {"facing": ""})

    def test_placement_region_mismatch_rejected(self):
        """放置记录指向的区域里没有这张牌 → 拒绝（不猜、不静默修）。"""
        m = _two_cards_in_board()
        # 模拟记录与成员不一致：把 left 从 B 区成员里去掉，但放置记录仍指 B 区
        region = m.regions["B"]
        trimmed = replace(region,
                          members=tuple(x for x in region.members if x != "left"))
        broken = m.with_region(trimmed)
        with self.assertRaises(BusinessFailure):
            plan_card_flip(broken, "left", {"facing": "face_down"})


if __name__ == "__main__":
    unittest.main()
