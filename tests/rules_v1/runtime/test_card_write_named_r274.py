"""R274-1：`plan_card_write` 的值校验走**命名参数**与真实索引。

此前的缺陷：`_card_value_problem(declaration, value, state)` 把 `MatchState`
当成第三个位置参数（`kind_table`），引用/集合类校验必然抛
"MatchState 不可迭代"。

C 的验收口径（QA-EC90-CARDWRITE01 未过范围）：
- 合法 `right` 能写；
- `ghost` 带字段原因拒绝，**并保持原值**；
- 保留本轮已通过的 `reset = 7`。
"""
from __future__ import annotations

import unittest

from rules_v1.domain import match as match_domain
from rules_v1.domain.errors import BusinessFailure
from rules_v1.model.instance import MatchState
from rules_v1.model.representations import CompiledPackage
from rules_v1.runtime.match_runtime import InvocationRequest, MatchRuntime

#: 一张牌：rank（整数，0—10）、slot（引用到地点）、tags（集合）。
CARD_INDEX = {
    "definitions": {"card_t": {
        "rank": {"type": "integer", "default": 3, "integerMin": 0,
                 "integerMax": 10, "unit": "point",
                 "resets": {"turnReset": 7},
                 "writes": {"H.WRITE": ["set", "add", "subtract", "reset"]}},
        "slot": {"type": "ref", "refKind": "location", "nullable": True,
                 "writes": {"H.WRITE": ["set"]}},
        "tags": {"type": "bounded_set", "itemType": "ref",
                 "refKind": "location", "maxCount": 2,
                 "writes": {"H.WRITE": ["set"]}},
    }},
    "instances": {
        "left": {"definitionId": "card_t", "initialValues": {"rank": 3}},
        "right": {"definitionId": "card_t", "initialValues": {"rank": 5}},
    },
    "formRules": {},
}

LOCATION = {"mapId": "board", "locationId": "slotA"}

#: 引用校验要真实的目标：`material_index` 的真实形状
#: （`instances`: 实例 → 定义；`definitions`: 定义 → 声明）。
MATERIAL_INDEX = {
    "instances": {"board": "tableMap"},
    "definitions": {"tableMap": {"kind": "map",
                                 "map": {"locations": ["slotA", "slotB"]}}},
}


def _runtime(*, instance: str = "left", invocation_id: str = "w1",
             **params) -> MatchRuntime:
    binding = {"id": invocation_id, "flowId": "main", "eventId": "e1",
               "receiverBinding": {"instanceId": instance, "kind": "material"},
               "methodBinding": {"methodId": "H.WRITE"},
               "parameters": params}
    compiled = CompiledPackage(
        schemaVersion="0.2.9", semanticVersion="0.2.9", packageId="pkg",
        authorDigest="d", compilerVersion="t", methodBindings=(binding,),
        flowIndex={"main": {"id": "main", "states": ["s1", "s2"]}},
        eventIndex={"e1": {"id": "e1", "binding": {"state": "s1"},
                           "control": {"transition": "s2"}}},
        cardIndex=CARD_INDEX,
        materialIndex=MATERIAL_INDEX,
    )
    state = MatchState(match_id="m", package_ref="pkg",
                       semantic_version="0.2.9", lifecycle="active",
                       players=("p1",),
                       cardValues={"left": {"rank": 3, "slot": None, "tags": []},
                                   "right": {"rank": 5, "slot": None, "tags": []}},
                       cardForms={})
    state = match_domain.create_region(state, "board", "board")
    state = match_domain.insert_unplaced(state, "left", "board")
    state = match_domain.insert_unplaced(state, "right", "board")
    return MatchRuntime(state=state, compiled=compiled)


def _submit(rt: MatchRuntime):
    request = InvocationRequest(
        requestId="r1", matchId="m", stateInstance=rt.state_instance,
        invocationSpecId=rt.compiled.methodBindings[0]["id"],
        inputVersion=rt.revision, viewGeneration=rt.revision, params={})
    return rt.submit_invocation(request)


class TestWritePassesNamedIndexes(unittest.TestCase):
    def test_legal_right_is_writable(self):
        """C 的口径：合法 `right` 能写。"""
        rt = _runtime(instance="right", fieldPath="rank", operation="set", value=9)
        receipt = _submit(rt)
        self.assertEqual(receipt.status, "accepted", receipt.publicReason)
        self.assertEqual(rt.state.cardValues["right"]["rank"], 9)
        self.assertEqual(rt.state.cardValues["left"]["rank"], 3)

    def test_reset_seven_is_kept(self):
        """保留本轮已通过的 reset = 7。"""
        rt = _runtime(invocation_id="turnReset", fieldPath="rank",
                      operation="reset")
        receipt = _submit(rt)
        self.assertEqual(receipt.status, "accepted", receipt.publicReason)
        self.assertEqual(rt.state.cardValues["left"]["rank"], 7)

    def test_reference_value_is_validated(self):
        """引用类值走真实 `materialIndex`，不再因 MatchState 而崩。"""
        rt = _runtime(fieldPath="slot", operation="set", value=LOCATION)
        receipt = _submit(rt)
        self.assertEqual(receipt.status, "accepted", receipt.publicReason)
        self.assertEqual(rt.state.cardValues["left"]["slot"], LOCATION)

    def test_collection_value_is_validated(self):
        """集合类值同样走真实索引。"""
        rt = _runtime(fieldPath="tags", operation="set", value=[LOCATION])
        receipt = _submit(rt)
        self.assertEqual(receipt.status, "accepted", receipt.publicReason)
        self.assertEqual(rt.state.cardValues["left"]["tags"], [LOCATION])

    def test_ghost_is_rejected_with_field_reason_and_value_kept(self):
        """`ghost` 带字段原因拒绝，且**保持原值**。"""
        rt = _runtime(fieldPath="ghost", operation="set", value=1)
        before = dict(rt.state.cardValues["left"])
        receipt = _submit(rt)
        self.assertEqual(receipt.status, "rejected")
        reason = str(receipt.publicReason)
        self.assertIn("ghost", reason)
        self.assertEqual(dict(rt.state.cardValues["left"]), before)

    def test_unknown_enum_member_is_rejected_with_value_kept(self):
        """引用/枚举类的非法值也要带原因拒绝并保持原值。"""
        rt = _runtime(fieldPath="slot", operation="set", value="not-a-location")
        before = dict(rt.state.cardValues["left"])
        receipt = _submit(rt)
        self.assertEqual(receipt.status, "rejected")
        self.assertIn("slot", str(receipt.publicReason))
        self.assertEqual(dict(rt.state.cardValues["left"]), before)


if __name__ == "__main__":
    unittest.main()
