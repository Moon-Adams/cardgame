"""90 完成点：同一局里左牌翻面 + 强化到 8，右牌原样。

经 `MatchRuntime` 连续执行两条调用（`T.CARD_FLIP` 与 `T.FORM`），验证：
- 左牌朝向变、点数变 8；
- **右牌朝向与点数都不变**；
- 两张牌当前形态各自独立。
"""
from __future__ import annotations

import unittest

from rules_v1.domain import match as match_domain
from rules_v1.model.instance import MatchState
from rules_v1.model.representations import CompiledPackage
from rules_v1.runtime.match_runtime import InvocationRequest, MatchRuntime

CARD_INDEX = {
    "definitions": {
        "card_t": {
            "rank": {"type": "integer", "integerMin": 0, "integerMax": 10},
        },
    },
    "instances": {
        "left": {"definitionId": "card_t", "initialValues": {"rank": 3},
                 "initialForm": "plain"},
        "right": {"definitionId": "card_t", "initialValues": {"rank": 5},
                  "initialForm": "plain"},
    },
    "formRules": {
        "card_t": {
            "initial": "plain",
            "transitions": [
                {"from": "plain", "to": "strong", "set": {"rank": 8}},
            ],
        },
    },
}


def _compiled() -> CompiledPackage:
    return CompiledPackage(
        schemaVersion="0.2.9", semanticVersion="0.2.9", packageId="pkg",
        authorDigest="d", compilerVersion="t",
        methodBindings=(
            {"id": "flip1", "flowId": "main", "eventId": "e1",
             "receiverBinding": {"kind": "card", "instanceId": "left"},
             "methodBinding": {"methodId": "T.CARD_FLIP"},
             "parameters": [{"facing": "face_down"}]},
            {"id": "form1", "flowId": "main", "eventId": "e2",
             "receiverBinding": {"kind": "card", "instanceId": "left"},
             "methodBinding": {"methodId": "T.FORM"},
             "parameters": [{"form": "strong"}]},
        ),
        flowIndex={"main": {"id": "main", "states": ["s1", "s2", "s3"]}},
        eventIndex={
            "e1": {"id": "e1", "binding": {"state": "s1"},
                   "control": {"transition": "s2"}},
            "e2": {"id": "e2", "binding": {"state": "s2"},
                   "control": {"transition": "s3"}},
        },
        cardIndex=CARD_INDEX,
    )


def _runtime() -> MatchRuntime:
    state = MatchState(match_id="m", package_ref="pkg",
                       semantic_version="0.2.9", lifecycle="active",
                       players=("p1",),
                       cardValues={"left": {"rank": 3}, "right": {"rank": 5}},
                       cardForms={"left": "plain", "right": "plain"})
    state = match_domain.create_region(state, "board", "board")
    state = match_domain.insert_unplaced(state, "left", "board", facing="face_up")
    state = match_domain.insert_unplaced(state, "right", "board", facing="face_up")
    return MatchRuntime(state=state, compiled=_compiled())


def _request(rt: MatchRuntime, spec: str, rid: str) -> InvocationRequest:
    """按 `_validate_new_request` 的要求：stateInstance 与两个版本号都取当前值。"""
    return InvocationRequest(requestId=rid, matchId="m",
                             stateInstance=rt.state_instance,
                             invocationSpecId=spec,
                             inputVersion=rt.revision,
                             viewGeneration=rt.revision,
                             params={})


class TestFlipAndStrengthen(unittest.TestCase):
    def test_left_flips_and_reaches_eight(self):
        rt = _runtime()
        flip = rt.submit_invocation(_request(rt, "flip1", "r1"))
        self.assertEqual(flip.status, "accepted", flip.publicReason)
        form = rt.submit_invocation(_request(rt, "form1", "r2"))
        self.assertEqual(form.status, "accepted", form.publicReason)

        # 左牌：翻面 + 点数 8 + 形态 strong
        self.assertEqual(rt.state.placements["left"].facing, "face_down")
        self.assertEqual(rt.state.cardValues["left"]["rank"], 8)
        self.assertEqual(rt.state.cardForms["left"], "strong")

        # 右牌：面、点数、形态全部原样
        self.assertEqual(rt.state.placements["right"].facing, "face_up")
        self.assertEqual(rt.state.cardValues["right"]["rank"], 5)
        self.assertEqual(rt.state.cardForms["right"], "plain")

    def test_missing_transition_leaves_state_untouched(self):
        """已切过一次后再切同一目标 → 无转换 → 拒绝且状态原样。"""
        rt = _runtime()
        rt.submit_invocation(_request(rt, "form1", "r1"))
        before = (rt.state, rt.revision)
        again = rt.submit_invocation(_request(rt, "form1", "r2"))
        self.assertEqual(again.status, "rejected")
        self.assertEqual((rt.state, rt.revision), before)


if __name__ == "__main__":
    unittest.main()
