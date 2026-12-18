"""Composition checks against the real scheduler and card input commands."""
import json
import unittest
from region_event_session import RegionEventSessionManager
from tests.rules_v1.runtime import test_penalty_rules as card, test_role_rules as role, test_compare_rules as compare


def simple_play(**changes):
    doc = card.project(deck_count=0)
    doc["definitions"] = [row for row in doc["definitions"] if row["id"] != "deck"]
    for rule in doc["initialSetup"]["penaltyRules"]:
        rule.update(playOptionsVersion=2, matchMode="any", fixedDraw=0, skipMode="never",
                    deck=None, colorField=None, rankField=None, penaltyField=None, wildField=None,
                    colorInput=None, colors=[])
        rule.update(changes)
    return doc


class ComposeTests(unittest.TestCase):
    def play(self, doc, choice="bad"):
        manager, session = card.open_game(doc)
        sid = session.session_id
        identity = card.round_identity(manager, session)
        result = card.choose(manager, session, identity, "choose", choice)
        self.assertEqual(result["inputReceipt"]["status"], "accepted", result)
        response = manager.command(sid, "play", "chooseAndCompare", identity)
        self.assertTrue(response["ok"], response)
        self.assertEqual(session.runtime.state.region("discard").members[-1], choice)
        return response["penaltyResult"], session.runtime.state

    def test_no_draw_pile_and_no_matching(self):
        result, _ = self.play(simple_play())
        self.assertEqual((result["count"], result["nextPlayer"]), (0, "B"))
        result, _ = self.play(simple_play(skipMode="always"))
        self.assertEqual((result["count"], result["nextPlayer"]), (0, "C"))

    def test_only_one_attribute_and_both(self):
        doc = simple_play(rankField="pip")
        m, s = card.open_game(doc)
        identity = card.round_identity(m, s)
        self.assertEqual(card.choose(m, s, identity, "bad", "bad")["inputReceipt"]["status"], "rejected")
        top = next(row for row in doc["initialSetup"]["cards"] if row["id"] == "top")
        top["values"] = {"pip": 9}
        self.assertEqual(self.play(doc)[0]["nextPlayer"], "B")
        doc["initialSetup"]["penaltyRules"][0].update(colorField="shade", colors=["red","blue"], matchMode="all")
        m, s = card.open_game(doc)
        identity = card.round_identity(m, s)
        self.assertEqual(card.choose(m, s, identity, "bad", "bad")["inputReceipt"]["status"], "rejected")
        top["values"]["shade"] = "blue"
        self.assertEqual(self.play(doc)[0]["count"], 0)

    def test_draw_and_keep_turn(self):
        doc = card.project()
        doc["initialSetup"]["penaltyRules"][0].update(
            playOptionsVersion=2, matchMode="any", skipMode="never", fixedDraw=1, penaltyField=None)
        result, board = self.play(doc, "redTwo")
        self.assertEqual((result["count"], result["nextPlayer"]), (1, "B"))
        self.assertEqual(board.region("BHand").members, ("bCard", "deck0"))

    def test_assign_without_vote(self):
        for target in (None, "night"):
            doc = role.project()
            setup = doc["initialSetup"]
            profile = setup["roleRules"]
            if target:
                target = setup["flowStart"]["states"][1]["id"]
            profile.update(version="assignment/1", phases=[], nextState=target)
            manager, session = role.open_match(doc)
            receipt = manager.schedule_command(session.session_id, "assign", "step_event")
            self.assertTrue(receipt["ok"], receipt)
            self.assertTrue(session.runtime.state.role_data["roles"])
            self.assertEqual(session.runtime.flow_states["game"], target or "setup")

    def test_winner_points_without_bid(self):
        doc = json.loads(compare.FIXTURE.read_bytes())["document"]
        setup = doc["initialSetup"]
        setup["flowStart"]["entryState"] = "lead"
        setup["compareRules"].pop(0)
        setup["compareRules"][-1].update(awardMode="winner/1", basePoints=3)
        doc["events"].pop(0)
        for key in ("trigger", "subscriptionScope"):
            doc["events"][0].pop(key)
        play = compare.Play.__new__(compare.Play)
        play.manager = RegionEventSessionManager()
        result = play.manager.open(dict(package=doc, entries=[dict(eventId="leadResult")], planSource="author"))
        self.assertTrue(result["ok"], result)
        play.sid = result["sessionId"]
        play.runtime = play.manager.sessions[play.sid].runtime
        play.test, play.command = self, 0
        play.play("p1", ["a8", "a9", "a10"], "straight", "respond")
        play.play("p2", ["b9", "b10", "b11"], "straight", "bomb")
        play.play("p1", ["c12a", "c12b", "c12c", "c12d"], "bomb", "rocket")
        play.play("p2", ["d13", "d14"], "rocket", "settle")
        play.step("award", "done")
        scores = play.runtime.state.score_history[0]["scores"]
        self.assertEqual([row["total"] for row in scores], [0, 18, 0])
