"""P05 candidate execution through real LG1 requests, segments and input rounds."""
from contextlib import closing
import json
from pathlib import Path
import unittest

from rules_v1.application.player_actions import resolve_action
from rules_v1.application.player_execution import PlayerExecutionError, execute_action
from rules_v1.application.player_projection import project_seat
from rules_v1.application.player_service import PlayerService, PlayerServiceError
from rules_v1.model.identity import ObjectRef
from rules_v1.runtime.region_commit import _decode, _encode
from rules_v1.runtime.store import SQLiteStore


_LG1 = Path(__file__).resolve().parents[3] / "reports/codex/initial-demo/lg1"
_EXPORTS = _LG1 / "exports"
_RESPONSE = _LG1 / "c/response2/first.json"


def _start(name):
    return _new((_EXPORTS / f"{name}.json").read_bytes())


def _new(raw):
    with closing(SQLiteStore()) as store:
        return PlayerService(store).create(raw)


def _encode_document(document):
    return json.dumps(document, ensure_ascii=False).encode("utf-8")


def _action_for(match, player=None):
    seat = ObjectRef(match.match_id, "player", player or match.cursor.eligible_players[0])
    action, = project_seat(match, seat)["actions"]
    internal = resolve_action(match, seat, action["actionId"], action["windowId"])
    if internal is None:
        raise AssertionError(action)
    return seat, internal


def _submit(match, request_id, arguments, player=None):
    seat, action = _action_for(match, player)
    execute_action(match, seat, action, arguments, request_id)


class PlayerExecutionTests(unittest.TestCase):
    def test_ordinary_and_expanded_invocations_move_real_card_and_advance_source(self):
        for package, facing in (("ordinary", "face_up"), ("action", "face_down")):
            with self.subTest(package=package):
                match = _start(package)
                seat, action = _action_for(match)
                runtime = match.runtime
                before = match.cursor
                execute_action(match, seat, action, {}, "player-move")
                self.assertEqual(runtime.state.placements["C9"].region_id, "D")
                self.assertEqual(runtime.state.placements["C9"].facing, facing)
                self.assertEqual((match.cursor.phase, match.cursor.state_id), ("idle", "S_done"))
                self.assertNotEqual(before.source_instance, match.cursor.source_instance)
                result, = runtime.region_records
                self.assertEqual((result.eventId, result.segment, result.actor_id), ("play", "result", seat.instanceId))
                self.assertEqual(runtime.submission_results["player-move"].status, "accepted")
                self.assertEqual(runtime.receipts["player-move"].executionRef, "exec-player-move")
                version = runtime.revision
                with self.assertRaisesRegex(PlayerServiceError, "STALE_VIEW"):
                    execute_action(match, seat, action, {}, "second-click")
                self.assertEqual(runtime.revision, version)
                self.assertEqual(len(runtime.region_records), 1)

    def test_g03_partial_bids_do_not_lock_then_actual_result_uses_three_inputs(self):
        match = _start("G03")
        runtime = match.runtime
        original_round = runtime.input_round.round_id
        for index, player in enumerate(("p1", "p2"), 1):
            _submit(match, f"bid-{index}", {"choice": index}, player)
            self.assertEqual(match.cursor.window_id, original_round)
            self.assertEqual(match.cursor.eligible_players, ("p1", "p2", "p3"))
            self.assertFalse(runtime.input_round.locked)
            self.assertEqual(len(runtime.input_round.responses), index)
            self.assertFalse(runtime.state.compare_history)
            self.assertEqual(runtime.reply_snapshots[f"bid-{index}"].complete, False)
        _submit(match, "bid-3", {"choice": 3}, "p3")
        bid, = runtime.state.compare_history
        self.assertEqual((bid["bid"], bid["solo"]), (3, "p3"))
        self.assertEqual(bid["bids"], {"p1": 1, "p2": 2, "p3": 3})
        self.assertEqual((match.cursor.phase, match.cursor.state_id), ("input", "lead"))
        self.assertNotEqual(match.cursor.window_id, original_round)
        commitment, = runtime.region_records
        self.assertEqual((commitment.eventId, commitment.segment), ("bidResult", "result"))

    def test_invalid_bid_keeps_the_original_wait_and_no_submission(self):
        match = _start("G03")
        initial = match.runtime.revision
        for value in (-1, 4, True, 2.5):
            with self.subTest(value=value), self.assertRaisesRegex(PlayerServiceError, "INVALID_ARGUMENTS"):
                _submit(match, "bad", {"choice": value}, "p1")
        self.assertEqual(match.runtime.revision, initial)
        self.assertEqual(match.runtime.input_round.responses, {})
        self.assertEqual(match.runtime.reply_snapshots, {})

    def test_g04_wild_color_is_real_and_wrong_target_or_extra_field_is_rejected(self):
        for color in ("red", "blue"):
            with self.subTest(color=color):
                match = _start("G04")
                runtime = match.runtime
                seat, action = _action_for(match, "A")
                for args in ({"cardId": "bad"}, {"cardId": "anyFour"},
                             {"cardId": "redTwo", "newColor": color},
                             {"cardId": {"kind": "object", "ref": {
                                 "matchId": "foreign", "instanceId": "anyFour", "kind": "card"}},
                              "newColor": color}):
                    with self.assertRaisesRegex(PlayerServiceError, "INVALID_ARGUMENTS"):
                        execute_action(match, seat, action, args, "bad")
                self.assertEqual(runtime.input_round.responses, {})
                execute_action(match, seat, action, {"cardId": "anyFour", "newColor": color}, "choose-wild")
                played, = runtime.state.penalty_history
                self.assertEqual((played["cardId"], played["color"]), ("anyFour", color))
                self.assertEqual(runtime.state.placements["anyFour"].region_id, "discard")
                self.assertEqual(match.cursor.state_id, "CTurn")
                self.assertEqual(runtime.region_records[0].eventId, "playA")

    def test_g06_observer_request_records_only_the_chosen_private_action(self):
        match = _start("G06")
        runtime = match.runtime
        seat, action = _action_for(match)
        self.assertEqual(action.kind, "observer-input")
        legal = next(option for option in action.fields[0]["options"] if option["value"] > 0)
        execute_action(match, seat, action, {"seat": legal}, "look-private")
        self.assertEqual(match.cursor.state_id, "day")
        records = runtime.state.role_data["records"]
        self.assertTrue(any(row["player"] == seat.instanceId for row in records))
        first, second = runtime.region_records
        self.assertEqual((first.eventId, second.eventId), ("assign", "inspect"))
        self.assertEqual(runtime.observer_state["receipts"]["player:" + seat.instanceId]["look-private"]["reply"]
                         ["status"], "accepted")

    def test_exact_saved_response_item_resumes_before_any_payment(self):
        doc = json.loads(_RESPONSE.read_bytes())
        doc["initialSetup"]["responseRules"]["windows"][0].update(eventId="play", timing="before")
        match = _new(_encode_document(doc))
        runtime = match.runtime
        _submit(match, "start-response", {})
        self.assertEqual((match.cursor.phase, match.cursor.state_id), ("response", "respond"))
        self.assertEqual(runtime.state.region("wallet").balances["coin"], 5)
        self.assertFalse(runtime.region_records)
        pending, = runtime.responses["formalPending"]
        self.assertEqual(pending.instance_id, "submit-start-response")
        runtime.responses = _decode(_encode(runtime.responses))
        _submit(match, "answer-response", {"eventId": "stop"}, "乙")
        self.assertEqual((match.cursor.phase, match.cursor.state_id), ("idle", "S_done"))
        self.assertEqual(runtime.state.region("wallet").balances["coin"], 3)
        self.assertEqual(runtime.state.region("bank").balances["blocks"], 1)
        self.assertEqual(runtime.state.placements["C9"].region_id, "D")
        self.assertNotIn("formalPending", runtime.responses)
        self.assertEqual([(row.eventId, row.segment) for row in runtime.region_records],
                         [("stop", "result"), ("play", "payment"), ("play", "result"),
                          ("oldA", "result"), ("oldB", "result")])

    def test_result_failure_preserves_payment_and_the_failed_window_cannot_charge_again(self):
        doc = json.loads(_RESPONSE.read_bytes())
        destination = next(row for row in doc["definitions"] if row["id"] == "D")
        destination["body"]["capacities"]["members"] = 0
        match = _new(_encode_document(doc))
        runtime = match.runtime
        original_rng = runtime.rng.getstate()
        with self.assertRaises(PlayerExecutionError) as received:
            _submit(match, "paid-failed", {})
        self.assertTrue(received.exception.commit_required)
        self.assertEqual(received.exception.receipt_ref, "exec-paid-failed")
        self.assertEqual(runtime.state.region("wallet").balances["coin"], 3)
        self.assertEqual(runtime.state.placements["C9"].region_id, "H")
        self.assertEqual(runtime.rng.getstate(), original_rng)
        self.assertEqual([(row.eventId, row.segment) for row in runtime.region_records], [("play", "payment")])
        self.assertEqual(runtime.submission_results["paid-failed"].status, "rejected")
        self.assertEqual(runtime.responses["formalFailure"]["requestId"], "paid-failed")
        self.assertEqual(match.cursor.phase, "idle")
        player = ObjectRef(match.match_id, "player", "甲")
        self.assertEqual(project_seat(match, player)["actions"], [])


if __name__ == "__main__":
    unittest.main()
