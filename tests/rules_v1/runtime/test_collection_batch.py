"""Real saved segments, with the two authored graphs shared with E03b-接口."""
import json
from pathlib import Path
import unittest
from region_event_session import RegionEventSessionManager
from rules_v1.application.observer_service import ObserverService

ROOT = Path(__file__).resolve().parents[3]/"reports/codex/initial-demo/lg1/pipeline"


def project(name, counts=(1,2,3,1,2), color="red", number=3, mode="color"):
    example = json.loads((ROOT/"examples.json").read_bytes())[name]
    q = example["query"]
    players = ["p"+str(i+1) for i in range(len(counts) if name == "pudding" else 2)]
    definitions = [dict(kind="player", id=p) for p in players]
    setup = dict(cards=[], placements=[])
    actions = []
    event = dict(id=name, flowId="table", binding=dict(state="play"), control=dict(transition="end"), priority=1,
                 segments=dict(paymentInvocationIds=[], resultInvocationIds=[]))
    doc = dict(schemaVersion="0.2.12", semanticVersion="0.2.12", packageId="collection", revision=0,
               definitions=definitions, flows=[dict(id="table",states=["play","end"])],
               events=[event], invocations=actions, initialSetup=setup, queries=[q])
    if name == "pudding":
        q["nodes"].extend([
            dict(id="zones",kind="distinct",input="players",limit=5,
                 key={"read":{"receiver":{"row":"playerRef"},"field":"puddingRegion"}}),
            dict(id="zoneCount",kind="count",input="zones"),
            dict(id="enoughSeats",kind="scalar",value={"op":"and","args":[
                {"op":"ge","args":[{"node":"playerCount"},{"literal":2}]},
                {"op":"eq","args":[{"node":"playerCount"},{"node":"zoneCount"}]}]})])
        q["outputs"]["validTable"] = "enoughSeats"
        q["batches"][0]["guardOutput"] = "validTable"
        definitions.append(dict(kind="material", id="pudding",body=dict(cardAttributes={"n":dict(type="integer",default=0)})))
        for i,p in enumerate(players):
            zone = f"z{i}"
            definitions.append(dict(kind="region", id=zone))
            for j in range(counts[i]):
                key = f"c{i}x{j}"
                setup["cards"].append(dict(id=key, definitionId="pudding"))
                setup["placements"].append(dict(member=key, region=zone))
            host = dict(kind="host-field/1", target=dict(kind="player", instanceId=p))
            doc["queries"].extend([
                dict(host, id=p+"Source", field="puddingRegion", type="string", default=zone, view="rule", source="fixed", writes=[]),
                dict(host, id=p+"Score", field="score", type="integer",default=0,view="public",source="instance",writes=["add"])])
    else:
        colors, numbers = example["inputs"].values()
        parameters = dict(hand="hand", target="p2", color=color, number=number, hintKind=mode)
        b = q["batches"][0]
        b["bind"] = {k:dict(source="literal",value=v) for k,v in parameters.items()}
        b["arguments"]["value"] = b["bind"]["target"]
        fields = dict(color=dict(q["parameters"]["color"],default="red"), number=dict(type="integer",default=1))
        for field in ("knownColorTo", "knownNumberTo"):
            fields[field] = dict(type="ref",refKind="player",writes={"H.WRITE":["set"]},default="p1")
        definitions.extend([dict(kind="material",id="deck",body=dict(cardAttributes=fields)),
                            dict(kind="material",id="hintPoint",body=dict(materialKind="resource")),
                            dict(kind="region", id="hand"),dict(kind="region",id="tokens")])
        for i, (c,n) in enumerate(zip(colors,numbers),1):
            setup["cards"].append(dict(id=f"c{i}",definitionId="deck",values=dict(color=c,number=n)))
            setup["placements"].append(dict(member=f"c{i}",region="hand"))
        setup["matchOptions"] = dict(version="match-options/1",regions={"hand":dict(ordered=True,memberKinds=["card"])})
        setup["resourceRules"] = dict(version="resource-rules/1", resources=[
            dict(definitionId="hintPoint",stores=[dict(region="tokens",kind="balance",initial=2,min=0,max=9)],unit="枚",precision=0)],conversions=[])
        setup["observerRules"] = [dict(id="hintRecipients",kind="group",players=["p2"]),
               dict(id="hand",kind="region",audience=dict(kind="public"),
                    positionAudience=dict(kind="public"), identityAudience=dict(kind="player",playerId="p1"))]
        actions.append(dict(id="useHint",eventId=name,flowId="table",
                     receiverBinding=dict(kind="region",instanceId="tokens"),methodBinding=dict(methodId="Z.ADJUST"),
                     parameters=dict(kind="balance",key="hintPoint",delta=-1)))
        event["segments"]["resultInvocationIds"] = ["useHint"]
    return dict(format="cardgame-rules-project",formatVersion="1.0.0",document=doc,materialImports=[])


def play(p):
    doc = p["document"]
    manager = RegionEventSessionManager()
    opened = manager.open(dict(package=doc,entries=[dict(eventId=doc["events"][0]["id"])],planSource="author"))
    if not opened["ok"]:
        raise ValueError(str(opened)[:1000])
    s = manager.sessions[opened["sessionId"]]
    manager.schedule_command(s.session_id,"run","run")
    return s


class CollectionBatchTests(unittest.TestCase):
    def test_all_matches_and_private_disclosure(self):
        s = play(project("hint"))
        r = s.runtime
        self.assertEqual(r.state.region("tokens").balances["hintPoint"], 1, str(s.port.trace)[-700:])
        service = ObserverService(r)
        public = service.project(service.grant("p1"))
        self.assertFalse(public["visibleRecords"])
        private = service.project(service.grant("p2"))
        self.assertEqual(private["visibleRecords"][0]["fields"][-1]["value"], "1、3、5")
        self.assertEqual([k for k,v in r.state.cardValues.items() if v.get("knownColorTo")=="p2"],["c1","c3","c5"])

    def test_empty_or_second_write_fails_without_using_token(self):
        from copy import deepcopy
        for case in ("empty","second","budget","source"):
            p = project("hint",color="white" if case=="empty" else "red")
            d = p["document"]
            if case == "second":
                other = deepcopy(d["definitions"][2])
                other["id"] = "blocked"
                del other["body"]["cardAttributes"]["knownColorTo"]["writes"]
                d["definitions"].append(other)
                d["initialSetup"]["cards"][2]["definitionId"] = other["id"]
            if case == "budget":
                d["queries"][0]["limits"]["operations"] = 2
            if case == "source":
                d["queries"][0]["nodes"][0]["limit"] = 4
            s = play(p)
            self.assertEqual(s.runtime.state.region("tokens").balances["hintPoint"], 2,case)
            self.assertEqual(s.port.trace[-1].segment_status,"result_error")
            self.assertFalse(s.runtime.state.batch_history)
            self.assertNotEqual(s.runtime.state.cardValues["c1"].get("knownColorTo"), "p2")

    def test_hidden_order_hides_complete_disclosure(self):
        p = project("hint",mode="number")
        p["document"]["initialSetup"]["observerRules"][1]["positionAudience"] = dict(kind="player",playerId="p1")
        s = play(p)
        self.assertEqual(s.runtime.state.batch_history[0]["disclosures"][0]["fields"]["positions"],[2])
        view = ObserverService(s.runtime)
        self.assertEqual(view.project(view.grant("p2"))["visibleRecords"],[])

    def test_score_requires_separate_zones_and_multiple_players(self):
        shared = project("pudding")
        shared["document"]["queries"][3]["default"] = "z0"
        for p in (shared,project("pudding",(1,))):
            s = play(p)
            self.assertFalse(s.runtime.state.host_history)
            self.assertEqual(s.port.trace[-1].segment_status,"result_error")

    def test_group_and_tie(self):
        for counts, expected in [((1,2,3,1,2),[-3,0,6,-3,0]),((1,1,1,1,1),[0]*5),((0,2),[0,6])]:
            with self.subTest(counts=counts):
                s = play(project("pudding", counts))
                self.assertEqual(len(s.runtime.state.host_history),len(counts),str(s.port.trace)[-640:])
                self.assertEqual([s.runtime.state.host_values[p+"Score"][p] for p in s.runtime.state.players],expected)
