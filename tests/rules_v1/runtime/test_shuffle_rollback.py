"""SHUFFLE 的**后段**失败回滚（round38 QA-EC06-04 返修）。

上一轮我写的 `test_a_failure_restores_the_region_and_the_rng` 传未知成员，
实际在**抽取前**就拒绝了——它证明的是输入拒绝，不是段回滚。
REVIEW 指出得准确：「它证明了输入拒绝，不能证明段回滚。」

这里补真正的后段失败：`enter_state` 已完成目标状态与实例分配后再抛错。
"""
from __future__ import annotations

import random
import unittest

from rules_v1.compiler import compile_package
from rules_v1.domain.errors import BusinessFailure
from rules_v1.domain.match import create_region, insert_unplaced
from rules_v1.model.instance import MatchState
from rules_v1.model.loader import load_method_catalog
from rules_v1.model.representations import AuthorPackage, Definition
from rules_v1.runtime.match_runtime import InvocationRequest, MatchRuntime

CATALOG = load_method_catalog()
MEMBERS = ["a", "b", "c", "d", "e"]


def build() -> object:
    invocation = {
        "id": "inv1", "flowId": "main", "eventId": "ev1",
        "receiverBinding": {"instanceId": "table", "kind": "region"},
        "methodBinding": {"methodId": "Z.SHUFFLE"},
        "parameters": [{"members": MEMBERS}],
    }
    package = AuthorPackage(
        schemaVersion="0.2.0", semanticVersion="0.2.0",
        packageId="shf", revision=1,
        definitions=(Definition(kind="region", id="table", fields=("members",)),),
        flows=({"id": "main", "states": ["s1", "s2"]},),
        invocations=(invocation,),
        events=({"id": "ev1", "priority": 1, "flowId": "main",
                 "binding": {"state": "s1"},
                 "control": {"transition": "s2"}},),
    )
    compiled, diagnostics = compile_package(package, CATALOG, {})
    assert not diagnostics, [d.message for d in diagnostics]
    return compiled


def scene() -> MatchState:
    state = MatchState(match_id="m", package_ref="shf",
                       semantic_version="0.2.0", lifecycle="running")
    state = create_region(state, "table", "table",
                          capacities={"members": 10}, ordered=True)
    for member in MEMBERS:
        state = insert_unplaced(state, member, "table", facing="face_up")
    return state


def submit(built: MatchRuntime, request_id: str):
    request = InvocationRequest(
        requestId=request_id, matchId="m", stateInstance=built.state_instance,
        invocationSpecId="inv1", batchId="b1",
        inputVersion=built.revision, viewGeneration=built.revision, params={})
    return built.submit_invocation(request)


class TestLateFailureRollsBack(unittest.TestCase):
    """后段失败（跳转已发生）必须把这些一起恢复。"""

    def _runtime_with_late_failure(self):
        built = MatchRuntime(state=scene(), compiled=build(),
                             rng=random.Random(7))
        built.enter_state("main", "s1")
        original = built.enter_state

        def boom(flow_id, state_name):
            original(flow_id, state_name)      # 先真的换实例
            raise BusinessFailure("BUSINESS-001", "injected after enter_state")

        built.enter_state = boom
        return built, original

    def test_the_rng_cursor_is_restored_to_before_the_draw(self):
        """原缺陷：`rng.shuffle` 在 `getstate()` 之前，恢复的是抽取后的游标。"""
        built, original = self._runtime_with_late_failure()
        before = built.rng.getstate()
        submit(built, "r1")
        built.enter_state = original
        self.assertEqual(built.rng.getstate(), before)

    def test_the_request_id_is_not_left_in_executed_requests(self):
        """原缺陷：备份的是原引用，而本段在可能失败的跳转前就 add 了。"""
        built, original = self._runtime_with_late_failure()
        submit(built, "r1")
        built.enter_state = original
        self.assertNotIn("r1", built.executed_requests)

    def test_region_revision_records_and_instance_all_restore(self):
        built, original = self._runtime_with_late_failure()
        before_members = list(built.state.regions["table"].members)
        before_revision = built.revision
        before_records = len(built.draw_records)
        before_instance = built.flow_instance("main")
        submit(built, "r1")
        built.enter_state = original
        self.assertEqual(list(built.state.regions["table"].members), before_members)
        self.assertEqual(built.revision, before_revision)
        self.assertEqual(len(built.draw_records), before_records)
        self.assertEqual(built.flow_instance("main"), before_instance)


class TestEarlierCommitSurvives(unittest.TestCase):
    def test_a_second_failure_keeps_the_first_commit(self):
        built = MatchRuntime(state=scene(), compiled=build(),
                             rng=random.Random(7))
        built.enter_state("main", "s1")
        first = submit(built, "r0")
        self.assertEqual(first.status, "accepted", first.publicReason)
        committed = list(built.state.regions["table"].members)
        committed_revision = built.revision

        original = built.enter_state
        built.enter_state("main", "s1")

        def boom(flow_id, state_name):
            original(flow_id, state_name)
            raise BusinessFailure("BUSINESS-001", "injected")

        built.enter_state = boom
        second = submit(built, "r2")
        built.enter_state = original

        self.assertEqual(second.status, "rejected")
        self.assertEqual(list(built.state.regions["table"].members), committed)
        self.assertEqual(built.revision, committed_revision)
        self.assertNotIn("r2", built.executed_requests)


if __name__ == "__main__":
    unittest.main()
