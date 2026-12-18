from dataclasses import replace
import unittest

from tests.native_author.test_play_action_dialog import e02c_document
from region_event_session import RegionEventSessionManager
from rules_v1.runtime.match_runtime import InvocationRequest
from rules_v1.runtime.region_occurrence_match import match_region_records


def subscription_document(scope="match"):
    doc = e02c_document(2)
    doc.update(schemaVersion="0.2.12", semanticVersion="0.2.12")
    listener = {
        "id": "respond", "flowId": "game", "priority": 5, "binding": {"state": "S_done"},
        "trigger": {"kind": "region_segment_committed", "eventId": "move", "segment": "result"},
        "quota": {"max": 1, "owner": "actor"},
        "segments": {"paymentInvocationIds": [], "resultInvocationIds": ["respondFace"]},
        "control": {"transition": "S_wait"},
        "condition": {"graph": {"basis": "committed_state", "nodes": [
            {"id": "ok", "kind": "constant", "type": {"type": "bool"},
             "literal": {"type": "bool", "value": True}}],
            "exits": [{"id": "return", "flow": "game", "state": "S_done",
                       "target": "S_wait", "condition": "ok"}]}},
    }
    if scope == "match":
        listener["subscriptionScope"] = scope
    doc["events"].append(listener)
    doc["invocations"].append({
        "id": "respondFace", "flowId": "game", "eventId": "respond",
        "receiverBinding": {"kind": "material", "instanceId": "C9"},
        "methodBinding": {"methodId": "T.CARD_FLIP"},
        "parameters": {"facing": "face_down"}})
    return doc


def played(scope="match", player=True, control=False, by_round=False):
    manager = RegionEventSessionManager()
    doc = subscription_document(scope)
    if by_round:
        doc["flows"][0]["inputRounds"] = [{"id": "choice", "stateId": "S_done",
                                          "participantRefs": ["p1"], "mode": "all"}]
        doc["initialSetup"]["flowStart"]["states"][1].update(input="open", actors=["p1"])
        doc["events"][-1]["quota"]["period"] = {"roundId": "choice"}
    if control:
        listener = doc["events"][-1]
        del listener["control"]
        listener["segments"]["resultInvocationIds"].append("back")
        doc["invocations"].append(dict(doc["invocations"][1], id="back", eventId="respond",
                                       parameters={"targetState": "S_wait"}))
    opened = manager.open({"package": doc, "planSource": "author",
                           "entries": [{"eventId": "move"}]})
    assert "sessionId" in opened, opened
    sid = opened["sessionId"]
    s = manager.sessions[sid]
    rt = s.runtime
    old = rt.flow_instance("game")
    if player:
        receipt = rt.submit_invocation(InvocationRequest(
            requestId="take", matchId=s.match_id, stateInstance=rt.state_instance,
            invocationSpecId="play", playerId="p1", inputVersion=rt.revision,
            viewGeneration=rt.revision))
        assert receipt.status == "accepted", receipt
        s.port.retire_source(old)
    else:
        s.port.step()
    s.status = s.port.status
    assert rt.flow_states["game"] == "S_done", rt.flow_states
    return manager, sid, s


def matches(s, records=None, instances=None):
    rt = s.runtime
    return match_region_records(rt.compiled, rt.region_records if records is None else records,
                                dict(rt.flow_states), instances or dict(rt.flow_instance_ids), s.match_id)


class EventScopeTest(unittest.TestCase):
    def test_state_subscription_expires_when_move_exits(self):
        _, _, session = played("state")
        self.assertFalse(matches(session).events[0].matchedRecordIds)

    def test_global_does_not_survive_closure_or_reentry(self):
        _, _, session = played()
        records = session.runtime.region_records
        self.assertTrue(matches(session).events[0].matchedRecordIds)
        self.assertFalse(matches(session, [replace(records[0], globalSubscriptionOpen=False)])
                         .events[0].matchedRecordIds)
        self.assertFalse(matches(session, instances={"game": "game#3"}).events[0].matchedRecordIds)

    def test_frozen_real_actor_once(self):
        for control in (False, True):
            with self.subTest(explicit_method=control):
                manager, sid, s = played(control=control)
                frozen = manager.freeze_region_checkpoint(sid, "f1")
                self.assertTrue(frozen["ok"], frozen)
                first = manager.arbitrate_region_checkpoint(sid, "a1")
                self.assertTrue(first["ok"], first)
                self.assertEqual(first, manager.arbitrate_region_checkpoint(sid, "a1"))
                self.assertEqual(s.quota_used, {("respond", "match", s.match_id, "p1"): 1})
                reply = manager.command(sid, "next", "step", {})
                self.assertTrue(reply["ok"], reply)
                self.assertEqual(s.runtime.state.placements["C9"].facing, "face_down")
                self.assertEqual(s.runtime.flow_states["game"], "S_wait")

    def test_debug_does_not_invent_actor(self):
        manager, sid, s = played(player=False)
        frozen = manager.freeze_region_checkpoint(sid, "f1")
        self.assertTrue(frozen["ok"], frozen)
        reply = manager.arbitrate_region_checkpoint(sid, "a1")
        self.assertEqual(reply["error"]["stage"], "quota_source_missing", reply)
        self.assertFalse(s.quota_used)

    def test_round_quota_tracks_bound_generation(self):
        for stale in (True, False):
            manager, sid, s = played(by_round=True)
            first = s.runtime.bind_input_round("game", sequence=1)
            self.assertIsNotNone(first)
            frozen = manager.freeze_region_checkpoint(sid, "f")
            self.assertTrue(frozen["ok"], frozen)
            if stale:
                s.runtime.bind_input_round("game", sequence=2)
            reply = manager.arbitrate_region_checkpoint(sid, "a")
            if stale:
                self.assertEqual(reply["error"]["stage"], "round", reply)
                self.assertFalse(s.quota_used)
            else:
                self.assertTrue(reply["ok"], reply)
                self.assertEqual(s.quota_used, {("respond", "round", first.round_id, "p1"): 1})
