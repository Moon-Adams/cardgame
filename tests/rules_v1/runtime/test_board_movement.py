"""Map movement through real event chain and journal, including the next-location barrier."""
from pathlib import Path
import tempfile
import unittest

from rules_v1.domain import match
from rules_v1.runtime.board_movement import map_query
from rules_v1.runtime.region_commit import ResumeMatch
from tests.rules_v1.runtime.test_host_fields import open_match, subscription_document


def route_doc():
    doc = subscription_document()
    doc["definitions"].extend([
        {"id": name, "kind": "region"} for name in ("start", "middle", "finish")])
    doc["definitions"].extend([
        {"id":"board", "kind":"material","body":{"materialKind":"map","map":{"locations":["A","B","C"]}}},
        {"id":"pawn", "kind":"material","body":{"materialKind":"pawn"}}])
    setup = doc["initialSetup"]
    setup["materials"] = [dict(id=k,definitionId=template) for k, template in
                          (("route","board"), ("red","pawn"), ("blue","pawn"))]
    setup["placements"] += [dict(member=p, region="start") for p in ("red","blue")]
    setup["movementRules"] = {"version":"movement/1", "routes":[dict(
        mapId="route", pieces=["red", "blue"], ring=False,
        stops=[dict(locationId="A", regionId="start"), dict(locationId="B", regionId="middle", eventId="arrive"),
               dict(locationId="C", regionId="finish")])]}
    doc["events"][0]["segments"]["resultInvocationIds"] = ["roll"]
    doc["invocations"] = [dict(id="roll", flowId="game",eventId="move",parameters={"steps":2},
                               receiverBinding={"kind":"material","instanceId":"blue"},
                               methodBinding={"methodId":"T.MOVE"})]
    doc["events"].append(dict(id="arrive", flowId="game",binding={"state":"S_wait"},priority=4,
                               segments=dict(paymentInvocationIds=[],resultInvocationIds=["charge"])))
    listener = doc["events"][1]
    listener["trigger"]["eventId"] = "arrive"
    listener["binding"]["state"] = "S_wait"
    listener["segments"]["resultInvocationIds"] = ["change"]
    for key in ("quota", "condition","control"):
        listener.pop(key, None)
    for key, event, delta in (("charge","arrive",3),("change","respond",-1)):
        doc["invocations"].append(dict(id=key, eventId=event,flowId="game",
            receiverBinding={"kind":"region","instanceId":"middle"}, methodBinding={"methodId":"Z.ADJUST"},
            parameters={"key":"credit","kind":"balance","delta":delta}))
    return doc


class MovementTests(unittest.TestCase):
    def test_walk_all_keeps_each_intermediate_step_and_legacy_mode(self):
        for enabled in (False, True):
            with self.subTest(enabled=enabled):
                doc = route_doc()
                rules = doc["initialSetup"]["movementRules"]
                rules["routes"][0]["stops"][1].pop("eventId")
                if enabled:
                    rules.update(version="movement/2", walkAll=["roll"])
                manager, session = open_match(doc)
                manager.schedule_command(session.session_id, "go", "advance")
                state = session.runtime.state
                self.assertEqual(state.placements["blue"].region_id, "finish" if enabled else "middle")
                self.assertEqual(state.placements["red"].region_id, "start")
                records = state.movement_data["records"]
                self.assertEqual([r["region"] for r in records if r["operation"] == "step"],
                                 ["middle", "finish"] if enabled else ["middle"])
                self.assertEqual(state.movement_data["active"]["blue"]["phase"],
                                 "complete" if enabled else "ready")

    def test_walk_all_cannot_skip_an_arrival_or_use_another_method(self):
        from rules_v1.compiler.board_movement import compile_movement
        for action in ("roll", "change", "unknown"):
            doc = route_doc()
            doc["initialSetup"]["movementRules"].update(version="movement/2", walkAll=[action])
            with self.assertRaises(ValueError):
                compile_movement(doc)

    def test_landing_returns_other_groups_only_on_the_last_selected_stop(self):
        for steps, locations, returned in ((2, ["B","C"], ["red","gold"]), (2, ["B"], []),
                                            (1, ["B","C"], ["passing"])):
            with self.subTest(steps=steps, locations=locations):
                doc = route_doc()
                doc["invocations"][0]["parameters"]["steps"] = steps
                setup = doc["initialSetup"]
                rules = setup["movementRules"]
                rules.update(version="movement/2", walkAll=["roll"])
                route = rules["routes"][0]
                route["stops"][1].pop("eventId")
                next(row for row in setup["placements"] if row["member"] == "red")["region"] = "finish"
                for piece in ("gold", "ally", "visitor", "passing"):
                    route["pieces"].append(piece)
                    setup["materials"].append(dict(id=piece, definitionId="pawn"))
                    setup["placements"].append(dict(member=piece, region="middle" if piece == "passing" else "finish"))
                setup["landingRules"] = [dict(version="landing/1", mapId="route", locations=locations,
                    groups=[dict(id="sky", homeRegion="start", pieces=["blue", "ally"]),
                            dict(id="sun", homeRegion="start", pieces=["red", "gold", "passing"])])]
                manager, session = open_match(doc)
                manager.schedule_command(session.session_id, "go", "advance")
                state = session.runtime.state
                self.assertEqual(state.placements["blue"].region_id, "middle" if steps == 1 else "finish")
                for piece in ("red", "gold", "ally", "visitor", "passing"):
                    original = "middle" if piece == "passing" else "finish"
                    self.assertEqual(state.placements[piece].region_id, "start" if piece in returned else original)
                self.assertCountEqual([r["piece"] for r in state.movement_data["records"]
                                       if r["operation"] == "return"], returned)

    def test_dynamic_move(self):
        for kind in ("piece", "integer", "roll"):
            with self.subTest(kind=kind):
                doc = route_doc()
                setup = doc["initialSetup"]
                binding = dict(invocationId="roll")
                setup["movementRules"]["bindings"] = [binding]
                if kind == "roll":
                    doc["definitions"].append(dict(id="dice",kind="material",body={"materialKind":"die"}))
                    setup["materials"].append(dict(id="die",definitionId="dice"))
                    setup["placements"].append(dict(member="die",region="start"))
                    setup["facilityDice"] = dict(version="facility-dice/1",facilities=[],rolls=[],
                        dice=[dict(instanceId="die",faces=[dict(id="one",value=1),dict(id="also",value=1)])])
                    doc["invocations"].append(dict(id="random",flowId="game",eventId="move",
                        methodBinding=dict(methodId="T.ROLL"),parameters={},
                        receiverBinding=dict(kind="material", instanceId="die")))
                    doc["events"][0]["segments"]["resultInvocationIds"].insert(0,"random")
                    binding["rollId"]="random"
                else:
                    spec = dict(version="input-collection/1",kind=kind,field="chosen",allowReplace=True,allowWithdraw=True)
                    if kind == "piece":
                        spec.update(regionId="start")
                    doc["flows"][0]["inputRounds"] = [dict(id="choose", stateId="S_wait", participantRefs=["p1"],
                                                          mode="first",collection=spec)]
                    binding.update(player="p1",inputId="choose")
                m,session = open_match(doc)
                sid,rt=session.session_id,session.runtime
                if kind != "roll":
                    params=dict(flowId="game",player="p1",value="red" if kind == "piece" else 1)
                    for op in ("open","submit","lock"):
                        reply=m.input_command(sid,op,op,params.copy())
                        self.assertTrue(reply["ok"],reply)
                        params.update({k:reply["view"][k] for k in ("generation","roundId")})
                reply = m.schedule_command(sid,"go","advance")
                who = "red" if kind == "piece" else "blue"
                self.assertEqual(rt.state.placements[who].region_id,"middle",str(reply)[:350])
                self.assertEqual(len(rt.state.movement_data["active"][who]["route"]),3 if kind=="piece" else 2)

    def test_work_before_next_step(self):
        doc = route_doc()
        manager, s = open_match(doc)
        sid, rt = s.session_id, s.runtime
        self.assertEqual(map_query(rt,"route","distance",{"locationId":"A","to":"C"}), 2)
        for i in range(10):
            outcome = manager.schedule_command(sid, f"tick-{i}", "advance")
            self.assertTrue(outcome["ok"], outcome)
            row = rt.state.movement_data["active"]["blue"]
            if row["phase"] == "ready":
                break
            self.assertFalse(manager.advance_movement(sid, f"early-{i}", "blue")["ok"])
        self.assertEqual([e.event_id for e in s.port.trace], ["move","arrive","respond"])
        self.assertEqual(rt.state.region("middle").balances["credit"], 2)
        edge = next(r for r in rt.state.movement_data["records"] if r["operation"] == "derived")
        self.assertEqual(edge["parent"], s.port.trace[1].instance_id)
        self.assertEqual(edge["children"], [s.port.trace[2].instance_id])
        self.assertTrue(set(edge["children"]) <= set(row["settled"]))
        self.assertEqual(rt.state.placements["red"].region_id, "start")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"move.sqlite"
            manager.save_match(sid,path)
            restored, other = open_match(doc, ResumeMatch(path))
            result = restored.advance_movement(other.session_id, "continue", "blue")
            self.assertTrue(result["ok"], result)
            self.assertEqual(result,restored.advance_movement(other.session_id,"continue","blue"))
            self.assertEqual(other.runtime.state.placements["blue"].region_id, "finish")
        rt.state = match.transfer_members(rt.state,"middle","finish",("blue",))
        rt.state = match.transfer_members(rt.state,"finish","middle",("blue",))
        self.assertFalse(manager.advance_movement(sid,"stale","blue")["ok"])
