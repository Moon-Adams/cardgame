"""One real L1 action, two seats, a child response and a journal."""
from copy import deepcopy
from pathlib import Path
import json
import tempfile
import unittest

from region_event_session import RegionEventSessionManager
from rules_v1.runtime.match_runtime import InvocationRequest
from rules_v1.runtime.region_commit import ResumeMatch

BASE = Path(__file__).resolve().parents[3] / "reports/codex/initial-demo/lg1"


def project():
    project = json.loads((BASE/"l1/samples/L1正常.json").read_bytes())
    doc = project["document"]
    doc["definitions"].extend(project["materialImports"][0]["materials"])
    doc["flows"].append(dict(id="counter",states=["respond"]))
    doc["events"].append(dict(id="stop",flowId="counter",binding=dict(state="respond"), priority=3,
                              segments=dict(paymentInvocationIds=[],resultInvocationIds=["block"])))
    doc["invocations"].append(dict(id="block",eventId="stop",flowId="counter",
        receiverBinding={"kind":"region","instanceId":"bank"},methodBinding={"methodId":"Z.ADJUST"},
        parameters=dict(kind="balance",key="blocks",delta=1)))
    doc["initialSetup"]["responseRules"] = dict(version="response/1",windows=[
        dict(id="cancelPlay",eventId="play",childFlowId="counter",players=["乙","甲"],
             options=[dict(eventId="stop",priority=3,outcome="cancel")],onExit="discard")])
    return doc


def open_game(doc, resume=None):
    manager=RegionEventSessionManager()
    reply=manager.open(dict(package=doc,entries=[dict(eventId="play")],planSource="author"),resume_path=resume)
    assert reply["ok"],reply
    session=manager.sessions[reply["sessionId"]]
    return manager,session,session.runtime


def submit(m,s,first="",second="",op="resolve"):
    def send(k, operation, **fields):
        params=dict(windowId=s.runtime.responses["current"]["windowId"],**fields)
        a=m.response_command(s.session_id,k,operation,params)
        assert a["ok"],a
        assert a==m.response_command(s.session_id,k,operation,params)
    send("a","submit",player="甲",eventId=first)
    send("b","submit",player="乙",eventId=second)
    send("decision",op)


class ResponseTest(unittest.TestCase):
    def test_resume_before_payment(self):
        doc=project()
        m,s,r=open_game(doc)
        source=r.flow_instance("S")
        before=list(s.port.queue.pending)
        pause=m.schedule_command(s.session_id,"suspend","run")
        self.assertEqual(pause["schedule"]["phase"],"response",pause)
        self.assertEqual(r.state.region("wallet").balances["coin"],5)
        self.assertTrue(r.is_active_flow("counter"))
        with tempfile.TemporaryDirectory() as directory:
            file=Path(directory)/"pending.sqlite"
            m.save_match(s.session_id,file)
            m,s,r=open_game(doc,ResumeMatch(file))
            submit(m,s)
            self.assertEqual(r.flow_instance("S"),source)
            self.assertEqual(s.port.queue.pending,before)
            for i in range(2):
                self.assertTrue(m.schedule_command(s.session_id,"continue"+str(i),"run")["ok"])
            self.assertEqual(r.state.region("wallet").balances["coin"],3)
            self.assertEqual(r.state.placements["C9"].region_id,"D")
            self.assertEqual(len([x for x in r.region_records if x.segment=="payment"]),1)

    def test_counter_priority(self):
        m,s,r=open_game(project())
        req=InvocationRequest(requestId="player",matchId=r.state.match_id,invocationSpecId="shuffle",playerId="甲",**r._context())
        accepted=r.defer_action(s.port,req)
        self.assertEqual(accepted.status,"accepted",accepted)
        self.assertEqual(m.schedule_command(s.session_id,"suspend","run")["schedule"]["phase"],"response")
        submit(m,s,"stop","stop")
        self.assertEqual(r.responses["history"][0]["winner"],"乙")
        self.assertTrue(m.schedule_command(s.session_id,"next","run")["ok"])
        self.assertEqual(r.state.region("bank").balances["blocks"],1)
        self.assertEqual(r.state.region("wallet").balances["coin"],5)
        self.assertEqual(r.state.placements["C9"].region_id,"H")
        self.assertEqual(r.submit_invocation(req).status,"rejected")

    def test_clocks_resume_and_reenter(self):
        doc=project()
        timers = [dict(target=dict(kind="flow", instanceId="S",stateId="S_wait"),timerId=policy,
                       unit="tick",duration=6,start="automatic",suspension=policy,
                       service={"kind":"clock"},allowed=["cancel"],output="empty",
                       delivery="global", **{"while":"always"}) for policy in ("continue","pause")]
        doc["initialSetup"]["hostLifecycle"]=dict(version="host-lifecycle/1",timers=timers,registers=[])
        m,s,r=open_game(doc)
        m.schedule_command(s.session_id,"pause","run")
        self.assertTrue(m.advance_clock(s.session_id,"tick",3)["ok"])
        submit(m,s)
        self.assertEqual({t["timerId"]:t["deadline"] for t in r.state.host_slots["timers"]},{"continue":6,"pause":9})
        self.assertEqual(r.responses["history"][0]["outcome"],"resume")
        m,s,r=open_game(doc)
        m.schedule_command(s.session_id,"other","run")
        stale = r.responses["current"]["windowId"]
        r._mint_instance("S")
        reply=m.response_command(s.session_id,"stale","submit",dict(windowId=stale,player="乙",eventId="stop"))
        self.assertEqual(reply["view"]["history"][-1]["outcome"],"expired")
        self.assertFalse(m.response_command(s.session_id,"stale2","resolve",dict(windowId=stale))["ok"])
        m.schedule_command(s.session_id,"later","run")
        self.assertEqual(r.state.region("wallet").balances["coin"],5)

    def test_completed_event_yields_at_end_then_first_answer_resumes(self):
        doc = project()
        window = doc["initialSetup"]["responseRules"]["windows"][0]
        window.update(timing="after", mode="first")
        window["options"][0]["outcome"] = "resume"
        doc["events"][0]["segments"]["resultInvocationIds"].remove("advance")
        doc["invocations"] = [row for row in doc["invocations"] if row["id"] != "advance"]
        m, s, r = open_game(doc)
        m.schedule_command(s.session_id, "one", "run")
        self.assertEqual(r.state.region("wallet").balances["coin"], 3)
        self.assertEqual(r.state.placements["C9"].region_id, "D")
        window = r.responses["current"]
        args = dict(windowId=window["windowId"])
        self.assertEqual(s.schedule.phase, "response")
        self.assertTrue(m.response_command(s.session_id, "a", "submit", dict(args, player="甲", eventId=""))["ok"])
        self.assertFalse(m.response_command(s.session_id, "b", "submit", dict(args, player="乙", eventId="stop"))["ok"])
        self.assertTrue(m.response_command(s.session_id, "c", "resolve", args)["ok"])
        self.assertEqual(window["sourceInstance"], window["resumed"])
        m.schedule_command(s.session_id, "two", "run")
        self.assertEqual(r.state.region("wallet").balances["coin"], 3)

    def test_clock_closes_missing_seat(self):
        doc = project()
        window = doc["initialSetup"]["responseRules"]["windows"][0]
        window.update(mode="fixed-count", required=2, deadlineTimerId="end")
        clock = dict(target=dict(kind="flow", instanceId="counter",stateId="respond"),timerId="end",
                     unit="tick",duration=3,start="automatic",suspension="continue",
                     service={"kind":"clock"},allowed=["cancel"],output="empty",delivery="global",
                     **{"while":"always"})
        doc["initialSetup"]["hostLifecycle"] = dict(version="host-lifecycle/1",timers=[clock],registers=[])
        m,s,r = open_game(doc)
        m.schedule_command(s.session_id,"one","run")
        args = dict(windowId=r.responses["current"]["windowId"])
        m.response_command(s.session_id,"a","submit", dict(args,player="甲", eventId=""))
        self.assertFalse(m.response_command(s.session_id,"early","resolve",args)["ok"])
        self.assertTrue(m.advance_clock(s.session_id,"tick",3)["ok"])
        self.assertEqual(r.responses["history"][0]["timeout"],["乙"])
        m.schedule_command(s.session_id,"two","run")
        self.assertEqual(r.state.region("wallet").balances["coin"],3)

    def test_recover_once(self):
        doc=project()
        doc["invocations"][-1]["parameters"].update(kind="balance",key="coin",delta=-1)
        doc["events"][-1]["segments"]["paymentInvocationIds"]=["charge"]
        doc["invocations"].append(dict(id="charge",flowId="counter",eventId="stop",
           methodBinding=dict(methodId="Z.ADJUST"),receiverBinding=dict(kind="region",instanceId="wallet"),
           parameters=dict(kind="balance",key="coin",delta=-1)))
        m,s,r=open_game(doc)
        m.schedule_command(s.session_id,"begin","run")
        submit(m,s,"stop")
        row = r.responses["current"]
        self.assertEqual(row["phase"],"failed")
        self.assertEqual(r.state.region("wallet").balances["coin"],4)
        args={"windowId":row["windowId"]}
        self.assertFalse(m.response_command(s.session_id,"retry","resolve",args)["ok"])
        self.assertTrue(m.response_command(s.session_id,"repair","recover",args)["ok"])
        self.assertTrue(m.schedule_command(s.session_id,"next","run")["ok"])
        self.assertEqual(r.state.region("wallet").balances["coin"],2)
