"""E05c marker candidates, deployed record shapes and shared logical clock."""
from copy import deepcopy
from dataclasses import replace
import json
from types import SimpleNamespace
import unittest

from rules_v1.compiler.host_fields import FieldError
from rules_v1.compiler.instance_markers import compile_markers, validator
from rules_v1.domain.errors import BusinessFailure
from rules_v1.model.instance import MatchState, RegionState
from rules_v1.runtime import host_lifecycle as clock
from rules_v1.runtime import instance_markers as markers
from rules_v1.runtime.region_segment_execution import RegionMethodCall


def ref(kind, identifier, match="$match"):
    return {"matchId": match, "kind": kind, "instanceId": identifier}


def method(node, method_id, receiver, params, kind="material"):
    return RegionMethodCall(method_id, receiver, params, node, kind)


def grant(node, source, host, **params):
    return method(node, "H.GRANT", source, {"host": host, "markerDef": "protect", "params": params})


def count(node, marker, amount=1, **options):
    return method(node, "T.MARKER_COUNT", marker, {"markerRef": ref("marker", marker), "count": amount, **options})


def document(calls, *, repeat="multiple"):
    return {
        "initialSetup": {"cards": [{"id": "early", "definitionId": "guard"},
                                   {"id": "late", "definitionId": "guard"}],
                         "markerRules": {"version": "marker/1", "rules": [{
            "definitionId": "protect", "repeat": repeat, "defaults": {"shield": 1},
            "maxUses": 3, "endOnExhaustion": True, "timer": {"timerId": "limit", "duration": 4},
            "endAction": {"eventId": "finished", "required": True},
        }]}},
        "definitions": [{"id": "alice", "kind": "player"}, {"id": "bob", "kind": "player"},
                        {"id": "guard", "kind": "material", "body": {"materialKind": "card"}},
                        {"id": "protect", "kind": "material", "body": {
            "materialKind": "marker", "attachmentKinds": ["player", "marker", "card"], "defaultUses": 1,
        }}],
        "events": [{"id": "act", "segments": {"resultInvocationIds": [c.invocation_id for c in calls]}},
                   {"id": "finished"}],
        "invocations": [{
            "id": c.invocation_id, "eventId": "act",
            "methodBinding": {"methodId": c.method_id, "version": "0.1.2" if c.method_id == "T.MARKER_COUNT" else "0.1.1"},
            "receiverBinding": {"kind": c.receiver_kind, "instanceId": c.receiver_id}, "parameters": c.params,
        } for c in calls],
    }


class MarkerCandidateTests(unittest.TestCase):
    def setUp(self):
        self.board = MatchState("trial", "package", "0.2.12", players=("alice", "bob"),
                                member_kinds={"early": "card", "late": "card"},
                                material_instances={"early": "guard", "late": "guard"})
        self.context = SimpleNamespace(item_id="occurrence")
        self.alice = ref("player", "alice")
        self.bob = ref("player", "bob")
        self.grant_a = grant("first", "early", self.alice)
        self.grant_b = grant("second", "late", self.alice)

    def runtime(self, *calls, repeat="multiple", selectors=()):
        doc = document(calls, repeat=repeat)
        if selectors:
            doc["initialSetup"]["markerSelectors"] = list(selectors)
        plans, ids = compile_markers(doc)
        self.assertEqual(ids, {c.invocation_id for c in calls})
        validator("CompiledMarkers").validate(plans[0])
        return SimpleNamespace(compiled=SimpleNamespace(readPlans=plans))

    def produce(self, runtime, *calls, start=None):
        board = self.board if start is None else start
        for call in calls:
            board = markers.plan_marker(runtime, board, call, self.context)
        return board

    def test_exact_source_and_replayed_receipt(self):
        use_late = count("use", "$selected")
        selected = {"invocationId": "use", "grantInvocationId": "second", "host": self.alice}
        runtime = self.runtime(self.grant_a, self.grant_b, use_late, selectors=(selected,))
        two = self.produce(runtime, self.grant_a, self.grant_b)
        self.assertEqual([r["grantedBy"]["sourceRef"]["instanceId"] for r in markers.active_markers(two, self.alice)],
                         ["early", "late"])
        result = self.produce(runtime, use_late, start=two)
        self.assertEqual([r["markerRef"]["instanceId"] for r in markers.active_markers(result, self.alice)],
                         ["runtime-1"])
        self.assertEqual(two.marker_data["active"]["runtime-2"]["remaining"], 1)
        receipt_board = markers.record_segment(result, two, "result-1", "first-attempt")
        restored = replace(receipt_board, marker_data=json.loads(json.dumps(receipt_board.marker_data)))
        replay = markers.record_segment(restored, two, "result-1", "ignored-attempt")
        receipt = markers.segment_receipt(replay, "result-1")
        self.assertEqual(receipt["attemptId"], "first-attempt")
        changed = receipt["changes"][0]["change"]
        self.assertEqual((changed["remainingBefore"], changed["remainingAfter"]), (1, 0))
        self.assertEqual(changed["end"]["reason"], "depleted")
        self.assertEqual(changed["end"]["endWorkId"], result.host_slots["pending"][0]["id"])
        self.assertTrue(result.host_slots["pending"][0]["required"])
        self.assertEqual([r["hostRef"]["instanceId"] for r in result.host_slots["timers"]], ["runtime-1"])

    def test_keep_returns_original_and_replace_ends_original(self):
        keep = self.runtime(self.grant_a, self.grant_b, repeat="keep")
        one = self.produce(keep, self.grant_a)
        two = self.produce(keep, self.grant_b, start=one)
        self.assertEqual(len(two.marker_data["changes"]), len(one.marker_data["changes"]))
        self.assertEqual(markers.marker_result(two, "occurrence", "second"), ref("marker", "runtime-1", "trial"))
        replace_runtime = self.runtime(self.grant_a, self.grant_b, repeat="replace")
        swapped = self.produce(replace_runtime, self.grant_a, self.grant_b)
        self.assertEqual(list(swapped.marker_data["active"]), ["runtime-2"])
        old = markers.ended_change(swapped, ref("marker", "runtime-1"))
        self.assertEqual(old["end"]["reason"], "replaced")
        self.assertEqual(old["end"]["cancelledTimers"][0]["status"], "cancelled")

    def test_current_attachment_closure_and_released_register(self):
        root_call = grant("root", "early", ref("card", "early"))
        a_child = grant("a-child", "early", ref("marker", "runtime-1"))
        b_child = grant("b-child", "late", ref("marker", "runtime-1"))
        child_child = grant("nested", "late", ref("marker", "runtime-3"))
        move = method("move", "T.REATTACH", "runtime-2", {"host": self.bob})
        runtime = self.runtime(root_call, a_child, b_child, child_child, move)
        tree = self.produce(runtime, root_call, a_child, b_child, child_child)
        slots = deepcopy(tree.host_slots)
        slots["registers"].append({"hostRef": ref("material", "runtime-3", "trial"), "registerId": "saved",
                                   "generation": 1, "entries": [], "default": 7})
        tree = replace(tree, host_slots=slots)
        cyclic_move = method("cycle", "T.REATTACH", "runtime-1", {"host": ref("marker", "runtime-4")})
        with self.assertRaises(BusinessFailure):
            self.produce(runtime, cyclic_move, start=tree)
        self.assertEqual(tree.attachments["runtime-1"], "early")
        moved = self.produce(runtime, move, start=tree)
        candidate = markers.end_host(runtime, moved, ref("card", "early"),
                                     {"occurrenceId": "destroy", "nodeId": "destroy-host"})
        self.assertEqual(candidate.attachments, {"runtime-2": "bob"})
        ended = [c["change"]["previous"]["markerRef"]["instanceId"]
                 for c in candidate.marker_data["changes"] if c["change"]["operation"] == "end"]
        self.assertEqual(ended, ["runtime-4", "runtime-3", "runtime-1"])
        release = candidate.marker_data["ended"]["runtime-3"]["end"]["releases"][0]
        self.assertEqual(release["entries"][0]["value"], 7)
        self.assertEqual(candidate.host_slots["releases"], [release])
        repeat = markers.end_host(runtime, candidate, ref("card", "early"),
                                  {"occurrenceId": "retry", "nodeId": "destroy-host"})
        self.assertIs(repeat, candidate)

    def test_capacity_failure_keeps_identity_and_attached_cleanup_is_atomic(self):
        on_card = grant("on-card", "early", ref("card", "early"))
        runtime = self.runtime(on_card)
        full = self.board.with_region(RegionState("table", "trial", "table", members=("early",),
                                                  capacities={"members": 1}, include_attached_capacity=True))
        with self.assertRaisesRegex(BusinessFailure, "超过成员容量"):
            self.produce(runtime, on_card, start=full)
        self.assertEqual(full.next_instance_number, 1)
        self.assertEqual(full.attachments, {})
        tree = self.produce(runtime, on_card)
        invalid = replace(tree, attachments={**tree.attachments, "legacy": "runtime-1"})
        with self.assertRaisesRegex(BusinessFailure, "附着后代"):
            markers.end_host(runtime, invalid, ref("card", "early"),
                             {"occurrenceId": "destroy", "nodeId": "destroy-host"})
        self.assertIn("runtime-1", invalid.marker_data["active"])
        self.assertEqual(invalid.host_slots["pending"], [])

    def test_clock_round_validates_full_notice_and_retains_original_end(self):
        runtime = self.runtime(self.grant_a)
        board = self.produce(runtime, self.grant_a)
        before = board.marker_data["active"]["runtime-1"]["expiry"]
        stale = dict(before, schedule=2)
        early, round_before = clock.advance(board, 3)
        self.assertEqual(round_before["items"], [])
        self.assertIs(markers.expire_markers(runtime, early, (before,)), early)
        due, current = clock.advance(early, 4, notifications=(stale,))
        self.assertEqual(current["items"], [before])
        self.assertIs(markers.expire_markers(runtime, due, (stale,)), due)
        ended = markers.expire_markers(runtime, due, current["items"])
        after = markers.due_receipt(ended, before)
        self.assertEqual(after["end"]["reason"], "deadline")
        self.assertEqual(after["end"]["cancelledTimers"], [])
        self.assertIsNone(markers.due_receipt(ended, stale))
        self.assertIs(markers.expire_markers(runtime, ended, (before,)), ended)
        self.assertEqual(len(ended.host_slots["pending"]), 1)

    def test_exact_count_and_selector_reject_invalid_operations(self):
        use = count("use", "$selected")
        selector = {"invocationId": "use", "grantInvocationId": "first"}
        runtime = self.runtime(self.grant_a, use, selectors=(selector,))
        twice = self.produce(runtime, self.grant_a, self.grant_a)
        with self.assertRaisesRegex(BusinessFailure, "恰好"):
            self.produce(runtime, use, start=twice)
        wrong = replace(count("spend", "runtime-1"), params=count("spend", "runtime-2").params)
        for call in (wrong, count("excess", "runtime-1", amount=2),
                     count("replenish", "runtime-1", amount=3, operation="replenish")):
            with self.subTest(call=call), self.assertRaises(BusinessFailure):
                self.produce(runtime, call, start=twice)
        self.assertEqual(twice.marker_data["active"]["runtime-1"]["remaining"], 1)
        topped = self.produce(runtime, count("top", "runtime-1", amount=2, operation="replenish"), start=twice)
        self.assertEqual(topped.marker_data["active"]["runtime-1"]["remaining"], 3)

    def test_compile_rejects_unbound_selector_and_foreign_parameter_type(self):
        dynamic = count("use", "$selected")
        wrong = grant("bad", "early", self.alice, shield=True)
        for doc, error in [(document((self.grant_a, dynamic)), "实例选择"),
                           (document((wrong,)), "类型一致")]:
            with self.subTest(doc=doc), self.assertRaisesRegex(FieldError, error):
                compile_markers(doc)

    def test_compile_checks_static_targets_and_resolves_default_method_version(self):
        use = count("use", "runtime-2")
        doc = document((self.grant_a, use))
        del doc["invocations"][1]["methodBinding"]["version"]
        self.assertIn("use", compile_markers(doc)[1])
        doc["invocations"][1]["methodBinding"]["version"] = "0.1.1"
        with self.assertRaisesRegex(FieldError, "0.1.2"):
            compile_markers(doc)
        for invalid in (grant("missing-host", "early", ref("player", "unknown")),
                        grant("missing-source", "unknown", self.alice),
                        count("wrong-kind", "early")):
            with self.subTest(invalid=invalid), self.assertRaisesRegex(FieldError, "类型一致的实例"):
                compile_markers(document((invalid,)))

    def test_opening_attachment_keeps_its_actual_id_and_match_end(self):
        runtime = self.runtime(self.grant_a)
        initial = replace(self.board, attachments={"standing": "early"},
                          member_kinds={**self.board.member_kinds, "standing": "marker"},
                          material_instances={**self.board.material_instances, "standing": "protect"})
        opened = markers.initialize_markers(runtime, initial)
        self.assertEqual(list(opened.marker_data["active"]), ["standing"])
        self.assertEqual(initial.attachments, opened.attachments)
        self.assertIs(markers.initialize_markers(runtime, opened), opened)
        ending = markers.end_all(runtime, opened, {"occurrenceId": "finish", "nodeId": "end"})
        self.assertFalse(ending.marker_data["active"])
        self.assertNotIn("standing", ending.attachments)
        self.assertEqual(ending.marker_data["ended"]["standing"]["end"]["reason"], "matchEnded")


if __name__ == "__main__":
    unittest.main()