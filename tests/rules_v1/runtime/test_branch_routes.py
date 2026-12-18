"""Saved branch rules through the authoritative movement and settlement entry points."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from rules_v1.domain import match
from rules_v1.compiler.branch_routes import compile_branches
from rules_v1.compiler.host_fields import compile_fields, FieldError
from rules_v1.runtime.host_fields import read_field
from rules_v1.runtime.region_commit import ResumeMatch
from region_event_session import RegionEventSessionManager
from tests.rules_v1.runtime.test_round_score_integration import project as round_project


def _event(event, priority, *calls):
    return dict(id=event, flowId="game", priority=priority, binding=dict(state="S_wait"),
                segments=dict(paymentInvocationIds=[], resultInvocationIds=list(calls)))


def _call(invocation, event, method, receiver_kind, receiver, **params):
    return dict(id=invocation, flowId="game", eventId=event, parameters=params,
                methodBinding=dict(methodId=method), receiverBinding=dict(kind=receiver_kind, instanceId=receiver))


def _stop(location, region, **extras):
    return dict(locationId=location, regionId=region, **extras)


def _route_document():
    move, arrive, listener = _event("move", 5, "roll"), _event("arrive", 4, "charge"), _event("respond", 3, "change")
    listener.update(trigger=dict(kind="region_segment_committed", eventId="arrive", segment="result"),
                    subscriptionScope="match")
    stations = [_stop("A", "start"), _stop("B", "middle", eventId="arrive"), _stop("X", "alternate"),
                _stop("C", "finish")]
    definitions = [dict(id=player, kind="player") for player in ("p1", "p2")]
    definitions += [dict(id=stop["regionId"], kind="region") for stop in stations]
    definitions += [
        dict(id="board", kind="material", body=dict(materialKind="map", map=dict(locations=["A", "B", "X", "C"]))),
        dict(id="pawn", kind="material", body=dict(materialKind="pawn")),
        dict(id="dieType", kind="material", body=dict(materialKind="die")),
    ]
    start = dict(version="flow-start/1", flowId="game", entryState="S_wait", groups=[], startEvents=[],
                 states=[dict(id="S_wait", actors=["p1"], input="open", enterEvents=[])])
    movement = dict(version="movement/1", routes=[dict(mapId="route", pieces=["blue", "red"], ring=False,
                                                      stops=stations)])
    setup = dict(flowStart=start, movementRules=movement,
                 materials=[dict(id=id, definitionId=template) for id, template in
                            (("blue", "pawn"), ("red", "pawn"), ("route", "board"))],
                 placements=[dict(member=pawn, region="start") for pawn in ("blue", "red")])
    return dict(schemaVersion="0.2.12", semanticVersion="0.2.12", packageId="branch-race", revision=0,
                definitions=definitions, initialSetup=setup, events=[move, arrive, listener],
                flows=[dict(id="game", states=["S_wait"])],
                invocations=[
                    _call("roll", "move", "T.MOVE", "material", "blue", steps=2),
                    _call("charge", "arrive", "Z.ADJUST", "region", "middle", key="credit", kind="balance", delta=3),
                    _call("change", "respond", "Z.ADJUST", "region", "middle", key="credit", kind="balance", delta=-1),
                ])


def project(*, choice="left", steps=2, overshoot="stay", dice=True):
    doc = _route_document()
    setup = doc["initialSetup"]
    setup["tableSetup"] = dict(version="table-setup/1", seats={}, relations=[
        dict(kind="material", id=pawn, owner=owner, controllers=["p1"])
        for pawn, owner in (("blue", "p1"), ("red", "p2"))
    ])
    if dice:
        setup["materials"].append(dict(id="die", definitionId="dieType"))
        setup["placements"].append(dict(member="die", region="start"))
        setup["facilityDice"] = dict(version="facility-dice/1", facilities=[], rolls=[], dice=[
            dict(instanceId="die", faces=[dict(id="faceOne", value=steps), dict(id="faceTwo", value=steps)])
        ])
        doc["invocations"].append(dict(id="throw", flowId="game", eventId="move", parameters={},
                                       methodBinding=dict(methodId="T.ROLL"),
                                       receiverBinding=dict(kind="material", instanceId="die")))
        doc["events"][0]["segments"]["resultInvocationIds"].insert(0, "throw")
        setup["movementRules"]["bindings"] = [dict(invocationId="roll", rollId="throw")]
    else:
        doc["invocations"][0]["parameters"]["steps"] = steps
    setup["branchRules"] = [dict(id="fork", invocationId="roll", pathId=choice, finish="C",
                                 overshoot=overshoot, limit=10, finishField="finishes",
                                 paths=[dict(id="left", locations=["A", "B", "C"]),
                                        dict(id="right", locations=["A", "X", "C"])])]
    doc["queries"] = [dict(kind="host-field/1", id=player + "Finishes", field="finishes",
                           target=dict(kind="player", instanceId=player), source="instance", type="integer",
                           default=0, min=0, max=4, writes=["add"], view="public", unit="point")
                      for player in ("p1", "p2")]
    return dict(format="cardgame-rules-project", formatVersion="1.0.0", document=doc, materialImports=[])


def open_match(doc, resume=None):
    manager = RegionEventSessionManager()
    opened = manager.open(dict(package=doc, entries=[dict(eventId="move")], planSource="author"),
                          resume_path=resume)
    assert opened["ok"], opened
    return manager, manager.sessions[opened["sessionId"]]


def _rank_project():
    doc = project(steps=1, dice=False)["document"]
    setup = doc["initialSetup"]
    setup["branchRules"][0]["paths"][0]["locations"] = ["A", "C"]
    red = dict(deepcopy(setup["branchRules"][0]), id="redFork", invocationId="redMove")
    setup["branchRules"].append(red)
    doc["invocations"].append(dict(deepcopy(doc["invocations"][0]), id="redMove",
                                   receiverBinding=dict(kind="material", instanceId="red")))
    doc["events"][0]["segments"]["resultInvocationIds"].append("redMove")
    # The rank event is independently queued after the move. Both writes in that
    # move have committed before the score query observes the same board.
    score_doc = round_project()["document"]
    fields = [row for row in score_doc["queries"] if row.get("field") == "points"
              and row["target"]["instanceId"] in ("p1", "p2")]
    pipeline, rule = score_doc["queries"][-2:]
    pipeline["nodes"] = pipeline["nodes"][:2]
    pipeline["nodes"][1]["value"]["record"]["value"]["read"]["field"] = "finishes"
    pipeline["outputs"] = {"gamePoints": "gamePoints"}
    rule["placement"]["settlementFlowId"] = "game"
    rule["terms"] = rule["terms"][:1]
    rule["view"] = [row for row in rule["view"] if row["field"] != "term.penalty"]
    doc["queries"] += [*fields, pipeline, rule]
    doc["events"].append(dict(id="postPoints", flowId="game", binding=dict(state="S_wait"), priority=1,
                              segments=dict(paymentInvocationIds=[], resultInvocationIds=[])))
    return doc


class BranchRoutesTests(unittest.TestCase):
    def test_two_fixed_routes_can_share_a_stop_and_have_different_finishes(self):
        doc = project(dice=False)["document"]
        setup = doc["initialSetup"]
        setup["placements"][1]["region"] = "finish"
        movement = setup["movementRules"]
        movement["routes"][0]["stops"][1].pop("eventId")
        movement.update(version="movement/2", walkAll=["roll", "other"])
        doc["events"][0]["segments"]["resultInvocationIds"].append("other")
        doc["invocations"].append(_call("other", "move", "T.MOVE", "material", "red", steps=2))
        setup["branchRules"] = [
            dict(id=key + "Way", invocationId=key, routeOptionsVersion=3, mode="fixed", pathId="main",
                 finish=stops[-1], overshoot="bounce", limit=10, paths=[dict(id="main", locations=stops)])
            for key, stops in (("roll", ["A", "X", "C"]), ("other", ["C", "X", "B"]))]
        manager, session = open_match(doc)
        self.assertTrue(manager.schedule_command(session.session_id, "roll", "run")["ok"])
        board = session.runtime.state
        self.assertEqual((board.placements["blue"].region_id, board.placements["red"].region_id),
                         ("finish", "middle"))
        self.assertEqual([(r["piece"], r["locationId"]) for r in board.movement_data["records"]
                          if r["operation"] == "step"], [("blue", "X"), ("blue", "C"), ("red", "X"), ("red", "B")])
        setup["branchRules"][0].pop("mode")
        setup["branchRules"][0]["routeOptionsVersion"] = 2
        with self.assertRaises(FieldError):
            compile_branches(doc, [])

    def test_same_dice_selected_path_and_resume_exact_finish(self):
        roll_results = []
        for choice, region in (("left", "middle"), ("right", "alternate")):
            with self.subTest(choice=choice):
                doc = project(choice=choice)["document"]
                manager, session = open_match(doc)
                sid, runtime = session.session_id, session.runtime
                self.assertTrue(manager.schedule_command(sid, "go", "run")["ok"])
                self.assertEqual(runtime.state.placements["blue"].region_id, region)
                self.assertEqual(runtime.state.placements["red"].region_id, "start")
                self.assertEqual(runtime.state.movement_data["active"]["blue"]["phase"], "ready")
                self.assertEqual(runtime.state.region("middle").balances.get("credit", 0),
                                 2 if choice == "left" else 0)
                self.assertEqual(read_field(runtime, "p1Finishes"), 0)
                roll_results.append([row["value"] for row in runtime.state.facility_dice["records"][0]["results"]])
                with TemporaryDirectory() as directory:
                    path = Path(directory) / "branch.sqlite"
                    manager.save_match(sid, path)
                    resumed, saved = open_match(doc, ResumeMatch(path))
                    receipt = resumed.advance_movement(saved.session_id, "continue", "blue")
                    self.assertTrue(receipt["ok"], receipt)
                    self.assertEqual(receipt, resumed.advance_movement(saved.session_id, "continue", "blue"))
                    self.assertEqual(saved.runtime.state.placements["blue"].region_id, "finish")
                    self.assertEqual(read_field(saved.runtime, "p1Finishes"), 1)
                    self.assertEqual(read_field(saved.runtime, "p2Finishes"), 0)
                    self.assertEqual(len(saved.runtime.state.host_history), 1)
                    _, reopened = open_match(doc, ResumeMatch(path))
                    self.assertEqual(reopened.runtime.state.host_history, saved.runtime.state.host_history)
                    self.assertEqual(reopened.runtime.state.movement_data["branchFinishes"],
                                     saved.runtime.state.movement_data["branchFinishes"])
        self.assertEqual(roll_results, [[2], [2]])

    def test_stay_bounce_and_visit_budget(self):
        for policy, locations in (("stay", []), ("bounce", ["X", "C", "X"])):
            with self.subTest(policy=policy):
                doc = project(choice="right", steps=3, overshoot=policy, dice=False)["document"]
                manager, session = open_match(doc)
                sid, runtime = session.session_id, session.runtime
                manager.schedule_command(sid, "go", "run")
                for index in range(1, len(locations)):
                    self.assertTrue(manager.advance_movement(sid, f"next-{index}", "blue")["ok"])
                moved = runtime.state.movement_data
                self.assertEqual([r["locationId"] for r in moved["records"] if r["operation"] == "step"], locations)
                self.assertEqual(runtime.state.placements["blue"].region_id, "alternate" if locations else "start")
                self.assertEqual(runtime.state.placements["red"].region_id, "start")
                self.assertFalse(runtime.state.host_history)
        doc = project(choice="right", steps=3, overshoot="bounce")["document"]
        doc["initialSetup"]["branchRules"][0]["limit"] = 2
        manager, session = open_match(doc)
        manager.schedule_command(session.session_id, "go", "run")
        self.assertEqual(session.port.trace[-1].segment_status, "result_error")
        self.assertFalse(session.runtime.state.facility_dice)
        self.assertEqual(session.runtime.state.placements["blue"].region_id, "start")

    def test_finish_write_failure_preserves_previous_step(self):
        doc = project(choice="right", dice=False)["document"]
        doc["queries"][0]["max"] = 0
        manager, session = open_match(doc)
        sid, runtime = session.session_id, session.runtime
        manager.schedule_command(sid, "go", "run")
        before = runtime.state
        self.assertEqual(before.placements["blue"].region_id, "alternate")
        reply = manager.advance_movement(sid, "overflow", "blue")
        self.assertFalse(reply["ok"], reply)
        self.assertIn("数值超出字段范围", str(reply))
        self.assertEqual(runtime.state, before)

    def test_actual_two_finishes_tie_in_round_score(self):
        manager = RegionEventSessionManager()
        opened = manager.open(dict(package=_rank_project(), planSource="author",
                                   entries=[dict(eventId="move"), dict(eventId="postPoints")]))
        self.assertTrue(opened["ok"], opened)
        sid = opened["sessionId"]
        session = manager.sessions[sid]
        manager.schedule_command(sid, "all", "run")
        runtime = session.runtime
        self.assertEqual([read_field(runtime, player + "Finishes") for player in ("p1", "p2")], [1, 1])
        self.assertEqual([(row["playerId"], row["total"], row["rank"])
                          for row in runtime.state.score_history[0]["scores"]], [("p1", 1, 1), ("p2", 1, 1)])

    def test_second_finish_after_relocation_is_refused(self):
        from rules_v1.runtime.match_runtime import InvocationRequest

        doc = project(choice="right", steps=2, dice=False)["document"]
        manager, session = open_match(doc)
        sid, rt = session.session_id, session.runtime
        manager.schedule_command(sid, "go", "run")
        self.assertTrue(manager.advance_movement(sid, "finish", "blue")["ok"])
        # Return the same instance to the start, then attempt another real call.
        rt.state = match.transfer_members(rt.state, "finish", "start", ("blue",))
        receipt = rt.submit_invocation(InvocationRequest(
            requestId="again", matchId=session.match_id, stateInstance=rt.state_instance, invocationSpecId="roll",
            playerId="p1", inputVersion=rt.revision, viewGeneration=rt.revision))
        self.assertNotEqual(receipt.status, "accepted", receipt)
        self.assertIn("已冲过这处终点", repr(receipt))
        self.assertEqual(read_field(rt, "p1Finishes"), 1)
        self.assertEqual(len(rt.state.host_history), 1)
        self.assertEqual(rt.state.placements["blue"].region_id, "start")

    def test_compile_rejects_outside_duplicate_locations_and_wrong_finish_field(self):
        for field, value, invalid in (("locations", ["A", "outside", "C"], "/paths/0/locations"),
                                      ("locations", ["A", "B", "B", "C"], "/paths/0/locations"),
                                      ("finishField", "unknown", "/finishField")):
            with self.subTest(value=value):
                doc = project()["document"]
                rule = doc["initialSetup"]["branchRules"][0]
                row = rule["paths"][0] if field == "locations" else rule
                row[field] = value
                fields, _ = compile_fields(doc)
                with self.assertRaisesRegex(FieldError, invalid):
                    compile_branches(doc, fields)
