"""Published vectors and real committed hand-score reads."""

from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
from unittest import TestCase

from region_event_session import RegionEventSessionManager

from rules_v1.compiler.hand_score import compile_hand_scores, HandScoreConfigError, schema_validator
from rules_v1.compiler.pattern_config import compile_dictionaries
from rules_v1.query.pattern_score import evaluate_frozen, rule_ref
from rules_v1.runtime import hand_score
from rules_v1.runtime.match_runtime import InvocationRequest

HERE = Path(__file__).resolve().parents[3] / "reports/codex/initial-demo/lg1/hand-score"
MEMBERS = tuple(f"c{i}" for i in range(1, 7))


def vectors():
    return json.loads((HERE / "examples.json").read_text(encoding="utf-8"))


def project():
    example = vectors()
    source, hand = "stock", "hand"
    event_id = "lockedWin"
    flow = "table"
    state = "receive"
    player = "p1"
    setup = dict(
        cards=[dict(id=key, definitionId="demo.tile", values=example["input"]["snapshot"]["cards"][i]["fields"])
               for i, key in enumerate(MEMBERS)],
        placements=[dict(member=key, region=source if key == "c6" else hand) for key in MEMBERS],
        tableSetup=dict(version="table-setup/1", seats={player: "east"}, relations=[
            dict(kind="region", id=zone, owner=player, controllers=[player]) for zone in (source, hand)]),
        flowStart=dict(version="flow-start/1", flowId=flow, entryState=state,
                       startEvents=[], groups=[], states=[dict(id=state, actors=[player], input="open", enterEvents=[])]),
    )
    event = dict(id=event_id, flowId=flow, binding=dict(state=state), priority=1,
                 segments=dict(paymentInvocationIds=[], resultInvocationIds=["receiveCard"]))
    transfer = dict(id="receiveCard", flowId=flow, eventId=event_id,
                    receiverBinding=dict(kind="region", instanceId=source),
                    methodBinding={"methodId":"Z.TRANSFER"},
                    parameters=dict(members=["c6"], target=dict(region=hand)))
    bonus = dict(kind="host-field/1", id="test.pairBonus", field="bonus",
                 target=dict(kind="player", instanceId=player),
                 type="bool", source="fixed", default=False, writes=[], view="rule")
    definitions = [
        dict(kind="player", id=player), dict(kind="region", id=source), dict(kind="region", id=hand),
        dict(kind="material", id="demo.tile", body=dict(materialKind="card", cardAttributes=dict(
            rank=dict(type="integer", default=1),
            suit=dict(type="enum", default="blue", enumValues=["blue", "green"])))),
    ]
    doc = dict(schemaVersion="0.2.12", semanticVersion="0.2.12", packageId="handScoreDemo", revision=0,
               definitions=definitions, initialSetup=setup, events=[event], flows=[dict(id=flow, states=[state])],
               invocations=[transfer], patterns=[example["dictionary"]], queries=[bonus, example["author"]])
    return dict(format="cardgame-rules-project", formatVersion="1.0.0", document=doc, materialImports=[])


def game(p=None):
    doc = (p or project())["document"]
    manager = RegionEventSessionManager()
    opened = manager.open(dict(package=doc, entries=[dict(eventId="lockedWin")], planSource="author"))
    if not opened["ok"]:
        raise ValueError(opened)
    session = manager.sessions[opened["sessionId"]]
    runtime = session.runtime
    request = InvocationRequest(requestId="receive", matchId=runtime.state.match_id,
                                invocationSpecId="receiveCard", playerId="p1", **runtime._context())
    receipt = runtime.defer_action(session.port, request)
    if receipt.status != "accepted":
        raise ValueError(receipt)
    manager.schedule_command(session.session_id, "receive", "run")
    if not runtime.region_records:
        raise ValueError(session.port.trace)
    return manager, session


class HandScoreVectors(TestCase):
    def setUp(self):
        self.example = vectors()
        self.doc = project()["document"]
        self.dictionary, = compile_dictionaries(self.doc["patterns"], self.doc["definitions"])
        self.author = self.doc["queries"][-1]
        self.request = self.example["input"]

    def evaluate(self):
        plan, = compile_hand_scores(self.doc, [self.dictionary])
        schema_validator("CompiledHandScore").validate(plan)
        self.request.update(rule=rule_ref(plan), dictionary=plan["dictionary"])
        result = evaluate_frozen(plan, self.dictionary, self.request, record_id="record", scope_id="scope")
        schema_validator("QueryOutput").validate(result)
        return result

    def test_canonical_partitions_and_equal_budget(self):
        result = self.evaluate()
        self.assertEqual(result["record"]["used"], dict(enumeration=69, scoring=35))
        candidates = result["candidates"]
        self.assertEqual(len({row["ref"]["explanationId"] for row in candidates}), 5)
        self.assertEqual([row["status"] for row in candidates].count("ineligible"), 1)
        for row in candidates:
            if row["layoutId"] == "twoRuns":
                self.assertEqual({p["id"]: p["value"] for p in row["outputs"]},
                                 self.example["expected"]["runOutputs"])
        self.request["snapshot"]["cards"].reverse()
        self.assertEqual(self.evaluate()["candidates"], candidates)
        for stage, limit in (("enumeration", 68), ("scoring", 34)):
            with self.subTest(stage=stage):
                prior = self.request["budget"][stage]
                self.request["budget"][stage] = limit
                error = self.evaluate()
                self.assertEqual(error["code"], "HAND-SCORE-BUDGET-EXCEEDED")
                self.assertEqual(error["path"], "/budget/" + stage)
                self.assertNotIn("record", error)
                self.request["budget"][stage] = prior

    def test_typed_facts_and_fixed_source_group(self):
        pair = self.example["pairEnabled"]
        self.author["terms"].append(pair["term"])
        self.author["eligibility"]["tags"].append("testPair")
        self.author["formulas"] = pair["formulas"]
        self.request["budget"] = pair["budget"]
        self.request["snapshot"]["facts"]["pairBonus"]["value"] = True
        self.author["roles"].append(dict(self.author["roles"][1], id="oldPair", fixedTag="prior"))
        self.author["layouts"][1]["groups"][0] = "oldPair"
        cards = self.request["snapshot"]["cards"]
        self.request["snapshot"]["fixedGroups"] = [dict(
            id="earlier", tag="prior", recordId="committed-pair",
            members=[row["card"] for row in cards[:2]])]
        candidate, = self.evaluate()["candidates"]
        self.assertEqual(candidate["layoutId"], "threePairs")
        self.assertEqual({p["id"]: p["value"] for p in candidate["outputs"]}, pair["outputs"])
        self.assertIn(dict(kind="fact_equals", factId="pairBonus", recordId="pair-bonus-record-1"),
                      candidate["terms"][0]["reads"])
        self.assertIn("earlier", {group.get("fixedGroupId") for group in candidate["groups"]})
        self.request["snapshot"]["facts"]["pairBonus"]["value"] = 1
        self.assertEqual(self.evaluate()["code"], "HAND-SCORE-INVALID-INPUT")

    def test_compiler_paths_and_conflicting_units(self):
        self.author["formulas"].append(dict(id="mixed", op="sum", inputs=["base", "points"]))
        with self.assertRaises(HandScoreConfigError) as caught:
            compile_hand_scores(self.doc, [self.dictionary])
        self.assertEqual(caught.exception.code, "HAND-SCORE-UNIT-MISMATCH")
        self.assertEqual(caught.exception.path, "/queries/1/formulas/3/inputs")
        self.author["formulas"].pop()
        self.author["roles"][0]["allowed"] = {"suit": ["red"]}
        with self.assertRaises(HandScoreConfigError) as caught:
            compile_hand_scores(self.doc, [self.dictionary])
        self.assertEqual(caught.exception.path, "/queries/1/roles/0/allowed/suit")


class RuntimeHandScore(TestCase):
    def test_committed_source_and_forged_snapshot(self):
        _, session = game()
        runtime = session.runtime
        source, = hand_score.options(runtime)["sources"]
        self.assertEqual(source["cardIds"], ["c6"])
        result = hand_score.evaluate(runtime, "demo.score", member_ids=MEMBERS,
                                     winning_card_id="c6", source_record_id=source["id"])
        self.assertEqual(result["status"], "resolved", result)
        record = result["record"]
        self.assertEqual(record["used"], dict(enumeration=69, scoring=35))
        self.assertEqual(record["snapshot"]["winning"]["source"]["actor"]["instanceId"], "p1")
        for card in record["snapshot"]["cards"]:
            stamp = hand_score.position_evidence(runtime, source["id"], card["positionEvidenceId"])
            self.assertEqual(stamp[0], card["card"]["instanceId"])
            self.assertEqual(stamp[2], "hand")
        request = dict(mode="evaluate", **{key: deepcopy(record[key])
                                          for key in ("rule", "dictionary", "snapshot", "budget")})
        self.assertEqual(hand_score.run_query(runtime, request)["status"], "resolved")
        request["snapshot"]["cards"][0]["fields"]["rank"] = 3
        self.assertEqual(hand_score.run_query(runtime, request)["code"], "HAND-SCORE-INVALID-INPUT")
        subset = hand_score.evaluate(runtime, "demo.score", member_ids=MEMBERS[1:],
                                     winning_card_id="c6", source_record_id=source["id"])
        self.assertEqual(subset["code"], "HAND-SCORE-INVALID-INPUT")

    def test_history_and_qualified_score_source(self):
        _, session = game()
        runtime = session.runtime
        source, = hand_score.options(runtime)["sources"]
        result = hand_score.evaluate(runtime, "demo.score", member_ids=MEMBERS,
                                     winning_card_id="c6", source_record_id=source["id"])
        record = result["record"]
        runtime.state = replace(runtime.state, hand_history=(deepcopy(result),))
        candidate = next(row for row in result["candidates"] if row["status"] == "scored")
        request = dict(matchId=runtime.state.match_id, recordId=record["id"], roundId="round",
                       explanation=candidate["ref"], output="gamePoints", unit="point")
        authority = dict(round_id="round", player_id="p1", authorized=True)
        score = hand_score.score_source(runtime, request, **authority)
        schema_validator("ScoreSource").validate(score)
        self.assertEqual(score["value"], 60)
        other_scope = dict(request, explanation=dict(candidate["ref"], scopeId="other"))
        self.assertEqual(hand_score.score_source(runtime, other_scope, **authority)["code"],
                         "HAND-SCORE-NOT-A-CANDIDATE")
        self.assertEqual(hand_score.score_source(runtime, dict(request, unit="base"), **authority)["code"],
                         "HAND-SCORE-UNIT-MISMATCH")
        runtime.enter_state("table", "receive")
        self.assertEqual(hand_score.score_source(runtime, request, **authority)["code"], "HAND-SCORE-BASIS-STALE")
        stored = hand_score.history(runtime, runtime.state.match_id, record["id"])
        self.assertEqual(stored, result)
        stored["candidates"].clear()
        self.assertEqual(hand_score.history(runtime, runtime.state.match_id, record["id"]), result)
