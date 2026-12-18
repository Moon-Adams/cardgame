"""E03c queries use compiled rows, the pure engine and actual match state."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict, replace
import unittest

from rules_v1.compiler.compile import compile_package
from rules_v1.compiler.pattern_config import (
    PatternConfigError, compile_dictionaries, pattern_validator, validate_compiled_dictionary,
)
from rules_v1.domain.match import flip_batch, transfer_members
from rules_v1.model.loader import load_method_catalog, schema_dir_for_version
from rules_v1.model.representations import AuthorPackage, Definition
from rules_v1.query.pattern_session import PatternQueryError, PatternSession
from rules_v1.runtime.expanded_actions import plan_digest
from rules_v1.runtime.init import initialize_match
from rules_v1.runtime.match_runtime import MatchRuntime


def dictionary(max_work=100, version="1"):
    return {
        "kind": "pattern-dictionary/1", "id": "trick", "version": version, "maxWork": max_work,
        "fieldOrders": {"rank": [2, 3, 4, 5, 6], "suit": ["leaf", "star"]},
        "allowedDefinitionIds": ["playing-card"],
        "definitions": [
            {"id": "single", "groups": [{"count": 1}], "compareFields": ["rank", "suit"]},
            {"id": "triple-with-roles", "groups": [
                {"count": 2, "sameValue": False, "allowed": [3, 4]},
                {"count": 1, "allowed": [3]},
            ]},
            {"id": "run-of-three", "sequence": {"length": 3}, "order": -1},
        ],
    }


def definitions():
    rules = {"rank": {"type": "integer", "default": 2},
             "suit": {"type": "enum", "default": "leaf", "enumValues": ["leaf", "star"]},
             "counter": {"type": "integer", "default": 0}}
    return [Definition("material", "playing-card", body={"cardAttributes": rules}),
            Definition("region", "west"), Definition("region", "east"), Definition("region", "table"),
            Definition("player", "p1"), Definition("player", "p2")]


def compiled_fixture(max_work=100):
    definitions_here = definitions()
    cards = {
        "a": (3, "star", "west"), "b": (3, "leaf", "east"), "c": (4, "leaf", "west"),
        "d": (5, "leaf", "west"), "e": (6, "leaf", "west"),
    }
    author = AuthorPackage(
        "0.2.12", "0.2.12", "cards", 0, definitions=tuple(definitions_here),
        flows=({"id": "turn", "states": ["choose"]},),
        patterns=(dictionary(max_work),),
        initialSetup={
            "cards": [{"id": key, "definitionId": "playing-card",
                       "values": {"rank": rank, "suit": suit}}
                      for key, (rank, suit, _) in cards.items()],
            "placements": [{"member": key, "region": region}
                           for key, (_, _, region) in cards.items()],
        },
    )
    compiled, problems = compile_package(author, load_method_catalog(schema_dir_for_version("0.2.12")), {})
    if problems:
        raise AssertionError(problems)
    flow = dict(compiled.flowIndex["turn"], inputRounds=[
        {"id": "choose-card", "stateId": "choose", "participantRefs": ["p1", "p2"],
         "cardChoice": {"inputField": "cardId", "regionByPlayer": {"p1": "west", "p2": "east"}}},
    ])
    compiled = replace(compiled, flowIndex={"turn": flow})
    compiled = replace(compiled, sourceMap={**compiled.sourceMap, "actionExpansion/1": plan_digest(compiled)})
    state = initialize_match(author, "trick-match", card_index=compiled.cardIndex).state
    return MatchRuntime(state, compiled)


def card(card_id, match_id="trick-match"):
    return {"kind": "card", "matchId": match_id, "instanceId": card_id}


class PatternConfigTests(unittest.TestCase):
    def test_compiled_shape_and_digest_change_only_for_configuration(self):
        author = dictionary()
        fields = [asdict(row) for row in definitions()]
        a = compile_dictionaries([author], fields)[0]
        b = compile_dictionaries([{"id": "old", "expression": {}}, author], fields)[0]
        self.assertEqual(a["dictionaryDigest"], b["dictionaryDigest"])
        self.assertEqual(b["sourcePath"], "/patterns/1")
        self.assertEqual(b["readFields"], ["rank", "suit"])
        self.assertEqual([row["memberCount"] for row in a["definitions"]], [3, 1, 3])
        validate_compiled_dictionary(b)
        b["definitions"][0]["memberCount"] = 2
        with self.assertRaises(PatternConfigError):
            validate_compiled_dictionary(b)

    def test_rejects_collisions_bad_types_roles_and_invalid_suppression(self):
        fields = [asdict(row) for row in definitions()]
        for changed in (
            [dictionary(), {"id": "trick", "expression": {}}],
            [dict(dictionary(), maxWork=True)],
            [dict(dictionary(), maxWork=100.0)],
            [dict(dictionary(), allowedDefinitionIds=["west"])],
            [dict(dictionary(), fieldOrders={"rank": ["2"], "suit": ["star"]})],
            [dict(dictionary(), suppressions=[{"winner": "bogus", "loser": "single"}])],
            [dict(dictionary(), suppressions=[{"winner": "single", "loser": "triple-with-roles"},
                                             {"winner": "triple-with-roles", "loser": "single"}])],
        ):
            with self.subTest(changed=changed), self.assertRaises(PatternConfigError):
                compile_dictionaries(changed, fields)
        role = dictionary()
        role["definitions"][1]["distinctGroups"] = True
        with self.assertRaisesRegex(PatternConfigError, "/patterns/0/definitions/1/groups"):
            compile_dictionaries([role], fields)


class PatternSessionTests(unittest.TestCase):
    def setUp(self):
        self.runtime = compiled_fixture()
        self.session = PatternSession(self.runtime)

    def request(self, *members, session=None, **values):
        session = session or self.session
        return dict({"mode": "recognize", "basis": session.committed_basis(),
                     "dictionary": {"id": "trick", "version": "1"},
                     "members": [card(member) for member in members]}, **values)

    def check_error(self, result, code):
        pattern_validator("QueryOutput").validate(result)
        self.assertEqual(result["status"], "error")
        self.assertEqual(result["code"], code)
        self.assertNotIn("candidates", result)

    def change_rank(self, key, value):
        values = deepcopy(self.runtime.state.cardValues)
        values[key]["rank"] = value
        self.runtime.state = replace(self.runtime.state, cardValues=values)
        self.runtime.revision += 1

    def test_duplicate_card_reports_the_selection_instead_of_the_basis(self):
        result = self.session.query(self.request("a", "a", "b"))
        self.check_error(result, "PATTERN-INVALID-INPUT")
        self.assertEqual(result["path"], "/members")
        self.assertIn("卡牌实例不得重复", result["message"])

    def test_two_explanations_are_stable_across_member_permutations(self):
        first = self.session.query(self.request("c", "b", "a"))
        second = self.session.query(self.request("b", "a", "c"))
        pattern_validator("QueryOutput").validate(first)
        self.assertEqual(first["status"], "matched")
        self.assertEqual(len(first["legalExplanationIds"]), 2)
        self.assertEqual(first["legalExplanationIds"], second["legalExplanationIds"])
        self.assertEqual({tuple(group[-1]["instanceId"] for group in entry["groups"])
                          for entry in first["candidates"]}, {("c", "a"), ("c", "b")})
        self.assertEqual(first["candidates"][0]["compareKeys"], [{"field": "rank", "value": 4}])
        expected = self.session.query(self.request("e", "c", "d"))
        self.assertEqual([item["patternId"] for item in expected["candidates"]], ["run-of-three"])

    def test_observer_authority_and_internal_primary(self):
        state = self.runtime.state
        west = state.region("west")
        self.runtime.state = replace(
            state.with_region(replace(west, policy=replace(west.policy, visibility={"front": "owner"}))),
            owners={("region", "west"): "p1"})
        query = self.request("a")
        self.check_error(self.session.query(query), "PATTERN-INVALID-INPUT")
        self.check_error(self.session.query(query, actor_id="p2"), "PATTERN-INVALID-INPUT")
        owned = self.session.query(query, actor_id="p1")
        self.assertEqual(owned["status"], "matched")
        ref = owned["candidates"][0]["ref"]
        with self.assertRaisesRegex(PatternQueryError, "PATTERN-NOT-A-CANDIDATE"):
            self.session.select(ref, actor_id="p2")
        primary = dict(query, primaryPurpose="internal-score")
        self.check_error(self.session.query(primary, actor_id="p1"), "PATTERN-INVALID-INPUT")
        internal = self.session.query(primary, actor_id="p1", rule_internal=True)
        pattern_validator("QueryOutput").validate(internal)
        self.assertEqual(internal["primaryExplanationId"], internal["legalExplanationIds"][0])
        self.runtime.state = flip_batch(self.runtime.state, "west", ("a",), "face_down")
        self.check_error(self.session.query(query, actor_id="p1"), "PATTERN-INVALID-INPUT")

    def test_table_uses_an_accepted_explanation_and_its_original_face(self):
        opening = self.session.query(self.request("b"), actor_id="p2", table_context_id="t")
        baseline = self.session.set_table("t", opening["candidates"][0]["ref"], actor_id="p2")
        self.change_rank("b", 6)
        request = self.request("a", mode="against_table", table=baseline, acceptedRelations=["greater"])
        follow = self.session.query(request, actor_id="p1")
        self.assertEqual(follow["candidates"][0]["relation"], "greater")  # equal rank, higher suit
        incomparable = self.session.query(self.request(
            "a", "b", "c", mode="against_table", table=baseline, acceptedRelations=["greater"]))
        self.assertEqual([entry["relation"] for entry in incomparable["candidates"]], [])
        self.assertEqual(incomparable["status"], "unmatched")  # b's current field is 6
        self.change_rank("b", 3)
        incomparable = self.session.query(self.request(
            "a", "b", "c", mode="against_table", table=baseline, acceptedRelations=["greater"]))
        self.assertEqual([entry["relation"] for entry in incomparable["candidates"]],
                         ["incomparable", "incomparable"])
        self.assertEqual(incomparable["legalExplanationIds"], [])
        with self.assertRaisesRegex(PatternQueryError, "PATTERN-NOT-A-CANDIDATE"):
            self.session.select(incomparable["candidates"][0]["ref"])
        self.session.clear_table("t")
        with self.assertRaisesRegex(PatternQueryError, "PATTERN-BASIS-STALE"):
            self.session.select(follow["candidates"][0]["ref"], actor_id="p1")
        self.check_error(self.session.query(request, actor_id="p1"), "PATTERN-BASIS-STALE")

    def test_history_is_read_only_and_action_detects_position_and_dictionary_changes(self):
        result = self.session.query(self.request("a"), actor_id="p1", flow_id="turn")
        ref = result["candidates"][0]["ref"]
        self.runtime.state = transfer_members(self.runtime.state, "west", "table", ["a"])
        self.runtime.state = transfer_members(self.runtime.state, "table", "west", ["a"])
        with self.assertRaisesRegex(PatternQueryError, "PATTERN-BASIS-STALE"):
            self.session.select(ref, actor_id="p1", flow_id="turn")
        history = {"mode": "history", "dictionary": {"id": "trick", "version": "1"},
                   "basis": {"kind": "history", "matchId": "trick-match", "recordId": ref["scopeId"]}}
        result["candidates"].clear()
        self.check_error(self.session.query(history, actor_id="p2"), "PATTERN-BASIS-STALE")
        self.assertEqual(self.session.query(history, actor_id="p1")["status"], "matched")
        latest = self.session.query(self.request("a"))
        new = compile_dictionaries([dictionary(101)], [asdict(row) for row in definitions()])
        self.runtime.compiled = replace(self.runtime.compiled, readPlans=tuple(new))
        with self.assertRaisesRegex(PatternQueryError, "PATTERN-DICTIONARY-STALE"):
            self.session.select(latest["candidates"][0]["ref"])
        self.assertEqual(self.session.query(history, actor_id="p1")["context"]["maxWork"], 100)

    def test_unrelated_field_change_preserves_scope_but_face_and_flow_changes_do_not(self):
        found = self.session.query(self.request("a"), flow_id="turn")
        reference = found["candidates"][0]["ref"]
        values = deepcopy(self.runtime.state.cardValues)
        values["a"]["counter"] = 9
        self.runtime.state = replace(self.runtime.state, cardValues=values)
        self.assertEqual(self.session.select(reference, flow_id="turn")["patternId"], "single")
        self.change_rank("a", 4)
        with self.assertRaisesRegex(PatternQueryError, "PATTERN-BASIS-STALE"):
            self.session.select(reference, flow_id="turn")
        found = self.session.query(self.request("a"), flow_id="turn")
        self.runtime.enter_state("turn", "choose")
        with self.assertRaisesRegex(PatternQueryError, "PATTERN-BASIS-STALE"):
            self.session.select(found["candidates"][0]["ref"], flow_id="turn")

    def test_no_partial_result_on_budget_or_invalid_members(self):
        small = PatternSession(compiled_fixture(max_work=9))
        self.check_error(small.query(self.request("a", "b", "c", session=small)),
                         "PATTERN-BUDGET-EXCEEDED")
        exact = PatternSession(compiled_fixture(max_work=10))
        self.assertEqual(exact.query(self.request("a", "b", "c", session=exact))["status"], "matched")
        self.check_error(self.session.query(self.request("a", "a")), "PATTERN-INVALID-INPUT")
        self.check_error(self.session.query(self.request("a", members=[card("a", "elsewhere")])),
                         "PATTERN-INVALID-INPUT")
        self.change_rank("a", 8)
        self.check_error(self.session.query(self.request("a")), "PATTERN-INVALID-INPUT")

    def test_real_sealed_input_is_frozen_and_only_selected_cards_can_be_read(self):
        round_ = self.runtime.bind_input_round("turn")
        round_.submit("p1", {"cardId": "a"})
        round_.submit("p2", {"cardId": "b"})
        with self.assertRaisesRegex(PatternQueryError, "PATTERN-BASIS-STALE"):
            self.session.freeze_locked_input()
        self.runtime.state = flip_batch(self.runtime.state, "west", ("a",), "face_down")
        self.runtime.seal_input_round()
        basis = self.session.freeze_locked_input()
        self.change_rank("a", 4)
        request = self.request("a", basis=basis)
        self.check_error(self.session.query(request, actor_id="p1"), "PATTERN-INVALID-INPUT")
        self.check_error(self.session.query(self.request("c", basis=basis), rule_internal=True),
                         "PATTERN-INVALID-INPUT")
        internal = self.session.query(request, rule_internal=True)
        self.assertEqual(internal["candidates"][0]["compareKeys"],
                         [{"field": "rank", "value": 3}, {"field": "suit", "value": "star"}])
        self.assertEqual(self.session.freeze_locked_input(), basis)
        with self.assertRaisesRegex(PatternQueryError, "PATTERN-BASIS-STALE"):
            self.session.select(internal["candidates"][0]["ref"], rule_internal=True)
        self.runtime.enter_state("turn", "choose")
        self.check_error(self.session.query(request, rule_internal=True), "PATTERN-BASIS-STALE")


if __name__ == "__main__":
    unittest.main()

