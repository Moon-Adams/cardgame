"""R268-2：卡牌 `H.WRITE` 经事件段执行（set/add/subtract/reset，含合法零值）。

依据 0.2.9 `H.WRITE`：`directWrites = host.fields`；`operation` 对卡牌必填；
`reset` 的 `value` 省略、取值来自字段声明 `resets[调用 id]`。
"""
from __future__ import annotations

import unittest

from rules_v1.domain import match as match_domain
from rules_v1.model.instance import MatchState
from rules_v1.model.representations import CompiledPackage
from rules_v1.runtime import region_segment_execution as segments
from rules_v1.runtime.match_runtime import MatchRuntime

CARD_INDEX = {
    "definitions": {"card_t": {
        "rank": {"type": "integer", "integerMin": 0, "integerMax": 10,
                 "resets": {"reset1": 3},
                 "writes": {"H.WRITE": ["set", "add", "subtract", "reset"]}},
        "boosted": {"type": "bool",
                    "writes": {"H.WRITE": ["set"]}},
    }},
    "instances": {
        "left": {"definitionId": "card_t",
                 "initialValues": {"rank": 3, "boosted": False}},
        "right": {"definitionId": "card_t",
                  "initialValues": {"rank": 5, "boosted": False}},
    },
    "formRules": {},
}


def _runtime() -> MatchRuntime:
    compiled = CompiledPackage(
        schemaVersion="0.2.9", semanticVersion="0.2.9", packageId="pkg",
        authorDigest="d", compilerVersion="t",
        methodBindings=(
            {"id": "w1", "flowId": "main", "eventId": "e1",
             "receiverBinding": {"instanceId": "left", "kind": "material"},
             "methodBinding": {"methodId": "H.WRITE"},
             "parameters": {"fieldPath": "rank", "operation": "set", "value": 8}},
        ),
        flowIndex={"main": {"id": "main", "states": ["s1", "s2"]}},
        eventIndex={"e1": {"id": "e1", "binding": {"state": "s1"},
                           "control": {"transition": "s2"}}},
        cardIndex=CARD_INDEX,
    )
    state = MatchState(match_id="m", package_ref="pkg",
                       semantic_version="0.2.9", lifecycle="active",
                       players=("p1",),
                       cardValues={"left": {"rank": 3, "boosted": False},
                                   "right": {"rank": 5, "boosted": False}},
                       cardForms={})
    state = match_domain.create_region(state, "board", "board")
    state = match_domain.insert_unplaced(state, "left", "board")
    state = match_domain.insert_unplaced(state, "right", "board")
    return MatchRuntime(state=state, compiled=compiled)


def _call(invocation_id=None, **params):
    """`invocation_id` 是**已匹配绑定的 id**（可信来源），不是作者参数。"""
    return segments.RegionMethodCall("H.WRITE", "left", params,
                                     invocation_id=invocation_id)


class TestCardWriteSegment(unittest.TestCase):
    def test_set_writes_only_target_field(self):
        rt = _runtime()
        result = segments.execute_region_segments(
            rt, [_call(fieldPath="rank", operation="set", value=8)], [])
        self.assertIn(result.status, ("segments_completed", "ok"), result)
        self.assertEqual(rt.state.cardValues["left"]["rank"], 8)
        # 同牌其他字段、另一张牌都原样
        self.assertIs(rt.state.cardValues["left"]["boosted"], False)
        self.assertEqual(rt.state.cardValues["right"]["rank"], 5)

    def test_set_zero_is_written(self):
        rt = _runtime()
        segments.execute_region_segments(
            rt, [_call(fieldPath="rank", operation="set", value=0)], [])
        self.assertEqual(rt.state.cardValues["left"]["rank"], 0)

    def test_add_and_subtract(self):
        rt = _runtime()
        segments.execute_region_segments(
            rt, [_call(fieldPath="rank", operation="add", value=2)], [])
        self.assertEqual(rt.state.cardValues["left"]["rank"], 5)
        segments.execute_region_segments(
            rt, [_call(fieldPath="rank", operation="subtract", value=4)], [])
        self.assertEqual(rt.state.cardValues["left"]["rank"], 1)

    def test_reset_takes_declared_value(self):
        rt = _runtime()
        segments.execute_region_segments(
            rt, [_call(fieldPath="rank", operation="set", value=9)], [])
        self.assertEqual(rt.state.cardValues["left"]["rank"], 9)
        result = segments.execute_region_segments(
            rt, [_call(invocation_id="reset1", fieldPath="rank",
                       operation="reset")], [])
        self.assertEqual(rt.state.cardValues["left"]["rank"], 3, result)

    def test_author_supplied_invocation_id_is_ignored(self):
        """**R270-1 负例**：作者参数里写 `invocationId` 不该被采信。"""
        rt = _runtime()
        segments.execute_region_segments(
            rt, [_call(fieldPath="rank", operation="set", value=9)], [])
        self.assertEqual(rt.state.cardValues["left"]["rank"], 9)
        result = segments.execute_region_segments(
            rt, [_call(fieldPath="rank", operation="reset",
                       invocationId="reset1")], [])
        # 没有可信来源 → 拒绝（reset 取不到声明值），且状态不变
        self.assertEqual(result.status, "payment_error")
        self.assertEqual(rt.state.cardValues["left"]["rank"], 9)

    def test_failed_write_leaves_state_untouched(self):
        rt = _runtime()
        state_before = rt.state
        revision_before = rt.revision
        result = segments.execute_region_segments(
            rt, [_call(fieldPath="ghost", operation="set", value=1)], [])
        self.assertEqual(result.status, "payment_error")
        self.assertIs(rt.state, state_before)
        self.assertEqual(rt.revision, revision_before)


if __name__ == "__main__":
    unittest.main()
