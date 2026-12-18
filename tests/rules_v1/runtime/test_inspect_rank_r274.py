"""R274-3：用 C 的 author-example.json 走单步 + `inspectRank` 条件预览。

C 给的样例（`reports/codex/TASK-00-15/20261130-round274/author-example.json`）里：

- `turnCard`：`s1 → s2`，支付段 `turnLeft`（`T.CARD_FLIP`）、结果段 `strengthen`（`T.FORM`）；
- `inspectRank`：在 **`s2`**，带 `condition.graph` 读 `left.rank` / `right.rank`，
  `gt` 出口 `higher-exit`。

所以：单步 `turnCard` 之后（revision 2、已在 s2），预览 `inspectRank` 就能
**读到左右牌的实际点数**并判定比较结果。这条路径**复用 C 的样例与页面既有入口**，
不新增快照、不新增运行路径。
"""
from __future__ import annotations

import dataclasses
import json
import pathlib
import unittest

from tools.region_event_session import RegionEventSessionManager

EXAMPLE = pathlib.Path(
    "reports/codex/TASK-00-15/20261130-round274/author-example.json")


def _package() -> dict:
    return json.loads(EXAMPLE.read_text(encoding="utf-8"))


class TestInspectRankComparison(unittest.TestCase):
    def test_example_file_exists(self):
        self.assertTrue(EXAMPLE.exists(), str(EXAMPLE))

    def test_example_has_inspect_rank_at_s2(self):
        package = _package()
        events = {one["id"]: one for one in package["events"]}
        self.assertIn("inspectRank", events)
        inspect = events["inspectRank"]
        self.assertEqual(inspect["binding"]["state"], "s2")
        graph = (inspect.get("condition") or {}).get("graph") or {}
        reads = [node for node in graph.get("nodes") or []
                 if node.get("kind") == "read"]
        fields = {(one.get("readFrom"), one.get("readField")) for one in reads}
        self.assertIn(("left", "rank"), fields)
        self.assertIn(("right", "rank"), fields)

    def test_step_then_preview_reads_left_eight(self):
        """单步 `turnCard` 后，`inspectRank` 的比较读到左牌 8、右牌原值。"""
        manager = RegionEventSessionManager()
        opened = manager.open({
            "package": _package(),
            "planSource": "author",
            "entries": [{"eventId": "turnCard", "payment": [], "result": []}],
            "selections": [],
        })
        self.assertTrue(opened.get("ok"), opened)
        session_id = opened["sessionId"]

        stepped = manager.command(session_id, "c1", "step", {})
        self.assertTrue(stepped.get("ok"), stepped)
        self.assertEqual(stepped.get("status"), "completed")
        self.assertEqual(stepped.get("flowStates", {}).get("main"), "s2")

        # 单步响应里的 `cards`：左牌 8/strong/face_down，右牌原样
        cards = stepped.get("cards") or {}
        self.assertEqual(cards["left"]["values"]["rank"], 8)
        self.assertEqual(cards["left"]["form"], "strong")
        self.assertEqual(cards["left"]["facing"], "face_down")
        right_rank = cards["right"]["values"]["rank"]
        self.assertNotEqual(right_rank, 8)

        # 同一会话（revision 2）预览 `inspectRank` 的条件
        preview = manager.preview_session_condition(session_id, "inspectRank")
        self.assertTrue(preview.get("ok"), preview)
        self.assertEqual(preview.get("revision"), stepped.get("revision"))

        outcome = preview.get("outcome") or {}
        # 比较确实求值了（不是 not_configured）
        self.assertNotEqual(outcome.get("kind"), "not_configured", preview)
        # 左 8 > 右原值 → 走 `higher-exit`
        self.assertEqual(outcome.get("exitId"), "higher-exit", preview)


if __name__ == "__main__":
    unittest.main()
