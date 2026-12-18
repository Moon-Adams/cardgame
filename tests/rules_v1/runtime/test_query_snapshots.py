"""E03a evidence against real compiled region events and recorded commits."""

import json
from dataclasses import replace
from pathlib import Path
from random import Random
import unittest

from region_event_session import RegionEventSessionManager
from rules_v1.domain.errors import BusinessFailure
from rules_v1.model.expression import ArgRef, ExprNode, ExpressionGraph, FlowExit
from rules_v1.model.value import TypedValue, ValueTypeDecl
from rules_v1.runtime.exit_eval import evaluate_exits
from rules_v1.runtime.query_snapshots import (
    freeze_eligibility,
    history_snapshot,
    plan_snapshot,
    run_frozen,
)


ROOT = Path(__file__).resolve().parents[3]
PROJECT = ROOT / "reports" / "codex" / "initial-demo" / "lg1" / "c" / "l0" / "甲出牌-导出.json"


def _document():
    return json.loads(PROJECT.read_text(encoding="utf-8"))


def _flow_graph(*, basis="committed_state", region="D", field="members"):
    integer = ValueTypeDecl("integer")
    boolean = ValueTypeDecl("boolean")
    read = ExprNode("members", "read", ValueTypeDecl("bounded_set", itemType="objectRef"),
                    read_from=region, read_field=field)
    count = ExprNode("size", "tool", integer, tool="count", args=(ArgRef(from_node="members"),))
    empty = ExprNode("empty", "tool", boolean, tool="eq", args=(
        ArgRef(from_node="size"), ArgRef(literal=TypedValue("integer", 0)),
    ))
    return ExpressionGraph(basis, (read, count, empty), (
        FlowExit("go", "S", "S_wait", "empty", "S_done"),
        FlowExit("leave", "S", "S_done", "empty", "S_wait"),
    ))


class QuerySnapshotTests(unittest.TestCase):
    def _open(self, document=None):
        self.manager = RegionEventSessionManager()
        opened = self.manager.open({
            "package": _document() if document is None else document,
            "planSource": "author",
            "entries": [{"eventId": "play"}],
        })
        self.assertTrue(opened["ok"], opened)
        return self.manager.sessions[opened["sessionId"]]

    def _commit(self, session):
        trace = session.port.step()
        self.assertEqual(trace.phase, "completed", trace)

    def test_history_uses_actual_commit_and_never_fills_from_live_state(self):
        document = _document()
        document["definitions"].append({"id": "untouched", "kind": "region"})
        session = self._open(document)
        runtime = session.runtime
        self.assertRaisesRegex(BusinessFailure, "历史记录", history_snapshot, runtime, "missing", "before")
        source = replace(runtime.state.region("H"), balances={"gold": 4}, stocks={"sand": 7})
        runtime.state = runtime.state.with_region(source)
        self._commit(session)
        record, = runtime.region_records
        before = history_snapshot(runtime, record.id, "before")
        after = history_snapshot(runtime, record.id, "after")
        self.assertEqual(before.read("H", "members"), ["C9"])
        self.assertEqual(before.read("D", "members"), [])
        self.assertEqual(after.read("H", "members"), [])
        self.assertEqual(after.read("D", "members"), ["C9"])
        self.assertEqual(before.read("H", "balances"), {"gold": 4})
        self.assertEqual(after.read("H", "stocks"), {"sand": 7})
        before.read("H", "balances")["gold"] = 999
        self.assertEqual(history_snapshot(runtime, record.id, "before").read("H", "balances"), {"gold": 4})
        self.assertIn("untouched", runtime.state.regions)
        with self.assertRaisesRegex(KeyError, "untouched.members"):
            after.read("untouched", "members")
        graph = _flow_graph(basis="history", region="H", field="unrecorded")
        failed = evaluate_exits(graph, after)
        self.assertEqual(failed.kind, "error")
        self.assertIn("H.unrecorded", failed.diagnostics[0])

    def test_history_rejects_foreign_context_and_uncommitted_record(self):
        session = self._open()
        runtime = session.runtime
        self._commit(session)
        record, = runtime.region_records
        for tampered, message in [
            (replace(record, matchId="foreign"), "不属于"),
            (replace(record, authorDigest="other"), "不属于"),
            (replace(record, kind="proposed"), "已提交"),
            (replace(record, beforeRevision=runtime.revision, afterRevision=runtime.revision + 1), "已提交"),
        ]:
            with self.subTest(record=tampered):
                runtime.region_records = (tampered,)
                self.assertRaisesRegex(BusinessFailure, message, history_snapshot, runtime, record.id, "after")
        runtime.region_records = (record, record)
        self.assertRaisesRegex(BusinessFailure, "唯一", history_snapshot, runtime, record.id, "after")
        runtime.region_records = (record,)
        self.assertRaisesRegex(BusinessFailure, "before/after", history_snapshot, runtime, record.id, "current")

    def test_plan_reads_prefix_without_publishing_move_or_control(self):
        session = self._open()
        runtime = session.runtime
        revision = runtime.revision
        original_instance = runtime.flow_instance("S")
        result_before = plan_snapshot(runtime, "play", "result", 0)
        result_after = plan_snapshot(runtime, "play", "result", 1)
        self.assertEqual(result_before.read("D", "members"), [])
        self.assertEqual(result_after.read("D", "members"), ["C9"])
        self.assertEqual(result_after.read("C9", "rank"), 9)
        self.assertEqual(runtime.state.region("H").members, ("C9",))
        self.assertEqual(runtime.revision, revision)
        self.assertEqual(runtime.region_records, ())
        self.assertEqual(runtime.flow_instance("S"), original_instance)
        self.assertRaisesRegex(BusinessFailure, "1 个普通调用", plan_snapshot, runtime, "play", "result", 2)
        self.assertRaisesRegex(BusinessFailure, "非负整数", plan_snapshot, runtime, "play", "result", True)
        self.assertRaisesRegex(BusinessFailure, "payment/result", plan_snapshot, runtime, "play", "control", 0)
        self._commit(session)
        self.assertRaisesRegex(BusinessFailure, "活动流程", plan_snapshot, runtime, "play", "result", 0)

    def test_result_plan_continues_payment_state_and_random_cursor(self):
        document = _document()
        document["definitions"][1]["body"]["capacities"]["members"] = 3
        setup = document["initialSetup"]
        members = ["C9", "C8", "C7"]
        for member in members[1:]:
            setup["cards"].append({"id": member, "definitionId": "nine"})
            setup["placements"].append({"member": member, "region": "H", "facing": "face_up"})
        for suffix in ("payment", "result"):
            document["invocations"].append({
                "id": f"shuffle-{suffix}", "flowId": "S", "eventId": "play",
                "receiverBinding": {"kind": "region", "instanceId": "H"},
                "methodBinding": {"methodId": "Z.SHUFFLE"},
                "parameters": {"members": members},
            })
        slots = document["events"][0]["segments"]
        slots["paymentInvocationIds"] = ["shuffle-payment"]
        slots["resultInvocationIds"].insert(0, "shuffle-result")
        session = self._open(document)
        runtime = session.runtime
        runtime.state = runtime.state.with_region(replace(runtime.state.region("H"), ordered=True))
        runtime.rng = Random(0)
        random_before = runtime.rng.getstate()
        initial = runtime.state
        first = plan_snapshot(runtime, "play", "payment", 1)
        actual_result_start = plan_snapshot(runtime, "play", "result", 0)
        result_shuffle = plan_snapshot(runtime, "play", "result", 1)
        result_complete = plan_snapshot(runtime, "play", "result", 2)
        self.assertEqual(first.values, actual_result_start.values)
        self.assertNotEqual(result_shuffle.read("H", "members"), first.read("H", "members"))
        self.assertIs(runtime.state, initial)
        self.assertEqual(runtime.rng.getstate(), random_before)
        self.assertEqual(runtime.draw_records, [])
        self._commit(session)
        payment, result = runtime.region_records
        self.assertEqual(history_snapshot(runtime, payment.id, "after").read("H", "members"),
                         first.read("H", "members"))
        self.assertEqual(runtime.draw_records[-1]["order"], result_shuffle.read("H", "members"))
        self.assertEqual(history_snapshot(runtime, result.id, "after").read("H", "members"),
                         result_complete.read("H", "members"))
        self.assertEqual(result_complete.read("D", "members"), ["C9"])
        self.assertNotEqual(runtime.rng.getstate(), random_before)

    def test_failed_prefix_returns_real_failure_and_leaves_match_untouched(self):
        document = _document()
        document["definitions"][2]["body"]["capacities"]["members"] = 0
        runtime = self._open(document).runtime
        state = runtime.state
        revision = runtime.revision
        self.assertEqual(plan_snapshot(runtime, "play", "result", 0).read("H", "members"), ["C9"])
        self.assertRaisesRegex(BusinessFailure, "capacity", plan_snapshot, runtime, "play", "result", 1)
        self.assertIs(runtime.state, state)
        self.assertEqual(runtime.revision, revision)
        self.assertEqual(runtime.region_records, ())

    def test_frozen_outcome_uses_same_value_and_scope_after_commit(self):
        session = self._open()
        runtime = session.runtime
        frozen = freeze_eligibility(runtime)
        self.assertEqual(frozen.match_id, runtime.state.match_id)
        self.assertEqual(frozen.author_digest, runtime.compiled.authorDigest)
        self.assertEqual(frozen.revision, runtime.revision)
        self.assertEqual(frozen.flow_instances["S"], runtime.flow_instance("S"))
        self.assertEqual(frozen.flow_states["S"], "S_wait")
        graph = _flow_graph()
        self.assertEqual(run_frozen(runtime, frozen, graph).candidate.exit_id, "go")
        frozen.snapshot.read("D", "members").append("tampered")
        self._commit(session)
        revision = runtime.revision
        self.assertEqual(runtime.flow_states["S"], "S_done")
        self.assertEqual(runtime.condition_values()["D"]["members"], ["C9"])
        self.assertEqual(run_frozen(runtime, frozen, graph).candidate.exit_id, "go")
        self.assertEqual(run_frozen(runtime, freeze_eligibility(runtime), graph).kind, "hold")
        self.assertEqual(runtime.revision, revision)
        self.assertEqual(runtime.flow_states["S"], "S_done")
        failed = run_frozen(runtime, frozen, _flow_graph(field="doesNotExist"))
        self.assertEqual(failed.kind, "error")
        self.assertIn("D.doesNotExist", failed.diagnostics[0])

    def test_frozen_rejects_other_match_project_or_read_basis(self):
        runtime = self._open().runtime
        frozen = freeze_eligibility(runtime)
        other_match = self._open().runtime
        self.assertRaisesRegex(BusinessFailure, "不属于", run_frozen, other_match, frozen, _flow_graph())
        other_doc = _document()
        other_doc["revision"] += 1
        other_project = self._open(other_doc).runtime
        other_project.state = replace(other_project.state, match_id=frozen.match_id)
        self.assertRaisesRegex(BusinessFailure, "不属于", run_frozen, other_project, frozen, _flow_graph())
        self.assertRaisesRegex(BusinessFailure, "committed_state", run_frozen, runtime, frozen,
                               _flow_graph(basis="locked_input"))
