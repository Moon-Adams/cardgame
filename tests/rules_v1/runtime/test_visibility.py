"""TASK-14 内核侧第二批验收：观察者可见性接入投影。

覆盖：不配置策略时投影保持全公开（L0 不变）；隐藏成员只对属主可见且不出现在他人视图
任何字段；调用按实例可见性过滤；调用执行后双方都不再获得该项；策略为纯函数不污染其他对局。
未覆盖：秘密双初态全量记录/日志验收（QA-T02-04 后续）、DOM 遮屏（E）。
"""
from __future__ import annotations

import unittest

from rules_v1.domain import match as match_domain
from rules_v1.model.identity import ObjectRef
from rules_v1.model.instance import MatchState
from rules_v1.model.representations import CompiledPackage
from rules_v1.runtime.match_runtime import InvocationRequest, MatchRuntime
from rules_v1.runtime.visibility import allowed_invocations, owner_visibility


def _compiled() -> CompiledPackage:
    return CompiledPackage(
        schemaVersion="0.1.9", semanticVersion="1.0.0", packageId="pkg-l0",
        authorDigest="d", compilerVersion="t",
        methodBindings=(
            {"id": "Q", "flowId": "F", "eventId": "E",
             "receiverBinding": {"instanceId": "H", "kind": "region"},
             "methodBinding": {"methodId": "Z.TRANSFER"}},
        ),
        flowIndex={"F": {"id": "F", "states": ["S_wait", "S_done"]}},
        eventIndex={"E": {"id": "E", "binding": {"state": "S_wait"},
                          "control": {"transition": "S_done"}}},
    )


def _state() -> MatchState:
    state = MatchState(match_id="m1", package_ref="pkg-l0", semantic_version="1.0.0",
                       lifecycle="active", players=("p1", "p2"))
    state = match_domain.create_region(state, "H", "hand")
    state = match_domain.create_region(state, "D", "discard")
    state = match_domain.insert_unplaced(state, "C9", "H")
    state = match_domain.insert_unplaced(state, "C10", "H")
    state = match_domain.insert_unplaced(state, "C11", "H")  # 公开成员
    return state


OWNERS = {"C9": "p1", "C10": "p2", "C11": "p1"}


def _observer(player: str) -> ObjectRef:
    return ObjectRef(matchId="m1", kind="player", instanceId=player)


class TestDefaultProjectionIsPublic(unittest.TestCase):
    def test_no_policy_keeps_everything_visible(self):
        rt = MatchRuntime(state=_state(), compiled=_compiled())
        view = rt.project(_observer("p1"))
        members = {member for member, _ in view.visibleRegions}
        self.assertEqual(members, {"C9", "C10", "C11"})
        self.assertEqual([entry["invocationSpecId"] for entry in view.availableInvocations], ["Q"])


class TestHiddenMembers(unittest.TestCase):
    def test_hidden_member_visible_only_to_owner(self):
        rt = MatchRuntime(
            state=_state(), compiled=_compiled(),
            visibility=owner_visibility({"C9", "C10"}, OWNERS))
        p1_members = {member for member, _ in rt.project(_observer("p1")).visibleRegions}
        p2_members = {member for member, _ in rt.project(_observer("p2")).visibleRegions}
        self.assertEqual(p1_members, {"C9", "C11"})
        self.assertEqual(p2_members, {"C10", "C11"})

    def test_hidden_member_not_leaked_in_other_view(self):
        rt = MatchRuntime(
            state=_state(), compiled=_compiled(),
            visibility=owner_visibility({"C9", "C10"}, OWNERS))
        rendered = repr(rt.project(_observer("p2")))
        self.assertNotIn("C9", rendered)  # 他人隐藏成员名
        self.assertNotIn("'p1'", rendered)  # 不因隐藏成员暴露其属主

    def test_public_member_still_visible_to_all(self):
        rt = MatchRuntime(
            state=_state(), compiled=_compiled(),
            visibility=owner_visibility({"C9"}, OWNERS))
        for player in ("p1", "p2"):
            members = {m for m, _ in rt.project(_observer(player)).visibleRegions}
            self.assertIn("C11", members)


class TestInvocationVisibility(unittest.TestCase):
    def test_only_allowed_instance_gets_invocation(self):
        rt = MatchRuntime(
            state=_state(), compiled=_compiled(),
            invocation_visibility=allowed_invocations({"Q": {"p1"}}))
        self.assertEqual(
            [e["invocationSpecId"] for e in rt.project(_observer("p1")).availableInvocations],
            ["Q"])
        self.assertEqual(rt.project(_observer("p2")).availableInvocations, ())

    def test_unregistered_invocation_stays_public(self):
        rt = MatchRuntime(
            state=_state(), compiled=_compiled(),
            invocation_visibility=allowed_invocations({"OTHER": {"p1"}}))
        self.assertEqual(
            [e["invocationSpecId"] for e in rt.project(_observer("p2")).availableInvocations],
            ["Q"])

    def test_after_execution_nobody_is_offered(self):
        rt = MatchRuntime(
            state=_state(), compiled=_compiled(),
            invocation_visibility=allowed_invocations({"Q": {"p1"}}))
        # 只验证投影：把流程推进到完成状态，模拟该调用已被执行
        rt.flow_states["F"] = "S_done"
        for player in ("p1", "p2"):
            self.assertEqual(rt.project(_observer(player)).availableInvocations, ())

    def test_policies_do_not_leak_between_matches(self):
        hidden_rt = MatchRuntime(
            state=_state(), compiled=_compiled(),
            visibility=owner_visibility({"C9"}, OWNERS))
        plain_rt = MatchRuntime(state=_state(), compiled=_compiled())
        self.assertNotIn("C9", {m for m, _ in hidden_rt.project(_observer("p2")).visibleRegions})
        self.assertIn("C9", {m for m, _ in plain_rt.project(_observer("p2")).visibleRegions})


if __name__ == "__main__":
    unittest.main()
