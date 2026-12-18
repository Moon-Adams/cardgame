"""Reversible inputs on a compiled flow. Exercise actual locks and historical evidence."""
import json
from pathlib import Path
import tempfile
import unittest
from region_event_session import RegionEventSessionManager
from rules_v1.runtime.region_commit import ResumeMatch
from rules_v1.domain import match


def project(kind="integer", mode="fixed-count", **extra):
    path = Path(__file__).resolve().parents[3] / "reports/codex/initial-demo/lg1/c/pattern/qt-project.json"
    doc = json.loads(path.read_bytes())["document"]
    doc["definitions"].append(dict(kind="player", id="p3"))
    config = dict(version="input-collection/1", field="choice", kind=kind, allowReplace=True, allowWithdraw=True)
    if mode == "fixed-count":
        config["required"] = 2
    if kind != "integer":
        config["regionId"] = "board"
    config.update(extra)
    doc["flows"][0]["inputRounds"] = [dict(id="vote", stateId="choose", participantRefs=["p1","p2","p3"],
                                               mode=mode, collection=config)]
    return doc


def open_round(doc, resume=None):
    manager = RegionEventSessionManager()
    opened = manager.open(dict(package=doc, entries=[dict(eventId="turnStart")], planSource="author"),
                          resume_path=resume)
    assert opened["ok"], opened
    session = manager.sessions[opened["sessionId"]]
    def send(cmd, op="submit", player="p1", **extra):
        batch = session.runtime.input_round
        args = {"flowId":"turn"} if op == "open" else {"player":player, "roundId":batch.round_id,
                                                        "generation":batch.view_generation}
        return manager.input_command(session.session_id,cmd,op,{**args,**extra})
    if not resume:
        reply = send("open","open")
        assert reply["ok"], reply
    return session.runtime, send, manager, session


class CollectionTests(unittest.TestCase):
    def test_modes_and_identity(self):
        for mode, count in [("all",3), ("first",1), ("fixed-count",2)]:
            rt, send, m, s = open_round(project(mode=mode, default=7))
            before = rt.input_round.view_generation
            first = send("v1", value=1)
            self.assertTrue(first["ok"], first)
            self.assertEqual(send("v1",value=1,generation=before), first)
            self.assertFalse(send("v1",value=2,generation=before)["ok"])
            self.assertFalse(send("stale",value=3,generation=before)["ok"])
            self.assertTrue(send("edit",value=2)["ok"])
            self.assertTrue(send("undo","withdraw")["ok"])
            for n in range(count):
                r = send(str(n),player=["p3","p2","p1"][n],value=n)
                self.assertTrue(r["ok"], r)
            self.assertTrue(send("change",player="p3",value=4)["ok"])
            r = send("seal","lock")
            self.assertTrue(r["ok"], r)
            self.assertEqual(r["view"]["order"], ["p3","p2","p1"][:count])
            self.assertEqual(rt.locked_snapshot("turn")["p1"]["choice"],2 if count==3 else 7)
            self.assertFalse(send("late","withdraw",player="p3")["ok"])

    def test_permutation_invalidated(self):
        rt, send, _, _ = open_round(project("permutation","first"))
        keys = send("see","view")["view"]["choices"]
        self.assertTrue(send("sort",value=keys[::-1])["ok"])
        rt.state = match.flip_batch(rt.state,"board",(keys[0],),"face_down")
        from dataclasses import replace
        rt.state = rt.state.with_placement(keys[0],replace(rt.state.placements[keys[0]],membership_revision=9))
        self.assertFalse(send("lock","lock")["ok"])
        self.assertEqual(rt.input_round.responses,{})

    def test_zero_and_reopen(self):
        doc = project("allocation","first",total=6)
        rt, send, m, s = open_round(doc)
        self.assertFalse(send("bad",value={"high":3})["ok"])
        self.assertTrue(send("good",value={"high":6})["ok"])
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)/"inputs.sqlite"
            m.save_match(s.session_id,path)
            rt, send, _, _ = open_round(doc,ResumeMatch(path))
            self.assertTrue(send("seal","lock")["ok"])
            self.assertEqual(rt.locked_snapshot("turn")["p1"]["choice"]["low"],0)

    def test_select_interpretation(self):
        rt, send, _, _ = open_round(project("pattern","first",dictionary={"id":"ladder","version":"4"}))
        members = ["high","low","next"]
        result = send("try","explain",members=members)
        self.assertTrue(result["ok"],result)
        choices = result["view"]["explanations"]
        self.assertEqual(len(choices),2)
        for j, row in enumerate(choices):
            self.assertTrue(send(str(j),value=dict(members=members,explanationId=row["id"]))["ok"])
        self.assertTrue(send("done","lock")["ok"])
        self.assertEqual(rt.input_history[-1]["values"]["p1"]["choice"]["explanationId"],choices[-1]["id"])
        from rules_v1.query.pattern_session import PatternSession
        session=PatternSession(rt)
        req = dict(mode="recognize",dictionary={"id":"ladder","version":"4"},basis=session.freeze_locked_input(),
                   members=[dict(kind="card",matchId=rt.state.match_id,instanceId=k) for k in members])
        self.assertEqual(len(session.query(req, actor_id="p1", flow_id="turn")["candidates"]),2)
        self.assertNotIn("candidates",session.query(req, actor_id="p2", flow_id="turn"))

    def test_no_winning_play(self):
        doc = project("pattern","first",dictionary={"id":"ladder","version":"4"},tableRegionId="table",onEmpty="finish")
        doc["definitions"].append(dict(kind="region",id="table"))
        doc["initialSetup"]["placements"][-1]["region"]="table"
        rt,send,_,_=open_round(doc)
        self.assertTrue(send("go","lock")["ok"])
        self.assertEqual(rt.flow_states["turn"],"finish")

    def test_cutoff_and_fallback(self):
        doc = project(onTimeout="finish",default=4)
        doc["initialSetup"]["hostLifecycle"] = {
            "version":"host-lifecycle/1","registers":[],
            "timers":[dict(target={"kind":"match","instanceId":"$match"},timerId="v",
                           unit="tick",duration=3,start="automatic",suspension="continue",
                           service={"kind":"input","id":"vote"},allowed=["cancel"],output="empty",
                           delivery="global", **{"while":"always"})]}
        rt,send,m,s = open_round(doc)
        self.assertTrue(send("first",value=3)["ok"])
        reply = m.advance_clock(s.session_id,"at",3)
        self.assertTrue(reply["ok"],reply)
        self.assertFalse(send("late",player="p2",value=2)["ok"])
        self.assertEqual(rt.input_history[-1]["values"]["p2"]["choice"],4)
        self.assertEqual(rt.input_history[-1]["deadlines"][0][-1],1)
        self.assertEqual(rt.flow_states["turn"],"finish")

        rt.enter_state("turn","choose")
        self.assertTrue(send("reopen","open")["ok"])
        self.assertTrue(send("new-input",value=8)["ok"])

    def test_missing_and_empty(self):
        rt,send,_,_ = open_round(project(onMissing="finish"))
        from dataclasses import replace
        rt.state = replace(rt.state, participation={"p3":"left"})
        result = send("go","lock")
        self.assertTrue(result["ok"],result)
        self.assertEqual(rt.flow_states["turn"],"finish")
        doc = project("allocation","first",total=1,onEmpty="finish")
        doc["initialSetup"]["placements"] = []
        rt,send,_,_=open_round(doc)
        self.assertTrue(send("empty","lock")["ok"])
        self.assertEqual(rt.input_history[-1]["reason"],"onEmpty")

    def test_table_and_locked_evidence(self):
        doc = project("pattern","first",dictionary={"id":"ladder","version":"4"},tableRegionId="table")
        doc["definitions"].append(dict(kind="region", id="table"))
        doc["initialSetup"]["placements"][0]["region"]="table"
        rt,send,_,_=open_round(doc)
        high = send("compare","explain",members=["next"])
        self.assertTrue(high["ok"], high)
        proposal = dict(members=["next"],explanationId=high["view"]["explanations"][0]["id"])
        self.assertTrue(send("pick",value=proposal)["ok"])
        rt.state.cardValues["low"]["rank"]=10
        self.assertFalse(send("stale","lock")["ok"])
        self.assertFalse(send("too-low","explain",members=["next"])["ok"])
        rt.state.cardValues["low"]["rank"]=8
        self.assertTrue(send("again",value=proposal)["ok"])
        rt.revision += 1
        self.assertTrue(send("yes","lock")["ok"])
        self.assertEqual(rt.locked_snapshot("turn")["p1"]["choice"]["members"],["next"])
        rt.state.cardValues["next"]["rank"]=10
        self.assertEqual(rt.input_history[-1]["values"]["p1"]["choice"]["cards"]["next"]["rank"],9)

    def test_wrong_state_lock(self):
        rt,send,_,_ = open_round(project(mode="first"))
        self.assertTrue(send("first",value=3)["ok"])
        rt.enter_state("turn","choose")
        self.assertFalse(send("no","lock")["ok"])
        self.assertEqual(rt.input_history,[])
