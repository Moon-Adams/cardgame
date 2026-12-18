"""Multiple specialized rules share a single candidate and result commit."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from region_event_session import RegionEventSessionManager
from rules_v1.runtime.region_write_set import planned_region_writes
from rules_v1.runtime.saved_region_event_plan import build_saved_region_event_plan

from tests.rules_v1.runtime.test_compare_rules import FIXTURE, Play
from tests.rules_v1.runtime.test_penalty_rules import choose, open_game, project, round_identity


def _trade(document, event, steps, **accounts):
    document["initialSetup"]["tradeRules"] = dict(version="steps/1", lots=[], contracts=[
        dict(eventId=event, action="custom", steps=steps),
    ], **accounts)


def _order(document, event, *kinds):
    document["initialSetup"]["resultOrder"] = dict(version="result-order/1",
                                                   events=[dict(eventId=event, kinds=list(kinds))])


class MultipleResultsTests(TestCase):
    def test_order_controls_which_active_player_draws(self):
        for order, recipient, next_state in (
            (None, "C", "ATurn"),
            (("trade/1", "penalty/1"), "C", "ATurn"),
            (("penalty/1", "trade/1"), "B", "CTurn"),
        ):
            with self.subTest(order=order), TemporaryDirectory() as directory:
                doc = project()
                _trade(doc, "playA", [dict(kind="leave", player="B")])
                if order is not None:
                    _order(doc, "playA", *order)
                manager, session = open_game(doc)
                rt = session.runtime
                plan = build_saved_region_event_plan(rt.compiled, "playA", allow_no_transition=True)
                writes, unknown = planned_region_writes(rt, plan, rt.flow_instance("turn"))
                self.assertFalse(unknown)
                self.assertIn(("result", "region", recipient + "Hand", ("members",)), writes)
                self.assertIn(("result", "player", "B", ("participation",)), writes)
                self.assertIn(("result", "match", rt.state.match_id, ("trade_history",)), writes)
                self.assertIn(("result", "match", rt.state.match_id, ("penalty_history",)), writes)
                identity = round_identity(manager, session)
                accepted = choose(manager, session, identity, "choose", "redTwo")
                self.assertEqual(accepted["inputReceipt"]["status"], "accepted", accepted)
                played = manager.command(session.session_id, "play", "chooseAndCompare", identity)
                self.assertTrue(played["ok"], played)
                self.assertEqual(rt.state.penalty_history[-1]["victim"], recipient)
                self.assertEqual(rt.state.region(recipient + "Hand").members[-2:], ("deck0", "deck1"))
                self.assertEqual(rt.state.participation_of("B"), "left")
                self.assertEqual(rt.flow_states["turn"], next_state)
                self.assertEqual([row.segment for row in rt.region_records].count("result"), 1)
                path = Path(directory) / "combined.sqlite"
                manager.save_match(session.session_id, path)
                reopened, saved = open_game(doc, path)
                replay = reopened.command(saved.session_id, "play", "chooseAndCompare", identity)
                self.assertEqual(replay["penaltyResult"], played["penaltyResult"])
                self.assertEqual(saved.runtime.state.trade_history, rt.state.trade_history)
                self.assertEqual(saved.runtime.state.penalty_history, rt.state.penalty_history)

    def test_later_trade_failure_rolls_back_bid_and_preserves_paid_wallet(self):
        doc = json.loads(FIXTURE.read_bytes())["document"]
        accounts = ["bank", "wallet1", "wallet2", "wallet3"]
        doc["definitions"].extend(dict(id=key, kind="region") for key in accounts)
        doc["definitions"].append(dict(id="gem", kind="material", body=dict(materialKind="resource")))
        doc["initialSetup"]["resourceRules"] = dict(version="resource-rules/1", conversions=[], resources=[
            dict(definitionId="gem", unit="枚", precision=0, stores=[
                dict(region=key, kind="balance", initial=2 if key == "wallet1" else 0, min=0)
                for key in accounts
            ]),
        ])
        _trade(doc, "bidResult", [dict(kind="pay", payer="p1", payee=None, amount=2)], currency="gem",
               bank="bank", wallets={f"p{i}": f"wallet{i}" for i in range(1, 4)})
        _order(doc, "bidResult", "compare/1", "trade/1")
        event = next(row for row in doc["events"] if row["id"] == "bidResult")
        event["segments"]["paymentInvocationIds"].append("entryFee")
        doc["invocations"].append(dict(id="entryFee", flowId="game", eventId="bidResult",
                                       receiverBinding=dict(kind="region", instanceId="wallet1"),
                                       methodBinding=dict(methodId="Z.ADJUST"),
                                       parameters=dict(kind="balance", key="gem", delta=-1)))
        play = Play(self, doc)
        rt = play.runtime
        plan = build_saved_region_event_plan(rt.compiled, "bidResult")
        writes, _ = planned_region_writes(rt, plan, rt.flow_instance("game"))
        for segment, wallet in (("payment", "wallet1"), ("result", "wallet1"), ("result", "bank")):
            self.assertIn((segment, "region", wallet, ("balances", "gem")), writes)
        self.assertIn(("result", "match", rt.state.match_id, ("compare_history",)), writes)
        play.input("open")
        for player, value in (("p1", 2), ("p2", 1), ("p3", 0)):
            play.input("submit", player, value=value)
        play.input("lock")
        play.step("failed-trade", "bid")
        self.assertEqual(play.session.port.trace[-1].segment_status, "result_error")
        self.assertEqual(rt.state.region("wallet1").balances["gem"], 1)
        self.assertEqual(rt.state.region("bank").balances["gem"], 0)
        self.assertFalse(rt.state.compare_history)
        self.assertFalse(rt.state.trade_history)
        self.assertEqual([row.segment for row in rt.region_records], ["payment"])

    def test_unknown_duplicate_and_stale_order_rejected(self):
        doc = project()
        _trade(doc, "playA", [dict(kind="leave", player="B")])
        _order(doc, "playA", "trade/1", "penalty/1")
        for entry in (
            dict(eventId="playA", kinds=["trade/1", "trade/1"]),
            dict(eventId="playA", kinds=["compare/1"]),
            dict(eventId="removed", kinds=["trade/1"]),
        ):
            with self.subTest(entry=entry):
                bad = deepcopy(doc)
                bad["initialSetup"]["resultOrder"]["events"] = [entry]
                reply = RegionEventSessionManager().open(dict(package=bad, entries=[], planSource="author"))
                self.assertFalse(reply["ok"], reply)
                self.assertIn("resultOrder", str(reply))
