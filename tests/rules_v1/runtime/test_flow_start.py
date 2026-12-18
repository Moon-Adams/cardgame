"""Start checkpoints execute saved rules over initialized match state."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
from pathlib import Path
import random
import sys
import unittest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "tools"))

from compile_run_driver import build_package
from rules_v1.compiler import compile_package
from rules_v1.domain.errors import BusinessFailure
from rules_v1.model.identity import ObjectRef
from rules_v1.model.loader import load_method_catalog
from rules_v1.runtime.flow_start import check_flow_start
from rules_v1.runtime.init import initialize_match
from rules_v1.runtime.input_request import InputRequest
from rules_v1.runtime.match_runtime import InvocationRequest, MatchRuntime


def opening_document(*, fail_entry: bool = False, fail_global: bool = False) -> dict:
    def event(identifier, *, leaf="wait", payment=(), result=(), **other):
        return {
            "id": identifier, "flowId": "game", "binding": {"state": leaf}, "priority": 5,
            "segments": {"paymentInvocationIds": list(payment), "resultInvocationIds": list(result)},
            **other,
        }

    def adjust(identifier, event_id, field):
        return {
            "id": identifier, "eventId": event_id, "flowId": "game",
            "receiverBinding": {"instanceId": "tokenA", "kind": "material"},
            "methodBinding": {"methodId": "H.WRITE"},
            "parameters": {"fieldPath": field, "operation": "add", "value": 1},
        }

    graph = {
        "basis": "committed_state", "nodes": [
            {"id": "x", "kind": "read", "type": {"type": "integer"},
             "readFrom": "tokenA", "readField": "x"},
            {"id": "zero", "kind": "constant", "type": {"type": "integer"},
             "literal": {"type": "integer", "value": 0}},
            {"id": "positive", "kind": "tool", "type": {"type": "bool"}, "tool": "gt",
             "args": [{"param": "a", "from": "x"}, {"param": "b", "from": "zero"}]},
        ], "exits": [
            {"id": "read-ok", "flow": "game", "state": "wait", "target": "wait",
             "condition": "positive"},
        ],
    }
    return {
        "schemaVersion": "0.2.11", "semanticVersion": "0.2.11",
        "packageId": "flow-start-test", "revision": 1,
        "definitions": [
            {"id": "p1", "kind": "player"}, {"id": "p2", "kind": "player"},
            {"id": "board", "kind": "region"},
            {"id": "token", "kind": "material", "body": {"materialKind": "card",
             "cardAttributes": {key: {"type": "integer", "default": 0, "integerMax": 10, "unit": "point",
                                      "writes": {"H.WRITE": ["add"]}}
                                for key in ("x", "y", "z")}}},
        ],
        "flows": [{"id": "game", "states": ["done", "wait"]}],
        "events": [
            event("global", payment=("adjust-x",), result=("adjust-z",)),
            event("enter", result=("adjust-y",), condition={"graph": graph}),
            event("move", result=("adjust-done",), control={"transition": "done"}),
        ],
        "invocations": [
            adjust("adjust-x", "global", "x"), adjust("adjust-z", "global", "z"),
            adjust("adjust-y", "enter", "y"), adjust("adjust-done", "move", "x"),
        ],
        "initialSetup": {
            "cards": [{"id": "tokenA", "definitionId": "token",
                       "values": {"y": 10 if fail_entry else 0, "z": 10 if fail_global else 0}}],
            "placements": [{"member": "tokenA", "region": "board"}],
            "flowStart": {
                "version": "flow-start/1", "flowId": "game", "entryState": "wait",
                "groups": [{"id": "入场准备组", "states": ["wait", "done"]}],
                "startEvents": ["global"],
                "states": [
                    {"id": "wait", "actors": ["p1"], "input": "open", "enterEvents": ["enter"]},
                    {"id": "done", "actors": [], "input": "locked", "enterEvents": []},
                ],
            },
        },
    }


def runtime_for(document: dict) -> MatchRuntime:
    package = build_package(document)
    compiled, diagnostics = compile_package(package, load_method_catalog(ROOT / "packages/contracts/schema/rules-v1/0.2.11"), {})
    if compiled is None:
        raise AssertionError([item.message for item in diagnostics])
    initial = initialize_match(package, "match-flow-start", card_index=compiled.cardIndex,
                               material_index=compiled.materialIndex)
    return MatchRuntime(state=initial.state, compiled=compiled,
                        flow_start=package.initialSetup["flowStart"])


class TestFlowStart(unittest.TestCase):
    def view(self, runtime, player):
        return runtime.project(ObjectRef(runtime.state.match_id, "player", player))

    def submit(self, runtime, player, name):
        return runtime.submit_invocation(InvocationRequest(
            requestId=name, matchId=runtime.state.match_id, stateInstance=runtime.state_instance,
            invocationSpecId="adjust-done", inputVersion=runtime.revision,
            viewGeneration=runtime.revision, playerId=player))

    def test_selected_leaf_created_after_global_and_entry_reads_live_value(self):
        runtime = runtime_for(opening_document())
        self.assertEqual(runtime.flow_states, {})
        self.assertEqual(self.view(runtime, "p1").availableInvocations, ())
        self.assertEqual(self.submit(runtime, "p1", "too-early").status, "rejected")
        self.assertEqual(runtime.state.cardValues["tokenA"], {"x": 0, "y": 0, "z": 0})

        outcome = runtime.start_flow("open")
        self.assertEqual(outcome.phase, "ready", outcome)
        self.assertEqual(runtime.flow_states, {"game": "wait"})
        self.assertEqual(outcome.instanceId, runtime.flow_instance("game"))
        self.assertEqual(runtime.state.cardValues["tokenA"], {"x": 1, "y": 1, "z": 1})
        self.assertEqual([one["invocationSpecId"] for one in
                          self.view(runtime, "p1").availableInvocations], ["adjust-done"])
        self.assertEqual(self.view(runtime, "p2").availableInvocations, ())
        self.assertEqual(self.submit(runtime, "p2", "wrong-actor").status, "rejected")
        self.assertEqual(self.submit(runtime, None, "missing-actor").status, "rejected")
        self.assertIs(runtime.start_flow("open"), outcome)
        with self.assertRaises(BusinessFailure):
            runtime.retry_flow_start("unrelated")

        self.assertEqual(self.submit(runtime, "p1", "transition").status, "accepted")
        self.assertEqual(runtime.flow_states, {"game": "done"})
        self.assertNotEqual(runtime.flow_instance("game"), outcome.instanceId)
        self.assertFalse(runtime.can_accept_flow_input("game", "p1"))

    def test_retry_entry_keeps_global_commit_and_same_match_identity(self):
        runtime = runtime_for(opening_document(fail_entry=True))
        state = runtime.state
        stopped = runtime.start_flow("open")
        self.assertEqual((stopped.phase, stopped.eventId, stopped.segment), ("entry", "enter", "result"))
        self.assertEqual(runtime.flow_states, {})
        self.assertIsNone(runtime.flow_instance("game"))
        self.assertEqual(runtime.state.cardValues["tokenA"], {"x": 1, "y": 10, "z": 1})
        self.assertEqual(runtime.state.match_id, state.match_id)
        self.assertEqual(runtime.state.member_index(), state.member_index())
        self.assertFalse(runtime.can_accept_flow_input("game", "p1"))
        self.assertIs(runtime.start_flow("open"), stopped)
        self.assertEqual(runtime.retry_flow_start("open").diagnostic, stopped.diagnostic)

        values = dict(runtime.state.cardValues["tokenA"], y=0)
        runtime.state = replace(runtime.state, cardValues={"tokenA": values})
        completed = runtime.retry_flow_start("open")
        self.assertEqual(completed.phase, "ready", completed)
        self.assertEqual(runtime.state.cardValues["tokenA"], {"x": 1, "y": 1, "z": 1})
        self.assertEqual(runtime.state.match_id, state.match_id)

    def test_retry_global_result_does_not_repeat_committed_payment(self):
        document = opening_document(fail_global=True)
        guard = deepcopy(document["events"][1]["condition"])
        nodes = guard["graph"]["nodes"]
        nodes[1]["literal"]["value"] = 1
        nodes[2]["args"] = [{"param": "a", "from": "zero"}, {"param": "b", "from": "x"}]
        document["events"][0]["condition"] = guard
        runtime = runtime_for(document)
        stopped = runtime.start_flow("open")
        self.assertEqual((stopped.phase, stopped.segment), ("global", "result"))
        self.assertEqual(runtime.state.cardValues["tokenA"], {"x": 1, "y": 0, "z": 10})
        self.assertEqual(runtime.flow_states, {})
        values = dict(runtime.state.cardValues["tokenA"], z=0)
        runtime.state = replace(runtime.state, cardValues={"tokenA": values})
        completed = runtime.retry_flow_start("open")
        self.assertEqual(completed.phase, "ready", completed)
        self.assertEqual(runtime.state.cardValues["tokenA"], {"x": 1, "y": 1, "z": 1})

    def test_virtual_parent_cannot_be_entry(self):
        document = opening_document()
        document["initialSetup"]["flowStart"]["entryState"] = "入场准备组"
        problems = check_flow_start("0.2.11", "0.2.11", document["initialSetup"],
                                    document["flows"], document["events"], ("p1", "p2"))
        self.assertIn("initialSetup.flowStart.entryState", dict(problems))

    def test_runtime_flow_controls_preserve_parent_identity_and_input_batch(self):
        document = opening_document()
        document["flows"].append({"id": "child", "states": ["child-wait"]})
        document["flows"][0]["inputRounds"] = [
            {"id": "input", "stateId": "wait", "mode": "all", "participantRefs": ["p1"]},
        ]
        document["initialSetup"]["flowStart"]["states"][0]["input"] = "locked"
        runtime = runtime_for(document)
        root = runtime.start_flow("open").instanceId
        execution = runtime.flow_execution_id("game")
        self.assertIsNone(runtime.bind_input_round("game"))
        self.assertFalse(runtime.can_accept_flow_input("game", "p1"))

        opened = runtime.apply_flow_control("F.INPUT", "game", root,
                                            {"invocationSpecId": "adjust-done", "params": {}})
        batch = opened["batchId"]
        self.assertTrue(runtime.can_accept_flow_input("game", "p1"))
        self.assertFalse(runtime.can_accept_flow_input("game", "p2"))

        def submit(player, identifier):
            return runtime.submit_input(InputRequest(
                requestId=identifier, matchId=runtime.state.match_id,
                flowId="game", stateId="wait", roundId=batch,
                roundGeneration=runtime.input_round.view_generation,
                op="submit", player=player, payload={"chosen": True}))

        self.assertEqual(submit("p2", "outsider").status, "rejected")
        with self.assertRaises(BusinessFailure):
            runtime.apply_flow_control("F.LOCK", "game", root, {"batchId": batch})
        self.assertFalse(runtime.input_round.locked)
        self.assertEqual(submit("p1", "allowed").status, "accepted")
        locked = runtime.apply_flow_control("F.LOCK", "game", root, {"batchId": batch})
        self.assertEqual(locked["batchId"], batch)
        self.assertFalse(runtime.can_accept_flow_input("game", "p1"))
        self.assertEqual(submit("p1", "after-lock").status, "rejected")
        self.assertIn("p1", runtime.sealed_values)

        child = runtime.apply_flow_control("F.START_CHILD", "game", root,
                                           {"childFlow": "child", "params": {"difficulty": 2}})
        self.assertEqual(runtime.state_instance, "child-wait")
        self.assertNotEqual(child["childFlowInstanceId"], execution)
        self.assertFalse(runtime.is_active_flow("game"))
        with self.assertRaises(BusinessFailure):
            runtime.apply_flow_control("F.FINISH", "game", root, {})
        result = runtime.apply_flow_control("F.FINISH", "child", child["targetInstance"], {})
        self.assertEqual(result["resumedFlowInstanceId"], execution)
        self.assertEqual(runtime.flow_instance("game"), root)
        self.assertEqual(runtime.input_round.round_id, batch)
        self.assertTrue(runtime.input_round.locked)

        target = runtime.apply_flow_control("F.TRANSITION", "game", root, {"targetState": "done"})
        self.assertNotEqual(target["targetInstance"], root)
        with self.assertRaises(BusinessFailure):
            runtime.apply_flow_control("F.ENTER", "game", target["targetInstance"],
                                       {"stateId": "入场准备组"})
        fresh = runtime.apply_flow_control("F.ENTER", "game", target["targetInstance"],
                                           {"stateId": "wait"})
        self.assertNotEqual(fresh["targetInstance"], root)
        self.assertEqual(fresh["flowInstanceId"], execution)
        runtime.apply_flow_control("F.FINISH", "game", fresh["targetInstance"], {})
        self.assertEqual(runtime.state.lifecycle, "active")
        self.assertFalse(runtime.is_active_flow("game"))
        self.assertEqual(runtime.state_instance, "flow-finished")

    def test_player_projection_uses_region_existence_and_identity_policy(self):
        runtime = runtime_for(opening_document())
        runtime.start_flow("open")
        state = runtime.state
        board = state.regions["board"]
        private = replace(board.policy, visibility={"existence": "public", "identity": "owner"})
        runtime.state = replace(
            state, regions={"board": replace(board, policy=private)},
            owners={("region", "board"): "p1"})
        self.assertEqual(self.view(runtime, "p1").visibleRegions, [("tokenA", "board")])
        self.assertEqual(self.view(runtime, "p2").visibleRegions, [])
        with self.assertRaises(BusinessFailure):
            runtime.project(ObjectRef("foreign-match", "player", "p1"))
        hidden = replace(private, visibility={"existence": "none", "identity": "public"})
        runtime.state = replace(runtime.state, regions={"board": replace(board, policy=hidden)})
        self.assertEqual(self.view(runtime, "p1").visibleRegions, [])

    def test_global_checkpoint_budget_can_continue_with_original_request(self):
        document = opening_document()
        global_event = document["events"][0]
        document["events"].append({
            **global_event, "id": "follow-up",
            "segments": {"paymentInvocationIds": [], "resultInvocationIds": []},
            "trigger": {"kind": "region_segment_committed", "eventId": "global", "segment": "result"},
        })
        document["initialSetup"]["flowStart"]["startEvents"].append("follow-up")
        document["autoChainStepLimit"] = 1
        runtime = runtime_for(document)
        first = runtime.start_flow("open")
        self.assertEqual((first.phase, first.eventId, first.segment), ("global", "follow-up", "budget"))
        self.assertFalse(runtime.can_accept_flow_input("game", "p1"))
        self.assertIs(runtime.start_flow("open"), first)
        self.assertEqual(runtime.retry_flow_start("open").phase, "ready")
        self.assertEqual(runtime.state.cardValues["tokenA"], {"x": 1, "y": 1, "z": 1})

    def test_later_leaf_entry_failure_keeps_source_state_and_method_effect_uncommitted(self):
        document = opening_document()
        document["events"].append({
            "id": "enter-done", "flowId": "game", "binding": {"state": "done"},
            "segments": {"paymentInvocationIds": [], "resultInvocationIds": ["bump-done-y"]},
        })
        source = next(row for row in document["invocations"] if row["id"] == "adjust-y")
        document["invocations"].append({**source, "id": "bump-done-y", "eventId": "enter-done"})
        document["initialSetup"]["flowStart"]["states"][1]["enterEvents"] = ["enter-done"]
        runtime = runtime_for(document)
        first = runtime.start_flow("open")
        self.assertEqual(first.phase, "ready", first)
        values = dict(runtime.state.cardValues["tokenA"], y=10)
        runtime.state = replace(runtime.state, cardValues={"tokenA": values})
        prior_state, prior_version = runtime.state, runtime.revision

        result = self.submit(runtime, "p1", "first-move")
        self.assertEqual(result.status, "rejected")
        self.assertIn("enter-done", result.publicReason)
        self.assertIs(runtime.state, prior_state)
        self.assertEqual(runtime.revision, prior_version)
        self.assertEqual(runtime.flow_instance("game"), first.instanceId)

        values["y"] = 1
        runtime.state = replace(runtime.state, cardValues={"tokenA": values})
        self.assertEqual(self.submit(runtime, "p1", "second-move").status, "accepted")
        self.assertEqual(runtime.state.cardValues["tokenA"], {"x": 2, "y": 2, "z": 1})
        self.assertEqual(runtime.revision, prior_version + 1)

    def test_two_batches_in_same_real_state_keep_distinct_identities(self):
        document = opening_document()
        document["flows"][0]["inputRounds"] = [
            {"id": "input", "stateId": "wait", "mode": "all", "participantRefs": ["p1"]},
        ]
        document["initialSetup"]["flowStart"]["states"][0]["input"] = "locked"
        runtime = runtime_for(document)
        state_id = runtime.start_flow("open").instanceId
        params = {"invocationSpecId": "adjust-done", "params": {}}
        first = runtime.apply_flow_control("F.INPUT", "game", state_id, params)["batchId"]
        request = InputRequest(requestId="first", matchId=runtime.state.match_id,
                               flowId="game", stateId="wait", roundId=first,
                               roundGeneration=runtime.input_round.view_generation,
                               op="submit", player="p1", payload={"chosen": True})
        self.assertEqual(runtime.submit_input(request).status, "accepted")
        runtime.apply_flow_control("F.LOCK", "game", state_id, {"batchId": first})
        second = runtime.apply_flow_control("F.INPUT", "game", state_id, params)["batchId"]
        self.assertNotEqual(first, second)
        self.assertEqual(runtime.flow_instance("game"), state_id)
        self.assertIs(runtime.input_round, runtime.bind_input_round("game"))
        self.assertEqual(runtime.submit_input(replace(request, requestId="stale")).status, "rejected")
        self.assertEqual(runtime.submit_input(replace(request, requestId="fresh", roundId=second,
                                                      roundGeneration=runtime.input_round.view_generation)).status,
                         "accepted")

    def test_entry_random_and_placement_commit_only_when_all_entry_methods_succeed(self):
        document = opening_document(fail_entry=True)
        order = ["tokenA", "tokenB", "tokenC"]
        document["initialSetup"]["cards"].extend(
            {"id": card, "definitionId": "token"} for card in order[1:])
        document["initialSetup"]["placements"].extend(
            {"member": card, "region": "board"} for card in order[1:])
        document["events"].append({
            "id": "shuffle-first", "flowId": "game", "binding": {"state": "wait"},
            "segments": {"paymentInvocationIds": [], "resultInvocationIds": ["shuffle-board"]},
        })
        document["invocations"].append({
            "id": "shuffle-board", "eventId": "shuffle-first", "flowId": "game",
            "receiverBinding": {"kind": "region", "instanceId": "board"},
            "methodBinding": {"methodId": "Z.SHUFFLE"}, "parameters": {"members": order},
        })
        document["initialSetup"]["flowStart"]["states"][0]["enterEvents"].insert(0, "shuffle-first")
        runtime = runtime_for(document)
        runtime.rng = random.Random(42)
        seeded = runtime.rng.getstate()
        stopped = runtime.start_flow("open")
        self.assertEqual((stopped.phase, stopped.eventId), ("entry", "enter"))
        self.assertEqual(runtime.state.region("board").members, tuple(order))
        self.assertEqual(runtime.rng.getstate(), seeded)
        self.assertEqual(runtime.draw_records, [])
        self.assertEqual(runtime.state.cardValues["tokenA"]["x"], 1)

        values = {**runtime.state.cardValues,
                  "tokenA": {**runtime.state.cardValues["tokenA"], "y": 0}}
        runtime.state = replace(runtime.state, cardValues=values)
        expected = random.Random(42)
        after = list(order)
        expected.shuffle(after)
        self.assertEqual(runtime.retry_flow_start("open").phase, "ready")
        self.assertEqual(runtime.state.region("board").members, tuple(after))
        self.assertEqual(runtime.rng.getstate(), expected.getstate())
        self.assertEqual(len(runtime.draw_records), 1)
        self.assertEqual(runtime.draw_records[0]["revision"], runtime.revision)

    def test_anonymous_flow_input_closes_when_all_configured_actors_are_out(self):
        runtime = runtime_for(opening_document())
        runtime.start_flow("open")
        self.assertTrue(runtime.can_accept_flow_input("game"))
        runtime.state = replace(runtime.state, participation={"p1": "left", "p2": "playing"})
        self.assertFalse(runtime.can_accept_flow_input("game"))
        self.assertFalse(runtime.can_accept_flow_input("game", "p1"))
        self.assertFalse(runtime.can_accept_flow_input("game", "p2"))
        self.assertEqual(self.view(runtime, "p1").availableInvocations, ())
        self.assertEqual(self.submit(runtime, "p1", "left-player").status, "rejected")
