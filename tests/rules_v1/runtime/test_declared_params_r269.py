"""R269-1：同一产物 + **空请求参数** 直接 submit_invocation。

- `parameters` 为**对象** `{"facing": "face_down"}`；
- `receiverBinding` 分别是 `kind: "material"` 与**省略 kind**；
- 两种都要按声明翻到 `face_down`；
- 旧的**对象数组**写法仍通过。
"""
from __future__ import annotations

import unittest

from rules_v1.domain import match as match_domain
from rules_v1.model.instance import MatchState
from rules_v1.model.representations import CompiledPackage
from rules_v1.runtime.match_runtime import InvocationRequest, MatchRuntime

CARD_INDEX = {
    "definitions": {"playingCard": {"rank": {"type": "integer",
                                             "integerMin": 0, "integerMax": 10}}},
    "instances": {
        "left": {"definitionId": "playingCard", "initialValues": {"rank": 3}},
        "right": {"definitionId": "playingCard", "initialValues": {"rank": 5}},
    },
    "formRules": {},
}


def _binding(receiver: dict, parameters) -> dict:
    return {"id": "turnLeft", "flowId": "main", "eventId": "e1",
            "receiverBinding": receiver,
            "methodBinding": {"methodId": "T.CARD_FLIP"},
            "parameters": parameters}


def _runtime(parameters, receiver=None) -> MatchRuntime:
    receiver = receiver if receiver is not None else {
        "instanceId": "left", "kind": "material"}
    compiled = CompiledPackage(
        schemaVersion="0.2.9", semanticVersion="0.2.9", packageId="pkg",
        authorDigest="d", compilerVersion="t",
        methodBindings=(_binding(receiver, parameters),),
        flowIndex={"main": {"id": "main", "states": ["s1", "s2"]}},
        eventIndex={"e1": {"id": "e1", "binding": {"state": "s1"},
                           "control": {"transition": "s2"}}},
        cardIndex=CARD_INDEX,
    )
    state = MatchState(match_id="m", package_ref="pkg",
                       semantic_version="0.2.9", lifecycle="active",
                       players=("p1",),
                       cardValues={"left": {"rank": 3}, "right": {"rank": 5}},
                       cardForms={})
    state = match_domain.create_region(state, "board", "board")
    state = match_domain.insert_unplaced(state, "left", "board", facing="face_up")
    state = match_domain.insert_unplaced(state, "right", "board", facing="face_up")
    return MatchRuntime(state=state, compiled=compiled)


def _submit(rt: MatchRuntime):
    """**空请求参数**：不传 facing，全靠产物里的声明。"""
    request = InvocationRequest(requestId="r1", matchId="m",
                                stateInstance=rt.state_instance,
                                invocationSpecId="turnLeft",
                                inputVersion=rt.revision,
                                viewGeneration=rt.revision,
                                params={})
    return rt.submit_invocation(request)


class TestDeclaredParamsShared(unittest.TestCase):
    def test_object_parameters_with_kind_material(self):
        rt = _runtime({"facing": "face_down"})
        receipt = _submit(rt)
        self.assertEqual(receipt.status, "accepted", receipt.publicReason)
        self.assertEqual(rt.state.placements["left"].facing, "face_down")
        self.assertEqual(rt.state.placements["right"].facing, "face_up")

    def test_object_parameters_without_kind(self):
        rt = _runtime({"facing": "face_down"}, receiver={"instanceId": "left"})
        receipt = _submit(rt)
        self.assertEqual(receipt.status, "accepted", receipt.publicReason)
        self.assertEqual(rt.state.placements["left"].facing, "face_down")

    def test_legacy_list_parameters_still_work(self):
        rt = _runtime([{"facing": "face_down"}])
        receipt = _submit(rt)
        self.assertEqual(receipt.status, "accepted", receipt.publicReason)
        self.assertEqual(rt.state.placements["left"].facing, "face_down")

    def test_legacy_list_order_is_kept(self):
        """列表按原顺序覆盖：后项为准。"""
        rt = _runtime([{"facing": "face_down"}, {"facing": "face_up"}])
        receipt = _submit(rt)
        self.assertEqual(receipt.status, "accepted", receipt.publicReason)
        self.assertEqual(rt.state.placements["left"].facing, "face_up")

    def test_missing_facing_still_rejected(self):
        """声明里没有 facing 时仍要拒绝（不能因为共用读取就放过）。"""
        rt = _runtime({})
        receipt = _submit(rt)
        self.assertEqual(receipt.status, "rejected")


if __name__ == "__main__":
    unittest.main()
