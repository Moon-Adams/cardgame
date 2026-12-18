"""Formal location and subscription dispatch through the released LG1 runtime."""
from contextlib import closing
from copy import deepcopy
import json
from pathlib import Path
import unittest

from rules_v1.application.player_schedule import settle_pending
from rules_v1.application.player_service import PlayerService
from rules_v1.domain.errors import BusinessFailure
from rules_v1.model.identity import ObjectRef
from rules_v1.runtime import board_movement, response_windows
from rules_v1.runtime.match_runtime import InvocationRequest
from rules_v1.runtime.region_commit import _decode, _encode
from rules_v1.runtime.store import SQLiteStore


_LG1 = Path(__file__).resolve().parents[3] / "reports/codex/initial-demo/lg1"


def _create(raw):
    with closing(SQLiteStore()) as store:
        return PlayerService(store).create(raw).runtime


def _walk_package():
    return (_LG1 / "exports/G02.json").read_bytes()


def _invoke(runtime, player, name):
    seat = ObjectRef(runtime.state.match_id, "player", player)
    action = next(row for row in runtime.project(seat).availableInvocations if row["invocationSpecId"] == name)
    request = InvocationRequest(
        requestId=f"test-{runtime.revision}", matchId=runtime.state.match_id, playerId=player,
        invocationSpecId=name, **action["context"],
    )
    reply = runtime.submit_invocation(request)
    if reply.status != "accepted":
        raise AssertionError(reply)


class FormalScheduleTests(unittest.TestCase):
    def test_location_and_derived_subscriber_each_commit_once_and_leave_next_step(self):
        runtime = _create(_walk_package())
        _invoke(runtime, "p1", "throw")
        self.assertEqual(runtime.state.placements["blue"].region_id, "middle")
        self.assertEqual(runtime.state.movement_data["active"]["blue"]["phase"], "waiting")
        self.assertEqual([row.eventId for row in runtime.region_records], ["move"])

        settle_pending(runtime)
        walk = runtime.state.movement_data["active"]["blue"]
        self.assertEqual((walk["phase"], walk["index"], walk["work"]), ("ready", 1, []))
        self.assertEqual(runtime.state.region("middle").balances["credit"], 2)
        move, arrive, respond = runtime.region_records
        self.assertEqual([row.eventId for row in (move, arrive, respond)], ["move", "arrive", "respond"])
        self.assertEqual({row.segment for row in (move, arrive, respond)}, {"result"})
        self.assertIn(respond.itemId, walk["settled"])
        schedule = runtime.responses["formalSchedule"]
        self.assertEqual(schedule["registeredKeys"], {(arrive.id, "respond", arrive.sourceInstance)})
        decision, = schedule["arbitrations"].values()
        self.assertEqual(decision["items"][0]["status"], "picked")
        self.assertEqual(decision["items"][0]["key"]["recordId"], arrive.id)
        self.assertNotIn("formalPending", runtime.responses)

        revision, records, rng = runtime.revision, runtime.region_records, runtime.rng.getstate()
        runtime.responses = _decode(_encode(runtime.responses))
        settle_pending(runtime)
        self.assertEqual((runtime.revision, runtime.region_records, runtime.rng.getstate()),
                         (revision, records, rng))

        runtime.state = board_movement.advance_piece(runtime, "blue")
        settle_pending(runtime)
        self.assertEqual(runtime.state.placements["blue"].region_id, "finish")
        self.assertEqual(runtime.state.movement_data["active"]["blue"]["phase"], "complete")
        self.assertEqual(runtime.state.region("middle").balances["credit"], 2)
        self.assertEqual(runtime.region_records, records)

    def test_frozen_subscriber_at_zero_quota_cannot_place_work_or_debit_credit(self):
        document = json.loads(_walk_package())
        event = next(row for row in document["events"] if row["id"] == "respond")
        event["quota"] = {"max": 0, "period": "match"}
        runtime = _create(json.dumps(document).encode())
        _invoke(runtime, "p1", "throw")
        settle_pending(runtime)
        self.assertEqual([row.eventId for row in runtime.region_records], ["move", "arrive"])
        self.assertEqual(runtime.state.region("middle").balances["credit"], 3)
        self.assertEqual(runtime.state.movement_data["active"]["blue"]["phase"], "ready")
        schedule = runtime.responses["formalSchedule"]
        decision, = schedule["arbitrations"].values()
        self.assertEqual(decision["queueOrder"], [])
        self.assertEqual(schedule["quotaUsed"], {})
        revision = runtime.revision
        settle_pending(runtime)
        self.assertEqual(runtime.revision, revision)
        self.assertEqual(len(schedule["arbitrations"]), 1)

    def test_spent_match_quota_survives_codec_reopen_and_a_new_source_record(self):
        document = json.loads(_walk_package())
        event = next(row for row in document["events"] if row["id"] == "respond")
        event["quota"] = {"max": 1, "period": "match"}
        runtime = _create(json.dumps(document).encode())
        _invoke(runtime, "p1", "throw")
        settle_pending(runtime)
        self.assertEqual(runtime.state.region("middle").balances["credit"], 2)

        runtime.responses = _decode(_encode(runtime.responses))
        _invoke(runtime, "p1", "charge")
        settle_pending(runtime)
        self.assertEqual(runtime.state.region("middle").balances["credit"], 5)
        self.assertEqual([row.eventId for row in runtime.region_records],
                         ["move", "arrive", "respond", "arrive"])
        schedule = runtime.responses["formalSchedule"]
        self.assertEqual(schedule["quotaUsed"], {("respond", "match", runtime.state.match_id, ""): 1})
        self.assertEqual(len(schedule["registeredKeys"]), 2)

    def test_existing_response_is_a_wait_boundary_for_derived_dispatch(self):
        runtime = _create((_LG1 / "c/response2/first.json").read_bytes())
        rule = response_windows.rule(runtime, "oldA")
        response_windows.start(runtime, rule, "S", runtime.flow_instance("S"), "waiting-response", [])
        same = (deepcopy(runtime.responses), runtime.rng.getstate(), runtime.revision, runtime.state)
        settle_pending(runtime)
        self.assertEqual((runtime.responses, runtime.rng.getstate(), runtime.revision, runtime.state), same)

    def test_no_subscription_does_not_install_scheduler_state_or_use_randomness(self):
        runtime = _create((_LG1 / "exports/ordinary.json").read_bytes())
        actor, = runtime.state.players
        _invoke(runtime, actor, "playCard")
        same = (runtime.state, runtime.revision, runtime.region_records, runtime.rng.getstate(),
                deepcopy(runtime.responses))
        settle_pending(runtime)
        self.assertEqual((runtime.state, runtime.revision, runtime.region_records, runtime.rng.getstate(),
                          runtime.responses), same)

    def test_budget_boundary_does_not_register_or_charge_the_next_candidate(self):
        document = json.loads(_walk_package())
        document["autoChainStepLimit"] = 1
        runtime = _create(json.dumps(document).encode())
        _invoke(runtime, "p1", "throw")
        with self.assertRaisesRegex(BusinessFailure, "自动推进上限"):
            settle_pending(runtime)
        self.assertEqual([row.eventId for row in runtime.region_records], ["move", "arrive"])
        self.assertEqual(runtime.state.region("middle").balances["credit"], 3)
        schedule = runtime.responses["formalSchedule"]
        self.assertEqual(schedule["registeredKeys"], set())
        self.assertEqual(schedule["quotaUsed"], {})
        self.assertEqual(schedule["state"].phase, "budget_pause")
        revision = runtime.revision
        with self.assertRaisesRegex(BusinessFailure, "自动推进上限"):
            settle_pending(runtime)
        self.assertEqual(runtime.revision, revision)


if __name__ == "__main__":
    unittest.main()
