"""Real author event, timer checkpoint, retry and durable release."""
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest

from rules_v1.runtime.host_lifecycle import notice
from rules_v1.runtime.region_commit import ResumeMatch
from tests.rules_v1.runtime.test_host_fields import open_match, subscription_document


PLAYER = {"kind": "player", "instanceId": "p1"}
REGISTER = dict(target=PLAYER, registerId="vote", type="string", capacity=2, write="replaceOwn",
                allowed=["write", "seal", "release"], release="manual", view="owner")
TIMER = dict(target=PLAYER, timerId="clock", unit="tick", duration=4, start="automatic",
             allowed=["start", "pause", "resume", "adjust", "cancel"],
             service={"kind": "clock"}, output="empty", delivery="global",
             **{"while": "always", "suspension": "continue"})


def project():
    doc = subscription_document()
    doc["initialSetup"]["hostLifecycle"] = deepcopy({
        "version": "host-lifecycle/1", "registers": [REGISTER],
        "timers": [TIMER, dict(TIMER, timerId="second"), dict(TIMER, timerId="third", duration=7)]})
    return doc


def reg(op, value=None):
    return {"slotRef": {"registerId": "vote", "operation": op}, "value": value}


class TestLifecycle(unittest.TestCase):
    def test_clock(self):
        m, s = open_match(project())
        sid = s.session_id
        old = notice(s.runtime.state.host_slots["timers"][0])
        def operate(cmd, op, amount):
            return m.operate_host(sid, cmd, PLAYER, "H.TIMER",
                                  {"slotRef": {"timerId": "clock", "operation": op}, "deadline": amount})
        self.assertTrue(operate("a", "cancel", 0)["ok"])
        self.assertTrue(operate("b", "start", 4)["ok"])
        live = notice(s.runtime.state.host_slots["timers"][0])
        notices = [old, live, live]
        reply = m.advance_clock(sid, "cross", 10, notices)
        self.assertEqual(reply, m.advance_clock(sid, "cross", 10, notices))
        self.assertEqual(reply["result"]["at"], 4)
        self.assertEqual([n["timerId"] for n in reply["result"]["items"]], ["clock", "second"])
        self.assertEqual(len([r for r in s.runtime.state.host_slots["records"] if r["operation"] == "discard"]), 2)
        self.assertFalse(m.advance_clock(sid, "cross", 11)["ok"])
        self.assertFalse(operate("too-late", "cancel", 0)["ok"])
        self.assertFalse(m.advance_clock(sid, "too-early", 6)["ok"])
        self.assertTrue(m.schedule_command(sid, "run-old", "advance")["ok"])
        self.assertEqual(m.advance_clock(sid, "next", 10)["result"]["at"], 7)

    def test_release(self):
        m, s = open_match(project())
        sid = s.session_id
        def invoke(cmd, *args):
            return m.operate_host(sid, cmd, PLAYER, "H.REGISTER", reg(*args))
        self.assertTrue(invoke("one", "write", "A")["ok"])
        self.assertTrue(invoke("two", "write", "B")["ok"])
        self.assertTrue(invoke("three", "seal")["ok"])
        self.assertFalse(invoke("four", "write", "C")["ok"])
        first = invoke("five", "release")["result"]
        self.assertEqual(first["entries"], [dict(id="entry-1", submitter="$author", value="B")])
        self.assertEqual(invoke("six", "release")["result"], first)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"match.db"
            m.save_match(sid, path)
            manager, other = open_match(project(), ResumeMatch(path))
            again = manager.operate_host(other.session_id, "seven", PLAYER, "H.REGISTER", reg("release"))
            self.assertEqual(again["result"], first)
            self.assertEqual(other.runtime.state.host_slots["releases"], [first])

    def test_author_method_and_end(self):
        from rules_v1.runtime.match_runtime import InvocationRequest
        for target in [PLAYER, {"kind":"flow","instanceId":"game","stateId":"S_wait"}]:
            with self.subTest(target=target):
                doc = project()
                doc["initialSetup"]["hostLifecycle"]["registers"][0]["target"] = target
                doc["invocations"].append(dict(id="keep", eventId="move", flowId="game", receiverBinding=target,
                    methodBinding={"methodId":"H.REGISTER"}, parameters=reg("write","blue")))
                doc["events"][0]["segments"]["resultInvocationIds"].insert(0, "keep")
                manager, session = open_match(doc)
                rt = session.runtime
                req = InvocationRequest(requestId="start", matchId=session.match_id, stateInstance=rt.state_instance,
                                        invocationSpecId="keep", playerId="p1", inputVersion=rt.revision,
                                        viewGeneration=rt.revision)
                reply = rt.submit_invocation(req)
                slots = rt.state.host_slots
                self.assertEqual(rt.flow_states["game"], "S_done", reply)
                if target == PLAYER:
                    entries = slots["registers"][0]["entries"]
                else:
                    self.assertEqual(slots["registers"], [])
                    self.assertEqual(slots["releases"][0]["reason"], "end")
                    entries = slots["releases"][0]["entries"]
                self.assertEqual(entries[0]["submitter"], "p1")
                self.assertEqual(entries[0]["value"], "blue")

    def test_release_deadline_real_failed_effect(self):
        doc = project()
        spec = doc["initialSetup"]["hostLifecycle"]
        spec["timers"][0]["service"] = {"kind": "register", "id": "vote"}
        spec["registers"][0].update(release="deadline", eventId="move", default="none")
        next(z for z in doc["definitions"] if z["id"]=="D")["body"]["capacities"]["members"] = 0
        m, s = open_match(doc)
        m.advance_clock(s.session_id, "time", 10)
        for i in range(3):
            result = m.schedule_command(s.session_id, str(i), "advance")
            self.assertTrue(result["ok"], result)
        self.assertEqual(len(s.port.trace), 2)
        self.assertIn("notice", s.port.trace[-1].instance_id)
        slots = s.runtime.state.host_slots
        self.assertEqual(slots["now"], 4)
        self.assertEqual(len(slots["releases"]), 1)
        self.assertEqual(slots["releases"][0]["entries"][0]["value"], "none")
        self.assertEqual(s.runtime.flow_states["game"], "S_wait")
        m.schedule_command(s.session_id, "after", "advance")
        self.assertEqual(s.runtime.state.host_slots["now"], 7)
