"""Compile real argument sources, then submit the player's projected action."""
from copy import deepcopy
import unittest

from region_event_session import RegionEventSessionManager
from rules_v1.runtime.match_runtime import InputRequest, InvocationRequest
from tests.rules_v1.runtime.test_argument_sources import _document, _ref, _source, PLAYER


def chain():
    doc = _document()
    doc["definitions"].append({"kind": "region", "id": "E"})
    doc["queries"] = [{"id": "publicCards", "expression": {"basis": "committed_state", "nodes": [
        {"id": "selection", "kind": "read", "type": {"type": "bounded_set", "itemType": "text"},
         "readFrom": "H", "readField": "members"}]}}]
    call = doc["invocations"][0]
    call["parameters"]["members"] = _source("query", queryId="publicCards")
    second = deepcopy(call)
    second.update(id="toE", receiverBinding=_ref("region", "D"),
                  parameters={"members": _source("stepResult", stepId="playCard", output="movedMembers"),
                              "target": {"region": "E"}})
    doc["invocations"].insert(1, second)
    doc["events"][0]["segments"]["resultInvocationIds"].insert(1, "toE")
    return doc


def start(doc, success=True):
    m = RegionEventSessionManager()
    result = m.open({"package": doc, "planSource": "author", "entries": [{"eventId": "play"}]})
    assert result["ok"] == success, result
    return m.sessions[result["sessionId"]].runtime if success else result


def request(rt):
    batch = rt.input_round
    return InvocationRequest(requestId="a", matchId=rt.state.match_id, stateInstance=rt.state_instance,
                             invocationSpecId="playCard", playerId=PLAYER, inputVersion=rt.revision,
                             viewGeneration=rt.revision, roundId=batch.round_id if batch else None,
                             roundGeneration=batch.view_generation if batch else None)


class SourceSubmissionTests(unittest.TestCase):
    def test_query_and_actual_transfer_output(self):
        rt = start(chain())
        asked = request(rt)
        result = rt.submit_invocation(asked)
        self.assertEqual(result.status, "accepted", result)
        self.assertEqual(rt.state.member_index(), {"C9": "E"})
        self.assertEqual(rt.flow_states["S"], "S_done")
        self.assertEqual(result, rt.submit_invocation(asked))

    def test_late_failure_rolls_back_both_transfers(self):
        doc = chain()
        doc["definitions"][-1]["body"] = {"capacities": {"members": 0}}
        rt = start(doc)
        reply = rt.submit_invocation(request(rt))
        self.assertIn("capacity", reply.publicReason)
        self.assertEqual(rt.state.member_index(), {"C9": "H"})
        self.assertEqual(rt.flow_states["S"], "S_wait")
        self.assertFalse(rt.region_records)

    def test_bad_sources_do_not_compile(self):
        for problem in ("cycle", "legacy", "private", "wrongQuery"):
            doc = chain()
            if problem == "cycle":
                doc["invocations"][1]["parameters"]["members"]["$source"]["stepId"] = "toE"
            elif problem == "legacy":
                doc.update(schemaVersion="0.2.11", semanticVersion="0.2.11")
            elif problem == "private":
                doc["initialSetup"]["matchOptions"] = {"version": "match-options/1",
                    "regions": {"H": {"visibility": {"order": "hidden"}}}}
            else:
                doc["queries"][0]["expression"]["nodes"][0]["readFrom"] = "D"
            with self.subTest(problem=problem):
                self.assertEqual(start(doc, False)["stage"], "compile")

    def test_real_actor(self):
        doc = _document()
        doc["initialSetup"]["relationActions"] = {"version": "relation-actions/1"}
        doc["definitions"].append({"kind": "player", "id": "p2"})
        next(row for row in doc["initialSetup"]["tableSetup"]["relations"] if row["id"] == "C9")["owner"] = "p2"
        target = _ref("material", "C9")
        doc["invocations"][0].update(receiverBinding=target, methodBinding={"methodId": "O.OWNER"},
                                     parameters={"target": target, "owner": _source("actor")})
        rt = start(doc)
        self.assertEqual(rt.state.owners[("material", "C9")], "p2")
        result = rt.submit_invocation(request(rt))
        self.assertEqual(result.status, "accepted", result)
        self.assertEqual(rt.state.owners[("material", "C9")], PLAYER)

    def test_sealed_selection(self):
        doc = _document()
        doc["definitions"][0]["fields"] = ["cardId"]
        doc["flows"][0]["inputRounds"] = [{
            "id": "pick", "stateId": "S_wait", "mode": "all", "participantRefs": [PLAYER],
            "cardChoice": {"inputField": "cardId", "regionByPlayer": {PLAYER: "H"}}}]
        doc["invocations"][0].update(methodBinding={"methodId": "Z.FACE"},
            parameters={"member": _source("lockedInput", roundId="pick", field="cardId"), "facing": "face_down"})
        rt = start(doc)
        current = rt.flow_instance("S")
        opened = rt.apply_flow_control("F.INPUT", "S", current, {"invocationSpecId": "playCard"})
        reply = rt.submit_input(InputRequest(requestId="pick", matchId=rt.state.match_id,
            flowId="S", stateId="S_wait", roundId=opened["batchId"],
            roundGeneration=rt.input_round.view_generation, op="submit", player=PLAYER, payload={"cardId": "C9"}))
        self.assertEqual(reply.status, "accepted", reply)
        self.assertEqual(rt.submit_invocation(request(rt)).status, "rejected")
        rt.apply_flow_control("F.LOCK", "S", current, {"batchId": opened["batchId"]})
        result = rt.submit_invocation(request(rt))
        self.assertEqual(result.status, "accepted", result)
        self.assertEqual(rt.state.placements["C9"].facing, "face_down")

    def test_fixed_payment_rechecks_before_spending_and_replay_does_not_charge(self):
        from dataclasses import replace
        doc = _document()
        setup = doc["initialSetup"]
        next(x for x in doc["definitions"] if x["id"] == "H")["body"]["capacities"]["members"] = 2
        next(x for x in doc["definitions"] if x["id"] == "D")["body"]["capacities"]["members"] = 0
        setup["cards"].append({"id": "fee", "definitionId": "nine"})
        setup["placements"].append({"member": "fee", "region": "H", "facing": "face_up"})
        setup["tableSetup"]["relations"].append({"kind": "material", "id": "fee",
                                                  "owner": PLAYER, "controllers": [PLAYER]})
        doc["events"][0]["segments"]["paymentInvocationIds"].append("pay")
        doc["invocations"].append({"id": "pay", "eventId": "play", "flowId": "S",
            "receiverBinding": _ref("material", "fee"), "methodBinding": {"methodId": "T.CARD_FLIP"},
            "parameters": {"facing": "face_down"}})
        blocked = start(doc)
        blocked.state = replace(blocked.state, controllers={**blocked.state.controllers, ("material", "fee"): ()})
        self.assertEqual(blocked.submit_invocation(request(blocked)).status, "rejected")
        self.assertEqual(blocked.state.placements["fee"].facing, "face_up")
        rt = start(doc)
        ask = request(rt)
        failed = rt.submit_invocation(ask)
        self.assertIn("capacity", failed.publicReason)
        self.assertEqual(rt.state.placements["fee"].facing, "face_down")
        self.assertEqual(rt.state.member_index()["C9"], "H")
        self.assertEqual(failed, rt.submit_invocation(ask))
        self.assertEqual(len(rt.region_records), 1)
