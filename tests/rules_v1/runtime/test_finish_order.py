"""A group ranks when its last distinct pawn actually finishes a move at its target."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from rules_v1.compiler.board_movement import compile_movement
from rules_v1.compiler.host_fields import FieldError
from rules_v1.runtime.match_runtime import InvocationRequest
from rules_v1.runtime.region_commit import ResumeMatch
from tests.rules_v1.runtime.test_branch_routes import _call, _event, _route_document, open_match


def race(*, rank_last=False):
    doc = _route_document()
    setup = doc["initialSetup"]
    route = setup["movementRules"]["routes"][0]
    route["stops"][1].pop("eventId")
    for piece in ("cyan", "gold"):
        route["pieces"].append(piece)
        setup["materials"].append(dict(id=piece, definitionId="pawn"))
        setup["placements"].append(dict(member=piece, region="start"))
    setup["finishOrders"] = [dict(version="finish-order/1", mapId="route", rankLast=rank_last, groups=[
        dict(id="sky", pieces=["blue", "cyan"], locationId="C"),
        dict(id="rose", pieces=["red"], locationId="B"),
        dict(id="sun", pieces=["gold"], locationId="C"),
    ])]

    # The red path can visit its finish at B then keep moving, or end there.
    moves = (
        ("roll", "blue", 3),
        ("bounceBlue", "blue", 3),
        ("finishCyan", "cyan", 3),
        ("passRed", "red", 3),
        ("finishRed", "red", 1),
        ("finishGold", "gold", 3),
    )
    doc["events"], doc["invocations"] = [], []

    def add(action, method, piece, **parameters):
        event = "move" if action == "roll" else action + "Event"
        doc["events"].append(_event(event, 5, action))
        doc["invocations"].append(_call(action, event, method, "material", piece, **parameters))

    for action, piece, steps in moves:
        add(action, "T.MOVE", piece, steps=steps)
    for action, piece in (("returnBlue", "blue"), ("returnRed", "red")):
        add(action, "T.RELOCATE", piece, target={"region": "start"})
    setup["branchRules"] = [dict(id="bounce", invocationId="bounceBlue", routeOptionsVersion=3,
                                 mode="fixed", pathId="track", finish="C", overshoot="bounce", limit=6,
                                 paths=[dict(id="track", locations=["A", "X", "C"])])]
    return doc


class FinishOrderTests(unittest.TestCase):
    def submit(self, session, action, request_id):
        rt = session.runtime
        receipt = rt.submit_invocation(InvocationRequest(
            requestId=request_id, matchId=session.match_id, stateInstance=rt.state_instance,
            invocationSpecId=action, playerId="p1", inputVersion=rt.revision, viewGeneration=rt.revision))
        self.assertEqual(receipt.status, "accepted", receipt)

    def step(self, manager, session, piece, request_id):
        reply = manager.advance_movement(session.session_id, request_id, piece)
        self.assertTrue(reply["ok"], reply)
        return reply

    def check_rank(self, session, arrivals, order):
        data = session.runtime.state.movement_data
        actual = data.get("finishOrders", {}).get("route", {"arrivals": {}, "order": []})
        self.assertEqual(actual, {"arrivals": arrivals, "order": order})

    def test_a_pass_or_bounce_does_not_count_and_revisiting_cannot_complete_a_group(self):
        doc = race()
        manager, session = open_match(doc)

        self.submit(session, "bounceBlue", "blue-bounce")
        self.step(manager, session, "blue", "bounce-visits-c")
        self.assertEqual(session.runtime.state.placements["blue"].region_id, "finish")
        self.check_rank(session, {}, [])
        self.step(manager, session, "blue", "bounce-lands-x")
        self.assertEqual(session.runtime.state.placements["blue"].region_id, "alternate")
        self.check_rank(session, {}, [])

        self.submit(session, "passRed", "red-passes-b")
        self.assertEqual(session.runtime.state.placements["red"].region_id, "middle")
        self.check_rank(session, {}, [])
        self.step(manager, session, "red", "red-visits-x")
        self.step(manager, session, "red", "red-lands-c")
        self.assertEqual(session.runtime.state.placements["red"].region_id, "finish")
        self.check_rank(session, {}, [])
        self.submit(session, "returnRed", "red-returns")
        self.submit(session, "finishRed", "red-finishes")
        self.assertEqual(session.runtime.state.placements["red"].region_id, "middle")
        self.check_rank(session, {"rose": ["red"]}, ["rose"])

        self.submit(session, "returnBlue", "blue-returns")
        self.submit(session, "roll", "blue-walks")
        self.step(manager, session, "blue", "blue-visits-x")
        receipt = self.step(manager, session, "blue", "blue-lands-c")
        self.assertEqual(session.runtime.state.placements["blue"].region_id, "finish")
        self.check_rank(session, {"rose": ["red"], "sky": ["blue"]}, ["rose"])

        with TemporaryDirectory() as folder:
            database = Path(folder) / "race.sqlite"
            manager.save_match(session.session_id, database)
            manager, session = open_match(doc, ResumeMatch(database))
            replay = self.step(manager, session, "blue", "blue-lands-c")
            self.assertEqual(replay, receipt)
            self.check_rank(session, {"rose": ["red"], "sky": ["blue"]}, ["rose"])

            self.submit(session, "returnBlue", "blue-restarts")
            self.submit(session, "roll", "blue-walks-again")
            self.step(manager, session, "blue", "blue-visits-x-again")
            self.step(manager, session, "blue", "blue-lands-c-again")
            self.check_rank(session, {"rose": ["red"], "sky": ["blue"]}, ["rose"])

            self.submit(session, "finishCyan", "cyan-walks")
            self.step(manager, session, "cyan", "cyan-visits-x")
            self.step(manager, session, "cyan", "cyan-lands-c")
            arrivals = {"rose": ["red"], "sky": ["blue", "cyan"]}
            self.check_rank(session, arrivals, ["rose", "sky"])

            self.submit(session, "finishGold", "gold-walks")
            self.step(manager, session, "gold", "gold-visits-x")
            self.step(manager, session, "gold", "gold-lands-c")
            self.check_rank(session, {**arrivals, "sun": ["gold"]}, ["rose", "sky", "sun"])
            self.assertFalse(session.runtime.state.ending)

    def test_rank_last_waits_until_only_one_group_remains(self):
        doc = race(rank_last=True)
        doc["initialSetup"]["movementRules"].update(version="movement/2", walkAll=["roll", "finishCyan"])
        manager, session = open_match(doc)
        self.submit(session, "finishRed", "red-finishes")
        self.check_rank(session, {"rose": ["red"]}, ["rose"])
        self.submit(session, "roll", "blue-finishes")
        self.check_rank(session, {"rose": ["red"], "sky": ["blue"]}, ["rose"])
        self.submit(session, "finishCyan", "cyan-finishes")
        self.check_rank(session, {"rose": ["red"], "sky": ["blue", "cyan"]}, ["rose", "sky", "sun"])
        self.assertEqual(session.runtime.state.placements["gold"].region_id, "start")
        self.assertFalse(session.runtime.state.ending)

    def test_invalid_finish_order_declarations_point_to_the_bad_field(self):
        def only_one(rules):
            rules[0]["groups"].pop()
            rules[0]["groups"].pop()

        base = "/initialSetup/finishOrders"
        cases = (
            (lambda rules: rules.append(deepcopy(rules[0])), "/1/mapId"),
            (only_one, "/0/groups"),
            (lambda rules: rules[0]["groups"][1].update(id="sky"), "/0/groups/1/id"),
            (lambda rules: rules[0]["groups"][1].update(pieces=["blue"]), "/0/groups/1/pieces"),
            (lambda rules: rules[0]["groups"][1].update(pieces=["outside"]), "/0/groups/1/pieces"),
            (lambda rules: rules[0]["groups"][1].update(locationId="outside"), "/0/groups/1/locationId"),
            (lambda rules: rules[0].update(rankLast=1), "/0"),
        )
        for mutate, suffix in cases:
            with self.subTest(path=suffix):
                doc = race()
                mutate(doc["initialSetup"]["finishOrders"])
                with self.assertRaises(FieldError) as error:
                    compile_movement(doc)
                self.assertEqual(error.exception.path, base + suffix)
