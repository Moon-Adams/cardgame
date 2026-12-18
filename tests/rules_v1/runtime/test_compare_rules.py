"""Compare rule regressions through real input, event and scoring commands."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from region_event_session import RegionEventSessionManager
from rules_v1.domain.match import transfer_members
from rules_v1.runtime.region_commit import ResumeMatch

FIXTURE = (Path(__file__).resolve().parents[3] / "reports" / "codex" / "initial-demo" / "lg1"
           / "compare" / "比牌和阵营积分.json")


class Play:
    def __init__(self, test, doc, resume=None):
        self.test = test
        self.manager = RegionEventSessionManager()
        opened = self.manager.open(dict(package=doc, entries=[dict(eventId="bidResult")], planSource="author"),
                                   resume_path=resume)
        test.assertTrue(opened["ok"], opened)
        self.sid = opened["sessionId"]
        self.session = self.manager.sessions[self.sid]
        self.runtime = self.session.runtime
        self.command = 0

    def input(self, op, player="p1", ok=True, **extra):
        self.command += 1
        if op == "open":
            args = dict(flowId="game")
        else:
            batch = self.runtime.input_round
            args = dict(player=player, roundId=batch.round_id, generation=batch.view_generation)
        reply = self.manager.input_command(self.sid, f"test-input-{self.command}", op, {**args, **extra})
        self.test.assertEqual(reply["ok"], ok, reply)
        return reply.get("view") if ok else reply["error"]

    def step(self, name, expected):
        receipt = self.manager.schedule_command(self.sid, name, "step_event")
        self.test.assertTrue(receipt["ok"], receipt)
        self.test.assertEqual(self.runtime.flow_states["game"], expected, receipt)
        return receipt

    def bid(self):
        self.input("open")
        self.test.assertIn("叫分", self.input("submit", "p1", ok=False, value=4))
        for player, number in (("p1", 2), ("p2", 1), ("p3", 0)):
            self.input("submit", player, value=number)
        self.input("lock")
        self.step("bid", "lead")

    def options(self, player, members, ok=True):
        reply = self.input("explain", player, ok, members=members)
        if ok:
            return {row["choice"]["patternId"]: row["id"] for row in reply["explanations"]}
        return reply

    def play(self, player, members, pattern, expected):
        self.input("open")
        options = self.options(player, members)
        self.input("submit", player, value=dict(members=members, explanationId=options[pattern]))
        self.input("lock", player)
        self.step(pattern + "-" + expected, expected)
        return options


class CompareRulesTests(TestCase):
    def doc(self):
        return json.loads(FIXTURE.read_bytes())["document"]

    def test_compare_transfer_scoring_and_resume(self):
        for rocket_factor, expected in [(3, [-24, 12, 12]), (5, [-40, 20, 20])]:
            with self.subTest(rocket_factor=rocket_factor), TemporaryDirectory() as directory:
                doc = self.doc()
                doc["initialSetup"]["compareRules"][-2]["multipliers"]["rocket"] = rocket_factor
                play = Play(self, doc)
                play.bid()
                roles = play.runtime.state.compare_history[-1]["roles"]
                self.assertEqual(roles, {"p1": "solo", "p2": "team", "p3": "team"})
                chosen = play.play("p1", ["a8", "a9", "a10"], "straight", "respond")
                self.assertEqual(set(chosen), {"straight", "suitRun"})
                self.assertEqual(tuple(play.runtime.state.region("table").members), ("a8", "a9", "a10"))
                sealed = play.runtime.input_history[-1]["values"]["p1"]["choice"]["choice"]
                self.assertEqual(play.runtime.state.compare_history[-1]["choice"], sealed)
                options = play.play("p2", ["b9", "b10", "b11"], "straight", "bomb")
                self.assertEqual(set(options), {"straight"})
                play.play("p1", ["c12a", "c12b", "c12c", "c12d"], "bomb", "rocket")
                play.play("p2", ["d13", "d14"], "rocket", "settle")
                board = play.runtime.state
                self.assertEqual(set(board.region("table").members), {"d13", "d14"})
                self.assertEqual(len(board.region("discard").members), 10)
                self.assertEqual(board.compare_history[-1]["multiplier"], 2 * rocket_factor)
                path = Path(directory) / "compare.sqlite"
                play.manager.save_match(play.sid, path)
                resumed = Play(self, doc, ResumeMatch(path))
                self.assertEqual(resumed.runtime.state.compare_history, board.compare_history)
                receipt = resumed.step("award", "done")
                self.assertEqual(resumed.step("award", "done"), dict(receipt, replayed=True))
                board = resumed.runtime.state
                self.assertEqual(len(board.score_history), 1)
                self.assertEqual([row["total"] for row in board.score_history[0]["scores"]], expected)
                self.assertEqual(board.compare_history[-1]["winningRole"], "team")
                self.assertEqual(board.score_history[0]["reads"][0]["source"]["queryId"], "roundInputs")

    def test_stale_basis_rejects_old_explanation_before_and_after_seal(self):
        play = Play(self, self.doc())
        play.bid()
        lead = ["a8", "a9", "a10"]
        play.play("p1", lead, "straight", "respond")
        play.input("open")
        response = ["b9", "b10", "b11"]
        token = play.options("p2", response)["straight"]
        play.input("submit", "p2", value=dict(members=response, explanationId=token))
        # Perturb the authoritative test board as an intervening table move would.
        runtime = play.runtime
        runtime.state = transfer_members(runtime.state, "table", "discard", tuple(lead))
        play.input("lock", "p2", ok=False)
        self.assertFalse(runtime.input_round.responses)
        retry = play.options("p2", response)
        self.assertNotEqual(retry["straight"], token)
        play.input("submit", "p2", ok=False, value=dict(members=response, explanationId=token))
        play.input("submit", "p2", value=dict(members=response, explanationId=retry["suitRun"]))
        play.input("lock", "p2")
        runtime.state = transfer_members(runtime.state, "discard", "table", tuple(lead))
        before = runtime.state
        play.step("reject-stale", "respond")
        self.assertEqual(play.session.port.trace[-1].segment_status, "result_error")
        self.assertEqual(runtime.state.compare_history, before.compare_history)
        self.assertEqual(runtime.state.placements, before.placements)
        self.assertFalse(runtime.state.score_history)

    def test_edit_suppression_changes_legal_response(self):
        for edit in (False, True):
            with self.subTest(edit=edit):
                doc = self.doc()
                suppressions = doc["patterns"][0]["suppressions"]
                suppressions.remove({"winner": "bomb", "loser": "straight"})
                if edit:
                    suppressions.append(dict(winner="suitRun", loser="straight"))
                play = Play(self, doc)
                play.bid()
                play.play("p1", ["a8", "a9", "a10"], "straight", "respond")
                play.input("open")
                cards = ["b9", "b10", "b11"]
                self.assertEqual(set(play.options("p2", cards)), {"straight", "suitRun"} if edit else {"straight"})
                self.assertIn("未组成可用牌型", play.options("p2", ["b9", "b11", "d13"], ok=False))
                self.assertIn("不可比", play.options("p2", ["c12a", "c12b", "c12c", "c12d"], ok=False))

    def test_score_failure_throws_away_comparison_contributions(self):
        doc = self.doc()
        doc["queries"][-1]["totalRange"]["min"] = -10
        play = Play(self, doc)
        play.bid()
        play.play("p1", ["a8", "a9", "a10"], "straight", "respond")
        play.play("p2", ["b9", "b10", "b11"], "straight", "bomb")
        play.play("p1", ["c12a", "c12b", "c12c", "c12d"], "bomb", "rocket")
        play.play("p2", ["d13", "d14"], "rocket", "settle")
        before = play.runtime.state
        play.step("overflow", "settle")
        self.assertEqual(play.session.port.trace[-1].segment_status, "result_error")
        self.assertEqual(play.runtime.state.compare_history, before.compare_history)
        self.assertEqual(play.runtime.state.host_history, before.host_history)
        self.assertFalse(play.runtime.state.score_history)


    def test_pass_can_clear_table_without_resetting_multiplier_or_assigning_points(self):
        doc = self.doc()
        events = doc["events"]
        events[1]["control"]["transition"] = "passTurn"
        events[2]["trigger"]["eventId"] = "passResult"
        events.insert(2, dict(id="passResult", flowId="game", priority=1, binding={"state": "passTurn"},
                              trigger={"kind": "region_segment_committed", "eventId": "leadResult", "segment": "result"},
                              subscriptionScope="match", control={"transition": "respond"},
                              segments={"paymentInvocationIds": [], "resultInvocationIds": []}))
        doc["flows"][0]["states"].insert(2, "passTurn")
        setup = doc["initialSetup"]
        setup["flowStart"]["states"].insert(2, dict(id="passTurn", actors=["p2"], input="locked", enterEvents=[]))
        setup["compareRules"][1]["multipliers"]["straight"] = 2
        setup["compareRules"].append(dict(id="passRule", eventId="passResult", group="matchRound", operation="pass",
                                           clearTable="table", discardRegion="discard"))
        play = Play(self, doc)
        play.bid()
        lead = ["a8", "a9", "a10"]
        response = ["b9", "b10", "b11"]
        play.play("p1", lead, "straight", "passTurn")
        play.step("pass", "respond")
        board = play.runtime.state
        self.assertFalse(board.region("table").members)
        self.assertEqual(tuple(board.region("discard").members), tuple(lead))
        self.assertFalse(board.score_history)
        self.assertEqual(board.compare_history[-1]["operation"], "pass")
        options = play.play("p2", response, "suitRun", "bomb")
        self.assertEqual(set(options), {"straight", "suitRun"})
        self.assertEqual(play.runtime.state.compare_history[-1]["multiplier"], 2)

    def test_tied_maximum_rejects_or_uses_first_valid_bid_as_configured(self):
        for tie in ("first", "reject"):
            with self.subTest(tie=tie):
                doc = self.doc()
                doc["initialSetup"]["compareRules"][0]["tie"] = tie
                play = Play(self, doc)
                play.input("open")
                for player, number in (("p2", 2), ("p1", 2), ("p3", 0)):
                    play.input("submit", player, value=number)
                play.input("lock")
                play.step("bid", "lead" if tie == "first" else "bid")
                if tie == "first":
                    self.assertEqual(play.runtime.state.compare_history[-1]["solo"], "p2")
                else:
                    self.assertEqual(play.session.port.trace[-1].segment_status, "result_error")
                    self.assertFalse(play.runtime.state.compare_history)
