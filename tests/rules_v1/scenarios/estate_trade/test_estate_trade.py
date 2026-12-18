"""G01B play through the exported player file and durable formal commands."""
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from native_author.rules_assembly import compile_project
from player_worker import handle_request
from rules_v1.application.player_service import PlayerService
from rules_v1.runtime.store import SQLiteStore
from tests.rules_v1.scenarios.estate_trade.scenario import make_project


PLAYER = Path(__file__).resolve().parents[4] / "examples/rules-v1/estate-trade/海湾置业·玩家.json"


class CasedMatch:
    def __init__(self, folder, seed, player):
        self.path = str(Path(folder) / "estate.sqlite")
        self.version = {"version": "player-platform/1"}
        self.num = 0
        self.open()
        with patch("rules_v1.application.player_service.random.Random", side_effect=[Random(seed)]):
            start = self.service.create(player.read_bytes())
        self.game = dict(matchId=start.match_id, packageDigest=start.package.packageDigest)
        self.start = start

    def open(self):
        self.store = SQLiteStore(self.path)
        self.service = PlayerService(self.store)

    def reopen(self):
        self.store.close()
        self.open()

    def request(self, operation, **fields):
        self.num += 1
        return dict(self.version, **self.game, operation=operation, requestId=str(self.num), **fields)

    def command(self, request):
        return handle_request(self.service, request)

    def take(self, token):
        return self.command(self.request("take", takeToken=token))

    def submit(self, view, label, **arguments):
        action = next(row for row in view["actions"] if row["label"].startswith(label))
        return self.request("submit", seatToken=view["seatToken"], actionId=action["actionId"],
                            windowId=action["windowId"], arguments=arguments,
                            **{k: view["view"][k] for k in ("revision", "viewGeneration", "snapshotId")})

    def runtime(self):
        return self.service.restore(self.game["matchId"]).runtime


class EstateMatchCase(unittest.TestCase):
    def setUp(self):
        self.folder = TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)

    def game(self, seed, package=PLAYER):
        game = CasedMatch(self.folder.name, seed, package)
        self.addCleanup(lambda: game.store.close())
        first = game.take(game.start.take_token)
        self.assertTrue(first["ok"], first)
        return game, first

    def check_seat(self, view, seat):
        self.assertTrue(view["ok"], view)
        self.assertEqual(view["view"]["observerRef"]["instanceId"], seat)

    def play(self, game, view, label, **args):
        response = game.command(game.submit(view, label, **args))
        self.assertTrue(response["ok"], response)
        if response["phase"] == "playing":
            response["seatToken"] = view["seatToken"]
        return response

    def take(self, game, waiting, seat):
        self.assertEqual(waiting["phase"], "handoff", waiting)
        result = game.take(waiting["takeToken"])
        self.check_seat(result, seat)
        return result


class EstateTradeTests(EstateMatchCase):
    def test_qt_package_purchase_changes_real_cash_and_owner_once(self):
        game, a = self.game(4)
        self.check_seat(a, "A")
        self.assertEqual(game.runtime().state.placements["棋A"].region_id, "Q00")
        self.assertEqual(game.runtime().state.region("cash-A").balances["cash"], 900)
        a = self.play(game, a, "掷双骰")
        self.assertEqual(a["phase"], "playing")
        self.assertEqual(game.runtime().state.placements["棋A"].region_id, "Q05")
        self.assertEqual(game.runtime().state.placements["棋A"].membership_revision, 6)
        self.assertEqual([row["value"] for row in game.runtime().state.facility_dice["records"][-1]["results"]], [2, 3])
        request = game.submit(a, "按标价 160")
        result = game.command(request)
        self.assertTrue(result["ok"], result)
        game.reopen()
        self.assertEqual(game.command(request), result)
        board = game.runtime().state
        self.assertEqual(board.region("cash-A").balances["cash"], 740)
        self.assertEqual(board.owners["material", "产权Q05"], "A")
        self.take(game, result, "B")

    def test_declining_auction_handoffs_old_view_and_bad_increment_are_rejected(self):
        game, a = self.game(4)
        a = self.play(game, a, "掷双骰")
        b = self.take(game, self.play(game, a, "放弃购买"), "B")
        wrong = game.submit(b, "提交公开报价", amount=11)
        before = game.runtime().revision
        self.assertFalse(game.command(wrong)["ok"])
        self.assertEqual(game.runtime().revision, before)
        c = self.take(game, self.play(game, b, "提交公开报价", amount=10), "C")
        old = game.submit(c, "提交公开报价", amount=20)
        handoff = game.command(old)
        self.assertTrue(handoff["ok"], handoff)
        game.reopen()
        self.assertEqual(game.command(old), handoff)
        a = self.take(game, handoff, "A")
        b = self.take(game, self.play(game, a, "退出"), "B")
        settled = self.play(game, b, "退出")
        self.assertEqual(settled["phase"], "playing")
        board = game.runtime().state
        self.assertEqual(board.owners["material", "产权Q05"], "C")
        self.assertEqual([board.region(f"cash-{p}").balances["cash"] for p in "ABC"], [900, 900, 880])
        self.assertEqual(game.runtime().responses["turnPolicy"]["lastAuction"]["highBid"], 20)
        self.assertFalse(game.command(old)["ok"])

    def test_wrap_pays_salary_then_lands_on_owned_property(self):
        game, a = self.game(13)
        a = self.play(game, a, "掷双骰")
        a = self.play(game, a, "按标价 140")
        a = self.play(game, a, "掷双骰")
        self.assertEqual(game.runtime().state.placements["棋A"].region_id, "Q18")
        next_screen = self.play(game, a, "掷双骰")
        rt = game.runtime()
        self.assertEqual(rt.state.placements["棋A"].region_id, "Q06")
        self.assertEqual(rt.state.region("cash-A").balances["cash"], 900 - 140 + 120)
        self.assertEqual(rt.responses["turnPolicy"]["lastMove"]["route"],
                         ["Q18", "Q19", "Q00", "Q01", "Q02", "Q03", "Q04", "Q05", "Q06"])
        self.take(game, next_screen, "B")

    def test_third_double_detains_without_dice_movement(self):
        game, a = self.game(440)
        a = self.play(game, a, "掷双骰")
        a = self.play(game, a, "掷双骰")
        a = self.play(game, a, "按标价 160")
        self.assertEqual(game.runtime().state.placements["棋A"].region_id, "Q08")
        result = self.play(game, a, "掷双骰")
        rt = game.runtime()
        board = rt.state
        self.assertEqual(board.placements["棋A"].region_id, "Q07")
        self.assertEqual(board.placements["棋A"].membership_revision, 10)
        self.assertEqual(board.region("cash-A").balances["cash"], 740)
        self.assertEqual(board.owners["material", "产权Q08"], "A")
        self.assertEqual(rt.responses["turnPolicy"]["detainees"], {"A": 0})
        self.assertIsNone(rt.responses["turnPolicy"]["lastMove"])
        self.take(game, result, "B")

    def test_direct_detention_from_true_landing_never_awards_salary(self):
        game, a = self.game(20)
        a = self.play(game, a, "掷双骰")
        a = self.play(game, a, "按标价 200")
        waiting = self.play(game, a, "掷双骰")
        rt = game.runtime()
        self.assertEqual(rt.state.region("cash-A").balances["cash"], 700)
        self.assertEqual(rt.state.placements["棋A"].region_id, "Q07")
        self.assertEqual(rt.responses["turnPolicy"]["lastMove"]["regionId"], "Q17")
        self.assertEqual(rt.responses["turnPolicy"]["lastMovementEvent"]["source"], "Q17")
        self.take(game, waiting, "B")

    def test_compile_rejects_duplicate_rings_and_inconsistent_cash_binding(self):
        for field, value in (("ring", ["Q00", "Q01", "Q01"]), ("cashKey", "骰一")):
            project = make_project()
            project["document"]["initialSetup"]["turnPolicy"]["rules"][field] = value
            result = compile_project(project)
            self.assertFalse(result.ok)
            self.assertIn(field, str(result.diagnostics))

