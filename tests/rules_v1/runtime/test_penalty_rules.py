"""E10d rule compilation and actual card-choice execution on a native debug session."""

from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from region_event_session import RegionEventSessionManager
from rules_v1.runtime.region_commit import ResumeMatch


def project(*, deck_count=6, hand_capacity=12, shortage="reject", penalty=2):
    seats = [dict(playerId=player, stateId=player + "Turn", handId=player + "Hand") for player in "ABC"]
    defs = [dict(id=player, kind="player") for player in "ABC"]
    defs.extend([dict(id="deck", kind="region"), dict(id="discard", kind="region")])
    defs.extend(dict(id=seat["handId"], kind="region", body=dict(capacities={
        "members": hand_capacity if seat["playerId"] == "B" else 15,
    })) for seat in seats)
    attributes = {key: dict(type=typ, default=value) for key, typ, value in (
        ("shade", "enum", "red"), ("pip", "integer", 5), ("drawCount", "integer", 0),
        ("wild", "bool", False),
    )}
    attributes["shade"]["enumValues"] = ["red", "blue"]
    defs.append(dict(id="card", kind="material", body=dict(materialKind="card", cardAttributes=attributes)))
    cards, placements = [], []

    def put(card, region, **values):
        cards.append(dict(id=card, definitionId="card", **({"values": values} if values else {})))
        placements.append(dict(member=card, region=region))

    for i in range(deck_count):
        put(f"deck{i}", "deck")
    for i in range(3):
        put(f"former{i}", "discard", pip=i)
    put("top", "discard")
    put("bad", "AHand", shade="blue", pip=9)
    put("redTwo", "AHand", pip=2, drawCount=penalty)
    put("redPlain", "AHand", pip=6)
    put("anyFour", "AHand", pip=-1, drawCount=4, wild=True)
    put("bCard", "BHand")
    put("blueTwo", "CHand", shade="blue", pip=2)

    states = [seat["stateId"] for seat in seats]
    inputs, events, rules = [], [], []
    for seat in seats:
        player, state, hand = seat["playerId"], seat["stateId"], seat["handId"]
        inputs.append(dict(id=f"pick{player}", stateId=state, mode="all", participantRefs=[player],
                           cardChoice=dict(inputField="cardId", regionByPlayer={player: hand})))
        event = f"play{player}"
        events.append(dict(id=event, flowId="turn", priority=5, binding=dict(state=state),
                           segments=dict(paymentInvocationIds=[], resultInvocationIds=[])))
        rules.append(dict(id=event, eventId=event, deck="deck", discard="discard", seats=deepcopy(seats),
                          colorField="shade", rankField="pip", penaltyField="drawCount", wildField="wild",
                          colors=["red", "blue"], colorInput="newColor", shortage=shortage))
    opening = dict(version="flow-start/1", flowId="turn", entryState=states[0], groups=[],
                   startEvents=[], states=[dict(id=seat["stateId"], actors=[seat["playerId"]], input="open",
                                                enterEvents=[]) for seat in seats])
    return dict(schemaVersion="0.2.12", semanticVersion="0.2.12", packageId="penalty-round", revision=1,
                definitions=defs, flows=[dict(id="turn", states=states, inputRounds=inputs)],
                initialSetup=dict(cards=cards, placements=placements, flowStart=opening, penaltyRules=rules),
                events=events, invocations=[])


def open_game(doc, resume=None):
    manager = RegionEventSessionManager()
    response = manager.open(dict(package=doc, entries=[], planSource="author"),
                            resume_path=ResumeMatch(resume) if resume else None)
    assert response["ok"], response
    session = manager.sessions[response["sessionId"]]
    return manager, session


def round_identity(manager, session):
    response = manager.command(session.session_id, "status", "status")
    assert response["ok"], response
    waiting = response["waiting"]
    return {key: waiting[key] for key in ("flowId", "roundId", "roundGeneration")}


def choose(manager, session, identity, command, card, player="A", **parameters):
    return manager.command(session.session_id, command, "submitCardChoice",
                           dict(identity, player=player, cardId=card, **parameters))


class PenaltyTests(unittest.TestCase):
    def test_color_rank_two_four_and_dynamic_count(self):
        for card, count, chosen in (("redTwo", 2, {}), ("redTwo", 3, {}), ("anyFour", 4, {"penaltyColor": "blue"})):
            with self.subTest(card=card, count=count):
                manager, session = open_game(project(penalty=count))
                state, sid = session.runtime, session.session_id
                identity = round_identity(manager, session)
                listed = manager.command(sid, "list", "cardChoices", {"flowId": "turn"})
                self.assertEqual(listed["cardChoices"]["A"], ["redTwo", "redPlain", "anyFour"])
                self.assertEqual(listed["penaltyColors"], {"anyFour": ["red", "blue"]})
                illegal = choose(manager, session, identity, "bad", "bad")
                self.assertEqual(illegal["inputReceipt"]["status"], "rejected")
                bad_color = choose(manager, session, identity, "wrong-color", "anyFour", penaltyColor="green")
                self.assertEqual(bad_color["inputReceipt"]["status"], "rejected")
                early = choose(manager, session, identity, "too-soon", "blueTwo", "C")
                self.assertEqual(early["inputReceipt"]["status"], "rejected")
                ok = choose(manager, session, identity, "choose", card, **chosen)
                self.assertEqual(ok["inputReceipt"]["status"], "accepted", ok)
                played = manager.command(sid, "play", "chooseAndCompare", identity)
                self.assertTrue(played["ok"], played)
                self.assertEqual(played["penaltyResult"]["count"], count, played)
                self.assertEqual(state.state.region("BHand").members, ("bCard", *(f"deck{i}" for i in range(count))))
                self.assertEqual(state.state.region("discard").members[-1], card)
                self.assertEqual(state.flow_states["turn"], "CTurn")
                self.assertTrue(state.can_accept_flow_input("turn", "C"))
                self.assertFalse(state.can_accept_flow_input("turn", "B"))
                replayed = manager.command(sid, "play", "chooseAndCompare", identity)
                self.assertEqual(played["penaltyResult"], replayed["penaltyResult"])
                self.assertEqual(len(state.state.penalty_history), 1)
                next_id = round_identity(manager, session)
                # C is valid by rank after redTwo, and by the chosen blue after anyFour.
                result = choose(manager, session, next_id, "choose-c", "blueTwo", "C")
                self.assertEqual(result["inputReceipt"]["status"], "accepted", result)
                next_play = manager.command(sid, "play-c", "chooseAndCompare", next_id)
                self.assertTrue(next_play["ok"], next_play)
                self.assertEqual(state.flow_states["turn"], "ATurn")

    def test_recycle_keeps_top_and_only_commits_real_random(self):
        doc = project(deck_count=1, shortage="recycle")
        manager, session = open_game(doc)
        runtime, sid = session.runtime, session.session_id
        initial_rng = runtime.rng.getstate()
        first = round_identity(manager, session)
        self.assertEqual(choose(manager, session, first, "choice", "anyFour", penaltyColor="blue")
                         ["inputReceipt"]["status"], "accepted")
        played = manager.command(sid, "play", "chooseAndCompare", first)
        self.assertTrue(played["ok"], played)
        self.assertEqual(runtime.state.region("discard").members, ("anyFour",))
        self.assertEqual(runtime.state.region("BHand").members[1], "deck0")
        self.assertNotEqual(runtime.rng.getstate(), initial_rng)
        self.assertEqual(len(runtime.draw_records), 1)
        self.assertEqual(set(runtime.draw_records[0]["members"]), {"former0", "former1", "former2", "top"})
        self.assertEqual(set(runtime.state.penalty_history[0]["drawn"]), set(runtime.state.region("BHand").members[1:]))
        with TemporaryDirectory() as directory:
            save_path = Path(directory) / "penalty.sqlite"
            manager.save_match(sid, save_path)
            reopened, current = open_game(doc, save_path)
            self.assertEqual(current.runtime.state.penalty_history, runtime.state.penalty_history)
            self.assertEqual(current.runtime.rng.getstate(), runtime.rng.getstate())
            replay = reopened.command(current.session_id, "play", "chooseAndCompare", first)
            self.assertEqual(replay["penaltyResult"], played["penaltyResult"])

    def test_capacity_and_supply_failure_keep_board_rng_and_allow_new_input(self):
        for doc in (project(deck_count=1), project(deck_count=1, shortage="recycle", hand_capacity=2)):
            manager, session = open_game(doc)
            runtime, sid = session.runtime, session.session_id
            identity = round_identity(manager, session)
            board, cursor = runtime.state, runtime.rng.getstate()
            self.assertEqual(choose(manager, session, identity, "choice", "redTwo")["inputReceipt"]["status"],
                             "accepted")
            failed = manager.command(sid, "play", "chooseAndCompare", identity)
            self.assertFalse(failed["ok"], failed)
            self.assertEqual(runtime.state, board)
            self.assertEqual(runtime.rng.getstate(), cursor)
            self.assertEqual(runtime.draw_records, [])
            self.assertEqual(runtime.flow_states["turn"], "ATurn")
            self.assertTrue(failed["waiting"]["penaltyRetry"])
            self.assertFalse(manager.command(sid, "stale", "retryPenaltyInput", identity)["ok"])
            retry = manager.command(sid, "retry", "retryPenaltyInput", round_identity(manager, session))
            self.assertTrue(retry["ok"], retry)
            self.assertNotEqual(retry["waiting"]["roundId"], identity["roundId"])
            fresh = round_identity(manager, session)
            accepted = choose(manager, session, fresh, "other", "redPlain")
            self.assertEqual(accepted["inputReceipt"]["status"], "accepted", accepted)
            recovery = manager.command(sid, "play-other", "chooseAndCompare", fresh)
            self.assertTrue(recovery["ok"], recovery)
            self.assertEqual(recovery["penaltyResult"]["nextPlayer"], "B")
            self.assertEqual(runtime.state.region("BHand").members, ("bCard",))
