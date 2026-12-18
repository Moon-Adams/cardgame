"""90：`T.CARD_FLIP` 经 MatchRuntime 端到端翻单张牌。

验证：
- 作者声明接收者为**卡牌实例**（`initialSetup.cards` 语义），运行期只翻那一张；
- 另一张牌与其朝向不变；区域 `facing_version` 递增；
- 牌已移到另一区域时从**新区域**翻；
- 未放置的牌被拒绝，且状态原样（不留半成品）。
"""
from __future__ import annotations

import unittest

from rules_v1.domain import match as match_domain
from rules_v1.model.instance import MatchState
from rules_v1.model.representations import CompiledPackage
from rules_v1.runtime.match_runtime import InvocationRequest, MatchRuntime


def compiled(receiver: str = "left", facing: str = "face_down") -> CompiledPackage:
    return CompiledPackage(
        schemaVersion="0.2.9", semanticVersion="0.2.9", packageId="pkg",
        authorDigest="d", compilerVersion="t",
        methodBindings=({"id": "flip1", "flowId": "main", "eventId": "e1",
                         "receiverBinding": {"kind": "card", "instanceId": receiver},
                         "methodBinding": {"methodId": "T.CARD_FLIP"},
                         "parameters": [{"facing": facing}]},),
        flowIndex={"main": {"id": "main", "states": ["s1", "s2"]}},
        eventIndex={"e1": {"id": "e1", "binding": {"state": "s1"},
                           "control": {"transition": "s2"}}},
    )


def runtime(receiver: str = "left") -> MatchRuntime:
    state = MatchState(match_id="m", package_ref="pkg",
                       semantic_version="0.2.9", lifecycle="active",
                       players=("p1",))
    state = match_domain.create_region(state, "board", "board")
    state = match_domain.create_region(state, "discard", "discard")
    state = match_domain.insert_unplaced(state, "left", "board", facing="face_up")
    state = match_domain.insert_unplaced(state, "right", "board", facing="face_up")
    return MatchRuntime(state=state, compiled=compiled(receiver))


def request(rt: MatchRuntime) -> InvocationRequest:
    return InvocationRequest(requestId="r1", matchId="m",
                             stateInstance=rt.state_instance,
                             invocationSpecId="flip1", params={})


class TestCardFlipThroughRuntime(unittest.TestCase):
    def test_only_target_card_flips(self):
        rt = runtime()
        version_before = rt.state.region("board").facing_version
        receipt = rt.submit_invocation(request(rt))
        self.assertEqual(receipt.status, "accepted", receipt.publicReason)
        self.assertEqual(rt.state.placements["left"].facing, "face_down")
        self.assertEqual(rt.state.placements["right"].facing, "face_up")
        self.assertEqual(rt.state.region("board").facing_version,
                         version_before + 1)

    def test_flip_from_new_region_after_move(self):
        rt = runtime()
        rt.state = match_domain.transfer_members(
            rt.state, "board", "discard", ["left"])
        board_before = rt.state.region("board").facing_version
        discard_before = rt.state.region("discard").facing_version
        receipt = rt.submit_invocation(request(rt))
        self.assertEqual(receipt.status, "accepted", receipt.publicReason)
        self.assertEqual(rt.state.placements["left"].facing, "face_down")
        self.assertEqual(rt.state.region("discard").facing_version,
                         discard_before + 1)
        self.assertEqual(rt.state.region("board").facing_version, board_before)

    def test_unplaced_card_rejected_and_state_unchanged(self):
        rt = runtime("ghost")
        before = (rt.state, rt.revision, dict(rt.flow_states))
        receipt = rt.submit_invocation(request(rt))
        self.assertEqual(receipt.status, "rejected")
        self.assertEqual((rt.state, rt.revision, dict(rt.flow_states)), before)

    def test_missing_instance_binding_rejected(self):
        rt = runtime("")
        receipt = rt.submit_invocation(request(rt))
        self.assertEqual(receipt.status, "rejected")


if __name__ == "__main__":
    unittest.main()
