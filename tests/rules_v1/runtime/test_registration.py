"""E02a 动态运行登记、编号提交和已处置区域移除。"""
from __future__ import annotations

from dataclasses import replace
import unittest

from region_event_session import RegionEventSessionManager
from rules_v1.domain.errors import BusinessFailure
from rules_v1.runtime.init import card_field
from rules_v1.runtime.region_method_plan import plan_region_method
from rules_v1.runtime.region_segment_execution import RegionMethodCall, execute_region_segments
from rules_v1.runtime.store import SQLiteStore


def _invocation(key, method, params, *, region=None):
    return {
        "id": key, "flowId": "main", "eventId": "ev",
        "receiverBinding": {"kind": "match", "instanceId": "$match"} if region is None
        else {"kind": "region", "instanceId": region},
        "methodBinding": {"methodId": method}, "parameters": params,
    }


def _setup(payment, result, *, opt_in=True):
    initial = {
        "tableSetup": {"version": "table-setup/1", "seats": {}, "relations": [
            {"kind": "region", "id": "gone", "owner": None, "controllers": []}]},
        "matchOptions": {"version": "match-options/1", "regions": {
            "R": {"ordered": True, "memberKinds": ["pawn", "card"]},
            "full": {"memberKinds": ["card"]},
        }},
    }
    if opt_in:
        initial["regionRemoval"] = {"version": "region-removal/1"}
    return {
        "schemaVersion": "0.2.11", "semanticVersion": "0.2.11",
        "packageId": "registrations", "revision": 0,
        "definitions": [
            {"kind": "player", "id": "alice"},
            {"kind": "region", "id": "runtime-1"},
            {"kind": "region", "id": "gone"},
            {"kind": "region", "id": "R", "body": {"capacities": {"members": 3}}},
            {"kind": "region", "id": "full", "body": {"capacities": {"members": 0}}},
            {"kind": "material", "id": "pawn-type", "body": {"materialKind": "pawn"}},
            {"kind": "material", "id": "card-type", "body": {
                "materialKind": "card",
                "cardAttributes": {"rank": {"type": "integer", "default": 3},
                                   "fixed": {"type": "integer", "source": "fixed", "default": 1}},
                "appearance": {"version": "1.0.0", "forms": [
                    {"formId": "plain", "faces": [{"faceId": "front", "style": {"text": "plain"}}]}]},
                "cardForms": {"initial": "plain", "transitions": []},
            }},
        ],
        "flows": [{"id": "main", "states": ["s1", "s2"]}],
        "events": [{"id": "ev", "flowId": "main", "priority": 0, "binding": {"state": "s1"},
                    "control": {"transition": "s2"},
                    "segments": {"paymentInvocationIds": [call["id"] for call in payment],
                                 "resultInvocationIds": [call["id"] for call in result]}}],
        "invocations": [*payment, *result],
        "initialSetup": initial,
    }


def _open(test, payment, result, **overrides):
    manager = RegionEventSessionManager()
    opened = manager.open({"package": _setup(payment, result, **overrides), "planSource": "author",
                           "entries": [{"eventId": "ev"}]})
    test.assertTrue(opened["ok"], opened)
    session_id = opened["sessionId"]
    return manager, session_id, manager.sessions[session_id].runtime


class SavedRegistrationTests(unittest.TestCase):
    def test_dynamic_defaults_placement_and_capacity_propagation(self):
        manager, session, runtime = _open(self, [], [
            _invocation("region", "M.CREATE_Z", {"definitionId": "R", "capacities": {"members": 1}}),
            _invocation("pawn", "M.CREATE_T", {"definitionId": "pawn-type", "regionId": None}),
            _invocation("card", "M.CREATE_T", {"definitionId": "card-type", "regionId": "R"}),
        ])
        answer = manager.command(session, "create", "step", {})
        self.assertTrue(answer["ok"], answer)
        state = runtime.state
        region = state.region("runtime-2")
        self.assertEqual((region.definition_id, region.capacities, region.ordered),
                         ("R", {"members": 1}, True))
        self.assertEqual(region.policy.member_kinds, ("pawn", "card"))
        self.assertEqual(state.region("R").capacities, {"members": 3})
        self.assertEqual(state.material_instances, {"runtime-3": "pawn-type", "runtime-4": "card-type"})
        self.assertEqual(state.member_kinds, {"runtime-3": "pawn", "runtime-4": "card"})
        self.assertIsNone(state.position_stamp("runtime-3").region_id)
        self.assertEqual(state.region("R").members, ("runtime-4",))
        self.assertEqual(state.cardValues["runtime-4"], {"rank": 3, "fixed": 1})
        self.assertEqual(state.cardForms["runtime-4"], "plain")
        index = runtime.compiled.cardIndex
        self.assertEqual(card_field(state, "runtime-4", "fixed", index["definitions"], index), 1)
        revision = runtime.revision
        manager.command(session, "create", "step", {})
        self.assertEqual(runtime.revision, revision)
        self.assertEqual(runtime.state.next_instance_number, 5)
        inserted = execute_region_segments(runtime, [], [
            RegionMethodCall("Z.INSERT", "runtime-2", {"member": "runtime-3", "facing": "face_up"})])
        self.assertTrue(inserted.resultCommitted, inserted)
        self.assertEqual(runtime.state.region("runtime-2").members, ("runtime-3",))

    def test_failed_result_keeps_paid_creation_and_reuses_unpublished_number(self):
        manager, session, runtime = _open(self, [
            _invocation("purchase", "M.CREATE_T", {"definitionId": "pawn-type", "regionId": None}),
        ], [
            _invocation("extra", "M.CREATE_Z", {"definitionId": "R", "capacities": {}}),
            _invocation("overflow", "M.CREATE_T", {"definitionId": "card-type", "regionId": "full"}),
        ])
        answer = manager.command(session, "failed-result", "step", {})
        self.assertTrue(answer["ok"], answer)
        self.assertEqual([row["segment"] for row in answer["regionCommitRecords"]], ["payment"])
        self.assertEqual(runtime.state.material_instances, {"runtime-2": "pawn-type"})
        self.assertNotIn("runtime-3", runtime.state.regions)
        self.assertEqual(runtime.state.next_instance_number, 3)
        call = RegionMethodCall("M.CREATE_Z", "$match", {"definitionId": "R", "capacities": {}},
                                receiver_kind="match")
        published = execute_region_segments(runtime, [], [call])
        self.assertTrue(published.resultCommitted, published)
        self.assertIn("runtime-3", runtime.state.regions)

    def test_empty_region_removal_reclaims_empty_relation_and_never_reuses_identity(self):
        manager, session, runtime = _open(self, [], [
            _invocation("remove", "Z.REMOVE", {"disposition": "empty"}, region="gone"),
            _invocation("recreate", "M.CREATE_Z", {"definitionId": "gone", "capacities": {}}),
        ])
        answer = manager.command(session, "remove-and-recreate", "step", {})
        self.assertTrue(answer["ok"], answer)
        state = runtime.state
        self.assertNotIn("gone", state.regions)
        self.assertEqual(state.retired_region_ids, ("gone",))
        self.assertNotIn(("region", "gone"), state.controllers)
        self.assertNotIn(("region", "gone"), state.owners)
        self.assertEqual(state.region("runtime-2").definition_id, "gone")
        again = execute_region_segments(
            runtime, [], [RegionMethodCall("Z.REMOVE", "gone", {"disposition": "empty"})])
        self.assertEqual(again.status, "result_error")
        removed_dynamic = execute_region_segments(runtime, [], [
            RegionMethodCall("Z.REMOVE", "runtime-2", {"disposition": "empty"})])
        self.assertTrue(removed_dynamic.resultCommitted, removed_dynamic)
        created_again = execute_region_segments(runtime, [], [
            RegionMethodCall("M.CREATE_Z", "$match", {"definitionId": "gone", "capacities": {}},
                             receiver_kind="match")])
        self.assertTrue(created_again.resultCommitted, created_again)
        state = runtime.state
        self.assertEqual(state.retired_region_ids, ("gone", "runtime-2"))
        self.assertNotIn("runtime-2", state.regions)
        self.assertEqual(state.region("runtime-3").definition_id, "gone")
        store = SQLiteStore()
        try:
            self.assertTrue(store.save_snapshot(state.match_id, runtime.revision, state))
            snapshot = store.load_snapshot(state.match_id)
            self.assertEqual(snapshot["retired_region_ids"], ["gone", "runtime-2"])
            self.assertEqual(snapshot["next_instance_number"], 4)
            self.assertEqual(snapshot["region_templates"]["R"]["capacities"], {"members": 3})
        finally:
            store.conn.close()

    def test_removal_rejects_live_host_marks_and_escrow(self):
        from rules_v1.runtime.host_runtime import EscrowEntry

        _, _, runtime = _open(self, [], [
            _invocation("create", "M.CREATE_Z", {"definitionId": "R", "capacities": {}}),
        ])
        call = RegionMethodCall("Z.REMOVE", "gone", {"disposition": "empty"})
        host = runtime.host
        runtime.host = replace(host, marks=host.marks.grant("gone", "wait"))
        blocked = execute_region_segments(runtime, [], [call])
        self.assertEqual(blocked.status, "result_error")
        self.assertIn("宿主标记", blocked.diagnostic["reason"])
        runtime.host = replace(host, escrow=host.escrow.hold(EscrowEntry("e", "gold", "gone", 1)))
        blocked = execute_region_segments(runtime, [], [call])
        self.assertEqual(blocked.status, "result_error")
        self.assertIn("未释放寄存", blocked.diagnostic["reason"])
        self.assertIn("gone", runtime.state.regions)

    def test_removal_rejects_spatial_and_attachment_references(self):
        _, _, runtime = _open(self, [], [
            _invocation("create", "M.CREATE_Z", {"definitionId": "R", "capacities": {}}),
        ])
        state = runtime.state
        spatial = state.with_region(replace(state.region("gone"), space_ref="test-map"))
        attached = replace(state, attachments={"tag": "gone"})
        occupied = replace(state, owners={("region", "gone"): "alice"})
        for candidate, reason in ((spatial, "空间"), (attached, "附着"), (occupied, "归属")):
            with self.subTest(reason=reason), self.assertRaisesRegex(BusinessFailure, reason):
                plan_region_method(candidate, "Z.REMOVE", "gone", {"disposition": "empty"})


if __name__ == "__main__":
    unittest.main()
