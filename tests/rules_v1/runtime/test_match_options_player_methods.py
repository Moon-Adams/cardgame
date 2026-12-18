"""E02a 保存段中的调席和参与状态。"""
from __future__ import annotations

from dataclasses import replace
import unittest

from region_event_session import RegionEventSessionManager
from rules_v1.domain.errors import BusinessFailure
from rules_v1.runtime.region_method_plan import plan_player_state_method
from rules_v1.runtime.region_segment_execution import RegionMethodCall, execute_region_segments
from rules_v1.runtime.store import SQLiteStore


def _invocation(key, method, receiver_kind, receiver, params):
    return {"id": key, "flowId": "main", "eventId": "ev",
            "receiverBinding": {"kind": receiver_kind, "instanceId": receiver},
            "methodBinding": {"methodId": method}, "parameters": params}


def _package(result=None):
    calls = [
        _invocation("swap", "M.SEAT", "match", "$match",
                    {"assignments": {"east-player": "west", "west-player": "east"}}),
        _invocation("leave", "P.PARTICIPATE", "player", "east-player", {"participation": "left"}),
    ] if result is None else result
    return {
        "schemaVersion": "0.2.11", "semanticVersion": "0.2.11",
        "packageId": "player-state", "revision": 0,
        "definitions": [{"kind": "player", "id": identity}
                        for identity in ("east-player", "west-player")],
        "flows": [{"id": "main", "states": ["s1", "s2"]}],
        "events": [{"id": "ev", "flowId": "main", "priority": 0, "binding": {"state": "s1"},
                    "control": {"transition": "s2"},
                    "segments": {"paymentInvocationIds": [],
                                 "resultInvocationIds": [call["id"] for call in calls]}}],
        "invocations": calls,
        "initialSetup": {"tableSetup": {"version": "table-setup/1", "relations": [],
                                       "seats": {"east-player": "east", "west-player": "west"}}},
    }


def _open(manager, result=None):
    return manager.open({"package": _package(result), "planSource": "author",
                         "entries": [{"eventId": "ev"}]})


class SavedPlayerMethods(unittest.TestCase):
    def test_saved_seat_swap_and_participation_change_keep_same_player_id(self):
        manager = RegionEventSessionManager()
        opened = _open(manager)
        self.assertTrue(opened["ok"], opened)
        session_id = opened["sessionId"]
        runtime = manager.sessions[session_id].runtime
        self.assertEqual(runtime.state.participating_players, ("east-player", "west-player"))
        command = manager.command(session_id, "swap-and-leave", "step", {})
        self.assertTrue(command["ok"], command)
        state = runtime.state
        self.assertEqual(state.seat_players, {"east": "west-player", "west": "east-player"})
        self.assertEqual(state.participation, {"east-player": "left"})
        self.assertEqual(state.players, ("east-player", "west-player"))
        self.assertEqual(state.participating_players, ("west-player",))
        self.assertEqual(runtime.flow_states["main"], "s2")
        revision = runtime.revision
        manager.command(session_id, "swap-and-leave", "step", {})
        self.assertEqual(runtime.revision, revision)

    def test_bad_assignments_cannot_publish_and_failed_result_keeps_paid_participation(self):
        manager = RegionEventSessionManager()
        opened = _open(manager)
        self.assertTrue(opened["ok"], opened)
        runtime = manager.sessions[opened["sessionId"]].runtime
        old_seats = dict(runtime.state.seats)
        ready = RegionMethodCall("P.PARTICIPATE", "east-player", {"participation": "ready"})
        bad = RegionMethodCall("M.SEAT", "$match", {"assignments": {"east-player": "west"}})
        result = execute_region_segments(runtime, [ready], [bad])
        self.assertEqual(result.status, "result_error")
        self.assertEqual(runtime.state.seats, old_seats)
        self.assertEqual(runtime.state.participation_of("east-player"), "ready")
        self.assertEqual(runtime.flow_states["main"], "s1")
        fact = next(item for item in result.facts if item["kind"] == "player_participation_changed")
        self.assertEqual((fact["beforeParticipation"], fact["afterParticipation"]), ("playing", "ready"))

    def test_participation_is_persisted_with_player_and_seat(self):
        manager = RegionEventSessionManager()
        opened = _open(manager)
        self.assertTrue(opened["ok"], opened)
        session_id = opened["sessionId"]
        manager.command(session_id, "save-player-change", "step", {})
        runtime = manager.sessions[session_id].runtime
        store = SQLiteStore()
        try:
            self.assertTrue(store.commit(runtime.state.match_id, runtime.revision, runtime.state))
            snapshot = store.load_snapshot(runtime.state.match_id)
            self.assertEqual(snapshot["seats"], {"east-player": "west", "west-player": "east"})
            self.assertEqual(snapshot["participation"], {"east-player": "left"})
            self.assertEqual(snapshot["players"], ["east-player", "west-player"])
        finally:
            store.conn.close()

    def test_invalid_participation_is_a_compile_error(self):
        invalid = _invocation("bad", "P.PARTICIPATE", "player", "east-player",
                              {"participation": "pending"})
        result = _open(RegionEventSessionManager(), [invalid])
        self.assertFalse(result["ok"], result)
        self.assertEqual(result["stage"], "compile")
        self.assertIn("parameters.participation", str(result["diagnostics"]))

    def test_phase_and_identity_must_match_live_receiver(self):
        manager = RegionEventSessionManager()
        opened = _open(manager)
        self.assertTrue(opened["ok"], opened)
        runtime = manager.sessions[opened["sessionId"]].runtime
        for state, method, receiver, params in [
            (replace(runtime.state, lifecycle="ended"), "P.PARTICIPATE", "east-player",
             {"participation": "playing"}),
            (runtime.state, "M.SEAT", "other-match", {"assignments": {}}),
            (runtime.state, "P.PARTICIPATE", "unknown", {"participation": "left"}),
        ]:
            with self.subTest(method=method, receiver=receiver), self.assertRaises(BusinessFailure):
                plan_player_state_method(state, method, receiver, params)


if __name__ == "__main__":
    unittest.main()
