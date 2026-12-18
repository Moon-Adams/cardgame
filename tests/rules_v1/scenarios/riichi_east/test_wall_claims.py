"""Boundary examples use rearranged real tiles without changing the wall size or card counts."""
from copy import deepcopy
from unittest import TestCase

from native_author.game_export import container_text
from native_author.rules_assembly import assemble_project
from rules_v1.application.player_service import PlayerService, SQLiteStore
from rules_v1.domain import match
from rules_v1.runtime import wall_round, wall_policy
from rules_v1.query.tile_score import HAN
from tests.rules_v1.scenarios.riichi_east.scenario import make_project


class Responses(TestCase):
    @classmethod
    def setUpClass(cls):
        _, project = make_project()
        cls.policy = project["document"]["initialSetup"]["turnPolicy"]
        cls.cfg = cls.policy["rules"]
        cls.cfg["settlement"] = dict(target=30000, deposit=1000, honors=list("东南西北白发中"), han=dict(HAN))
        dead = next(row for row in project["document"]["definitions"] if row["id"] == cls.cfg["deadWall"])
        dead["body"]["capacities"]["members"] = 13
        assembled = assemble_project(project, include_dependencies=True)
        text, _ = container_text(dict(project, document=assembled.document))
        store = SQLiteStore()
        cls.addClassCleanup(store.close)
        cls.rt = PlayerService(store).create(text.encode()).runtime

    def arrange(self, desired):
        self.data = deepcopy(self.rt.responses["turnPolicy"])
        self.board = self.rt.state
        deck = self.cfg["deck"]
        for key, zone in self.board.regions.items():
            if key != deck and zone.members:
                self.move(key, deck, *zone.members)
        requested = {p + "手牌": values for p, values in desired.items()}
        requested.update({"未揭示王牌": [33]*3 + [32]*3 + [31]*3 + [30]*4, "公开宝牌指示": [33]})
        for key, needs in requested.items():
            cards = wall_round._matching(self.data, self.board.region(deck).members, needs)
            self.assertEqual(len(cards), len(needs))
            self.move(deck, key, *cards)
        reserve = self.board.region("未揭示王牌").members
        self.data.update(hidden=list(reserve[4::2]), indicator=[self.board.region("公开宝牌指示").members[0],
                         *reserve[5::2]], replacements=list(reserve[:4]))
        for p in "ABCD":
            key = p + "手牌"
            need = 13 + (p == "A") - len(self.board.region(key).members)
            if need:
                self.move(deck, key, *self.board.region(deck).members[:need])
        self.data["drawn"] = self.hand("A")[0]

    def move(self, origin, dest, *tiles):
        self.board = match.transfer_members(self.board, origin, dest, tiles)

    def hand(self, p):
        return self.board.region(p + "手牌").members

    def options(self):
        return {a["id"] for a in wall_policy.actions(self.rt, self.board, self.policy, self.data,
                                                     self.data["playerId"])}

    def act(self, player, operation, **args):
        self.assertEqual(self.data["playerId"], player)
        self.assertIn(operation, self.options())
        self.board, self.data = wall_policy.apply(self.rt, self.board, self.policy, self.data,
                                                  player, operation, args, self.rt.rng)
        ids = [key for zone in self.board.regions.values() for key in zone.members]
        self.assertEqual((len(ids), len(set(ids))), (136, 136))

    def test_claims_stay_pending_until_last_choice(self):
        # 5m: B wants 345, C wants a triplet, D has pinfu 34 waiting for 2 or 5.
        self.arrange({"A": [4], "B": [2, 3], "C": [4, 4],
                      "D": [2, 3, 9, 10, 11, 14, 15, 16, 18, 19, 20, 23, 23]})
        self.act("A", "discard", tile=self.hand("A")[0])
        self.act("B", "chi/2")
        self.act("C", "pon")
        self.assertEqual(len(self.board.region("A牌河").members), 1)
        self.assertFalse(self.board.region("C副露").members)
        self.act("D", "ron")
        record = self.data["history"][-1]
        self.assertEqual((record["winner"], record["paid"]["A"]), ("D", -1000))
        self.assertEqual(record["score"]["terms"], {"平和": 1})

    def test_history_furiten_and_pass(self):
        self.arrange({"A": [4], "D": [2, 3, 9, 10, 11, 14, 15, 16, 18, 19, 20, 23, 23]})
        self.act("A", "discard", tile=self.hand("A")[0])
        self.act("B", "pass")
        self.act("C", "pass")
        self.assertIn("ron", self.options())
        self.data["discardHistory"]["D"].append(next(k for k,v in self.data["numbers"].items() if v == 1))
        self.assertNotIn("ron", self.options())
        self.data["discardHistory"]["D"].clear()
        self.act("D", "pass")
        self.assertIn("D", self.data["temporary"])
        self.act("B", "draw")
        self.assertIn("D", self.data["temporary"])

    def test_pending_add_can_be_robbed_without_kan(self):
        # A adds 5s, B is waiting on 46s. The old triplet remains pending until all respond.
        self.arrange({"A": [22]*4, "B": [0,1,2,6,7,8,9,10,11,15,15,21,23]})
        members = self.hand("A")[1:4]
        self.move("A手牌", "A副露", *members)
        self.data["melds"]["A"].append(wall_round._new_meld(self.data, "triplet", members, True, "D"))
        self.data["interrupted"] = True
        self.act("A", "add/22")
        self.act("B", "ron")
        self.act("C", "pass")
        self.assertEqual(len(self.board.region("A副露").members), 3)
        self.assertEqual(len(self.data["replacements"]), 4)
        self.act("D", "pass")
        record = self.data["history"][-1]
        self.assertEqual(record["paid"]["A"], -1300)
        self.assertEqual(record["score"]["terms"], {"抢杠": 1})
        self.assertEqual(len(record["indicators"]), 1)
