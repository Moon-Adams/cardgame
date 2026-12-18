"""309 · 会话层端到端：乙先手、两人各自交牌、各看自己的结论。

用 C 已验的双人作者工程 `reports/codex/TASK-00-15/20261201-round306/saved.json`
（PLAN：「使用已验的双人作者工程」）。

对着 PLAN 验收段逐条：
- 「在真实页面让乙先手，提交后查看下一次玩家 HTTP 响应和页面：
  **交接屏无上一人的牌**；甲仅见自己的候选」；
- 「两人交完后甲见 win 和 tableA=1，乙见 win 和 tableB=0；
  **互相的专属分数不出现在另一人的响应**」；
- 「再核一次**旧轮或过期句柄被拒**且不产生额外提交／计分，新局无上局结果」。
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


def _document() -> dict:
    return json.loads(SAMPLE.read_text(encoding="utf-8"))


def _open(manager) -> str:
    opened = manager.open({"package": _document(), "planSource": "author",
                           "entries": [], "selections": []})
    if not opened.get("ok"):
        raise unittest.SkipTest(f"打不开：{opened.get('error')}")
    return opened["sessionId"]


class TestLocalPlay(unittest.TestCase):

    def _start(self, first="p2"):
        manager = RegionEventSessionManager()
        session_id = _open(manager)
        started = manager.start_local_play(session_id, first)
        self.assertTrue(started.get("ok"), started.get("error"))
        return manager, session_id, started

    def test_second_seat_can_go_first(self):
        """PLAN：「在真实页面让**乙先手**」。"""
        _m, _s, started = self._start("p2")
        self.assertEqual(started["seat"], "p2")
        self.assertEqual(started["phase"], "handoff")
        self.assertNotIn("m1", started["playHandle"])

    def test_handoff_screen_has_no_cards(self):
        """契约：**交接屏无上一个人的牌** —— handoff 不带 choices/resultRows。"""
        manager, session_id, started = self._start("p2")
        handle = started["playHandle"]
        reply = manager.local_player_command(handle, "v1", "view", {})
        self.assertTrue(reply.get("ok"), reply.get("error"))
        self.assertEqual(reply["phase"], "handoff")
        self.assertEqual(reply["seat"], "p2")
        self.assertEqual(reply["progress"], {"submitted": 0, "total": 2})
        self.assertNotIn("choices", reply)
        self.assertNotIn("resultRows", reply)

    def test_take_then_only_own_choices(self):
        """PLAN：「甲仅见自己的候选」。"""
        manager, session_id, started = self._start("p2")
        handle = started["playHandle"]
        manager.local_player_command(handle, "t1", "take", {})
        reply = manager.local_player_command(handle, "v2", "view", {})
        self.assertEqual(reply["phase"], "choose")
        self.assertIn("choices", reply)
        # 候选是**本席位**的：与 runtime 直接给该座位的候选一致
        session = manager.sessions[session_id]
        expected = [str(one) for one in session.runtime.card_choices_for("p2")]
        self.assertEqual(reply["choices"], expected)

    def test_no_debug_session_id_in_player_reply(self):
        """契约：**玩家回复不含调试会话标识**。"""
        manager, session_id, started = self._start("p2")
        handle = started["playHandle"]
        manager.local_player_command(handle, "t1", "take", {})
        for operation in ("view", "take"):
            reply = manager.local_player_command(handle, "x", operation, {})
            text = json.dumps(reply, ensure_ascii=False)
            self.assertNotIn(session_id, text, f"{operation} 漏了 sessionId")
            for forbidden in ("_snapshot", "eventBatch", "authorDigest",
                              "trace"):
                self.assertNotIn(forbidden, reply, f"{operation} 带了 {forbidden}")

    def test_two_rounds_of_submission_then_own_results(self):
        """PLAN：两人交完后**甲见 win+tableA=1、乙见 win+tableB=0**。"""
        manager, session_id, started = self._start("p2")
        handle = started["playHandle"]
        # 乙先手：拿候选 → 提交
        manager.local_player_command(handle, "t1", "take", {})
        view = manager.local_player_command(handle, "v2", "view", {})
        self.assertIn("choices", view)
        card_p2 = view["choices"][0]
        submitted = manager.local_player_command(handle, "s1", "submit", {
            "cardId": card_p2, "roundId": view["roundId"],
            "roundGeneration": view["roundGeneration"]})
        self.assertTrue(submitted.get("ok"), submitted.get("error"))
        self.assertEqual(submitted["progress"], {"submitted": 1, "total": 2})
        self.assertEqual(submitted["seat"], "p1", "换人")

        # 甲接手
        handle = submitted["nextHandle"]
        handoff = manager.local_player_command(handle, "v3", "view", {})
        self.assertEqual(handoff["phase"], "handoff")
        self.assertNotIn("choices", handoff)
        manager.local_player_command(handle, "t2", "take", {})
        view1 = manager.local_player_command(handle, "v4", "view", {})
        self.assertIn("choices", view1)
        # 甲取 **a9**（9 对 6）才能构造出胜局 —— 这份工程甲的候选是 (a3, a9)、
        # 乙的候选只有 (b6,)。取 choices[0] 会得到 a3、比较结果是 loss。
        card_p1 = "a9" if "a9" in view1["choices"] else view1["choices"][0]
        done = manager.local_player_command(handle, "s2", "submit", {
            "cardId": card_p1, "roundId": view1["roundId"],
            "roundGeneration": view1["roundGeneration"]})
        self.assertTrue(done.get("ok"), done.get("error"))
        self.assertTrue(done.get("compared"), "最后一人交完后比较一次")

        # 结果：先给第一位，两人各自读自己的
        seen: dict[str, dict] = {}
        handle = done["nextHandle"]
        for _ in range(2):
            manager.local_player_command(handle, "t", "take", {})
            reply = manager.local_player_command(handle, "v", "view", {})
            self.assertEqual(reply["phase"], "result")
            self.assertIn("resultRows", reply)
            seen[reply["seat"]] = reply
            passed = manager.local_player_command(handle, "pass", "passResult", {})
            self.assertTrue(passed.get("ok"), passed.get("error"))
            handle = passed["nextHandle"]

        self.assertEqual(set(seen), {"p1", "p2"}, "两人都能读到自己的结论")
        labels_p1 = {one["label"]: one["value"] for one in seen["p1"]["resultRows"]}
        labels_p2 = {one["label"]: one["value"] for one in seen["p2"]["resultRows"]}
        self.assertEqual(labels_p1.get("出口"), "win")
        self.assertEqual(labels_p1.get("tableA 分数"), 1)
        self.assertEqual(labels_p2.get("出口"), "win")
        self.assertEqual(labels_p2.get("tableB 分数"), 0, "乙的 0 分保留")
        # **互相的专属分数不出现**
        self.assertNotIn("tableB 分数", labels_p1)
        self.assertNotIn("tableA 分数", labels_p2)

    def test_stale_handle_rejected_without_extra_submit(self):
        """PLAN：「旧轮或过期句柄被拒且**不产生额外提交／计分**」。"""
        manager, session_id, started = self._start("p2")
        old = started["playHandle"]
        manager.local_player_command(old, "t", "take", {})
        view = manager.local_player_command(old, "v", "view", {})
        manager.local_player_command(old, "s", "submit", {
            "cardId": view["choices"][0], "roundId": view["roundId"],
            "roundGeneration": view["roundGeneration"]})
        session = manager.sessions[session_id]
        submitted_count = len(session.local_play.submitted)

        for operation in ("view", "take"):
            reply = manager.local_player_command(old, "x", operation, {})
            self.assertFalse(reply.get("ok"), f"{operation} 该被拒")
            self.assertEqual(reply.get("errorCode"), "staleHandle")
        reply = manager.local_player_command(old, "x", "submit", {
            "cardId": "a1", "roundId": "?", "roundGeneration": 1})
        self.assertFalse(reply.get("ok"))
        self.assertEqual(len(session.local_play.submitted), submitted_count,
                         "拒绝后计数不变")

    def test_same_request_id_from_two_seats_both_accepted(self):
        """**命令 ID 撞车**：两位玩家用**同一个 requestId** 时都必须被受理。

        实测过的缺陷：`_local_submit` 原来拿 `f"local-{request_id}"` 当命令 ID，
        而 `command()` 对"同 ID 不同内容"是**拒绝**，于是第二个人的提交被回
        "commandId local-s was reused with different content" ——
        玩家只会看到"没受理"，看不出是 ID 撞了。

        修法：命令 ID 带上座位与轮身份。这条用例就钉这一点。
        """
        manager, session_id, started = self._start("p2")
        handle = started["playHandle"]

        # 乙用 requestId "same"
        manager.local_player_command(handle, "t", "take", {})
        view = manager.local_player_command(handle, "v", "view", {})
        first = manager.local_player_command(handle, "same", "submit", {
            "cardId": view["choices"][0], "roundId": view["roundId"],
            "roundGeneration": view["roundGeneration"]})
        self.assertTrue(first.get("ok"), first.get("error"))

        # 甲**故意用同一个 requestId** "same"
        handle = first["nextHandle"]
        manager.local_player_command(handle, "t", "take", {})
        view1 = manager.local_player_command(handle, "v", "view", {})
        second = manager.local_player_command(handle, "same", "submit", {
            "cardId": "a9" if "a9" in view1["choices"] else view1["choices"][0],
            "roundId": view1["roundId"],
            "roundGeneration": view1["roundGeneration"]})
        self.assertTrue(second.get("ok"),
                        f"同一 requestId 的第二位玩家被拒：{second.get('error')}")
        self.assertTrue(second.get("compared"), "最后一人交完应比较一次")

    def test_terminal_project_closes_after_both_pass(self):
        """终局工程：两人看完结果、都 `passResult` 之后应是 **closed**。

        PLAN：「若已终局返回 closed」。这条在**终局**工程（C306 那份）上验 ——
        它是无回环的，所以两人看完就没有下一轮了。
        """
        manager, session_id, started = self._start("p2")
        handle = started["playHandle"]
        # 两人交完
        for card in (None, "a9"):
            manager.local_player_command(handle, "t", "take", {})
            view = manager.local_player_command(handle, "v", "view", {})
            choices = view.get("choices") or []
            if card is not None and card in choices:
                picked = card
            else:
                picked = choices[0] if choices else ""
            reply = manager.local_player_command(handle, "s", "submit", {
                "cardId": picked, "roundId": view["roundId"],
                "roundGeneration": view["roundGeneration"]})
            self.assertTrue(reply.get("ok"), reply.get("error"))
            handle = reply["nextHandle"]

        # 两人各看一次、各 pass 一次
        phases = []
        for _ in range(2):
            manager.local_player_command(handle, "t", "take", {})
            shown = manager.local_player_command(handle, "v", "view", {})
            self.assertEqual(shown.get("phase"), "result",
                             f"应是结果阶段：{shown.get('phase')}")
            passed = manager.local_player_command(handle, "p", "passResult", {})
            self.assertTrue(passed.get("ok"), passed.get("error"))
            phases.append(passed.get("phase"))
            handle = passed.get("nextHandle") or handle

        self.assertEqual(phases[-1], "closed",
                         f"终局工程两人看完后应为 closed，实际 {phases}")
        session = manager.sessions[session_id]
        self.assertTrue(session.local_play.closed)
        # 关闭之后旧句柄一律不能再用
        after = manager.local_player_command(handle, "v", "view", {})
        self.assertFalse(after.get("ok"), "closed 之后不该还能读")

    def test_pass_result_progress_matches_the_advanced_phase(self):
        """C310 QA-LOCALPLAY-END01②：回环新轮的**最后一次** `passResult` 不能带旧进度。

        实测过的缺陷：`passResult` 只更新了 `phase`/`seat`/`nextHandle`，
        `progress` 还是推进**前**算的那份 —— 于是"已经换到新一轮、进度却还是 2/2"，
        要等下一次 `view` 才变 0/2。同一个回复里两个字段互相矛盾。
        """
        loop = ROOT / ("reports/deepseek/rework-round644"
                       "/localplay-loop-example.json")
        if not loop.exists():
            raise unittest.SkipTest("缺回环工程")
        manager = RegionEventSessionManager()
        opened = manager.open({
            "package": json.loads(loop.read_text(encoding="utf-8")),
            "planSource": "author", "entries": [], "selections": []})
        self.assertTrue(opened.get("ok"), opened.get("error"))
        session_id = opened["sessionId"]
        started = manager.start_local_play(session_id, "p2")
        handle = started["playHandle"]

        # 两人交完
        for card in ("b6", "a9"):
            manager.local_player_command(handle, "t", "take", {})
            view = manager.local_player_command(handle, "v", "view", {})
            picked = card if card in (view.get("choices") or ()) \
                else (view.get("choices") or [""])[0]
            reply = manager.local_player_command(handle, "s", "submit", {
                "cardId": picked, "roundId": view["roundId"],
                "roundGeneration": view["roundGeneration"]})
            self.assertTrue(reply.get("ok"), reply.get("error"))
            handle = reply["nextHandle"]

        # 两人各看一次并 pass；**最后一次**的回复要与它自己声明的阶段自洽
        last = None
        for _ in range(2):
            manager.local_player_command(handle, "t", "take", {})
            manager.local_player_command(handle, "v", "view", {})
            last = manager.local_player_command(handle, "p", "passResult", {})
            self.assertTrue(last.get("ok"), last.get("error"))
            handle = last.get("nextHandle") or handle

        # 回环工程：两人看完后应进入**新一轮**
        self.assertEqual(last.get("phase"), "handoff",
                         f"回环工程应换到新一轮，实际 {last.get('phase')}")
        self.assertEqual(last.get("progress"), {"submitted": 0, "total": 2},
                         f"新轮的进度必须是 0/2，不能是旧进度："
                         f"{last.get('progress')}")
        self.assertIn("roundId", last, "新轮要给出新的轮身份")

    def test_stale_round_rejected(self):
        """旧轮：拒绝并保留轮次与计数。"""
        manager, session_id, started = self._start("p2")
        handle = started["playHandle"]
        manager.local_player_command(handle, "t", "take", {})
        view = manager.local_player_command(handle, "v", "view", {})
        reply = manager.local_player_command(handle, "s", "submit", {
            "cardId": view["choices"][0], "roundId": "m9:main#99:choose",
            "roundGeneration": view["roundGeneration"]})
        self.assertFalse(reply.get("ok"))
        self.assertEqual(reply.get("errorCode"), "staleRound")
        session = manager.sessions[session_id]
        self.assertEqual(session.local_play.submitted, [])
        self.assertEqual(session.local_play.round_id, view["roundId"])


if __name__ == "__main__":
    unittest.main()
