"""Exercise compiled selection rules with the real dice and movement segment planners."""
from dataclasses import replace
from types import SimpleNamespace
import unittest

from rules_v1.compiler.board_movement import compile_movement
from rules_v1.compiler.branch_routes import compile_branches
from rules_v1.compiler.facility_dice import compile_facility_dice
from rules_v1.compiler.host_fields import FieldError
from rules_v1.compiler.movement_turn import compile_turn
from rules_v1.domain.errors import BusinessFailure
from rules_v1.model.instance import MatchState, PlacementRecord, RegionState
from rules_v1.runtime.board_movement import plan_movement
from rules_v1.runtime.facility_dice import plan_facility
from rules_v1.runtime.movement_turn import after, before, choices, current, rule, state
from rules_v1.runtime.region_occurrence import RegionRecordContext
from rules_v1.runtime.region_segment_execution import RegionMethodCall


def document():
    players = ("red", "blue")
    homes = ("redHome", "blueHome")
    pieces = ("red1", "red2", "blue1")
    places = ["P0", "P1", "P2", "P3", "P4", "P5", "P6", "P7", "P8"]
    definitions = [
        *[dict(id=key, kind="player") for key in players],
        *[dict(id=key, kind="region") for key in (*homes, *places)],
        dict(id="pawn", kind="material", body={"materialKind": "pawn"}),
        dict(id="die", kind="material", body={"materialKind": "die"}),
        dict(id="map", kind="material", body={"materialKind": "map", "map": {"locations": [*homes, *places]}}),
    ]
    flow = dict(id="game", states=["turn"])
    leaf = dict(id="turn", actors=list(players), input="open", enterEvents=[])
    setup = {
        "materials": [*[dict(id=piece, definitionId="pawn") for piece in pieces],
                      dict(id="d6", definitionId="die"), dict(id="map1", definitionId="map")],
        "placements": [dict(member="d6", region="P0"), dict(member="red1", region=homes[0]),
                       dict(member="red2", region=homes[0]), dict(member="blue1", region=homes[1])],
        "flowStart": dict(version="flow-start/1", flowId="game", entryState="turn",
                          groups=[], startEvents=[], states=[leaf]),
        "tableSetup": dict(version="table-setup/1", relations=[
            dict(kind="material", id=key, owner=owner, controllers=[owner])
            for key, owner in zip(pieces, ("red", "red", "blue"))
        ]),
        "movementRules": dict(version="movement/2", routes=[
            dict(mapId="map1", ring=False, pieces=list(pieces),
                 stops=[dict(locationId=key, regionId=key) for key in [*homes, *places]])
        ], walkAll=[f"move-{key}" for key in pieces]),
        "facilityDice": dict(version="facility-dice/1", facilities=[], rolls=[], dice=[
            dict(instanceId="d6", faces=[dict(id=str(n), value=n) for n in range(1, 7)])
        ]),
        "branchRules": [
            dict(id=f"route-{key}", invocationId=f"move-{key}", pathId="fixed",
                 routeOptionsVersion=3, mode="fixed", overshoot="bounce", finish=places[-1],
                 paths=[dict(id="fixed", locations=places)], limit=6)
            for key in pieces
        ],
        "movementTurn": dict(version="movement-turn/1", flowId="game", stateId="turn",
                             mapId="map1", rollId="roll", entryValues=[6], repeatValues=[6], streakLimit=3,
                             players=[
                                 dict(playerId=owner, homeRegion=home, entryLocation=places[0], pieces=[
                                     dict(id=key, moveId=f"move-{key}", enterId=f"enter-{key}")
                                     for key in pieces if key.startswith(owner)
                                 ]) for owner, home in zip(players, homes)
                             ]),
    }
    call_specs = [("roll", "d6", "T.ROLL", {})]
    for key in pieces:
        call_specs.extend([
            (f"enter-{key}", key, "T.RELOCATE", {"target": {"region": places[0]}}),
            (f"move-{key}", key, "T.MOVE", {"steps": 1}),
        ])
    return dict(schemaVersion="0.2.12", semanticVersion="0.2.12", packageId="turn-test", revision=1,
                definitions=definitions, flows=[flow], initialSetup=setup,
                events=[dict(id=f"event-{key}", flowId="game", binding={"state": "turn"}, priority=1,
                             segments=dict(paymentInvocationIds=[], resultInvocationIds=[key]))
                        for key, _, _, _ in call_specs],
                invocations=[dict(id=key, flowId="game", eventId=f"event-{key}",
                                  receiverBinding=dict(kind="material", instanceId=piece),
                                  methodBinding=dict(methodId=method), parameters=params)
                             for key, piece, method, params in call_specs])


class TurnTests(unittest.TestCase):
    def setUp(self):
        doc = document()
        setup = doc["initialSetup"]
        calls = {row["id"]: row for row in doc["invocations"]}
        plans = [*compile_movement(doc)[0], *compile_facility_dice(doc)[0],
                 *compile_branches(doc, []), *compile_turn(doc)]
        self.runtime = SimpleNamespace(
            compiled=SimpleNamespace(readPlans=plans), flow_states={"game": "turn"},
            flow_instance=lambda _: "game#1", flow_execution_id=lambda _: "game#execution",
            _find_invocation=calls.get, is_active_flow=lambda _: True,
        )
        self.turn = rule(self.runtime, "game", "turn")
        relations = setup["tableSetup"]["relations"]
        placements = {row["member"]: PlacementRecord(row["region"]) for row in setup["placements"]}
        regions = {row["id"]: RegionState(row["id"], "match", row["id"], members=tuple(
            key for key, item in placements.items() if item.region_id == row["id"]))
            for row in doc["definitions"] if row["kind"] == "region"}
        self.board = MatchState(
            "match", "test", "0.2.12", lifecycle="active", regions=regions, placements=placements,
            players=("red", "blue"), owners={(r["kind"], r["id"]): r["owner"] for r in relations},
            controllers={(r["kind"], r["id"]): tuple(r["controllers"]) for r in relations},
            member_kinds={"d6": "die", "red1": "pawn", "red2": "pawn", "blue1": "pawn"},
            movement_data={"active": {}, "fields": {"map1": {}}, "records": []},
        )
        self.calls = {key: RegionMethodCall(
            c["methodBinding"]["methodId"], c["receiverBinding"]["instanceId"], c["parameters"], key, "material",
        ) for key, c in calls.items()}
        self.sequence = 0

    def context(self, actor, action, source="game#1"):
        self.sequence += 1
        return RegionRecordContext("match", "demo", str(self.sequence), "event-" + action, "game", source, actor)

    def act(self, key, actor, *, value=None):
        context = self.context(actor, key)
        call = before(self.runtime, self.board, self.calls[key], context)
        if key == "roll":
            candidate = plan_facility(self.runtime, self.board, call, context,
                                      SimpleNamespace(randint=lambda _begin, _end: value))
        else:
            candidate = plan_movement(self.runtime, self.board, call, context)
        self.board = after(self.runtime, candidate, call, context)

    def test_roll_enters_and_binds_actual_steps_to_second_piece(self):
        self.assertEqual(current(self.board, self.turn), "red")
        self.act("roll", "red", value=6)
        self.assertEqual(set(choices(self.board, self.turn)), {"enter-red1", "enter-red2"})
        self.act("enter-red2", "red")
        self.assertEqual(self.board.placements["red1"].region_id, "redHome")
        self.assertEqual(self.board.placements["red2"].region_id, "P0")
        self.assertEqual(current(self.board, self.turn), "red")
        self.assertEqual(state(self.board, self.turn)["value"], None)
        self.act("roll", "red", value=3)
        self.assertEqual(set(choices(self.board, self.turn)), {"move-red2"})
        self.act("move-red2", "red")
        self.assertEqual(self.board.placements["red1"].region_id, "redHome")
        self.assertEqual(self.board.placements["red2"].region_id, "P3")
        self.assertEqual(self.board.placements["blue1"].region_id, "blueHome")
        self.assertEqual(current(self.board, self.turn), "blue")
        self.assertEqual(self.board.movement_data["fields"], {"map1": {}})
        self.assertEqual(len(self.board.movement_data["records"]), 4)

    def test_empty_roll_passes_and_third_repeat_does_not_move(self):
        self.act("roll", "red", value=5)
        self.assertEqual(current(self.board, self.turn), "blue")
        self.act("roll", "blue", value=4)
        self.act("roll", "red", value=6)
        self.act("enter-red1", "red")
        self.act("roll", "red", value=6)
        self.act("move-red1", "red")
        self.act("roll", "red", value=6)
        self.assertEqual(self.board.placements["red1"].region_id, "P6")
        self.assertEqual(self.board.placements["red2"].region_id, "redHome")
        self.assertEqual(state(self.board, self.turn), {
            "playerId": "blue", "value": None, "streak": 0, "rollId": "facility-dice-5",
            "lastValue": 6, "lastPlayerId": "red",
        })

    def test_wrong_player_stale_instance_and_changed_ownership_fail(self):
        self.act("roll", "red", value=6)
        call = self.calls["enter-red1"]
        for context in (self.context("blue", "enter-red1"), self.context("red", "enter-red1", source="game#0")):
            with self.assertRaises(BusinessFailure):
                before(self.runtime, self.board, call, context)
        controllers = {**self.board.controllers, ("material", "red1"): ("blue",)}
        changed = replace(self.board, controllers=controllers)
        self.assertEqual(set(choices(changed, self.turn)), {"enter-red2"})
        with self.assertRaises(BusinessFailure):
            before(self.runtime, changed, call, self.context("red", "enter-red1"))

    def test_missing_configuration_remains_unchanged(self):
        self.runtime.compiled.readPlans = []
        call = self.calls["roll"]
        context = self.context("blue", "roll")
        self.assertIsNone(rule(self.runtime, "game", "turn"))
        self.assertIs(before(self.runtime, self.board, call, context), call)
        self.assertIs(after(self.runtime, self.board, call, context), self.board)

    def test_foreign_or_misconfigured_references_are_rejected(self):
        edits = [
            ("/rollId", lambda d: d["initialSetup"]["movementTurn"].update(rollId="move-red1")),
            ("/enterId", lambda d: d["invocations"][1]["parameters"]["target"].update(region="P2")),
            ("/moveId", lambda d: d["initialSetup"]["movementRules"]["walkAll"].remove("move-red1")),
            ("/moveId", lambda d: d["events"][2].update(trigger={"kind": "anything"})),
            ("/id", lambda d: d["initialSetup"]["tableSetup"]["relations"][0].update(owner="blue")),
            ("/players", lambda d: d["initialSetup"]["flowStart"]["states"][0].update(actors=["blue"])),
        ]
        for path, change in edits:
            with self.subTest(path=path):
                doc = document()
                change(doc)
                with self.assertRaises(FieldError) as rejected:
                    compile_turn(doc)
                self.assertTrue(rejected.exception.path.endswith(path), rejected.exception.path)

