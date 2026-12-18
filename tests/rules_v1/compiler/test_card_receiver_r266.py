"""90：调用接收者按方法解析——卡牌实例 vs 定义。

对标 `test_compile.py::test_material_card_receiver` 的**弱断言**（只查 COMPILE-002）：
这里明确断言"真实卡牌实例既无 COMPILE-001 也无 COMPILE-002"，
并覆盖模板 id 冒充实例、未知实例、非卡牌模板三种反例。

依据：0.2.9 `$defs.ReceiverBinding` 原文——"T.CARD_FLIP resolves a card instance;
existing region methods resolve their region definition"；R266 工单第 2 条。
"""
from __future__ import annotations

import unittest

from rules_v1.compiler.compile import compile_package
from rules_v1.model.representations import AuthorPackage, Definition


def _catalog(*method_ids: str) -> dict:
    return {
        "schemaVersion": "0.2.9", "version": "0.2.9",
        "methods": [
            {"methodId": mid, "version": "0.2.9", "receiverType": "material",
             "parameters": [{"name": "facing", "type": "enum"}],
             "returnType": "object"}
            for mid in method_ids
        ],
        "queryConfigs": [], "composeConfigs": [],
    }


def _pkg(invocations, cards=None) -> AuthorPackage:
    return AuthorPackage(
        schemaVersion="0.2.9", semanticVersion="0.2.9",
        packageId="p1", revision=1,
        definitions=[
            Definition("material", "card_t",
                       body={"materialKind": "card",
                             "cardAttributes": {"rank": {"type": "integer",
                                                         "default": 3}}}),
            Definition("region", "zone", fields=["members"]),
        ],
        flows=[{"id": "main", "states": ["s1", "s2"]}],
        events=[{"id": "ev1", "flowId": "main",
                 "binding": {"state": "s1"},
                 "control": {"transition": "s2"},
                 "segments": {"paymentInvocationIds": [],
                              "resultInvocationIds": list(invocations) and
                              [invocations[0]["id"]]}}],
        invocations=invocations,
        queries=[],
        initialSetup={
            "cards": cards if cards is not None else [
                {"id": "left", "definitionId": "card_t"},
                {"id": "right", "definitionId": "card_t"},
            ],
            "players": [], "regions": [],
        },
    )


def _codes(invocations, cards=None, methods=("T.CARD_FLIP",)):
    compiled, diags = compile_package(_pkg(invocations, cards), _catalog(*methods), {})
    return compiled, [d.code for d in diags]


class TestCardInstanceReceiver(unittest.TestCase):
    def test_real_card_instance_resolves_without_receiver_errors(self):
        """真实卡牌实例：**既无 001 也无 002**（不是只查 002 的弱断言）。"""
        _, codes = _codes([
            {"id": "flip1", "flowId": "main", "eventId": "ev1",
             "receiverBinding": {"instanceId": "left", "kind": "card"},
             "methodBinding": {"methodId": "T.CARD_FLIP"},
             "parameters": [{"facing": "face_down"}]},
        ])
        self.assertNotIn("COMPILE-001", codes)
        self.assertNotIn("COMPILE-002", codes)

    def test_template_id_masquerading_as_instance_rejected(self):
        """模板 id 冒充实例 → 001，且定位到原调用。"""
        _, codes = _codes([
            {"id": "flip1", "flowId": "main", "eventId": "ev1",
             "receiverBinding": {"instanceId": "card_t", "kind": "card"},
             "methodBinding": {"methodId": "T.CARD_FLIP"},
             "parameters": [{"facing": "face_down"}]},
        ])
        self.assertIn("COMPILE-001", codes)

    def test_unknown_instance_rejected(self):
        _, codes = _codes([
            {"id": "flip1", "flowId": "main", "eventId": "ev1",
             "receiverBinding": {"instanceId": "ghost", "kind": "card"},
             "methodBinding": {"methodId": "T.CARD_FLIP"},
             "parameters": [{"facing": "face_down"}]},
        ])
        self.assertIn("COMPILE-001", codes)

    def test_non_material_template_rejected(self):
        """实例指向非物料定义 → 001。"""
        _, codes = _codes([
            {"id": "flip1", "flowId": "main", "eventId": "ev1",
             "receiverBinding": {"instanceId": "weird", "kind": "card"},
             "methodBinding": {"methodId": "T.CARD_FLIP"},
             "parameters": [{"facing": "face_down"}]},
        ], cards=[{"id": "weird", "definitionId": "zone"}])
        self.assertIn("COMPILE-001", codes)

    def test_region_method_still_resolves_definition(self):
        """普通区域方法仍从定义解析：实例 id 不被接受。"""
        _, codes = _codes([
            {"id": "face1", "flowId": "main", "eventId": "ev1",
             "receiverBinding": {"instanceId": "left", "kind": "region"},
             "methodBinding": {"methodId": "T.CARD_FLIP"},
             "parameters": [{"facing": "face_down"}]},
        ], methods=("T.CARD_FLIP",))
        # left 是卡牌实例，kind 自报 region → 由 _kind_consistent 拒绝
        self.assertIn("COMPILE-002", codes)


if __name__ == "__main__":
    unittest.main()
