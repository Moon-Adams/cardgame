"""Round settlement through real versioned events and the ordinary host store."""
import json
from pathlib import Path
from unittest import TestCase

from region_event_session import RegionEventSessionManager
from rules_v1.application.observer_service import ObserverService

HERE = Path(__file__).resolve().parents[3]/"reports/codex/initial-demo/lg1/scoring"


def project():
    source = json.loads((HERE/"examples.json").read_bytes())
    players, rounds = source["players"], source["rounds"]
    declarations, calls = [], []
    for i, player in enumerate(players):
        target = dict(kind="player", instanceId=player)
        field = dict(kind="host-field/1", target=target, source="instance", type="integer", unit="point")
        declarations.append(dict(field, id=f"{player}.points", field="points", default=0, writes=["add"], view="public"))
        for name in ("gamePoints", "penalties"):
            value = rounds[0]["observations"][name][i]
            declarations.append(dict(field,id=f"{player}.{name}",field=name,default=value,writes=["set"],view="rule"))
        calls.append(dict(id="next"+player, flowId="settlement", eventId="postPoints", receiverBinding=target,
            methodBinding={"methodId":"H.WRITE"},parameters=dict(fieldPath="gamePoints",operation="set",
                value=rounds[1]["observations"]["gamePoints"][i])))
    seat = dict(row="playerRef")
    nodes = [dict(id="participants",kind="source",source={"kind":"participants"}, limit=4,
                  itemType=dict(type="record", fields=dict(playerRef=dict(type="ref", refKind="player"))))]
    outputs = {}
    for field in ("gamePoints", "penalties"):
        nodes.append(dict(id=field,kind="map", input="participants",limit=4,
            value={"record":{"playerRef":seat, "value":{"read":{"receiver":seat,"field":field}}}}))
        outputs[field] = field
    pipeline = dict(id="frozenScoring",kind="collectionPipeline",version="collection-pipeline/1",
        basis=dict(kind="plan_state",segment="result",at="start"),parameters={},
        limits=dict(sourceRows=4,intermediateRows=4,groups=4,batchRows=4,operations=800),nodes=nodes,outputs=outputs)
    flow = dict(id="settlement",states=["post"])
    event = dict(id="postPoints", flowId=flow["id"], binding=dict(state="post"), priority=1,
                 segments=dict(paymentInvocationIds=[],resultInvocationIds=[c["id"] for c in calls]))
    start = dict(version="flow-start/1",flowId="settlement",entryState="post",groups=[],startEvents=[],
                 states=[dict(id="post",actors=["p1"],input="open",enterEvents=[])])
    doc = dict(schemaVersion="0.2.12",semanticVersion="0.2.12", packageId="roundScores",revision=0,
               definitions=[dict(id=p,kind="player") for p in players],initialSetup=dict(flowStart=start),
               events=[event],flows=[flow],invocations=calls,queries=[*declarations,pipeline,source["author"]])
    return dict(format="cardgame-rules-project",formatVersion="1.0.0",document=doc,materialImports=[])


def game(p, count=2):
    m = RegionEventSessionManager()
    result = m.open(dict(package=p["document"],entries=[dict(eventId="postPoints") for _ in range(count)],planSource="author"))
    if not result["ok"]:
        raise ValueError(str(result)[:1050])
    return m, m.sessions[result["sessionId"]]

class Rounds(TestCase):
    def test_saved_first_round_and_next(self):
        from tempfile import TemporaryDirectory
        from rules_v1.runtime.region_commit import ResumeMatch
        doc = project()
        m, s = game(doc)
        receipt = m.schedule_command(s.session_id, "first", "advance")
        history = s.runtime.state.score_history
        self.assertEqual([r["rank"] for r in history[0]["scores"]], [1,1,3,4])
        with TemporaryDirectory() as folder:
            path = Path(folder) / "round.sqlite"
            m.save_match(s.session_id, path)
            other = RegionEventSessionManager()
            resumed = other.open(dict(package=doc["document"],entries=[dict(eventId="postPoints")],
                                      planSource="author"), resume_path=ResumeMatch(path))
            self.assertTrue(resumed["ok"], resumed)
            s = other.sessions[resumed["sessionId"]]
            self.assertEqual(s.runtime.state.score_history, history)
            self.assertEqual(other.schedule_command(s.session_id,"first","advance"), dict(receipt, replayed=True))
            other.schedule_command(s.session_id,"second","run")
            history2 = s.runtime.state.score_history
            self.assertEqual(history2[0], history[0])
            self.assertEqual([r["total"] for r in history2[1]["scores"]],[3]*4)
            view = ObserverService(s.runtime)
            rows = view.project(view.grant("p2"))["visibleRecords"]
            self.assertEqual(len(rows), 8)
            for r in rows:
                values = {v["fieldId"]:v["value"] for v in r["fields"]}
                self.assertEqual("term.penalty" in values,values["playerId"]=="p2")

    def test_weight_and_result_rollback(self):
        p = project()
        p["document"]["queries"][-1]["terms"][1]["weight"] = -2
        m, s = game(p, 1)
        m.schedule_command(s.session_id, "score", "run")
        self.assertEqual([r["total"] for r in s.runtime.state.score_history[0]["scores"]],[2,2,-1,-7])
        p["document"]["queries"][-1]["totalRange"]["min"] = -4
        m, s = game(p,1)
        m.schedule_command(s.session_id,"overflow","run")
        self.assertEqual(s.port.trace[-1].segment_status,"result_error")
        self.assertFalse(s.runtime.state.host_history)
        self.assertFalse(s.runtime.state.score_history)

    def test_restrict_public_total(self):
        p = project()
        p["document"]["queries"][-1]["view"][1]["audience"] = "self"
        with self.assertRaisesRegex(ValueError,"可见范围"):
            game(p, 1)
