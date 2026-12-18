"""回复**字段面**的矩阵：每个操作 × 每个阶段，带什么、不许带什么。

上一轮矩阵（`test_local_player_matrix_r309.py`）查的是**行为**（合法/拒绝、
拒绝不改状态），**没查字段面**。这里补上：契约 `replyFields` 是定长集合，
两个方向都要守 ——

1. **不该少**：选择阶段要有 `roundId`/`roundGeneration`/`choices`，
   结果阶段要有 `resultRows`；
2. **不该多**：交接屏不许带 `choices`/`resultRows`；
   任何回复都不许带调试数据（`sessionId`/`matchId`/`_snapshot`/`eventBatch`/
   `trace`/`cardChoices`/`waiting`/`settled`）。

第 2 条比第 1 条要紧：多带字段不会让人发现，但它**正是"玩家看到别人的牌"**那条
契约（`visibility`）的破口。
"""
from __future__ import annotations

import json
import pathlib
import sys
import unittest

sys.path.insert(0, "python")
sys.path.insert(0, "tools")
sys.stdout.reconfigure(encoding="utf-8")

from region_event_session import RegionEventSessionManager  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parents[3]
SAMPLE = (ROOT / "reports/codex/TASK-00-15/20261201-round306"
          / "saved.json")

#: 契约 `replyFields`（外加几个通用状态键，它们不含私有数据）。
ALLOWED = {
    "phase", "seat", "progress", "roundId", "roundGeneration",
    "choices", "resultRows", "nextHandle",
    "ok", "error", "errorCode", "compared", "requestId",
}

#: **绝不能**出现在玩家回复里的东西。
FORBIDDEN = (
    "sessionId", "matchId", "_snapshot", "eventBatch", "trace",
    "authorDigest", "cardChoices", "waiting", "settled", "result",
    "regionCommitRecords", "players", "document", "package",
)


class TestPlayerReplyFieldSurface(unittest.TestCase):

    def setUp(self):
        document = json.loads(SAMPLE.read_text(encoding="utf-8"))
        self.manager = RegionEventSessionManager()
        opened = self.manager.open({
            "package": document, "planSource": "author",
            "entries": [], "selections": []})
        if not opened.get("ok"):
            raise unittest.SkipTest(f"打不开：{opened.get('error')}")
        self.session_id = opened["sessionId"]
        started = self.manager.start_local_play(self.session_id, "p2")
        self.handle = started["playHandle"]
        self.replies: list[tuple[str, dict]] = []

    def _call(self, tag: str, handle: str, operation: str,
              args: dict | None = None) -> dict:
        reply = self.manager.local_player_command(
            handle, f"rid-{len(self.replies)}", operation, args or {})
        self.replies.append((tag, reply))
        return reply

    def _walk_whole_flow(self) -> None:
        """把整条流程走一遍，顺手把所有回复收集起来。"""
        h = self.handle
        self._call("handoff.view", h, "view")
        self._call("handoff.take", h, "take")
        view = self._call("choose.view", h, "view")
        first = self._call("choose.submit", h, "submit", {
            "cardId": view["choices"][0], "roundId": view["roundId"],
            "roundGeneration": view["roundGeneration"]})
        h = first["nextHandle"]
        self._call("handoff2.view", h, "view")
        self._call("handoff2.take", h, "take")
        view2 = self._call("choose.view2", h, "view")
        last = self._call("choose.submit2", h, "submit", {
            "cardId": ("a9" if "a9" in (view2.get("choices") or ())
                       else view2["choices"][0]),
            "roundId": view2["roundId"],
            "roundGeneration": view2["roundGeneration"]})
        h = last["nextHandle"]
        self._call("result.view_before_take", h, "view")
        self._call("result.take", h, "take")
        self._call("result.view", h, "view")
        self._call("result.passResult", h, "passResult")

    def test_no_reply_carries_debug_or_author_data(self):
        """**任何**回复都不许带调试数据/作者工程 —— 契约 `No debug session identifier`。"""
        self._walk_whole_flow()
        self.assertGreaterEqual(len(self.replies), 10)
        for tag, reply in self.replies:
            with self.subTest(tag=tag):
                for key in FORBIDDEN:
                    self.assertNotIn(key, reply,
                                     f"{tag} 带出了 {key}")

    def test_no_reply_carries_fields_outside_the_contract(self):
        """契约 `replyFields` 是定长集合 —— 多带一个都算漏。"""
        self._walk_whole_flow()
        for tag, reply in self.replies:
            with self.subTest(tag=tag):
                self.assertTrue(set(reply) <= ALLOWED,
                                f"{tag} 多带了：{set(reply) - ALLOWED}")

    def test_handoff_never_carries_private_payload(self):
        """契约 `visibility`：**中立交接只给席位与公开进度**。"""
        h = self.handle
        handoff = self._call("handoff.view", h, "view")
        self.assertEqual(handoff["phase"], "handoff")
        self.assertNotIn("choices", handoff)
        self.assertNotIn("resultRows", handoff)
        self.assertEqual(sorted(handoff),
                         sorted(["phase", "seat", "progress", "nextHandle",
                                 "ok"]))

    def test_choose_carries_round_identity_and_choices(self):
        h = self.handle
        self._call("t", h, "take")
        view = self._call("choose.view", h, "view")
        for required in ("roundId", "roundGeneration", "choices"):
            self.assertIn(required, view, f"选择阶段缺 {required}")

    def test_result_carries_result_rows(self):
        self._walk_whole_flow()
        result_views = [reply for tag, reply in self.replies
                        if tag.startswith("result.view")
                        and reply.get("phase") == "result"]
        self.assertTrue(result_views, "没走到结果阶段")
        for reply in result_views:
            self.assertIn("resultRows", reply)
            self.assertNotIn("choices", reply, "结果阶段不该带候选")


if __name__ == "__main__":
    unittest.main()
