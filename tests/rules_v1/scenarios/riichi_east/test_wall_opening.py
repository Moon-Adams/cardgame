"""G05B checks on the exported package, formal requests and persisted windows."""

from collections import Counter
import json
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from native_author.rules_assembly import assemble_project, compile_project
from player_worker import handle_request
from rules_v1.application.player_service import PlayerService
from rules_v1.runtime.store import SQLiteStore
from rules_v1.runtime import wall_policy
from tests.rules_v1.scenarios.riichi_east.scenario import DECK, DEAD_WALL, INDICATORS, NAME, make_project


EXAMPLES = Path(__file__).resolve().parents[4] / "examples/rules-v1/riichi-east"
AREAS = (DECK, DEAD_WALL, INDICATORS, *(p + kind for p in "ABCD" for kind in ("手牌", "牌河", "副露")))


class WallOpeningTests(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        self.database = str(folder / "wall.sqlite")
        self.open_service()
        self.addCleanup(lambda: self.store.close())
        self.counter = 0
        self.editor = json.loads((EXAMPLES / f"{NAME}·工程.json").read_bytes())
        package = (EXAMPLES / f"{NAME}·玩家.json").read_bytes()
        self.east = self.start_match(package)

    def start_match(self, package):
        with patch("rules_v1.application.player_service.random.Random", return_value=Random(17)):
            match = self.service.create(package)
        self.game = dict(version="player-platform/1", matchId=match.match_id,
                         packageDigest=match.package.packageDigest)
        return self.take(dict(phase="handoff", takeToken=match.take_token), "A")

    def open_service(self):
        self.store = SQLiteStore(self.database)
        self.service = PlayerService(self.store)

    def restart(self):
        self.store.close()
        self.open_service()

    def runtime(self):
        return self.service.restore(self.game["matchId"]).runtime

    def members(self):
        state = self.runtime().state
        return {area: state.region(area).members for area in AREAS}

    def request(self, operation, **fields):
        self.counter += 1
        return dict(self.game, operation=operation, requestId=str(self.counter), **fields)

    def command(self, request):
        return handle_request(self.service, request)

    def take(self, neutral, player):
        self.assertEqual(neutral["phase"], "handoff", neutral)
        result = self.command(self.request("take", takeToken=neutral["takeToken"]))
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["view"]["observerRef"]["instanceId"], player)
        return result

    def submit(self, reply, label, **values):
        action = next(row for row in reply["actions"] if row["label"] == label)
        identity = {key: reply["view"][key] for key in ("revision", "snapshotId", "viewGeneration")}
        return self.request("submit", actionId=action["actionId"], windowId=action["windowId"],
                            seatToken=reply["seatToken"], arguments=values, **identity)

    def play(self, reply, label, **values):
        result = self.command(self.submit(reply, label, **values))
        self.assertTrue(result["ok"], result)
        return result

    def assert_projection(self, reply, player):
        members = self.members()
        zones = {row["ref"]["instanceId"]: row for row in reply["view"]["visibleRegions"]}
        public = {INDICATORS, *(p + kind for p in "ABCD" for kind in ("牌河", "副露"))}
        private = set(AREAS) - public - {player + "手牌"}
        visible_ids = {row["ref"]["instanceId"] for row in reply["view"]["visibleObjects"]}
        self.assertEqual(visible_ids, set().union(*(members[area] for area in public | {player + "手牌"})))
        for area in private:
            self.assertNotIn("members", zones[area])
        self.assertCountEqual(
            (row["target"]["ref"]["instanceId"] for row in zones[player + "手牌"]["members"]),
            members[player + "手牌"],
        )
        wire = json.dumps(reply, ensure_ascii=False)
        for area in private:
            for tile in members[area]:
                self.assertNotIn(tile, wire)

    def assert_conserved(self):
        cards = self.editor["document"]["initialSetup"]["cards"]
        self.assertEqual(len(cards), 136)
        self.assertEqual(Counter(Counter(row["definitionId"] for row in cards).values()), {4: 34})
        self.assertCountEqual([tile for group in self.members().values() for tile in group],
                              [row["id"] for row in cards])

    def test_opening_wall_order_and_private_projection(self):
        members = self.members()
        deck = [row["id"] for row in self.editor["document"]["initialSetup"]["cards"]]
        Random(17).shuffle(deck)
        self.assertEqual(members[INDICATORS], (deck[-10],))
        self.assertEqual(members[DEAD_WALL], (*deck[-14:-10], *deck[-9:]))
        self.assertEqual(members[DECK], tuple(deck[53:-14]))
        self.assertEqual(members["A手牌"], tuple(deck[:52:4] + [deck[52]]))
        for i, player in enumerate("BCD", 1):
            self.assertEqual(members[player + "手牌"], tuple(deck[i:52:4]))
        state = self.runtime().responses["turnPolicy"]
        self.assertEqual(state["points"], dict.fromkeys("ABCD", 25000))
        self.assertEqual((state["dealer"], state["drawCount"]), ("A", 1))
        self.assert_conserved()
        self.assert_projection(self.east, "A")
        field, = self.east["actions"][0]["fields"]
        self.assertCountEqual([option["value"] for option in field["options"]], members["A手牌"])

    def test_discard_wait_pass_then_draw_once_after_restart(self):
        initial = self.members()
        tile = initial["A手牌"][-1]
        forbidden = initial["B手牌"][0]
        invalid = self.command(self.submit(self.east, "舍牌", tile=forbidden))
        self.assertFalse(invalid["ok"], invalid)
        self.assertEqual(self.members(), initial)

        request = self.submit(self.east, "舍牌", tile=tile)
        waiting = self.command(request)
        self.assertTrue(waiting["ok"], waiting)
        self.assertNotIn(tile, json.dumps(waiting, ensure_ascii=False))
        self.restart()
        self.assertEqual(self.command(request), waiting)
        south = self.take(waiting, "B")
        self.assertFalse(self.command(request)["ok"])
        self.assert_projection(south, "B")
        self.assertEqual([row["label"] for row in south["actions"]], ["过"])
        west = self.take(self.play(south, "过"), "C")
        self.assert_projection(west, "C")
        self.assertEqual([row["label"] for row in west["actions"]], ["过"])
        north_wait = self.play(west, "过")
        self.restart()
        north = self.take(north_wait, "D")
        self.assert_projection(north, "D")
        self.assertEqual([row["label"] for row in north["actions"]], ["过"])
        self.assertEqual(self.members()[DECK], initial[DECK])
        self.assertEqual(self.members()["A牌河"], (tile,))
        self.assertEqual(len(self.members()["A手牌"]), 13)
        south_draw = self.take(self.play(north, "过"), "B")
        self.assertEqual([row["label"] for row in south_draw["actions"]], ["摸牌"])
        self.assertEqual(len(self.members()["B手牌"]), 13)
        request = self.submit(south_draw, "摸牌")
        drawn = self.command(request)
        self.assertTrue(drawn["ok"], drawn)
        self.assertEqual(drawn["phase"], "playing")
        self.assert_projection(drawn, "B")
        self.restart()
        self.assertEqual(self.command(request), drawn)
        self.assertEqual(self.members()["B手牌"], (*initial["B手牌"], initial[DECK][0]))
        self.assertEqual(self.members()[DECK], initial[DECK][1:])
        self.assert_conserved()

    def test_exhausted_wall_stops_after_last_response(self):
        runtime = self.runtime()
        cfg = self.editor["document"]["initialSetup"]["turnPolicy"]
        board, data = runtime.state, runtime.responses["turnPolicy"]
        for _ in range(70):
            player = data["playerId"]
            board, data = wall_policy.apply(runtime, board, cfg, data, player, "discard",
                                            {"tile": data["drawn"]}, runtime.rng)
            for _ in range(3):
                self.assertEqual(data["phase"], "response")
                item, = wall_policy.actions(runtime, board, cfg, data, data["playerId"])
                self.assertEqual(item["id"], "pass")
                board, data = wall_policy.apply(runtime, board, cfg, data, data["playerId"],
                                                "pass", {}, runtime.rng)
            if board.region(DECK).members:
                board, data = wall_policy.apply(runtime, board, cfg, data, data["playerId"],
                                                "draw", {}, runtime.rng)
        self.assertEqual((data["phase"], data["drawCount"], data["discardCount"]), ("finished", 70, 70))
        self.assertTrue(data["ended"])
        self.assertEqual(wall_policy.actions(runtime, board, cfg, data, data["playerId"]), [])
        self.assertEqual(board.region(DECK).members, ())
        self.assertEqual(len(board.region(DEAD_WALL).members), 13)
        self.assertEqual(len(board.region(INDICATORS).members), 1)

    def test_formal_exhaustion_receipt_with_small_authored_wall(self):
        _, editor = make_project()
        setup = editor["document"]["initialSetup"]
        setup["cards"] = setup["cards"][:8]
        setup["placements"] = setup["placements"][:8]
        setup["turnPolicy"]["rules"].update(handSize=1, replacementCount=1, indicatorPairs=1,
                                             sequenceSuits=["万"])
        assembled = assemble_project(editor, include_dependencies=True)
        self.assertTrue(assembled.ok, assembled.diagnostics)
        east = self.start_match(json.dumps(assembled.document, ensure_ascii=False).encode("utf8"))
        tile = self.members()["A手牌"][0]
        waiting = self.play(east, "舍牌", tile=tile)
        for player in "BC":
            waiting = self.play(self.take(waiting, player), "过")
        north = self.take(waiting, "D")
        request = self.submit(north, "过")
        finished = self.command(request)
        self.assertTrue(finished["ok"], finished)
        self.assertEqual(finished["phase"], "result")
        self.assertEqual(finished["actions"], [])
        self.assertEqual(finished["layout"]["turn"]["title"], "活牌用尽 · 摸打演示结束")
        self.assertIsNone(finished["view"]["result"])
        self.assertEqual(self.runtime().state.lifecycle, "ended")
        self.restart()
        self.assertEqual(self.command(request), finished)
        self.assertEqual(self.members()["A牌河"], (tile,))


class WallCompileTests(unittest.TestCase):
    def test_rejects_hidden_tiles_made_public_and_bad_configuration(self):
        def visibility(setup, region):
            setup["matchOptions"]["regions"][region]["visibility"]["identity"] = "public"

        cases = (
            ("deadWall", lambda setup: visibility(setup, DEAD_WALL)),
            ("seats", lambda setup: visibility(setup, "B手牌")),
            ("indicatorRegion", lambda setup: setup["turnPolicy"]["rules"].update(indicatorRegion=DEAD_WALL)),
            ("handSize", lambda setup: setup["turnPolicy"]["rules"].update(handSize=40)),
            ("copiesPerTile", lambda setup: setup["turnPolicy"]["rules"].update(copiesPerTile=5)),
            ("seats", lambda setup: setup["matchOptions"]["regions"].update(
                {"B牌河": {"combinedCapacity": {"limit": 1, "members": 1}}})),
        )
        for path, mutate in cases:
            with self.subTest(path=path):
                _, editor = make_project()
                mutate(editor["document"]["initialSetup"])
                result = compile_project(editor)
                self.assertFalse(result.ok)
                self.assertIn(path, str(result.diagnostics))


if __name__ == "__main__":
    unittest.main()
