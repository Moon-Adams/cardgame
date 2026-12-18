"""E02a 归属与控制写入只作用于实际已声明的区域及物料。"""
from __future__ import annotations

import unittest

from region_event_session import RegionEventSessionManager
from rules_v1.runtime.region_segment_execution import RegionMethodCall, execute_region_segments
from rules_v1.runtime.store import SQLiteStore


def _reference(kind, identifier):
    return {"kind": kind, "instanceId": identifier}


def _call(identifier, method_id, kind, receiver, **params):
    return {
        "id": identifier, "flowId": "main", "eventId": "ev",
        "receiverBinding": _reference(kind, receiver),
        "methodBinding": {"methodId": method_id}, "parameters": {
            "target": _reference(kind, receiver), **params},
    }


def _package(*, opt_in=True, calls=None):
    if calls is None:
        calls = [
            _call("give", "O.OWNER", "material", "pawn", owner="bob"),
            _call("control", "O.CONTROL", "material", "pawn", controllers=["alice", "bob"]),
            _call("release", "O.OWNER", "region", "R", owner=None),
            _call("withdraw", "O.CONTROL", "region", "R", controllers=[]),
        ]
    setup = {
        "materials": [{"id": "pawn", "definitionId": "token"}],
        "placements": [{"member": "pawn", "region": "R"}],
        "tableSetup": {"version": "table-setup/1", "seats": {}, "relations": [
            {"kind": "material", "id": "pawn", "owner": "alice", "controllers": ["alice"]},
            {"kind": "region", "id": "R", "owner": "alice", "controllers": ["bob"]},
        ]},
    }
    if opt_in:
        setup["relationActions"] = {"version": "relation-actions/1"}
    return {
        "schemaVersion": "0.2.11", "semanticVersion": "0.2.11",
        "packageId": "relation-methods", "revision": 0,
        "definitions": [
            {"kind": "player", "id": "alice"}, {"kind": "player", "id": "bob"},
            {"kind": "region", "id": "R"}, {"kind": "region", "id": "other"},
            {"kind": "material", "id": "token", "body": {"materialKind": "pawn"}},
        ],
        "flows": [{"id": "main", "states": ["s1", "s2"]}],
        "events": [{"id": "ev", "flowId": "main", "priority": 0, "binding": {"state": "s1"},
                    "control": {"transition": "s2"}, "segments": {"paymentInvocationIds": [],
                                 "resultInvocationIds": [candidate["id"] for candidate in calls]}}],
        "invocations": calls,
        "initialSetup": setup,
    }


def _open(manager, **overrides):
    return manager.open({"package": _package(**overrides), "planSource": "author",
                         "entries": [{"eventId": "ev"}]})


class SavedRelationMethods(unittest.TestCase):
    def test_saved_event_writes_owner_and_control_independently_and_persists(self):
        manager = RegionEventSessionManager()
        opened = _open(manager)
        self.assertTrue(opened["ok"], opened)
        session_id = opened["sessionId"]
        runtime = manager.sessions[session_id].runtime
        result = manager.command(session_id, "apply", "step", {})
        self.assertTrue(result["ok"], result)
        state = runtime.state
        self.assertEqual(state.owners, {("material", "pawn"): "bob", ("region", "R"): None})
        self.assertEqual(state.controllers,
                         {("material", "pawn"): ("alice", "bob"), ("region", "R"): ()})
        self.assertEqual(state.member_index(), {"pawn": "R"})
        before_revision = runtime.revision
        manager.command(session_id, "apply", "step", {})
        self.assertEqual(runtime.revision, before_revision)
        store = SQLiteStore()
        try:
            self.assertTrue(store.save_snapshot(state.match_id, runtime.revision, state))
            snapshot = store.load_snapshot(state.match_id)
            self.assertTrue(snapshot["relation_actions"])
            self.assertEqual(snapshot["owners"], state.owners)
            self.assertEqual(snapshot["controllers"], state.controllers)
        finally:
            store.conn.close()

    def test_opt_in_and_explicit_relation_are_compile_boundaries(self):
        manager = RegionEventSessionManager()
        result = _open(manager, opt_in=False)
        self.assertFalse(result["ok"], result)
        self.assertEqual(result["stage"], "compile")
        undeclared = _call("undeclared", "O.OWNER", "region", "other", owner="bob")
        result = _open(manager, calls=[undeclared])
        self.assertFalse(result["ok"], result)
        self.assertEqual(result["stage"], "compile")

    def test_failed_result_cannot_change_target_and_keeps_paid_owner(self):
        manager = RegionEventSessionManager()
        opened = _open(manager)
        self.assertTrue(opened["ok"], opened)
        runtime = manager.sessions[opened["sessionId"]].runtime
        pay = RegionMethodCall("O.OWNER", "pawn",
                               {"target": _reference("material", "pawn"), "owner": "bob"},
                               receiver_kind="material")
        bad = RegionMethodCall("O.CONTROL", "R",
                               {"target": _reference("material", "pawn"), "controllers": []},
                               receiver_kind="region")
        result = execute_region_segments(runtime, [pay], [bad])
        self.assertEqual(result.status, "result_error")
        self.assertEqual(runtime.state.owners[("material", "pawn")], "bob")
        self.assertEqual(runtime.state.controllers[("material", "pawn")], ("alice",))
        self.assertEqual(runtime.state.controllers[("region", "R")], ("bob",))
        fact = next(item for item in result.facts if item["kind"] == "object_owner_changed")
        self.assertEqual(fact["before"], "alice")
        self.assertEqual(fact["after"], "bob")


if __name__ == "__main__":
    unittest.main()
