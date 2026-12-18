"""P06 authority checks for hot-seat handoff and private collection."""
from contextlib import closing
from dataclasses import replace
import json
from pathlib import Path
from types import SimpleNamespace
import unittest

from rules_v1.application.observer_service import ObserverPrincipal, ObserverService
from rules_v1.application.player_handoff import after_submit, designated_player, neutral_screen, require_seat, take
from rules_v1.application.player_opening import waiting_cursor
from rules_v1.application.player_service import PlayerService, PlayerServiceError
from rules_v1.runtime import response_windows
from rules_v1.runtime.input_request import InputRequest
from rules_v1.runtime.store import SQLiteStore


_LG1 = Path(__file__).resolve().parents[3] / "reports/codex/initial-demo/lg1"


class PlayerHandoffTests(unittest.TestCase):
    def create(self, relative_path, configure=None):
        doc = json.loads((_LG1 / relative_path).read_bytes())
        if configure:
            configure(doc)
        encoded = json.dumps(doc, ensure_ascii=False).encode("utf-8")
        with closing(SQLiteStore()) as store:
            return PlayerService(store).create(encoded)

    def assert_token_rejected(self, call, match, trial, field):
        with self.assertRaises(PlayerServiceError) as caught:
            call(match, trial)
        self.assertEqual((caught.exception.code, caught.exception.path), ("NOT_AVAILABLE", "/" + field))
        self.assertNotIn(str(trial), caught.exception.message)

    def submit_bid(self, match, token, choice):
        seat = require_seat(match, token)
        rt = match.runtime
        batch = rt.input_round
        reply = rt.submit_input(InputRequest(
            "bid-" + seat.instanceId, match.match_id, match.cursor.flow_id, match.cursor.state_id,
            seat.instanceId, {"choice": choice}, roundId=batch.round_id, roundGeneration=batch.view_generation,
        ))
        self.assertEqual(reply.status, "accepted")
        return after_submit(match, seat.instanceId)

    def test_three_seats_follow_input_order_and_keep_other_players_choices_private(self):
        def configure(doc):
            doc["flows"][0]["inputRounds"][0]["participantRefs"] = ["p3", "p1", "p2"]
            setup = doc["initialSetup"]
            setup["tableSetup"] = {
                "version": "table-setup/1",
                "seats": {"p1": "东", "p2": "南", "p3": "西"},
                "relations": [{"kind": "region", "id": "available", "owner": "p3", "controllers": ["p3"]}],
            }
            setup["matchOptions"] = {"version": "match-options/1", "regions": {
                "available": {"visibility": {"identity": "owner", "front": "owner", "back": "owner",
                                                "order": "owner"}},
            }}

        match = self.create("exports/G03.json", configure)
        rt = match.runtime
        self.assertEqual(rt.state.players, ("p1", "p2", "p3"))
        first_handoff = match.cursor.handoff_id
        original_recovery = match.recovery_token
        first_take = match.take_token
        self.assertEqual(neutral_screen(match), {"seatLabel": "西", "progress": "0/3", "handoffId": first_handoff})
        self.assert_token_rejected(require_seat, match, first_take, "seatToken")
        for trial in (original_recovery, "猜测", "\ud800", ""):
            with self.subTest(trial=repr(trial)):
                with self.assertRaises(PlayerServiceError) as caught:
                    take(match, trial)
                self.assertEqual(caught.exception.path, "/takeToken")
        revision = rt.revision
        first = take(match, first_take)
        self.assertEqual(take(match, first_take), first)
        self.assertEqual(rt.revision, revision)
        self.assertEqual(first["view"]["observerRef"]["instanceId"], "p3")
        self.assertTrue(any(row["ref"]["instanceId"] == "a8" for row in first["view"]["visibleObjects"]))
        subject = rt.observer_state["subjects"]["player:p3"]
        old_principal = ObserverPrincipal(match.match_id, "p3", subject["epoch"], subject["credential"])

        next_seat = self.submit_bid(match, first["seatToken"], 3)
        self.assertEqual(set(next_seat), {"phase", "screen", "takeToken"})
        self.assertEqual(next_seat["phase"], "handoff")
        self.assertEqual(next_seat["screen"], neutral_screen(match))
        self.assertEqual((next_seat["screen"]["seatLabel"], next_seat["screen"]["progress"]), ("东", "1/3"))
        self.assertNotEqual(next_seat["screen"]["handoffId"], first_handoff)
        self.assertEqual(match.recovery_token, original_recovery)
        self.assertIsNone(match.seat_token)
        self.assertIsNone(match.current_player)
        self.assert_token_rejected(take, match, first_take, "takeToken")
        self.assert_token_rejected(require_seat, match, first["seatToken"], "seatToken")
        with self.assertRaises(PermissionError):
            ObserverService(rt).project(old_principal)
        self.assertFalse(rt.input_round.locked)
        self.assertEqual(rt.input_round.responses, {"p3": {"choice": 3}})

        second = take(match, next_seat["takeToken"])
        self.assertEqual(second["view"]["observerRef"]["instanceId"], "p1")
        self.assertEqual(second["view"]["visibleRecords"], [])
        self.assertNotIn('"a8"', json.dumps(second, ensure_ascii=False))
        self.assertNotEqual(second["seatToken"], first["seatToken"])
        third_seat = self.submit_bid(match, second["seatToken"], 0)
        self.assertEqual((third_seat["screen"]["seatLabel"], third_seat["screen"]["progress"]), ("南", "2/3"))
        self.assertNotEqual(third_seat["screen"]["handoffId"], next_seat["screen"]["handoffId"])
        third = take(match, third_seat["takeToken"])
        self.assertEqual(third["view"]["observerRef"]["instanceId"], "p2")
        self.assertEqual(third["view"]["visibleRecords"], [])
        self.assert_token_rejected(require_seat, match, second["seatToken"], "seatToken")

    def test_live_response_window_overrides_the_previous_action_roster(self):
        def configure(doc):
            doc["initialSetup"]["responseRules"]["windows"][0]["mode"] = "all"

        match = self.create("c/response2/first.json", configure)
        first = take(match, match.take_token)
        self.assertEqual(first["view"]["observerRef"]["instanceId"], "甲")
        rt = match.runtime
        parent = match.cursor
        response_windows.start(rt, response_windows.rule(rt, "oldA"), parent.flow_id, parent.source_instance,
                               "opening-action", [])
        row = response_windows.pending(rt)
        match.cursor = waiting_cursor(rt, row["child"], parent.handoff_id)

        next_seat = after_submit(match, "甲")
        self.assertEqual((next_seat["screen"]["seatLabel"], next_seat["screen"]["progress"]), ("西", "0/2"))
        west = take(match, next_seat["takeToken"])
        self.assertEqual(west["view"]["observerRef"]["instanceId"], "乙")
        queue = SimpleNamespace(pending=[])
        session = SimpleNamespace(runtime=rt, port=SimpleNamespace(queue=queue, trace=[]), schedule=None)
        response_windows.command(session, "submit", {"windowId": row["windowId"], "player": "乙", "eventId": ""})
        east_handoff = after_submit(match, "乙")
        self.assertEqual((east_handoff["screen"]["seatLabel"], east_handoff["screen"]["progress"]), ("东", "1/2"))
        self.assertEqual(set(east_handoff), {"phase", "screen", "takeToken"})
        east = take(match, east_handoff["takeToken"])
        self.assertEqual(east["view"]["observerRef"]["instanceId"], "甲")
        self.assertNotEqual(east["seatToken"], first["seatToken"])
        self.assert_token_rejected(require_seat, match, first["seatToken"], "seatToken")
        self.assert_token_rejected(require_seat, match, west["seatToken"], "seatToken")
        self.assertEqual(east["view"]["visibleRecords"], [])
        action, = east["actions"]
        self.assertEqual(action["windowId"], row["windowId"])
        response_windows.command(session, "submit", {"windowId": row["windowId"], "player": "甲", "eventId": "stop"})
        outcome = response_windows.command(session, "resolve", {"windowId": row["windowId"]})
        self.assertIsNone(outcome["current"])
        self.assertEqual(outcome["history"][-1]["winner"], "甲")

    def test_same_seat_keeps_tokens_through_idle_and_ended_views(self):
        match = self.create("c/response2/first.json")
        initial_take = match.take_token
        initial_handoff = match.cursor.handoff_id
        active = take(match, initial_take)
        token = active["seatToken"]
        seat = require_seat(match, token)
        self.assertEqual(after_submit(match, seat.instanceId), {k: v for k, v in active.items() if k != "seatToken"})

        # Keep the submitted seat even if an idle or final cursor lists another seat first.
        rt = match.runtime
        rt.state = replace(rt.state, players=("乙", "甲"))
        match.cursor = replace(match.cursor, phase="idle", eligible_players=rt.state.players)
        self.assertEqual(designated_player(match), "甲")
        self.assertEqual(after_submit(match, seat.instanceId)["view"]["observerRef"]["instanceId"], "甲")
        rt.state = replace(rt.state, lifecycle="ended")
        match.cursor = waiting_cursor(rt, match.cursor.flow_id, initial_handoff)
        self.assertEqual(after_submit(match, seat.instanceId)["phase"], "result")
        self.assertEqual(require_seat(match, token), seat)
        self.assertEqual(match.cursor.handoff_id, initial_handoff)
        self.assertEqual(take(match, initial_take)["seatToken"], token)


if __name__ == "__main__":
    unittest.main()
