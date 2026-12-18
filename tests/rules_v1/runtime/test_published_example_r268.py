"""R268-1：按**已发布样例的形状**从合法作者事件编译到计划。

已发布样例 `reports/codex/workflow/20261128-card-flip-contract/author-example.json`
是 **0.2.7**（被 `SCHEMA-002` 拒），本片固定在 0.2.9。因此这里**照抄它的形状**：
- `receiverBinding = {instanceId: "left", kind: "material"}`（物料父类，不是 "card"）
- `parameters = {"facing": "face_down"}`（**对象**，不是数组）
- 调用在**结果段**、`flowId=main`、`eventId=turnCard`
- 卡牌实例 `left`/`right`，模板 `playingCard`（material），外加形态规则

要证明：这份形状能编译、能走到计划、实例与 facing 正确，并按原例拒绝模板 ID。
"""
from __future__ import annotations

import json
import unittest

from rules_v1.compiler.compile import compile_package
from rules_v1.domain.errors import BusinessFailure
from rules_v1.model.representations import AuthorPackage
from rules_v1.runtime import region_event_plan

#: 与已发布样例逐键同形，只把版本换成 0.2.9 并补上形态规则。
EXAMPLE: dict = {
    "schemaVersion": "0.2.9",
    "semanticVersion": "0.2.9",
    "packageId": "flip-example",
    "revision": 1,
    "definitions": [
        {"kind": "material", "id": "playingCard", "body": {
            "materialKind": "card",
            "appearance": {"version": "1.0.0", "forms": [
                {"formId": "plain", "faces": [{"faceId": "front",
                                               "style": {"text": "p"}}]},
                {"formId": "strong", "faces": [{"faceId": "front",
                                                "style": {"text": "s"}}]},
            ]},
            "cardAttributes": {
                "rank": {"type": "integer", "default": 3,
                         "integerMin": 0, "integerMax": 10,
                         "writes": {"T.FORM": ["set"]}},
            },
            "cardForms": {"initial": "plain", "transitions": [
                {"from": "plain", "to": "strong", "set": {"rank": 8}},
            ]},
        }},
        {"kind": "region", "id": "table", "fields": ["members"]},
    ],
    "initialSetup": {
        "cards": [{"id": "left", "definitionId": "playingCard"},
                  {"id": "right", "definitionId": "playingCard"}],
        "players": [], "regions": [],
    },
    "flows": [{"id": "main", "states": ["s1", "s2"]}],
    "queries": [],
    "events": [{"id": "turnCard", "flowId": "main", "priority": 1,
                "binding": {"state": "s1"},
                "control": {"transition": "s2"},
                "segments": {"paymentInvocationIds": [],
                             "resultInvocationIds": ["turnLeft"]}}],
    "invocations": [
        {"id": "turnLeft",
         "receiverBinding": {"instanceId": "left", "kind": "material"},
         "methodBinding": {"methodId": "T.CARD_FLIP"},
         "parameters": {"facing": "face_down"},
         "flowId": "main", "eventId": "turnCard"},
    ],
}


def _catalog() -> dict:
    return {
        "schemaVersion": "0.2.9", "version": "0.2.9",
        "methods": [
            {"methodId": "T.CARD_FLIP", "version": "0.2.7",
             "receiverType": "material",
             "parameters": [{"name": "facing", "type": "enum"}],
             "returnType": "object"},
            {"methodId": "T.FORM", "version": "0.2.9",
             "receiverType": "material",
             "parameters": [{"name": "form", "type": "enum"}],
             "returnType": "object"},
        ],
        "queryConfigs": [], "composeConfigs": [],
    }


def _package(raw: dict | None = None) -> AuthorPackage:
    data = json.loads(json.dumps(raw if raw is not None else EXAMPLE))
    return AuthorPackage(
        schemaVersion=str(data["schemaVersion"]),
        semanticVersion=str(data["semanticVersion"]),
        packageId=str(data["packageId"]),
        revision=int(data.get("revision", 1)),
        definitions=tuple(data.get("definitions") or ()),
        flows=tuple(data.get("flows") or ()),
        events=tuple(data.get("events") or ()),
        invocations=tuple(data.get("invocations") or ()),
        queries=tuple(data.get("queries") or ()),
        initialSetup=data.get("initialSetup") or {},
    )


class TestExampleShapeReachesPlan(unittest.TestCase):
    def test_compiles_without_missing_facing(self):
        """`parameters` 是**对象**时不能被判「缺少 facing」。"""
        _, diags = compile_package(_package(), _catalog(), {})
        missing = [d for d in diags if "缺少参数 facing" in d.message]
        self.assertEqual(missing, [], [d.message for d in diags])
        self.assertFalse(any(d.code == "COMPILE-013" for d in diags),
                         [d.message for d in diags])

    def test_plan_carries_instance_and_facing(self):
        compiled, _ = compile_package(_package(), _catalog(), {})
        plan = region_event_plan.build_region_event_plan(
            compiled, "turnCard", [], ["turnLeft"])
        calls = list(getattr(plan, "result_calls", ()))
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0].method_id, "T.CARD_FLIP")
        self.assertEqual(calls[0].receiver_id, "left")
        self.assertEqual(calls[0].params.get("facing"), "face_down")

    def test_template_id_is_rejected(self):
        raw = json.loads(json.dumps(EXAMPLE))
        raw["invocations"][0]["receiverBinding"] = {
            "instanceId": "playingCard", "kind": "material"}
        compiled, _ = compile_package(_package(raw), _catalog(), {})
        with self.assertRaises(BusinessFailure):
            region_event_plan.build_region_event_plan(
                compiled, "turnCard", [], ["turnLeft"])

    def test_kind_is_optional(self):
        """契约只要求 `instanceId`；省略 `kind` 不应被拒。"""
        raw = json.loads(json.dumps(EXAMPLE))
        raw["invocations"][0]["receiverBinding"] = {"instanceId": "left"}
        compiled, _ = compile_package(_package(raw), _catalog(), {})
        plan = region_event_plan.build_region_event_plan(
            compiled, "turnCard", [], ["turnLeft"])
        self.assertEqual(len(getattr(plan, "result_calls", ())), 1)

    def test_wrong_explicit_kind_is_rejected(self):
        """显式 kind 与已解析类型不符 → 拒绝。"""
        raw = json.loads(json.dumps(EXAMPLE))
        raw["invocations"][0]["receiverBinding"] = {
            "instanceId": "left", "kind": "region"}
        compiled, _ = compile_package(_package(raw), _catalog(), {})
        with self.assertRaises(BusinessFailure):
            region_event_plan.build_region_event_plan(
                compiled, "turnCard", [], ["turnLeft"])


if __name__ == "__main__":
    unittest.main()
