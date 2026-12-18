"""G03C declared combinations, formal play and zero-sum termination."""
import unittest

from rules_v1.domain.errors import BusinessFailure
from rules_v1.runtime.host_end import SEAL_MARK
from rules_v1.runtime.trick_patterns import declared
from tests.rules_v1.scenarios.landlord_three.test_landlord_opening import EXAMPLES, PlayerCase

FULL = EXAMPLES / "港湾竞牌·全局·玩家.json"
SUITS = ("黑桃", "红桃", "梅花", "方块")


def cards(*groups):
    return [suit + rank if rank not in ("小王", "大王") else rank
            for rank, count in groups for suit in SUITS[:count]]


class CompletedGame(PlayerCase):
    package = FULL

    def first_lead(self):
        b = self.pass_to(self.play(self.a, "叫分", bid=2), "B")
        c = self.pass_to(self.play(b, "叫分", bid=0), "C")
        return self.pass_to(self.play(c, "叫分", bid=0), "A")

    def full_bid(self):
        result = self.play(self.a, "叫分", bid=3)
        self.assertEqual(result["phase"], "playing")
        result["seatToken"] = self.a["seatToken"]
        return result

    def play_group(self, view, group, pattern):
        return self.play(view, "出牌", cards=group, patternId=pattern, core="")

    def clear_table(self, waiting, leader, first, second):
        next_view = self.pass_to(waiting, first)
        next_view = self.pass_to(self.play(next_view, "过牌"), second)
        return self.pass_to(self.play(next_view, "过牌"), leader)

    def unload(self, view, leader, first, second):
        members = self.members()[leader + "手牌"]
        for card in members[:-1]:
            waiting = self.play_group(view, [card], "单张")
            view = self.clear_table(waiting, leader, first, second)
        request = self.submit(view, "出牌", cards=[members[-1]], patternId="单张", core="")
        terminal = self.command(request)
        self.assertTrue(terminal["ok"], terminal)
        self.assertEqual(terminal["phase"], "result")
        self.assertEqual(terminal["actions"], [])
        runtime = self.runtime()
        self.assertEqual(runtime.state.lifecycle, "ended")
        sealed = runtime.host.marks.entities_with(SEAL_MARK)
        self.assertEqual(sealed, (self.game["matchId"],))
        self.reopen()
        self.assertEqual(self.command(request), terminal)
        restored = self.runtime()
        self.assertEqual(restored.revision, runtime.revision)
        self.assertEqual(restored.host.marks.entities_with(SEAL_MARK), sealed)
        self.assertEqual(self.members()[leader + "手牌"], ())
        outcome = {row["fieldId"]: row["value"] for row in terminal["view"]["result"]["fields"]}
        return outcome


class LandlordSpringTests(CompletedGame):
    seed = 9
    after_bomb = 2
    final_multiplier = 4
    expected_scores = {"total:A": 24, "total:B": -12, "total:C": -12}

    def test_landlord_bomb_then_spring_and_restart_full_match(self):
        a = self.full_bid()
        a = self.clear_table(self.play_group(a, cards(("K", 4)), "四炸"), "A", "B", "C")
        self.assertEqual(self.data()["multiplier"], self.after_bomb)
        outcome = self.unload(a, "A", "B", "C")
        self.assertEqual(outcome, dict(winner="A", reason="春天", **self.expected_scores))
        self.assertEqual(self.data()["playCounts"], dict(A=17, B=0, C=0))
        self.assertEqual(self.data()["multiplier"], self.final_multiplier)
        self.assert_conserved([0, 17, 17, 0, 20])


class LandlordCounterSpringTests(CompletedGame):
    seed = 17

    def test_rocket_beats_bomb_and_teammate_wins_without_playing(self):
        a = self.first_lead()
        b = self.pass_to(self.play_group(a, cards(("3", 4)), "四炸"), "B")
        self.assertEqual(self.data()["multiplier"], 2)
        request = self.submit(b, "出牌", cards=["小王", "大王"], patternId="王炸", core="大王")
        waiting = self.command(request)
        self.assertTrue(waiting["ok"], waiting)
        self.reopen()
        self.assertEqual(self.command(request), waiting)
        self.assertEqual(self.data()["multiplier"], 4)
        self.assertEqual(self.data()["tableMatch"]["pattern_id"], "王炸")
        b = self.clear_table(waiting, "B", "C", "A")
        outcome = self.unload(b, "B", "C", "A")
        self.assertEqual(outcome, dict(winner="B、C", reason="反春", **{"total:A": -32, "total:B": 16, "total:C": 16}))
        self.assertEqual(self.data()["playCounts"], dict(A=1, B=16, C=0))
        self.assertEqual(self.data()["multiplier"], 8)
        self.assert_conserved([16, 0, 17, 0, 21])


class LandlordPatternsTests(PlayerCase):
    package = FULL

    def recognize(self, pattern, hand, core="", table=None):
        runtime = self.runtime()
        row = next(item for item in runtime.compiled.readPlans if item.get("kind") == "pattern-dictionary/1")
        config = next(item["policy"]["rules"] for item in runtime.compiled.readPlans
                      if item.get("kind") == "turn-policy/1")
        return declared(runtime, runtime.state, config, row, hand, pattern, core, table)

    def test_planes_require_exact_disjoint_wings_and_contiguous_core(self):
        singles = cards(("3", 3), ("4", 3), ("5", 1), ("6", 1))
        pairs = cards(("3", 3), ("4", 3), ("5", 2), ("6", 2))
        low = self.recognize("飞机带单（2 组）", singles, "4")
        self.assertEqual([len(group) for group in low.groups], [3, 3, 1, 1])
        self.recognize("飞机带对（2 组）", pairs, "4")
        with self.assertRaises(BusinessFailure):
            self.recognize("飞机带单（2 组）", singles, "6")
        for group in (cards(("3", 3), ("4", 3), ("5", 2)),
                      cards(("3", 3), ("5", 3), ("6", 1), ("7", 1)),
                      cards(("A", 3), ("2", 3), ("6", 1), ("7", 1))):
            with self.subTest(group=group), self.assertRaises(BusinessFailure):
                self.recognize("飞机带单（2 组）", group)
        with self.assertRaises(BusinessFailure):
            self.recognize("飞机带对（2 组）", cards(("3", 4), ("4", 4), ("5", 2)))
        with self.assertRaises(BusinessFailure):
            self.recognize("四带两对", cards(("4", 4), ("7", 2), ("8", 2)), table=low)

    def test_long_chains_and_bomb_suppressions(self):
        self.recognize("连对（10 组）", cards(*[(str(rank), 2) for rank in range(3, 11)], ("J", 2), ("Q", 2)))
        self.recognize("连三（6 组）", cards(*[(str(rank), 3) for rank in range(3, 9)]))
        self.recognize("飞机带对（4 组）", cards(*[(str(rank), 3) for rank in range(3, 7)],
                                                 *[(str(rank), 2) for rank in range(7, 11)]), "6")
        with self.assertRaises(BusinessFailure):
            self.recognize("连三（2 组）", cards(("A", 3), ("2", 3)))
        with self.assertRaises(BusinessFailure):
            self.recognize("顺子（5 张）", cards(("J", 1), ("Q", 1), ("K", 1), ("A", 1), ("2", 1)))
        four = self.recognize("四带两张", cards(("4", 4), ("小王", 1), ("大王", 1)), "4")
        bomb = self.recognize("四炸", cards(("3", 4)), table=four)
        rocket = self.recognize("王炸", ["小王", "大王"], table=bomb)
        with self.assertRaises(BusinessFailure):
            self.recognize("四炸", cards(("4", 4)), table=rocket)
        with self.assertRaises(BusinessFailure):
            self.recognize("四带两张", cards(("4", 4), ("7", 2)))

    def test_pure_group_keeps_all_cards_in_exact_rank_groups(self):
        pure = self.recognize("连三（2 组）", cards(("3", 3), ("4", 3)))
        self.assertEqual([len(group) for group in pure.groups], [3, 3])
        missing = cards(("4", 4), ("5", 2))
        with self.assertRaises(BusinessFailure):
            self.recognize("连三（2 组）", missing)


if __name__ == "__main__":
    unittest.main()
