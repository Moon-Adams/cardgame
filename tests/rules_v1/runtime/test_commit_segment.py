"""R26-05「同段发布」：状态、实例身份、控制必须一起提交或一起回滚。

用领域辅助构造状态（与既有 test_debug_port 同一手法），
因为本片只验证**提交段**的原子性。
"""
from __future__ import annotations

import unittest

from rules_v1.domain import match as match_domain
from rules_v1.domain.errors import BusinessFailure
from rules_v1.model.instance import MatchState
from rules_v1.model.representations import CompiledPackage
from rules_v1.runtime.match_runtime import InvocationRequest, MatchRuntime

OBJECTS = ("c1", "c2")


def compiled() -> CompiledPackage:
    return CompiledPackage(
        schemaVersion="0.1.9", semanticVersion="1.0.0", packageId="pkg",
        authorDigest="d", compilerVersion="t",
        methodBindings=({"id": "i1", "flowId": "main", "eventId": "e1",
                         "receiverBinding": {"kind": "region", "instanceId": "hand"},
                         "methodBinding": {"methodId": "Z.TRANSFER"},
                         "parameters": [{"members": list(OBJECTS),
                                         "target": {"region": "discard"}}]},),
        flowIndex={"main": {"id": "main", "states": ["s1", "s2"]}},
        eventIndex={"e1": {"id": "e1", "binding": {"state": "s1"},
                           "control": {"transition": "s2"}}},
    )


def runtime() -> MatchRuntime:
    state = MatchState(match_id="m", package_ref="pkg",
                       semantic_version="1.0.0", lifecycle="active",
                       players=("p1",))
    state = match_domain.create_region(state, "hand", "hand")
    state = match_domain.create_region(state, "discard", "discard")
    state = match_domain.insert_unplaced(state, "c1", "hand")
    state = match_domain.insert_unplaced(state, "c2", "hand")
    return MatchRuntime(state=state, compiled=compiled())


def request(rt: MatchRuntime, request_id: str = "r1") -> InvocationRequest:
    return InvocationRequest(requestId=request_id, matchId="m",
                             stateInstance=rt.state_instance,
                             invocationSpecId="i1", params={})


class TestSameSegmentPublish(unittest.TestCase):
    """提交段内失败必须整体回滚，不能留下半局。"""

    def test_success_commits_state_flow_and_instance_together(self):
        rt = runtime()
        before_instance = rt.flow_instance("main")
        receipt = rt.submit_invocation(request(rt))
        self.assertEqual(receipt.status, "accepted", receipt.publicReason)
        self.assertIn("c1", rt.state.region("discard").members)
        self.assertEqual(rt.flow_states["main"], "s2")
        self.assertNotEqual(rt.flow_instance("main"), before_instance)

    def test_failure_inside_commit_segment_rolls_everything_back(self):
        rt = runtime()
        before = (rt.state, rt.revision, dict(rt.flow_states),
                  dict(rt.flow_instance_ids), set(rt.executed_requests))

        rt.enter_state = lambda flow_id, state: (_ for _ in ()).throw(
            BusinessFailure("BUSINESS-001", "injected transition failure"))  # type: ignore[method-assign]
        receipt = rt.submit_invocation(request(rt))

        self.assertEqual(receipt.status, "rejected")
        # 物料**没有**被转走、流程**没有**前进、实例身份与 revision 均未变
        self.assertEqual(rt.state, before[0])
        self.assertEqual(rt.revision, before[1])
        self.assertEqual(dict(rt.flow_states), before[2])
        self.assertEqual(dict(rt.flow_instance_ids), before[3])
        self.assertEqual(set(rt.executed_requests), before[4])
        self.assertIn("c1", rt.state.region("hand").members)
        self.assertNotIn("c1", rt.state.region("discard").members)

    def test_retry_after_rollback_can_succeed(self):
        """回滚后重试同一请求应当能正常提交（前态确实干净）。"""
        rt = runtime()
        original = rt.enter_state
        rt.enter_state = lambda flow_id, state: (_ for _ in ()).throw(
            BusinessFailure("BUSINESS-001", "injected"))  # type: ignore[method-assign]
        self.assertEqual(rt.submit_invocation(request(rt)).status, "rejected")

        rt.enter_state = original          # 恢复真实实现再重试
        # 换新 requestId：同一 requestId 的失败结果会被复用（不重复执行），这是正确语义
        receipt = rt.submit_invocation(request(rt, "r2"))
        self.assertEqual(receipt.status, "accepted", receipt.publicReason)
        self.assertEqual(rt.flow_states["main"], "s2")
        self.assertIn("c1", rt.state.region("discard").members)


if __name__ == "__main__":
    unittest.main()
