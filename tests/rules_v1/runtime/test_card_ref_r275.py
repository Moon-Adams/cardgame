"""R275-1：卡牌**引用终值**——`refKind: "card"` 的实例集合校验。

C 的口径：`_kind_table_of` 原来生成"实例→模板"，而
`card_values.ref_target_problem` 按 `refKind` 查"种类→ID 集合"，两者对不上。

验收：对**同一个已声明字段**分别写 `right`（合法实例）与 `ghost`（不存在），
**两条入口**（直接提交 / 结果段）都应：收 `right`、拒 `ghost` 且**保持原值**。
`ghost` 是**目标值**，字段名不变。
"""
from __future__ import annotations

import unittest

from rules_v1.domain import match as match_domain
from rules_v1.model.instance import MatchState
from rules_v1.model.representations import CompiledPackage
from rules_v1.runtime import region_segment_execution as segments
from rules_v1.runtime.match_runtime import InvocationRequest, MatchRuntime

#: 一个"指向卡牌"的引用字段：`refKind: "card"`。
CARD_INDEX = {
    "definitions": {"card_t": {
        "target": {"type": "ref", "refKind": "card", "nullable": True,
                   "writes": {"H.WRITE": ["set"]}},
    }},
    "instances": {
        "left": {"definitionId": "card_t", "initialValues": {"target": None}},
        "right": {"definitionId": "card_t", "initialValues": {"target": None}},
    },
    "formRules": {},
}

FIELD = "target"


def _runtime(**params) -> MatchRuntime:
    binding = {"id": "w1", "flowId": "main", "eventId": "e1",
               "receiverBinding": {"instanceId": "left", "kind": "material"},
               "methodBinding": {"methodId": "H.WRITE"},
               "parameters": params}
    compiled = CompiledPackage(
        schemaVersion="0.2.9", semanticVersion="0.2.9", packageId="pkg",
        authorDigest="d", compilerVersion="t", methodBindings=(binding,),
        flowIndex={"main": {"id": "main", "states": ["s1", "s2"]}},
        eventIndex={"e1": {"id": "e1", "binding": {"state": "s1"},
                           "control": {"transition": "s2"}}},
        cardIndex=CARD_INDEX,
    )
    state = MatchState(match_id="m", package_ref="pkg",
                       semantic_version="0.2.9", lifecycle="active",
                       players=("p1",),
                       cardValues={"left": {FIELD: None},
                                   "right": {FIELD: None}},
                       cardForms={})
    state = match_domain.create_region(state, "board", "board")
    state = match_domain.insert_unplaced(state, "left", "board")
    state = match_domain.insert_unplaced(state, "right", "board")
    return MatchRuntime(state=state, compiled=compiled)


def _submit(rt: MatchRuntime):
    request = InvocationRequest(
        requestId="r1", matchId="m", stateInstance=rt.state_instance,
        invocationSpecId="w1", inputVersion=rt.revision,
        viewGeneration=rt.revision, params={})
    return rt.submit_invocation(request)


class TestDirectSubmit(unittest.TestCase):
    def test_right_is_accepted(self):
        rt = _runtime(fieldPath=FIELD, operation="set", value="right")
        receipt = _submit(rt)
        self.assertEqual(receipt.status, "accepted", receipt.publicReason)
        self.assertEqual(rt.state.cardValues["left"][FIELD], "right")

    def test_ghost_is_rejected_and_value_kept(self):
        rt = _runtime(fieldPath=FIELD, operation="set", value="ghost")
        before = dict(rt.state.cardValues["left"])
        receipt = _submit(rt)
        self.assertEqual(receipt.status, "rejected")
        self.assertIn("ghost", str(receipt.publicReason))
        self.assertEqual(dict(rt.state.cardValues["left"]), before)


class TestResultSegment(unittest.TestCase):
    def _call(self, value):
        return segments.RegionMethodCall(
            "H.WRITE", "left",
            {"fieldPath": FIELD, "operation": "set", "value": value},
            invocation_id="w1")

    def test_right_is_accepted_in_result_segment(self):
        rt = _runtime()
        result = segments.execute_region_segments(rt, [], [self._call("right")])
        self.assertEqual(result.status, "segments_completed", result.facts)
        self.assertEqual(rt.state.cardValues["left"][FIELD], "right")

    def test_ghost_is_rejected_in_result_segment(self):
        rt = _runtime()
        before = dict(rt.state.cardValues["left"])
        result = segments.execute_region_segments(rt, [], [self._call("ghost")])
        self.assertEqual(result.status, "result_error")
        self.assertEqual(dict(rt.state.cardValues["left"]), before)


class TestCollectionMember(unittest.TestCase):
    """集合成员的校验共用同一份 `kind_table`。"""

    def test_collection_rejects_ghost_member(self):
        from rules_v1.compiler.card_values import set_member_problem

        declaration = {"type": "bounded_set", "itemType": "ref",
                       "refKind": "card", "maxCount": 2}
        table = {"card": {"left", "right"}}
        self.assertIsNone(set_member_problem(
            declaration, "right", material_index={}, kind_table=table,
            null_allowed=False))
        problem = set_member_problem(
            declaration, "ghost", material_index={}, kind_table=table,
            null_allowed=False)
        self.assertIsNotNone(problem)
        self.assertIn("ghost", str(problem))


if __name__ == "__main__":
    unittest.main()
