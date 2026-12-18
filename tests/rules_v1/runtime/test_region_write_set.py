"""R4 checkpoint coverage through the saved-plan and executable session paths."""

from copy import deepcopy
import json
from pathlib import Path
import unittest

from region_event_session import RegionEventSessionManager
from rules_v1.runtime.region_arbitration import QuotaSnapshot, prepare_region_arbitration
from rules_v1.runtime.region_write_set import planned_region_writes
from rules_v1.runtime.saved_region_event_plan import build_saved_region_event_plan


ROOT = Path(__file__).resolve().parents[3]
BASE = ROOT / "reports/codex/initial-demo/lg1/c/l0/甲出牌-导出.json"
TRIGGER = {"kind": "region_segment_committed", "eventId": "play", "segment": "result"}


def _call(event, name, receiver, method, params):
    return {"id": name, "flowId": "S", "eventId": event, "receiverBinding": receiver,
            "methodBinding": {"methodId": method}, "parameters": params}


def _region(region):
    return {"kind": "region", "instanceId": region}


def _event(event, results, **options):
    return {
        "id": event, "flowId": "S", "binding": {"state": "S_wait"},
        "trigger": TRIGGER, "segments": {"paymentInvocationIds": [],
                                         "resultInvocationIds": results}, **options,
    }


def _condition():
    graph = {
        "basis": "committed_state",
        "nodes": [
            {"id": "members", "kind": "read",
             "type": {"type": "bounded_set", "itemType": "ref"},
             "readFrom": "D", "readField": "members"},
            {"id": "count", "kind": "tool", "tool": "count", "type": {"type": "integer"},
             "args": [{"index": 0, "from": "members"}]},
            {"id": "zero", "kind": "constant", "type": {"type": "integer"},
             "literal": {"type": "integer", "value": 0}},
            {"id": "placed", "kind": "tool", "tool": "gt", "type": {"type": "bool"},
             "args": [{"index": 0, "from": "count"}, {"index": 1, "from": "zero"}]},
        ],
        "exits": [{"id": "eligible", "condition": "placed", "target": "S_wait",
                   "flow": "S", "state": "S_wait", "isElse": False}],
    }
    return {"graph": graph}


def _document(exit_priority=5, face_region="D"):
    document = json.loads(BASE.read_text(encoding="utf-8"))
    document["schemaVersion"] = document["semanticVersion"] = "0.2.12"
    document["events"][0]["segments"]["resultInvocationIds"] = ["playCard"]
    transition = document["invocations"].pop()
    transition["eventId"] = "exit"
    # A same-name transition must still retire this instance.
    transition["parameters"]["targetState"] = "S_wait"
    document["events"].extend([
        _event("move", ["moveBack"], priority=6),
        _event("exit", ["advance"], priority=exit_priority),
        _event("face", ["turnOver"], priority=5, condition=_condition(), subscriptionScope="match"),
    ])
    document["invocations"].extend([
        _call("move", "moveBack", _region("D"), "Z.TRANSFER",
              {"members": ["C9"], "target": {"region": "H"}}),
        transition,
        _call("face", "turnOver", _region(face_region), "Z.FACE",
              {"member": "C9", "facing": "face_down"}),
    ])
    return document


class RegionWriteSetTests(unittest.TestCase):
    def _open(self, document):
        manager = RegionEventSessionManager()
        opened = manager.open({"package": document, "planSource": "author",
                               "entries": [{"eventId": "play"}]})
        self.assertTrue(opened["ok"], opened)
        session_id = opened["sessionId"]
        return manager, session_id, manager.sessions[session_id].runtime

    def _freeze(self, **options):
        manager, session_id, runtime = self._open(_document(**options))
        source = manager.command(session_id, "play-it", "step", {})
        self.assertTrue(source["ok"], source)
        self.assertEqual(runtime.state.placements["C9"].region_id, "D")
        before = (runtime.revision, runtime.rng.getstate(), runtime.region_records)
        frozen = manager.freeze_region_checkpoint(session_id, "freeze")
        self.assertTrue(frozen["ok"], frozen)
        self.assertEqual((runtime.revision, runtime.rng.getstate(), runtime.region_records), before)
        checkpoint_id = frozen["checkpoint"]["checkpointId"]
        checkpoint = manager.sessions[session_id].checkpoints[checkpoint_id]
        self.assertEqual([row.plan.event_id for row in checkpoint.candidates], ["move", "exit", "face"])
        self.assertNotIn("writeSet", frozen["checkpoint"]["candidates"][0])
        return manager, session_id, runtime, checkpoint

    def test_nontransitive_conflict_uses_exit_dependency_and_keeps_compatible_writers(self):
        manager, sid, runtime, checkpoint = self._freeze()
        move, jump, face = checkpoint.candidates
        self.assertEqual(face.priority, 5)
        self.assertEqual(move.depends, jump.depends)
        self.assertEqual(face.depends, jump.exits)
        self.assertEqual(move.exits, face.exits)
        self.assertEqual(face.exits, ())
        self.assertIn(("result", "region", "D", ("members",)), move.write_set)
        self.assertIn(("result", "region", "H", ("members",)), move.write_set)
        self.assertNotIn(("result", "region", "D", ("order_version",)), move.write_set)
        self.assertIn(("result", "placement", "C9", ("membership_revision",)), move.write_set)
        self.assertNotIn(("result", "placement", "C9", ("facing",)), move.write_set)
        self.assertIn(("result", "region", "D", ("facing_version",)), face.write_set)
        self.assertIn(("result", "placement", "C9", ("facing",)), face.write_set)
        self.assertIn(("result", "flow", "S", ("flow_instance_ids",)), jump.write_set)
        self.assertTrue(all(not row.write_set_unresolved for row in checkpoint.candidates))

        result = manager.arbitrate_region_checkpoint(sid, "award", checkpoint.checkpoint_id)
        self.assertTrue(result["ok"], result)
        plan = result["arbitration"]
        self.assertEqual(plan["conflictEdges"], [
            {"leftCandidateId": move.candidate_id, "rightCandidateId": jump.candidate_id},
            {"leftCandidateId": jump.candidate_id, "rightCandidateId": face.candidate_id},
        ])
        self.assertEqual(plan["queueOrder"], [move.candidate_id, face.candidate_id])
        self.assertEqual(plan["drawRounds"], [])
        self.assertEqual(runtime.flow_instance("S"), jump.source_instance)
        self.assertEqual(runtime.state.placements["C9"].region_id, "D")
        manager.command(sid, "run-move", "step", {})
        self.assertEqual(runtime.state.placements["C9"].region_id, "H")
        revision = runtime.revision
        reply = manager.command(sid, "run-face", "step", {})
        self.assertTrue(reply["ok"], reply)
        self.assertEqual(runtime.state.placements["C9"].facing, "face_up")
        self.assertEqual(runtime.revision, revision)
        self.assertEqual(manager.sessions[sid].port.trace[-1].segment_status, "result_error")

    def test_same_source_exit_at_highest_priority_eliminates_both_writers(self):
        manager, sid, runtime, checkpoint = self._freeze(exit_priority=7)
        move, jump, face = checkpoint.candidates
        decision = prepare_region_arbitration(checkpoint, QuotaSnapshot(), runtime.rng)
        self.assertEqual(decision.queue_order, (jump.candidate_id,))
        self.assertEqual([row.status for row in decision.items], ["outranked", "picked", "outranked"])
        result = manager.arbitrate_region_checkpoint(sid, "award", checkpoint.checkpoint_id)
        self.assertTrue(result["ok"], result)
        manager.command(sid, "run-jump", "step", {})
        self.assertEqual(runtime.flow_states["S"], "S_wait")
        self.assertNotEqual(runtime.flow_instance("S"), jump.source_instance)
        self.assertEqual(runtime.state.placements["C9"].region_id, "D")

    def test_same_priority_draw_warns_about_actual_eligible_endpoints(self):
        manager, sid, _, checkpoint = self._freeze(exit_priority=6)
        move, jump, face = checkpoint.candidates
        result = manager.arbitrate_region_checkpoint(sid, "award", checkpoint.checkpoint_id)
        self.assertTrue(result["ok"], result)
        arbitration = result["arbitration"]
        self.assertEqual(arbitration["drawRounds"][0]["participants"],
                         [move.candidate_id, jump.candidate_id])
        self.assertNotIn(face.candidate_id, arbitration["drawParticipants"])
        self.assertEqual([row["code"] for row in arbitration["diagnostics"]],
                         ["same_priority_conflict"])

    def test_awarded_condition_stays_frozen_after_prior_event_changes_current_values(self):
        manager, sid, runtime, checkpoint = self._freeze(face_region="H")
        result = manager.arbitrate_region_checkpoint(sid, "award", checkpoint.checkpoint_id)
        self.assertTrue(result["ok"], result)
        manager.command(sid, "run-move", "step", {})
        self.assertEqual(runtime.state.region("D").members, ())
        manager.command(sid, "run-face", "step", {})
        self.assertEqual(runtime.state.placements["C9"].facing, "face_down")
        self.assertEqual(manager.sessions[sid].port.trace[-1].segment_status, "segments_completed")

    def test_write_set_tracks_payment_and_random_result_without_drawing(self):
        document = _document()
        event = document["events"][0]
        event["segments"] = {"paymentInvocationIds": ["playCard"], "resultInvocationIds": ["shuffle"]}
        document["invocations"].append(
            _call("play", "shuffle", _region("D"), "Z.SHUFFLE", {"members": ["C9"]}))
        _, _, runtime = self._open(document)
        plan = build_saved_region_event_plan(runtime.compiled, "play", allow_no_transition=True)
        before = (deepcopy(runtime.state), runtime.rng.getstate(), tuple(runtime.draw_records))
        writes, unresolved = planned_region_writes(runtime, plan, runtime.flow_instance("S"))
        self.assertEqual(unresolved, ())
        match_id = runtime.state.match_id
        self.assertIn(("payment", "region", "H", ("members",)), writes)
        self.assertIn(("payment", "placement", "C9", ("region_id",)), writes)
        self.assertIn(("result", "region", "D", ("order_version",)), writes)
        self.assertIn(("result", "match", match_id, ("rng",)), writes)
        self.assertIn(("result", "match", match_id, ("draw_records",)), writes)
        self.assertNotIn(("payment", "match", match_id, ("rng",)), writes)
        self.assertEqual((runtime.state, runtime.rng.getstate(), tuple(runtime.draw_records)), before)


    def test_entry_hook_writes_belong_to_the_outer_result_segment(self):
        document = _document(exit_priority=7)
        transition = next(call for call in document["invocations"] if call["id"] == "advance")
        transition["parameters"]["targetState"] = "S_done"
        document["initialSetup"]["flowStart"]["states"][1]["enterEvents"] = ["enter"]
        enter = _event("enter", ["enterFace"], priority=5)
        enter.pop("trigger")
        enter["binding"] = {"state": "S_done"}
        document["events"].append(enter)
        document["invocations"].append(
            _call("enter", "enterFace", _region("D"), "Z.FACE",
                  {"member": "C9", "facing": "face_down"}))
        manager, sid, runtime = self._open(document)
        manager.command(sid, "play-it", "step", {})
        jump = build_saved_region_event_plan(runtime.compiled, "exit", allow_no_transition=True)
        writes, unresolved = planned_region_writes(runtime, jump, runtime.flow_instance("S"))
        self.assertIn(("result", "placement", "C9", ("facing",)), writes)
        self.assertEqual(unresolved, ())
        self.assertEqual(runtime.state.placements["C9"].facing, "face_up")
        frozen = manager.freeze_region_checkpoint(sid, "freeze")
        self.assertTrue(frozen["ok"], frozen)
        awarded = manager.arbitrate_region_checkpoint(sid, "award", frozen["checkpoint"]["checkpointId"])
        self.assertTrue(awarded["ok"], awarded)
        manager.command(sid, "run-entry", "step", {})
        self.assertEqual(runtime.flow_states["S"], "S_done")
        self.assertEqual(runtime.state.placements["C9"].facing, "face_down")

