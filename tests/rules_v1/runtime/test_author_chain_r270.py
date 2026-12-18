"""R270-4（内核侧）：90 的整条链 —— 编译 → 段执行 → 卡片事实 → 查询读 8。

原例（EC-NEXT-R270-FLIP）：作者给同模板两张牌中的**左牌**配置翻面和强化，
执行后**只有左牌**翻面且点数为 8，**比较读取 8**，右牌不变。

这里是内核侧的端到端证据；页面闭环另见 `browser-r270-loop.mjs`。
"""
from __future__ import annotations

import json
import unittest

from rules_v1.compiler.compile import compile_package
from rules_v1.model.representations import AuthorPackage
from rules_v1.runtime import region_segment_execution as segments

#: 与已发布样例同形的作者包：左牌翻面 + 强化到 8，右牌不动。
PACKAGE: dict = {
    "schemaVersion": "0.2.9", "semanticVersion": "0.2.9",
    "packageId": "r270-flip", "revision": 1,
    "definitions": [
        {"kind": "material", "id": "playingCard", "body": {
            "materialKind": "card",
            "appearance": {"version": "1.0.0", "forms": [
                {"formId": "plain", "faces": [{"faceId": "front",
                                               "style": {"text": "P"}}]},
                {"formId": "strong", "faces": [{"faceId": "front",
                                                "style": {"text": "S"}}]},
            ]},
            "cardAttributes": {
                "rank": {"type": "integer", "default": 3,
                         "integerMin": 0, "integerMax": 10,
                         "unit": "point",
                         "writes": {"T.FORM": ["set"],
                                    "H.WRITE": ["set", "add", "subtract"]}},
            },
            "cardForms": {"initial": "plain", "transitions": [
                {"from": "plain", "to": "strong", "set": {"rank": 8}},
            ]},
        }},
        {"kind": "region", "id": "board", "fields": ["members"]},
    ],
    "initialSetup": {
        "cards": [{"id": "left", "definitionId": "playingCard"},
                  {"id": "right", "definitionId": "playingCard"}],
        "players": [], "regions": [],
    },
    "flows": [{"id": "main", "states": ["s1", "s2"]}],
    "queries": [{"id": "compareRanks", "expression": {
        "basis": "committed_state",
        "nodes": [
            {"id": "leftRead", "kind": "read", "type": {"type": "integer"},
             "readFrom": "left", "readField": "rank"},
            {"id": "rightRead", "kind": "read", "type": {"type": "integer"},
             "readFrom": "right", "readField": "rank"},
        ],
        "outputs": [{"name": "left", "from": "leftRead"},
                    {"name": "right", "from": "rightRead"}],
    }}],
    "events": [{"id": "turnCard", "flowId": "main", "priority": 1,
                "binding": {"state": "s1"},
                "control": {"transition": "s2"},
                "segments": {"paymentInvocationIds": ["turnLeft"],
                             "resultInvocationIds": ["strengthen"]}}],
    "invocations": [
        {"id": "turnLeft",
         "receiverBinding": {"instanceId": "left", "kind": "material"},
         "methodBinding": {"methodId": "T.CARD_FLIP"},
         "parameters": {"facing": "face_down"},
         "flowId": "main", "eventId": "turnCard"},
        {"id": "strengthen",
         "receiverBinding": {"instanceId": "left", "kind": "material"},
         "methodBinding": {"methodId": "T.FORM"},
         "parameters": {"form": "strong"},
         "flowId": "main", "eventId": "turnCard"},
    ],
}

CATALOG = {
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
        {"methodId": "H.WRITE", "version": "0.2.9",
         "receiverType": "match+player+material+region+flow",
         "parameters": [{"name": "fieldPath", "type": "fieldRef"},
                        {"name": "operation", "type": "enum"},
                        {"name": "value", "type": "typedValue"}],
         "returnType": "object"},
    ],
    "queryConfigs": [], "composeConfigs": [],
}


def _package() -> AuthorPackage:
    data = json.loads(json.dumps(PACKAGE))
    return AuthorPackage(
        schemaVersion=str(data["schemaVersion"]),
        semanticVersion=str(data["semanticVersion"]),
        packageId=str(data["packageId"]),
        revision=int(data["revision"]),
        definitions=tuple(data["definitions"]),
        flows=tuple(data["flows"]),
        events=tuple(data["events"]),
        invocations=tuple(data["invocations"]),
        queries=tuple(data["queries"]),
        initialSetup=data["initialSetup"],
    )


class TestAuthorChain(unittest.TestCase):
    def test_package_compiles_clean(self):
        compiled, diags = compile_package(_package(), CATALOG, {})
        blocking = [d for d in diags if d.severity in ("error", "fatal")]
        self.assertEqual(blocking, [], [f"{d.code}: {d.message}" for d in blocking])
        self.assertIsNotNone(compiled)

    def test_card_index_carries_forms_and_fields(self):
        compiled, _ = compile_package(_package(), CATALOG, {})
        index = compiled.cardIndex
        self.assertEqual(index["instances"]["left"]["initialForm"], "plain")
        self.assertEqual(index["instances"]["right"]["initialForm"], "plain")
        rules = index["formRules"]["playingCard"]
        self.assertEqual(rules["initial"], "plain")
        self.assertEqual(rules["transitions"][0]["set"], {"rank": 8})
        self.assertIn("H.WRITE",
                      index["definitions"]["playingCard"]["rank"]["writes"])

    def test_segment_turns_only_left_and_reads_eight(self):
        from rules_v1.domain import match as match_domain
        from rules_v1.model.instance import MatchState
        from rules_v1.runtime.match_runtime import MatchRuntime

        compiled, _ = compile_package(_package(), CATALOG, {})
        state = MatchState(
            match_id="m", package_ref="r270-flip", semantic_version="0.2.9",
            lifecycle="active", players=("p1",),
            cardValues={"left": {"rank": 3}, "right": {"rank": 5}},
            cardForms={"left": "plain", "right": "plain"})
        state = match_domain.create_region(state, "board", "board")
        state = match_domain.insert_unplaced(state, "left", "board",
                                             facing="face_up")
        state = match_domain.insert_unplaced(state, "right", "board",
                                             facing="face_up")
        runtime = MatchRuntime(state=state, compiled=compiled)

        flip = segments.RegionMethodCall(
            "T.CARD_FLIP", "left", {"facing": "face_down"},
            invocation_id="turnLeft")
        strengthen = segments.RegionMethodCall(
            "T.FORM", "left", {"form": "strong"},
            invocation_id="strengthen")
        result = segments.execute_region_segments(
            runtime, [flip], [strengthen])
        self.assertEqual(result.status, "segments_completed", result.facts)

        # 左牌：翻面 + 强化到 8
        self.assertEqual(runtime.state.placements["left"].facing, "face_down")
        self.assertEqual(runtime.state.cardValues["left"]["rank"], 8)
        self.assertEqual(runtime.state.cardForms["left"], "strong")
        # 右牌：完全不变
        self.assertEqual(runtime.state.placements["right"].facing, "face_up")
        self.assertEqual(runtime.state.cardValues["right"]["rank"], 5)
        self.assertEqual(runtime.state.cardForms["right"], "plain")

        # 事实：翻面 up→down，形态 plain→strong 且 rank 3→8
        facing = [f for f in result.facts if f.get("kind") == "card_facing_set"]
        form = [f for f in result.facts if f.get("kind") == "card_form_set"]
        self.assertEqual(len(facing), 1)
        self.assertEqual((facing[0]["beforeFacing"], facing[0]["afterFacing"]),
                         ("face_up", "face_down"))
        self.assertEqual(len(form), 1)
        self.assertEqual((form[0]["beforeForm"], form[0]["afterForm"]),
                         ("plain", "strong"))
        self.assertEqual(form[0]["afterValues"], {"rank": 8})


if __name__ == "__main__":
    unittest.main()
