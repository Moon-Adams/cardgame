"""R273：90 的闭环（内核侧权威证据）。

走**真实会话协议**：`RegionEventSessionManager.open`（planSource=author）→
`command("step")`，读同一 `runtime.state` 的点数、面与形态。

原例（EC-NEXT-R273-FLIP）：作者给同模板两张牌中的**左牌**配置翻面和强化，
执行后**只有左牌**翻面且点数为 8，**右牌原样**，比较读取 8。

依据：
- R273-1：摆放写进 `initialSetup.placements`（`initialize_match` 读整份工程）；
- R273-3：0.2.9 可用其契约已有的**已保存事件两段**（`planSource="author"`）；
- R273-4：会话快照暴露实例的**点数、面与形态**。
"""
from __future__ import annotations

import unittest

from tools.region_event_session import RegionEventSessionManager

PACKAGE: dict = {
    "schemaVersion": "0.2.9", "semanticVersion": "0.2.9",
    "packageId": "r273-loop", "revision": 1,
    "definitions": [
        {"kind": "material", "id": "playingCard", "body": {
            "materialKind": "card",
            "appearance": {"version": "1.0.0", "forms": [
                {"formId": "plain", "faces": [{"faceId": "front", "style": {}}]},
                {"formId": "strong", "faces": [{"faceId": "front", "style": {}}]},
            ]},
            "cardAttributes": {
                "rank": {"type": "integer", "default": 3, "integerMin": 0,
                         "integerMax": 10, "unit": "point",
                         "writes": {"T.FORM": ["set"]}},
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
        # R273-1：摆放随工程保存，不靠实验的摆放选择器
        "placements": [
            {"member": "left", "region": "board", "facing": "face_up"},
            {"member": "right", "region": "board", "facing": "face_up"},
        ],
        "players": [], "regions": [],
    },
    "flows": [{"id": "main", "states": ["s1", "s2"]}],
    "queries": [],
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


class TestAuthorClosedLoop(unittest.TestCase):
    def _open(self, manager: RegionEventSessionManager) -> dict:
        opened = manager.open({
            "package": PACKAGE,
            "planSource": "author",
            "entries": [{"eventId": "turnCard", "payment": [], "result": []}],
            "selections": [],
        })
        self.assertTrue(opened.get("ok"), opened)
        return opened

    def test_initial_cards_snapshot(self):
        """开局：两张牌都在 board、都 face_up、rank 3。"""
        opened = self._open(RegionEventSessionManager())
        cards = opened["cards"]
        for name in ("left", "right"):
            self.assertEqual(cards[name]["values"], {"rank": 3})
            self.assertEqual(cards[name]["form"], "plain")
            self.assertEqual(cards[name]["region"], "board")
            self.assertEqual(cards[name]["facing"], "face_up")

    def test_step_turns_only_left_and_reads_eight(self):
        """R273-4：单步后 left {rank 8, strong, face_down}，right 原样。"""
        manager = RegionEventSessionManager()
        opened = self._open(manager)
        stepped = manager.command(opened["sessionId"], "c1", "step", {})
        self.assertTrue(stepped.get("ok"), stepped)
        self.assertEqual(stepped.get("status"), "completed")
        # 同一会话、revision 前进了
        self.assertGreaterEqual(int(stepped.get("revision") or 0), 2)

        cards = stepped["cards"]
        self.assertEqual(cards["left"]["values"], {"rank": 8})
        self.assertEqual(cards["left"]["form"], "strong")
        self.assertEqual(cards["left"]["facing"], "face_down")
        # 右牌完全不变
        self.assertEqual(cards["right"]["values"], {"rank": 3})
        self.assertEqual(cards["right"]["form"], "plain")
        self.assertEqual(cards["right"]["facing"], "face_up")

    def test_flow_advanced_and_payment_committed(self):
        """流程 s1→s2、两段都提交、支付事实在。"""
        manager = RegionEventSessionManager()
        opened = self._open(manager)
        stepped = manager.command(opened["sessionId"], "c1", "step", {})
        self.assertEqual(stepped.get("flowStates", {}).get("main"), "s2")
        records = stepped.get("regionCommitRecords") or []
        segments = [one.get("segment") for one in records]
        self.assertIn("payment", segments)
        self.assertIn("result", segments)

    def test_0_2_9_can_use_saved_segments(self):
        """R273-3：0.2.9 能用契约已有的已保存事件两段（不被版本门拒）。"""
        opened = self._open(RegionEventSessionManager())
        self.assertEqual(opened.get("planSource"), "author")


if __name__ == "__main__":
    unittest.main()
