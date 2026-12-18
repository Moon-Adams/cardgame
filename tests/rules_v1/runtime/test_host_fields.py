"""Field ownership, history, rollback and state lifetimes in compiled author events."""
import unittest
from pathlib import Path
import tempfile

from region_event_session import RegionEventSessionManager
from rules_v1.runtime.host_fields import read_field, history
from rules_v1.runtime.region_commit import ResumeMatch
from rules_v1.runtime.match_runtime import InvocationRequest
from rules_v1.domain.errors import BusinessFailure
from tests.native_author.test_event_scope_lg1 import subscription_document


def health(name, kind="player", instance="p1", **overrides):
    row = {"kind": "host-field/1", "id": name, "target": {"kind": kind, "instanceId": instance},
           "field": "生命", "source": "instance", "type": "integer", "unit": "点",
           "default": 10, "min": 0, "max": 20, "reset": 8, "writes": ["set", "subtract", "reset"],
           "view": "public"}
    return {**row, **overrides}


def game(capacity=1, *, payment=False):
    doc = subscription_document()
    doc["queries"] = [
        health("a"), health("b", instance="p2"),
        {"kind": "host-field/1", "id": "team", "target": {"kind": "player", "instanceId": "p2"},
         "field": "阵营", "source": "fixed", "type": "string", "default": "蓝", "writes": [], "view": "owner"},
        {"kind": "host-field/1", "id": "delta", "target": {"kind": "match", "instanceId": "$match"},
         "field": "差值", "source": "difference", "type": "integer", "unit": "点",
         "left": "b", "right": "a", "writes": [], "view": "public"}]
    doc["invocations"].append({"id": "damage", "eventId": "move", "flowId": "game",
                                "receiverBinding": dict(doc["queries"][0]["target"]),
                                "methodBinding": {"methodId": "H.WRITE"},
                                "parameters": {"fieldPath": "生命", "operation": "subtract", "value": 2}})
    doc["events"][0]["segments"]["paymentInvocationIds" if payment else "resultInvocationIds"].insert(0, "damage")
    next(z for z in doc["definitions"] if z["id"] == "D")["body"]["capacities"]["members"] = capacity
    return doc


def open_match(doc, resume=None):
    m = RegionEventSessionManager()
    reply = m.open({"package": doc, "entries": [{"eventId": "move"}], "planSource": "author"},
                   resume_path=resume)
    assert reply["ok"], reply
    return m, m.sessions[reply["sessionId"]]


class HostTests(unittest.TestCase):
    def test_actual_invocation_and_history(self):
        doc = game()
        m, session = open_match(doc)
        rt = session.runtime
        req = InvocationRequest(requestId="attempt", matchId=session.match_id, stateInstance=rt.state_instance,
                                invocationSpecId="damage", playerId="p1", inputVersion=rt.revision,
                                viewGeneration=rt.revision)
        reply = rt.submit_invocation(req)
        self.assertEqual(reply.status, "accepted", reply)
        self.assertEqual(rt.submit_invocation(req), reply)
        self.assertEqual([read_field(rt, k) for k in ("a", "b", "delta")], [8, 10, 2])
        self.assertEqual(read_field(rt, "team", actor="p2"), "蓝")
        with self.assertRaises(BusinessFailure):
            read_field(rt, "team", actor="p1")
        rows = history(rt, request="attempt", internal=True)
        self.assertEqual([(r["before"], r["after"], r["host"]) for r in rows], [(10, 8, "p1")])
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "life.db"
            m.save_match(session.session_id, path)
            _, restored = open_match(doc, ResumeMatch(path))
            self.assertEqual(history(restored.runtime, internal=True), rows)

    def test_segment_rollback_does_not_undo_payment(self):
        for paid in (False, True):
            _, s = open_match(game(0, payment=paid))
            self.assertTrue(s.port.step().diagnostic)
            self.assertEqual(read_field(s.runtime, "a"), 8 if paid else 10)
            self.assertEqual(len(history(s.runtime)), int(paid))

    def test_reject_cycle_and_wrong_type(self):
        for name, value in (("left", "delta"), ("unit", "元")):
            doc = game()
            doc["queries"][-1][name] = value
            with self.assertRaisesRegex(AssertionError, "queries"):
                open_match(doc)
        doc = game()
        doc["invocations"][-1]["parameters"]["value"] = False
        with self.assertRaisesRegex(AssertionError, "parameters"):
            open_match(doc)

    def test_region_match_flow_and_real_state(self):
        for kind, identity in [("region", "H"), ("match", "$match"), ("flow", "game"), ("state", "game")]:
            with self.subTest(kind=kind):
                doc = game()
                row = health("a", "flow" if kind == "state" else kind, identity)
                if kind == "state":
                    row["target"]["stateId"] = "S_wait"
                doc["queries"][0] = row
                doc["invocations"][-1]["receiverBinding"] = dict(row["target"])
                _, s = open_match(doc)
                trace = s.port.step()
                self.assertFalse(trace.diagnostic, trace.diagnostic)
                if kind == "state":
                    with self.assertRaises(BusinessFailure):
                        read_field(s.runtime, "a")
                    s.runtime.enter_state("game", "S_wait")
                    self.assertEqual(read_field(s.runtime, "a"), 10)
                else:
                    self.assertEqual(read_field(s.runtime, "a"), 8)
