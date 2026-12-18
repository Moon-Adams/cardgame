"""R269-2：同一段内对同一张牌连续操作，事实要按**每次调用**记录。

反例（修复前）：_card_facts 用段首/段尾快照推算，一次结果段里
"先翻下再翻上"会被压成 `up→up`，丢掉中间的 down。
修复后应依次得到 `up→down`、`down→up`。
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
        "transitions": [{"from": "plain", "to": "strong", "set": {"rank": 8}},
                        {"from": "strong", "to": "plain"}],
    }},
}


def _runtime() -> MatchRuntime:
    compiled = CompiledPackage(
        schemaVersion="0.2.9", semanticVersion="0.2.9", packageId="pkg",
        authorDigest="d", compilerVersion="t", methodBindings=(),
        flowIndex={"main": {"id": "main", "states": ["s1", "s2"]}},
        eventIndex={"e1": {"id": "e1", "binding": {"state": "s1"},
                           "control": {"transition": "s2"}}},
        cardIndex=CARD_INDEX,
    )
    state = MatchState(match_id="m", package_ref="pkg",
                       semantic_version="0.2.9", lifecycle="active",
                       players=("p1",),
                       cardValues={"left": {"rank": 3}, "right": {"rank": 5}},
                       cardForms={"left": "plain", "right": "plain"})
    state = match_domain.create_region(state, "board", "board")
    state = match_domain.insert_unplaced(state, "left", "board", facing="face_up")
    state = match_domain.insert_unplaced(state, "right", "board", facing="face_up")
    return MatchRuntime(state=state, compiled=compiled)


def _call(method_id, receiver, **params):
    return segments.RegionMethodCall(method_id, receiver, params)


class TestConsecutiveActionsKeepIntermediate(unittest.TestCase):
    def test_flip_down_then_up_keeps_both_steps(self):
        rt = _runtime()
        result = segments.execute_region_segments(
            rt, [],
            [_call("T.CARD_FLIP", "left", facing="face_down"),
             _call("T.CARD_FLIP", "left", facing="face_up")])
        facts = [f for f in result.facts if f.get("kind") == "card_facing_set"]
        self.assertEqual(len(facts), 2, facts)
        self.assertEqual((facts[0]["beforeFacing"], facts[0]["afterFacing"]),
                         ("face_up", "face_down"))
        self.assertEqual((facts[1]["beforeFacing"], facts[1]["afterFacing"]),
                         ("face_down", "face_up"))
        # 段末状态确实是 face_up（净效果），但中间值没被吞掉
        self.assertEqual(rt.state.placements["left"].facing, "face_up")

    def test_form_then_flip_back_keeps_both_steps(self):
        rt = _runtime()
        result = segments.execute_region_segments(
            rt, [],
            [_call("T.FORM", "left", form="strong"),
             _call("T.FORM", "left", form="plain")])
        facts = [f for f in result.facts if f.get("kind") == "card_form_set"]
        self.assertEqual(len(facts), 2, facts)
        self.assertEqual((facts[0]["beforeForm"], facts[0]["afterForm"]),
                         ("plain", "strong"))
        self.assertEqual((facts[1]["beforeForm"], facts[1]["afterForm"]),
                         ("strong", "plain"))
        # 第一步写了 rank=8，第二步没有 set，字段保持不变
        self.assertEqual(facts[0]["afterValues"], {"rank": 8})
        self.assertEqual(facts[1]["afterValues"], {"rank": 8})

    def test_single_action_still_one_fact(self):
        rt = _runtime()
        result = segments.execute_region_segments(
            rt, [_call("T.CARD_FLIP", "left", facing="face_down")], [])
        facts = [f for f in result.facts if f.get("kind") == "card_facing_set"]
        self.assertEqual(len(facts), 1)

    def test_result_failure_drops_whole_group(self):
        """结果段失败 → 本段这一组事实全部丢弃（含前面成功的步）。"""
        rt = _runtime()
        result = segments.execute_region_segments(
            rt, [],
            [_call("T.CARD_FLIP", "left", facing="face_down"),
             _call("T.FORM", "right", form="ghost")])
        self.assertEqual(result.status, "result_error")
        self.assertEqual([f for f in result.facts
                          if f.get("kind") in ("card_facing_set", "card_form_set")],
                         [])


if __name__ == "__main__":
    unittest.main()
