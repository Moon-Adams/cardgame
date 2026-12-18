"""R267-3：段层执行卡牌方法（翻面/形态），并按契约撤回结果段、保留已付。

依据 0.2.9 `T.CARD_FLIP`/`T.FORM` 的 `failures`：
"写入失败恢复本段，已提交支付保持；恢复按原身份及新尝试"。
"""
from __future__ import annotations

import unittest

from rules_v1.domain import match as match_domain
from rules_v1.model.instance import MatchState
from rules_v1.model.representations import CompiledPackage
from rules_v1.runtime import region_segment_execution as segments
from rules_v1.runtime.match_runtime import MatchRuntime

CARD_INDEX = {
    "definitions": {"card_t": {"rank": {"type": "integer", "integerMin": 0,
                                        "integerMax": 10}}},
    "instances": {
        "left": {"definitionId": "card_t", "initialValues": {"rank": 3},
                 "initialForm": "plain"},
        "right": {"definitionId": "card_t", "initialValues": {"rank": 5},
                  "initialForm": "plain"},
    },
    "formRules": {"card_t": {
        "initial": "plain",
        "transitions": [{"from": "plain", "to": "strong", "set": {"rank": 8}}],
    }},
}

BINDINGS = (
    {"id": "flip1", "flowId": "main", "eventId": "e1",
     "receiverBinding": {"kind": "card", "instanceId": "left"},
     "methodBinding": {"methodId": "T.CARD_FLIP"},
     "parameters": [{"facing": "face_down"}]},
    {"id": "form1", "flowId": "main", "eventId": "e1",
     "receiverBinding": {"kind": "card", "instanceId": "left"},
     "methodBinding": {"methodId": "T.FORM"},
     "parameters": [{"form": "strong"}]},
    {"id": "badform", "flowId": "main", "eventId": "e1",
     "receiverBinding": {"kind": "card", "instanceId": "right"},
     "methodBinding": {"methodId": "T.FORM"},
     "parameters": [{"form": "ghost"}]},
)


def _compiled() -> CompiledPackage:
    return CompiledPackage(
        schemaVersion="0.2.9", semanticVersion="0.2.9", packageId="pkg",
        authorDigest="d", compilerVersion="t",
        methodBindings=BINDINGS,
        flowIndex={"main": {"id": "main", "states": ["s1", "s2"]}},
        eventIndex={"e1": {"id": "e1", "binding": {"state": "s1"},
                           "control": {"transition": "s2"}}},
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


def _call(method_id, receiver, **params):
    return segments.RegionMethodCall(method_id, receiver, params)


class TestSegmentCardMethods(unittest.TestCase):
    def test_flip_and_form_commit_together(self):
        rt = _runtime()
        result = segments.execute_region_segments(
            rt,
            [_call("T.CARD_FLIP", "left", facing="face_down")],
            [_call("T.FORM", "left", form="strong")],
        )
        self.assertEqual(result.status, "segments_completed", result)
        self.assertEqual(rt.state.placements["left"].facing, "face_down")
        self.assertEqual(rt.state.cardValues["left"]["rank"], 8)
        self.assertEqual(rt.state.cardForms["left"], "strong")
        # 右牌原样
        self.assertEqual(rt.state.placements["right"].facing, "face_up")
        self.assertEqual(rt.state.cardValues["right"]["rank"], 5)
        self.assertEqual(rt.state.cardForms["right"], "plain")

    def test_result_failure_retracts_result_but_keeps_payment(self):
        rt = _runtime()
        revision_before = rt.revision
        result = segments.execute_region_segments(
            rt,
            # 支付段：翻面成功
            [_call("T.CARD_FLIP", "left", facing="face_down")],
            # 结果段：right 没有 plain→ghost 的转换 → 失败
            [_call("T.FORM", "right", form="ghost")],
        )
        self.assertEqual(result.status, "result_error")
        # 支付保留：left 仍是 face_down，revision 已因支付推进
        self.assertEqual(rt.state.placements["left"].facing, "face_down")
        self.assertEqual(rt.revision, revision_before + 1)
        # 结果段的改动被撤回：right 形态与点数原样
        self.assertEqual(rt.state.cardForms["right"], "plain")
        self.assertEqual(rt.state.cardValues["right"]["rank"], 5)

    def test_payment_failure_keeps_everything(self):
        rt = _runtime()
        state_before = rt.state
        revision_before = rt.revision
        result = segments.execute_region_segments(
            rt,
            [_call("T.CARD_FLIP", "left", facing="sideways")],
            [_call("T.FORM", "left", form="strong")],
        )
        self.assertEqual(result.status, "payment_error")
        self.assertIs(rt.state, state_before)
        self.assertEqual(rt.revision, revision_before)


if __name__ == "__main__":
    unittest.main()
