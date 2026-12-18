"""Drive the exported G03B package through actual handoffs and SQLite."""
import json
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from native_author.rules_assembly import compile_project
from player_worker import handle_request
from rules_v1.application.player_service import PlayerService
from rules_v1.runtime.store import SQLiteStore
from tests.rules_v1.scenarios.landlord_three.scenario import make_project

EXAMPLES = Path(__file__).resolve().parents[4] / "examples/rules-v1/landlord-three"
PACKAGE = EXAMPLES / "港湾竞牌·玩家.json"
AREAS = ("A手牌", "B手牌", "C手牌", "封底牌堆", "公开出牌区")
RESERVE = ("梅花3", "方块Q", "红桃A")


class PlayerCase(unittest.TestCase):
    package = PACKAGE
    seed = 0
    def setUp(self):
        temporary = self.enterContext(TemporaryDirectory())
        self.database = str(Path(temporary) / "round.sqlite")
        self.open_service()
        self.addCleanup(lambda: self.store.close())
        self.counter = 0
        with patch("rules_v1.application.player_service.random.Random", side_effect=[Random(self.seed)]):
            started = self.service.create(self.package.read_bytes())
        self.game = dict(version="player-platform/1", matchId=started.match_id,
                         packageDigest=started.package.packageDigest)
        self.a = self.take(started.take_token, "A")

    def open_service(self):
        self.store = SQLiteStore(self.database)
        self.service = PlayerService(self.store)

    def reopen(self):
        self.store.close()
        self.open_service()

    def request(self, operation, **fields):
        self.counter += 1
        return dict(self.game, operation=operation, requestId=str(self.counter), **fields)

    def command(self, request):
        return handle_request(self.service, request)

    def take(self, token, player):
        result = self.command(self.request("take", takeToken=token))
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["view"]["observerRef"]["instanceId"], player)
        return result

    def submit(self, view, label, **values):
        action = next(row for row in view["actions"] if row["label"] == label)
        identity = {key: view["view"][key] for key in ("revision", "snapshotId", "viewGeneration")}
        return self.request("submit", actionId=action["actionId"], windowId=action["windowId"],
                            seatToken=view["seatToken"], arguments=values, **identity)

    def play(self, view, label, **values):
        result = self.command(self.submit(view, label, **values))
        self.assertTrue(result["ok"], result)
        return result

    def pass_to(self, waiting, player):
        self.assertEqual(waiting["phase"], "handoff", waiting)
        return self.take(waiting["takeToken"], player)

    def runtime(self):
        return self.service.restore(self.game["matchId"]).runtime

    def data(self):
        return self.runtime().responses["turnPolicy"]

    def members(self):
        board = self.runtime().state
        return {area: board.region(area).members for area in AREAS}

    def assert_conserved(self, expected_counts):
        members = self.members()
        self.assertEqual([len(cards) for cards in members.values()], expected_counts)
        ids = [card for cards in members.values() for card in cards]
        authored = json.loads((EXAMPLES / "港湾竞牌·工程.json").read_bytes())
        self.assertCountEqual(ids, [row["id"] for row in authored["document"]["initialSetup"]["cards"]])

    def assert_private_hands(self, view, seat, size):
        hands = {row["ref"]["instanceId"]: row for row in view["view"]["visibleRegions"]}
        mine = seat + "手牌"
        self.assertEqual(len(hands[mine]["members"]), size)
        for other in set(AREAS[:3]) - {mine}:
            self.assertNotIn("members", hands[other])
        self.assertNotIn("members", hands["封底牌堆"])

    def assert_rejected(self, request):
        before = self.runtime().revision
        state, regions = self.data(), self.members()
        result = self.command(request)
        self.assertFalse(result["ok"], result)
        self.assertEqual(self.runtime().revision, before)
        self.assertEqual(self.data(), state)
        self.assertEqual(self.members(), regions)



class LandlordOpeningTests(PlayerCase):
    def test_call_receive_reserve_and_play_pair(self):
        self.assert_conserved([17, 17, 17, 3, 0])
        self.assertEqual(self.members()["封底牌堆"], RESERVE)
        self.assert_private_hands(self.a, "A", 17)
        b = self.pass_to(self.play(self.a, "叫分", bid=0), "B")
        self.assert_private_hands(b, "B", 17)
        c = self.pass_to(self.play(b, "叫分", bid=1), "C")
        self.assert_private_hands(c, "C", 17)
        self.assert_rejected(self.submit(c, "叫分", bid=1))
        won = self.play(c, "叫分", bid=3)
        self.assertEqual(won["phase"], "playing")
        won["seatToken"] = c["seatToken"]
        self.assert_private_hands(won, "C", 20)
        self.assertTrue(all(card in self.members()["C手牌"] for card in RESERVE))
        self.assertIn("地主 西席", " ".join(won["layout"]["turn"]["lines"]))
        self.assertIn("公开底牌：梅花3、方块Q、红桃A", won["layout"]["turn"]["lines"])
        self.assertNotIn("过牌", [action["label"] for action in won["actions"]])
        self.assert_conserved([17, 17, 20, 0, 0])
        field = next(field for action in won["actions"] for field in action["fields"]
                     if field["parameterId"] == "cards")
        self.assertEqual(field["kind"], "choices")
        self.assertCountEqual([row["value"] for row in field["options"]], self.members()["C手牌"])

        for cards, pattern in ((["红桃7", "红桃7"], "对子"), (["黑桃A"], "单张"),
                               (["红桃7", "梅花7"], "单张")):
            self.assert_rejected(self.submit(won, "出牌", cards=cards, patternId=pattern))

        request = self.submit(won, "出牌", cards=["红桃7", "梅花7"], patternId="对子")
        waiting = self.command(request)
        self.assertTrue(waiting["ok"], waiting)
        self.reopen()
        self.assertEqual(self.command(request), waiting)
        self.assertEqual(self.data()["tableMatch"]["pattern_id"], "对子")
        self.assert_conserved([17, 17, 18, 0, 2])
        a = self.pass_to(waiting, "A")
        self.assert_private_hands(a, "A", 17)
        for cards, pattern in ((["黑桃A"], "单张"), (["方块7", "黑桃7"], "对子")):
            self.assert_rejected(self.submit(a, "出牌", cards=cards, patternId=pattern))
        self.assert_rejected(request)
        b = self.pass_to(self.play(a, "过牌"), "B")
        c = self.pass_to(self.play(b, "过牌"), "C")
        self.assertNotIn("过牌", [action["label"] for action in c["actions"]])
        self.assertIsNone(self.data()["tableMatch"])
        self.assertEqual(self.data()["playerId"], "C")

    def test_three_passes_redeal_rotate_and_persist_rng(self):
        before = self.members()
        b = self.pass_to(self.play(self.a, "叫分", bid=0), "B")
        c = self.pass_to(self.play(b, "叫分", bid=0), "C")
        request = self.submit(c, "叫分", bid=0)
        waiting = self.command(request)
        self.assertTrue(waiting["ok"], waiting)
        after = self.members()
        random_state = self.runtime().rng.getstate()
        self.reopen()
        self.assertEqual(self.command(request), waiting)
        self.assertEqual(self.members(), after)
        self.assertEqual(self.runtime().rng.getstate(), random_state)
        b = self.pass_to(waiting, "B")
        self.assert_private_hands(b, "B", 17)
        self.assertEqual(self.data()["dealNumber"], 2)
        self.assertEqual(self.data()["bids"], {})
        self.assertNotEqual(before, after)
        self.assert_conserved([17, 17, 17, 3, 0])
        b_won = self.play(b, "叫分", bid=3)
        self.assertEqual(b_won["phase"], "playing")
        self.assert_conserved([17, 20, 17, 0, 0])

    def test_lower_bid_and_early_high_bid(self):
        b = self.pass_to(self.play(self.a, "叫分", bid=2), "B")
        self.assert_rejected(self.submit(b, "叫分", bid=1))
        result = self.play(b, "叫分", bid=3)
        self.assertEqual(result["phase"], "playing")
        self.assertEqual(self.data()["bids"], {"A": 2, "B": 3})
        self.assertEqual(self.data()["solo"], "B")
        self.assert_conserved([17, 20, 17, 0, 0])


    def test_last_pass_transfers_reserve_to_previous_high_bidder(self):
        b = self.pass_to(self.play(self.a, "叫分", bid=1), "B")
        c = self.pass_to(self.play(b, "叫分", bid=2), "C")
        b = self.pass_to(self.play(c, "叫分", bid=0), "B")
        self.assert_private_hands(b, "B", 20)
        self.assertEqual(self.data()["highBid"], 2)
        self.assertEqual(self.data()["solo"], "B")
        self.assert_conserved([17, 20, 17, 0, 0])


class LandlordAuthorTests(unittest.TestCase):
    def test_compile_rejects_public_hand_and_bad_reserve(self):
        for path, value in (("visibility", "public"), ("reserveSize", 2), ("dictionaryId", "缺失")):
            _, editor = make_project()
            setup = editor["document"]["initialSetup"]
            if path == "visibility":
                setup["matchOptions"]["regions"]["B手牌"]["visibility"]["identity"] = value
            else:
                setup["turnPolicy"]["rules"][path] = value
            result = compile_project(editor)
            self.assertFalse(result.ok)
            self.assertIn("seats" if path == "visibility" else path, str(result.diagnostics))


if __name__ == "__main__":
    unittest.main()
