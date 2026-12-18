"""The fee is the last card in H. The original settlement target then expires."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from region_event_session import RegionEventSessionManager
from rules_v1.runtime.region_commit import ResumeMatch
from rules_v1.application.observer_service import _sealed_final
from tests.rules_v1.runtime.test_round_score_integration import project as scores
REGISTER = dict(target=dict(kind="player", instanceId="p1"), registerId="vote", type="string", capacity=2,
                write="replaceOwn", allowed=["write","seal","release"],release="manual",view="owner")


def project():
    p = scores()
    doc = p["document"]
    doc["packageId"] = "settleOnce"
    doc["definitions"].extend([dict(kind="region",id=name,fields=["members"],body=dict(capacities=dict(members=1)))
                                for name in ("H","D")])
    doc["definitions"].append(dict(kind="material",id="fee",body=dict(cardAttributes=dict(rank=dict(type="integer",default=9)))))
    rule = dict(id="end", endInvocationId="finish", reason="最后一张牌已打出", steps=[
        dict(id="total",eventId="transfer",required=True,onFailure="replace",alternativeEventId="postPoints"),
        dict(id="notice",eventId="notify",required=False,onFailure="retry")],
        resultFields=[dict(playerId="p"+str(i), field="points") for i in range(1,5)])
    doc["initialSetup"].update(cards=[dict(id="C9",definitionId="fee")],
        placements=[dict(member="C9",region="H",facing="face_up")],
        hostLifecycle=dict(version="host-lifecycle/1",registers=[dict(REGISTER,default="无人投票")],timers=[]),
        observerRules=[dict(kind="result",id="final",audience=dict(kind="public"),
                            fields={f"p{i}.points":dict(kind="public") for i in range(1,5)})],
        endRules=[rule])
    def transfer(event, key):
        return dict(id=key,flowId="settlement", eventId=event, methodBinding=dict(methodId="Z.TRANSFER"),
                    receiverBinding=dict(kind="region",instanceId="H"),parameters=dict(members=["C9"],target=dict(region="D")))
    for name in ("close","transfer","notify"):
        item = deepcopy(doc["events"][0])
        item.update(id=name,segments=dict(paymentInvocationIds=[],resultInvocationIds=[name+"Call"]))
        if name == "close":
            item["segments"] = dict(paymentInvocationIds=["pay"],resultInvocationIds=["finish"])
            doc["invocations"].extend([transfer(name,"pay"), dict(id="finish",flowId="settlement",eventId=name,
                methodBinding=dict(methodId="M.END"),receiverBinding=dict(kind="match",instanceId="$match"),
                parameters=dict(reason="normal",source=name))])
        else:
            doc["invocations"].append(transfer(name,name+"Call"))
        doc["events"].append(item)
    return p


def open_game(p, path=None):
    m = RegionEventSessionManager()
    config = dict(package=p["document"],entries=[dict(eventId="close"),dict(eventId="close")],planSource="author")
    result = m.open(config, **({"resume_path":ResumeMatch(path)} if path else {}))
    if not result["ok"]:
        raise ValueError(str(result)[:1000])
    return m, m.sessions[result["sessionId"]]


class EndWork(TestCase):
    def test_end_retry_and_seal(self):
        p = project()
        m,s = open_game(p)
        m.schedule_command(s.session_id,"end","run")
        self.assertTrue(s.runtime.state.ending, s.port.trace)
        self.assertEqual(s.runtime.state.member_index()["C9"], "D")
        self.assertFalse(s.port.queue.pending)
        self.assertEqual(len(s.runtime.state.host_slots["releases"]),1)
        row = m.end_command(s.session_id,"attempt","advance",dict(stepId="total"))
        self.assertEqual(row["view"]["steps"][0]["status"],"failed")
        self.assertFalse(m.end_command(s.session_id,"early","seal",{})["ok"])
        self.assertFalse(_sealed_final(s.runtime))
        from rules_v1.application.observer_service import ObserverService
        def result():
            service = ObserverService(s.runtime)
            return service.project(service.grant("p1"))["result"]
        self.assertIsNone(result())
        with TemporaryDirectory() as folder:
            path=Path(folder)/"end.sqlite"
            m.save_match(s.session_id,path)
            m,s=open_game(p,path)
            self.assertEqual(row,m.end_command(s.session_id,"attempt","advance",dict(stepId="total")))
            self.assertFalse(m.end_command(s.session_id,"attempt","recover",dict(stepId="total"))["ok"])
            done=m.end_command(s.session_id,"fix","recover",dict(stepId="total"))
            self.assertEqual(done["view"]["steps"][0]["status"],"done",done)
            self.assertFalse(m.end_command(s.session_id,"stale","recover",dict(stepId="total"))["ok"])
            self.assertEqual(m.end_command(s.session_id,"optional","advance",dict(stepId="notice"))["view"]["steps"][1]["status"],"skipped")
            final=m.end_command(s.session_id,"final","seal",{})
            self.assertTrue(_sealed_final(s.runtime))
            self.assertEqual([r["value"] for r in final["view"]["results"]],[3,3,0,-6])
            m,s=open_game(p,path)
            self.assertEqual([f["value"] for f in result()["fields"]],[3,3,0,-6])
            self.assertEqual(final,m.end_command(s.session_id,"again","seal",{}))
            self.assertEqual(len(s.runtime.state.score_history),1)
            self.assertEqual(len(s.runtime.state.host_slots["releases"]),1)
            self.assertEqual(s.runtime.state.member_index()["C9"], "D")
            self.assertTrue(_sealed_final(s.runtime))
