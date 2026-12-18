"""R270-2：`H.WRITE` 经 `MatchRuntime.submit_invocation` 的整条链。

C 列的五条：

1. 授权字段写 **0** 成功；
2. **3+8 超过上限 10** 被拒；
3. **未授权字段**被拒；
4. **整数写 false** 被拒；
5. **合法 reset 取 7**。

另外核 `reset` 只认**已绑定调用的 id**（不读作者参数 `invocationId`），
以及拒绝时**原值不变**（所属段提交语义：拒绝即整段不动）。
"""
from __future__ import annotations

import unittest

from rules_v1.domain import match as match_domain
from rules_v1.model.instance import MatchState
from rules_v1.model.representations import CompiledPackage
from rules_v1.runtime.match_runtime import InvocationRequest, MatchRuntime

CARD_INDEX = {
    "definitions": {"card_t": {
        # rank：0—10，授权 set/add/subtract/reset，reset 取 7
        "rank": {"type": "integer", "integerMin": 0, "integerMax": 10,
                 "resets": {"resetRank": 7},
                 "writes": {"H.WRITE": ["set", "add", "subtract", "reset"]}},
        # sealed：**没有任何写入授权**
        "sealed": {"type": "integer", "integerMin": 0, "integerMax": 10},
    }},
    "instances": {
        "left": {"definitionId": "card_t",
                 "initialValues": {"rank": 3, "sealed": 1}},
        "right": {"definitionId": "card_t",
                  "initialValues": {"rank": 5, "sealed": 2}},
    },
    "formRules": {},
}


def _runtime(invocation_id: str = "w1", **params) -> MatchRuntime:
    binding = {"id": invocation_id, "flowId": "main", "eventId": "e1",
               "receiverBinding": {"instanceId": "left", "kind": "material"},
               "methodBinding": {"methodId": "H.WRITE"},
               "parameters": params}
    compiled = CompiledPackage(
        schemaVersion="0.2.9", semanticVersion="0.2.9", packageId="pkg",
        authorDigest="d", compilerVersion="t",
        methodBindings=(binding,),
        flowIndex={"main": {"id": "main", "states": ["s1", "s2"]}},
        eventIndex={"e1": {"id": "e1", "binding": {"state": "s1"},
                           "control": {"transition": "s2"}}},
        cardIndex=CARD_INDEX,
    )
    state = MatchState(match_id="m", package_ref="pkg",
                       semantic_version="0.2.9", lifecycle="active",
                       players=("p1",),
                       cardValues={"left": {"rank": 3, "sealed": 1},
                                   "right": {"rank": 5, "sealed": 2}},
                       cardForms={})
    state = match_domain.create_region(state, "board", "board")
    state = match_domain.insert_unplaced(state, "left", "board")
    state = match_domain.insert_unplaced(state, "right", "board")
    return MatchRuntime(state=state, compiled=compiled)


def _submit(rt: MatchRuntime):
    request = InvocationRequest(requestId="r1", matchId="m",
                                stateInstance=rt.state_instance,
                                invocationSpecId=rt.compiled.methodBindings[0]["id"],
                                inputVersion=rt.revision,
                                viewGeneration=rt.revision,
                                params={})
    return rt.submit_invocation(request)


class TestCardWriteAuthorized(unittest.TestCase):
    def test_authorized_zero_is_written(self):
        rt = _runtime(fieldPath="rank", operation="set", value=0)
        receipt = _submit(rt)
        self.assertEqual(receipt.status, "accepted", receipt.publicReason)
        self.assertEqual(rt.state.cardValues["left"]["rank"], 0)

    def test_legal_reset_takes_seven(self):
        rt = _runtime("resetRank", fieldPath="rank", operation="reset")
        receipt = _submit(rt)
        self.assertEqual(receipt.status, "accepted", receipt.publicReason)
        self.assertEqual(rt.state.cardValues["left"]["rank"], 7)

    def test_add_within_range(self):
        rt = _runtime(fieldPath="rank", operation="add", value=2)
        receipt = _submit(rt)
        self.assertEqual(receipt.status, "accepted", receipt.publicReason)
        self.assertEqual(rt.state.cardValues["left"]["rank"], 5)

    def test_right_card_untouched(self):
        rt = _runtime(fieldPath="rank", operation="set", value=0)
        _submit(rt)
        self.assertEqual(rt.state.cardValues["right"]["rank"], 5)


class TestCardWriteRejected(unittest.TestCase):
    def _rejected_without_change(self, invocation_id="w1", **params):
        rt = _runtime(invocation_id, **params)
        before = dict(rt.state.cardValues["left"])
        receipt = _submit(rt)
        self.assertEqual(receipt.status, "rejected", receipt.publicReason)
        # 拒绝时原值不变
        self.assertEqual(dict(rt.state.cardValues["left"]), before)
        return receipt

    def test_add_over_upper_bound_is_rejected(self):
        """3 + 8 = 11 > 上限 10。"""
        self._rejected_without_change(fieldPath="rank", operation="add", value=8)

    def test_unauthorized_field_is_rejected(self):
        """`sealed` 没有任何写入授权。"""
        receipt = self._rejected_without_change(
            fieldPath="sealed", operation="set", value=0)
        self.assertIn("not authorized", str(receipt.publicReason))

    def test_integer_field_cannot_take_false(self):
        """整数写 `false` 被拒（bool 不是整数）。"""
        self._rejected_without_change(fieldPath="rank", operation="set", value=False)

    def test_reset_without_bound_id_is_rejected(self):
        """`reset` 只有在**已绑定调用的 id** 有条目时才能取到值。"""
        self._rejected_without_change("unknownInvocation",
                                      fieldPath="rank", operation="reset")

    def test_author_supplied_invocation_id_is_ignored(self):
        """作者参数里的 `invocationId` 不算数。"""
        self._rejected_without_change("otherId", fieldPath="rank",
                                      operation="reset",
                                      invocationId="resetRank")


if __name__ == "__main__":
    unittest.main()
