"""17A 首小片：掷骰移动、落点判定、拒买必拍卖。

业务依据：G12 Monopoly 检验场景「拒绝购买未售地产后应进入拍卖，不能默认跳过该格」，
以及 `reports/deepseek/rework-round28/a-17a-first-slice.md`（A 侧 agent_decided）。

金额一律断言「等于 Rules 常量」，不断言具体数字——A 锁定官方价目后测试不应失效。
"""
from __future__ import annotations

import unittest

from rules_v1.domain.errors import BusinessFailure
from rules_v1.runtime.monopoly_turn import (
    Auction, Lot, Rules, advance, decline_to_auction, purchase, resolve_landing,
)


def rules() -> Rules:
    return Rules(rents={"lot5": 25}, prices={"lot5": 100})


def lots():
    return {"5": Lot("lot5", 100), "7": Lot("lot7", 120, owner="p2")}


class TestAdvance(unittest.TestCase):
    def test_advance_without_passing_start(self):
        self.assertEqual(advance(3, 2, rules()), (5, False))

    def test_advance_passing_start_wraps_and_flags_bonus(self):
        position, passed = advance(38, 5, rules())
        self.assertEqual(position, 3)
        self.assertTrue(passed)

    def test_landing_exactly_on_start_counts_as_passing(self):
        position, passed = advance(38, 2, rules())
        self.assertEqual(position, 0)
        self.assertTrue(passed)

    def test_negative_steps_rejected(self):
        with self.assertRaises(BusinessFailure):
            advance(3, -1, rules())


class TestLandingBranches(unittest.TestCase):
    """三类落点必须显式区分，不能默认落入某一支。"""

    def test_unowned_lot_offers_buy_or_auction(self):
        turn = resolve_landing(5, lots(), rules())
        self.assertEqual(turn.kind, "buy_or_auction")
        self.assertEqual(turn.lot_id, "lot5")

    def test_owned_lot_requires_rent(self):
        turn = resolve_landing(7, lots(), rules())
        self.assertEqual(turn.kind, "pay_rent")
        self.assertEqual(turn.owner, "p2")
        # lot7 未配置租金，故为 0；租金额由 Rules 表决定，见下一用例
        self.assertEqual(turn.rent, 0)

    def test_rent_comes_from_the_rules_table(self):
        local = {"7": Lot("lot7", 120, owner="p2")}
        configured = Rules(rents={"lot7": 33})
        self.assertEqual(resolve_landing(7, local, configured).rent, 33)

    def test_other_cells_are_explicitly_uncovered(self):
        self.assertEqual(resolve_landing(1, lots(), rules()).kind, "uncovered")


class TestDeclineForcesAuction(unittest.TestCase):
    """G12 检验场景：拒买不得跳过该格。"""

    def test_declining_starts_an_auction(self):
        turn = resolve_landing(5, lots(), rules())
        auction = decline_to_auction(turn, lots())
        self.assertEqual(auction.lot_id, "lot5")
        self.assertIsNone(auction.settled())

    def test_declining_a_rent_turn_is_rejected(self):
        turn = resolve_landing(7, lots(), rules())
        with self.assertRaises(BusinessFailure):
            decline_to_auction(turn, lots())

    def test_declining_an_uncovered_cell_is_rejected(self):
        turn = resolve_landing(1, lots(), rules())
        with self.assertRaises(BusinessFailure):
            decline_to_auction(turn, lots())


class TestAuction(unittest.TestCase):
    def test_no_bid_leaves_lot_unsold(self):
        auction = Auction(lot_id="lot5")
        self.assertIsNone(auction.settled())

    def test_first_bid_is_accepted(self):
        auction = Auction(lot_id="lot5").bid("p1", 50, 10)
        self.assertEqual(auction.settled(), ("p1", 50))

    def test_bid_below_increment_is_rejected(self):
        auction = Auction(lot_id="lot5").bid("p1", 50, 10)
        with self.assertRaises(BusinessFailure):
            auction.bid("p2", 55, 10)

    def test_bid_meeting_increment_wins(self):
        auction = Auction(lot_id="lot5").bid("p1", 50, 10).bid("p2", 60, 10)
        self.assertEqual(auction.settled(), ("p2", 60))

    def test_non_integer_bid_rejected(self):
        with self.assertRaises(BusinessFailure):
            Auction(lot_id="lot5").bid("p1", True, 10)      # type: ignore[arg-type]

    def test_non_positive_bid_rejected(self):
        with self.assertRaises(BusinessFailure):
            Auction(lot_id="lot5").bid("p1", 0, 10)


class TestPurchase(unittest.TestCase):
    def test_purchase_assigns_owner(self):
        turn = resolve_landing(5, lots(), rules())
        lot = purchase(turn, "p1", lots())
        self.assertEqual(lot.owner, "p1")

    def test_cannot_buy_an_owned_lot(self):
        turn = resolve_landing(7, lots(), rules())
        with self.assertRaises(BusinessFailure):
            purchase(turn, "p1", lots())


if __name__ == "__main__":
    unittest.main()
