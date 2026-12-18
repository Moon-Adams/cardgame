"""Round score candidates use the compiled graph and real host field planner."""

from copy import deepcopy
from dataclasses import replace
from unittest import TestCase
from unittest.mock import patch

from rules_v1.compiler.round_score import KIND, validator
from rules_v1.domain.errors import BusinessFailure
from rules_v1.runtime import collection_batch, host_fields
from rules_v1.runtime.region_segment_execution import RegionRecordContext
from rules_v1.runtime.round_score import MAX_INTEGER, plan_round_score, visible_scores
from tests.rules_v1.runtime.test_round_score_integration import game, project


class RoundScoreTests(TestCase):
    def setup_match(self, authored=None):
        _, session = game(project() if authored is None else authored)
        self.runtime = session.runtime
        self.plan = next(p for p in self.runtime.compiled.readPlans if p.get("kind") == KIND)
        self.context = RegionRecordContext(
            self.runtime.state.match_id, self.runtime.compiled.authorDigest, "score-first",
            "postPoints", "settlement", self.runtime.flow_instance("settlement"),
        )

    def test_candidate_has_real_host_writes_ranks_and_original_view(self):
        self.setup_match()
        start = self.runtime.state
        with patch.object(collection_batch, "evaluate_graph", wraps=collection_batch.evaluate_graph) as evaluate:
            candidate, steps = plan_round_score(self.runtime, start, self.context, self.plan, 1)
        evaluate.assert_called_once()
        self.assertIs(self.runtime.state, start)
        self.assertFalse(start.host_values)
        self.assertFalse(start.score_history)
        self.assertEqual([call.method_id for call, _, _ in steps], ["H.WRITE"] * 4)
        self.assertEqual([after.host_history[-1]["after"] for _, _, after in steps], [3, 3, 0, -6])
        self.assertTrue(all(steps[i-1][2] is steps[i][1] for i in range(1, len(steps))))
        record = candidate.score_history[0]
        validator("RoundScoreRecord").validate(record)
        self.assertEqual([row["rank"] for row in record["scores"]], [1, 1, 3, 4])
        self.assertEqual(record["commit"]["basisRevision"], self.runtime.revision)
        self.assertEqual(record["commit"]["revision"], self.runtime.revision + 1)
        self.assertEqual({row["basisKind"] for row in record["reads"]}, {"plan_state"})
        self.assertEqual(len({row["readId"] for row in record["reads"]}), 1)
        self.runtime.state = candidate

        outsider = visible_scores(self.runtime, None)
        private = visible_scores(self.runtime, "p2")
        for row in [*outsider, *private]:
            validator("VisibleRoundScoreRow").validate(row)
            self.assertEqual(set(row), {"recordId", "eventCode", "fields"})
        self.assertEqual([row["fields"][0]["value"] for row in outsider], ["p1", "p2", "p3", "p4"])
        self.assertEqual(outsider[2]["fields"][2], {"fieldId": "roundDelta", "value": 0})
        self.assertEqual(private[1]["fields"][-1], {"fieldId": "term.penalty", "value": -1})
        self.assertEqual([private[i] for i in (0, 2, 3)], [outsider[i] for i in (0, 2, 3)])
        self.assertEqual(visible_scores(self.runtime, "unknown"), [])
        detached = deepcopy(record)
        detached["rule"]["planDigest"] = "0" * 64
        self.runtime.state = replace(candidate, score_history=(detached,))
        self.assertEqual(visible_scores(self.runtime, None), [])

    def test_same_round_reads_nothing_and_a_different_number_cannot_reuse_item(self):
        self.setup_match()
        candidate, _ = plan_round_score(self.runtime, self.runtime.state, self.context, self.plan, 1)
        self.runtime.state = candidate
        next_item = replace(self.context, item_id="score-replay")
        with patch.object(collection_batch, "evaluate_graph") as evaluate:
            result, steps = plan_round_score(self.runtime, candidate, next_item, self.plan, 1)
            evaluate.assert_not_called()
        self.assertIs(result, candidate)
        self.assertEqual(steps, [])
        with self.assertRaisesRegex(BusinessFailure, "同一结算事项"):
            plan_round_score(self.runtime, candidate, self.context, self.plan, 2)
        second, _ = plan_round_score(self.runtime, candidate, next_item, self.plan, 2)
        with self.assertRaisesRegex(BusinessFailure, "同一结算事项"):
            plan_round_score(self.runtime, second, next_item, self.plan, 1)

    def test_history_cannot_continue_from_a_modified_host_total(self):
        self.setup_match()
        first, _ = plan_round_score(self.runtime, self.runtime.state, self.context, self.plan, 1)
        corrupted = replace(first, host_values={**first.host_values, "p1.points": {"p1": 19}})
        self.runtime.state = corrupted
        with self.assertRaisesRegex(BusinessFailure, "上一轮"):
            plan_round_score(self.runtime, corrupted, replace(self.context, item_id="score-second"), self.plan, 2)

    def test_source_rejects_wrong_match_duplicate_missing_boolean_and_overflow(self):
        self.setup_match()
        state = self.runtime.state
        outputs = collection_batch.evaluate_graph(
            self.runtime, state,
            next(p for p in self.runtime.compiled.readPlans if p.get("kind") == "collectionPipeline"),
            {}, {}, set(),
        )

        def update(case, rows):
            if case == "match":
                rows[0]["playerRef"]["matchId"] = "other-match"
            elif case == "duplicate":
                rows[1]["playerRef"] = rows[0]["playerRef"]
            elif case == "missing":
                rows.pop()
            elif case == "boolean":
                rows[0]["value"] = True
            else:
                rows[0]["value"] = MAX_INTEGER + 1

        for case in ("match", "duplicate", "missing", "boolean", "overflow"):
            with self.subTest(case=case):
                changed = deepcopy(outputs)
                update(case, changed["gamePoints"])
                with patch.object(collection_batch, "evaluate_graph", return_value=changed):
                    with self.assertRaises(BusinessFailure):
                        plan_round_score(self.runtime, state, self.context, self.plan, 1)
                self.assertIs(self.runtime.state, state)
                self.assertFalse(state.score_history)
                self.assertFalse(state.host_history)

    def test_checks_integer_limits_after_weight_sum_and_total(self):
        p = project()
        next(q for q in p["document"]["queries"] if q["id"] == "p1.points")["default"] = 3
        self.setup_match(p)
        state = self.runtime.state
        match_id = state.match_id
        for game_points, penalty, weight, reason in (
            (MAX_INTEGER, 1, 2, "积分项"),
            (MAX_INTEGER, -1, 1, "轮次积分增量"),
            (MAX_INTEGER, 0, 1, "累计积分"),
        ):
            with self.subTest(reason=reason):
                outputs = {name: [
                    dict(playerRef=dict(kind="player", instanceId=player, matchId=match_id),
                         value=value if player == "p1" else 0)
                    for player in state.participating_players
                ] for name, value in (("gamePoints", game_points), ("penalties", penalty))}
                plan = deepcopy(self.plan)
                plan["terms"][0]["weight"] = weight
                with patch.object(collection_batch, "evaluate_graph", return_value=outputs):
                    with self.assertRaisesRegex(BusinessFailure, reason):
                        plan_round_score(self.runtime, state, self.context, plan, 1)
        self.assertIs(self.runtime.state, state)
        self.assertFalse(state.score_history)

    def test_third_host_write_failure_discards_earlier_candidate_writes(self):
        p = project()
        queries = {q["id"]: q for q in p["document"]["queries"]}
        queries["p3.points"]["min"] = 0
        queries["p3.gamePoints"]["default"] = 0
        self.setup_match(p)
        start = self.runtime.state
        with patch.object(host_fields, "plan_write", wraps=host_fields.plan_write) as write:
            with self.assertRaisesRegex(BusinessFailure, "数值超出字段范围"):
                plan_round_score(self.runtime, start, self.context, self.plan, 1)
        self.assertEqual(write.call_count, 3)
        self.assertIs(self.runtime.state, start)
        self.assertFalse(start.host_values)
        self.assertFalse(start.host_history)
        self.assertFalse(start.score_history)
