"""E02a 从已保存作者事件调用首次放入、洗牌和空间设定。"""
from __future__ import annotations

import random
import unittest

from region_event_session import RegionEventSessionManager
from rules_v1.model.identity import LocationRef, ObjectRef
from rules_v1.runtime.region_segment_execution import (
    RegionFlowControl, RegionMethodCall, execute_region_segments,
)


def _invocation(name, method, params):
    return {"id": name, "flowId": "main", "eventId": "ev",
            "receiverBinding": {"kind": "region", "instanceId": "D"},
            "methodBinding": {"methodId": method}, "parameters": params}


def _package(payment, result):
    return {
        "schemaVersion": "0.2.11", "semanticVersion": "0.2.11",
        "packageId": "region-methods", "revision": 0,
        "definitions": [
            {"kind": "player", "id": "alice"},
            {"kind": "region", "id": "D", "fields": ["members", "balances", "stocks"]},
            {"kind": "material", "id": "pawn-model", "body": {"materialKind": "pawn"}},
            {"kind": "material", "id": "board-model", "body": {
                "materialKind": "map", "map": {"locations": ["east", "west"]}}},
        ],
        "flows": [{"id": "main", "states": ["s1", "s2"]}],
        "events": [{"id": "ev", "flowId": "main", "priority": 0, "binding": {"state": "s1"},
                    "control": {"transition": "s2"},
                    "segments": {"paymentInvocationIds": [call["id"] for call in payment],
                                 "resultInvocationIds": [call["id"] for call in result]}}],
        "invocations": [*payment, *result],
        "initialSetup": {
            "materials": [
                *({"id": key, "definitionId": "pawn-model"} for key in ("a", "b", "c", "aside")),
                {"id": "board", "definitionId": "board-model"},
            ],
            "placements": [{"member": key, "region": "D"} for key in ("a", "aside", "b")],
        },
    }


def _open(test, payment, result):
    manager = RegionEventSessionManager()
    opened = manager.open({"package": _package(payment, result), "planSource": "author",
                           "entries": [{"eventId": "ev"}]})
    test.assertTrue(opened["ok"], opened)
    session_id = opened["sessionId"]
    runtime = manager.sessions[session_id].runtime
    runtime.rng = random.Random(42)
    return manager, session_id, runtime


class SavedRegionMethods(unittest.TestCase):
    def test_saved_result_inserts_then_shuffles_and_assigns_space(self):
        result = [
            _invocation("insert", "Z.INSERT", {"member": "c", "facing": "face_down"}),
            _invocation("shuffle", "Z.SHUFFLE", {"members": ["a", "b", "c"]}),
            _invocation("spatial", "Z.SPATIAL", {"spaceRef": {"mapId": "board", "locationId": "east"}}),
        ]
        manager, session_id, runtime = _open(self, [], result)
        expected_rng = random.Random(42)
        expected_members = ["a", "b", "c"]
        expected_rng.shuffle(expected_members)
        report = manager.command(session_id, "step1", "step", {})
        self.assertTrue(report["ok"], report)
        self.assertEqual(runtime.state.region("D").members,
                         (expected_members[0], "aside", *expected_members[1:]))
        self.assertEqual(runtime.state.placements["c"].facing, "face_down")
        self.assertEqual(runtime.state.position_stamp("c").membership_revision, 1)
        self.assertEqual(runtime.state.position_stamp("c").mapping_revision, 1)
        self.assertEqual(runtime.state.region("D").space_ref,
                         LocationRef(ObjectRef(runtime.state.match_id, "map", "board"), "east"))
        self.assertEqual(runtime.rng.getstate(), expected_rng.getstate())
        self.assertEqual(runtime.draw_records[-1]["order"], expected_members)
        self.assertEqual(runtime.draw_records[-1]["invocationId"], "shuffle")
        replayed = manager.command(session_id, "step1", "step", {})
        self.assertTrue(replayed["ok"], replayed)
        self.assertEqual(len(runtime.draw_records), 1)

    def test_failed_result_shuffle_restores_cursor_but_keeps_paid_shuffle(self):
        payment = [_invocation("paid", "Z.SHUFFLE", {"members": ["a", "b", "aside"]})]
        result = [
            _invocation("unpaid", "Z.SHUFFLE", {"members": ["a", "b", "aside"]}),
            _invocation("bad_space", "Z.SPATIAL", {"spaceRef": {"mapId": "board", "locationId": "wrong"}}),
        ]
        manager, session_id, runtime = _open(self, payment, result)
        expected_order = ["a", "b", "aside"]
        expected_rng = random.Random(42)
        expected_rng.shuffle(expected_order)
        report = manager.command(session_id, "step2", "step", {})
        self.assertTrue(report["ok"], report)
        self.assertEqual([row["segment"] for row in report["regionCommitRecords"]], ["payment"])
        self.assertEqual(runtime.state.region("D").members, tuple(expected_order))
        self.assertEqual(runtime.rng.getstate(), expected_rng.getstate())
        self.assertEqual([record["invocationId"] for record in runtime.draw_records], ["paid"])
        self.assertIsNone(runtime.state.region("D").space_ref)

    def test_failed_payment_or_flow_control_changes_neither_rng_nor_order(self):
        _, _, runtime = _open(self, [], [
            _invocation("valid", "Z.SHUFFLE", {"members": ["a", "b", "aside"]})])
        state, rng_state = runtime.state, runtime.rng.getstate()
        call = RegionMethodCall("Z.SHUFFLE", "D", {"members": ["a", "b", "aside"]})
        bad = RegionMethodCall("Z.INSERT", "D", {"member": "pawn-model", "facing": "face_up"})
        report = execute_region_segments(runtime, [call, bad], [])
        self.assertEqual(report.status, "payment_error")
        self.assertIs(runtime.state, state)
        self.assertEqual(runtime.rng.getstate(), rng_state)
        control = RegionFlowControl("main", "wrong-source", "s2")
        report = execute_region_segments(runtime, [], [call], result_control=control)
        self.assertEqual(report.status, "result_error")
        self.assertIs(runtime.state, state)
        self.assertEqual(runtime.rng.getstate(), rng_state)
        self.assertEqual(runtime.draw_records, [])

    def test_explicit_null_clears_spatial_reference_missing_key_rejects(self):
        _, _, runtime = _open(self, [], [
            _invocation("valid", "Z.SHUFFLE", {"members": ["a", "b", "aside"]})])
        map_ref = {"mapId": "board", "locationId": "west"}
        attach = RegionMethodCall("Z.SPATIAL", "D", {"spaceRef": map_ref})
        self.assertTrue(execute_region_segments(runtime, [attach], []).paymentCommitted)
        missing = RegionMethodCall("Z.SPATIAL", "D", {})
        self.assertEqual(execute_region_segments(runtime, [], [missing]).status, "result_error")
        self.assertEqual(runtime.state.region("D").space_ref.locationId, "west")
        clear = RegionMethodCall("Z.SPATIAL", "D", {"spaceRef": None})
        self.assertTrue(execute_region_segments(runtime, [], [clear]).resultCommitted)
        self.assertIsNone(runtime.state.region("D").space_ref)
        self.assertEqual(runtime.state.region("D").mapping_revision, 2)


if __name__ == "__main__":
    unittest.main()
