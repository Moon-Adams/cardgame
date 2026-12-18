"""`tools/local_player.py`：契约 `local-player-handoff-v1.json` 的每条一句话。

逐条对着契约写，不自造规则：
- `phases: handoff, choose, result, closed`；**接手才显示候选或结果**；
- `visibility`：中立交接**只给席位与公开进度**；候选只给当前席位、结果只给当前席位；
- `advance`：submit 由**宿主**席位推玩家；最后一人后用**一次**比较；换人**换句柄**；
  **不传调试 sessionId**；旧句柄立即失效且**不改状态**；
- `result`：`result-view-binding-v1` 的 **player viewer**，public 项与本人的零分都保留。
"""
from __future__ import annotations

import sys
import unittest

sys.path.insert(0, "tools")
sys.stdout.reconfigure(encoding="utf-8")

import local_player as lp  # noqa: E402


def play_two(p1="p1", p2="p2", first="p2"):
    return lp.new_play([p1, p2], first, "m1:main#1:choose", 1)


class TestHandlesAndPhases(unittest.TestCase):

    def test_new_play_issues_one_handle_for_the_first_seat(self):
        play = play_two()
        self.assertEqual(play.seat, "p2", "支持乙先手")
        self.assertTrue(play.handle)
        self.assertEqual(play.handle_seat, "p2")
        self.assertFalse(play.taken)

    def test_handle_is_opaque(self):
        """契约：`No debug session identifier in player reply`。"""
        play = play_two()
        for secret in ("m1", "main", "p1", "p2", "session"):
            self.assertNotIn(secret, play.handle)

    def test_view_before_take_shows_only_handoff(self):
        """契约：接手时才显示候选；**交接屏无上一个人的牌**。"""
        play = play_two()
        reply = lp.view_reply(play, play.handle,
                              choices=["a1", "a2"], result_rows=[{"x": 1}])
        self.assertEqual(reply["phase"], "handoff")
        self.assertEqual(reply["seat"], "p2")
        self.assertEqual(reply["progress"], {"submitted": 0, "total": 2})
        self.assertNotIn("choices", reply)
        self.assertNotIn("resultRows", reply)

    def test_take_then_view_shows_only_own_choices(self):
        play = play_two()
        lp.take_reply(play, play.handle)
        reply = lp.view_reply(play, play.handle, choices=["a1", "a2"])
        self.assertEqual(reply["phase"], "choose")
        self.assertEqual(reply["choices"], ["a1", "a2"])
        self.assertEqual(reply["roundId"], "m1:main#1:choose")
        self.assertEqual(reply["roundGeneration"], 1)

    def test_reply_only_carries_contract_fields(self):
        """回复**不能**带 `_snapshot`/全体候选/提交记录/调试跟踪。"""
        play = play_two()
        lp.take_reply(play, play.handle)
        reply = lp.view_reply(play, play.handle, choices=["a1"])
        allowed = set(lp.REPLY_FIELDS) | {"ok", "error", "message"}
        self.assertTrue(set(reply) <= allowed, f"多带了字段：{set(reply) - allowed}")
        for forbidden in ("_snapshot", "eventBatch", "sessionId", "matchId",
                          "trace", "authorDigest"):
            self.assertNotIn(forbidden, reply)


class TestSubmit(unittest.TestCase):

    def test_submit_refused_before_take(self):
        """没接手不能提交（否则等于绕过交接屏）。"""
        play = play_two()
        with self.assertRaises(lp.LocalPlayError) as raised:
            lp.submit_reply(play, play.handle, "a9", play.round_id, 1)
        self.assertEqual(raised.exception.code, "notTaken")
        self.assertEqual(play.submitted, [], "拒绝后不动状态")

    def test_submit_player_comes_from_host_seat(self):
        """契约：`submit derives player from host seat` —— 不信玩家自报。"""
        play = play_two(first="p2")
        lp.take_reply(play, play.handle)
        owner = lp.submit_reply(play, play.handle, "a9", play.round_id, 1)
        self.assertEqual(owner, "p2")

    def test_stale_round_refused_and_state_kept(self):
        play = play_two()
        lp.take_reply(play, play.handle)
        with self.assertRaises(lp.LocalPlayError) as raised:
            lp.submit_reply(play, play.handle, "a9", "m1:main#9:choose", 1)
        self.assertEqual(raised.exception.code, "staleRound")
        self.assertEqual(play.submitted, [])
        self.assertEqual(play.round_id, "m1:main#1:choose", "轮次保留")

    def test_stale_generation_refused(self):
        play = play_two()
        lp.take_reply(play, play.handle)
        with self.assertRaises(lp.LocalPlayError) as raised:
            lp.submit_reply(play, play.handle, "a9", play.round_id, 99)
        self.assertEqual(raised.exception.code, "staleGeneration")
        self.assertEqual(play.submitted, [])

    def test_double_submit_same_seat_refused(self):
        play = play_two(first="p2")
        lp.take_reply(play, play.handle)
        owner = lp.submit_reply(play, play.handle, "a9", play.round_id, 1)
        lp.record_submit(play, owner)
        with self.assertRaises(lp.LocalPlayError) as raised:
            lp.submit_reply(play, play.handle, "a9", play.round_id, 1)
        self.assertEqual(raised.exception.code, "alreadySubmitted")
        self.assertEqual(len(play.submitted), 1, "计数不变")

    def test_old_handle_refused_after_rotation(self):
        """契约：换人换句柄，**旧句柄不能再读或写**。"""
        play = play_two(first="p2")
        old = play.handle
        lp.take_reply(play, old)
        owner = lp.submit_reply(play, old, "a9", play.round_id, 1)
        lp.record_submit(play, owner)
        lp.rotate_after_submit(play)
        self.assertNotEqual(play.handle, old, "句柄必须换")
        for call in (
            lambda: lp.view_reply(play, old),
            lambda: lp.take_reply(play, old),
            lambda: lp.submit_reply(play, old, "a1", play.round_id, 1),
        ):
            with self.assertRaises(lp.LocalPlayError) as raised:
                call()
            self.assertEqual(raised.exception.code, "staleHandle")
        self.assertEqual(len(play.submitted), 1, "旧句柄不改状态")

    def test_rotation_goes_to_the_remaining_seat(self):
        play = play_two(first="p2")
        lp.take_reply(play, play.handle)
        lp.record_submit(play, lp.submit_reply(play, play.handle, "a9",
                                               play.round_id, 1))
        lp.rotate_after_submit(play)
        self.assertEqual(play.seat, "p1", "乙先手交完后轮到甲")
        self.assertFalse(play.taken, "换人后要重新确认接手")
        self.assertEqual(lp.view_reply(play, play.handle)["phase"], "handoff")


class TestResultPhase(unittest.TestCase):

    def _reached_result(self):
        play = play_two(first="p2")
        for card in ("a9", "a6"):
            lp.take_reply(play, play.handle)
            lp.record_submit(play, lp.submit_reply(play, play.handle, card,
                                                   play.round_id, 1))
            lp.rotate_after_submit(play)
        return play

    def test_last_submission_enters_result(self):
        play = self._reached_result()
        self.assertEqual(play.phase, "result")
        self.assertEqual(play.pending(), [], "两人都交了")
        self.assertFalse(play.taken, "结果阶段先给交接屏")

    def test_result_view_shows_only_own_rows(self):
        play = self._reached_result()
        seat = play.seat
        lp.take_reply(play, play.handle)
        reply = lp.view_reply(play, play.handle, result_rows=[{"label": "x"}])
        self.assertEqual(reply["phase"], "result")
        self.assertEqual(reply["seat"], seat)
        self.assertEqual(reply["resultRows"], [{"label": "x"}])
        self.assertNotIn("choices", reply, "结果阶段不带候选")

    def test_second_person_gets_result_after_rotation(self):
        play = self._reached_result()
        first_seat = play.seat
        lp.take_reply(play, play.handle)
        lp.view_reply(play, play.handle)
        lp.rotate_after_result_view(play)
        self.assertNotEqual(play.seat, first_seat, "换给另一位看自己的结论")
        self.assertFalse(play.taken)


class TestResultRows(unittest.TestCase):
    """`result-view-binding-v1` 的 **player viewer**。"""

    RESULT = {"exit": "win", "sourceEventId": "settle-win",
              "scores": {"tableA": 1, "tableB": 0}, "lifecycle": "active"}

    @staticmethod
    def _entry(fields):
        return [{"kind": "compareResult", "fields": fields}]

    def test_public_and_own_zero_are_kept(self):
        fields = self._entry([
            {"source": "exit", "visibleTo": "public"},
            {"source": "score", "regionId": "tableA", "visibleTo": "p1"},
            {"source": "score", "regionId": "tableB", "visibleTo": "p2"},
        ])
        p1, mode = lp.build_result_rows(fields, self.RESULT, "p1")
        self.assertEqual(mode, "view")
        self.assertEqual([one["value"] for one in p1], ["win", 1])
        p2, _ = lp.build_result_rows(fields, self.RESULT, "p2")
        self.assertEqual([one["value"] for one in p2], ["win", 0],
                         "本人的 0 分必须保留")

    def test_other_person_score_never_leaks(self):
        fields = self._entry([
            {"source": "score", "regionId": "tableA", "visibleTo": "p1"},
        ])
        p2, _ = lp.build_result_rows(fields, self.RESULT, "p2")
        self.assertEqual(p2, [], "甲的专属分数不能出现在乙的响应里")

    def test_source_event_follows_visible_to(self):
        """PLAN「两处数据来源」：显式配置的 `sourceEventId` **沿 `visibleTo`** 处理。

        公开 → 两人都可见；指定 p1 → 仅甲可见。
        我上轮无条件跳过它，那是错的 —— 作者**显式**配了就是想让人看到。
        """
        public_entry = self._entry([{"source": "sourceEventId",
                                     "visibleTo": "public"}])
        p1, _ = lp.build_result_rows(public_entry, self.RESULT, "p1")
        p2, _ = lp.build_result_rows(public_entry, self.RESULT, "p2")
        self.assertEqual([one["value"] for one in p1], ["settle-win"])
        self.assertEqual([one["value"] for one in p2], ["settle-win"],
                         "公开的来源事件两人都能看到")

        only_p1 = self._entry([{"source": "sourceEventId", "visibleTo": "p1"}])
        self.assertEqual(len(lp.build_result_rows(only_p1, self.RESULT, "p1")[0]), 1)
        self.assertEqual(lp.build_result_rows(only_p1, self.RESULT, "p2")[0], [],
                         "指定给甲的就只有甲能看到")

    def test_missing_config_uses_public_exit_scores_lifecycle(self):
        rows, mode = lp.build_result_rows([], self.RESULT, "p1")
        self.assertEqual(mode, "public")
        labels = [one["label"] for one in rows]
        self.assertIn("出口", labels)
        self.assertIn("tableA 分数", labels)
        self.assertIn("终局状态", labels)

    def test_zero_config_gives_zero_rows(self):
        rows, mode = lp.build_result_rows(self._entry([]), self.RESULT, "p1")
        self.assertEqual((rows, mode), ([], "zero"))

    def test_conflict_gives_zero_rows(self):
        fields = self._entry([]) + self._entry([
            {"source": "exit", "visibleTo": "public"}])
        rows, mode = lp.build_result_rows(fields, self.RESULT, "p1")
        self.assertEqual((rows, mode), ([], "conflict"))

    def test_no_result_yet_is_waiting(self):
        rows, mode = lp.build_result_rows(self._entry([]), None, "p1")
        self.assertEqual((rows, mode), ([], "waiting"))


class TestClosed(unittest.TestCase):

    def test_close_invalidates_handle(self):
        play = play_two()
        handle = play.handle
        lp.close(play)
        self.assertEqual(play.public_phase, "closed")
        with self.assertRaises(lp.LocalPlayError):
            lp.view_reply(play, handle)


if __name__ == "__main__":
    unittest.main()

class TestPassResult(unittest.TestCase):
    """契约 v1.1 `resultHandoff`。"""

    def _reached_result(self):
        play = play_two(first="p2")
        for card in ("b6", "a9"):
            lp.take_reply(play, play.handle)
            lp.record_submit(play, lp.submit_reply(play, play.handle, card,
                                                   play.round_id, 1))
            lp.rotate_after_submit(play)
        return play

    def test_pass_result_rotates_to_the_other_seat(self):
        play = self._reached_result()
        lp.take_reply(play, play.handle)
        first = play.seat
        reply = lp.pass_result_reply(play, play.handle)
        self.assertNotEqual(play.seat, first, "换到另一位")
        self.assertEqual(reply["phase"], "handoff", "回到**中立遮挡页**")
        self.assertFalse(play.taken, "下一位要重新 take 才看到自己的行")

    def test_pass_result_requires_result_phase(self):
        """契约 `reject`：错相位保持原样。"""
        play = play_two()
        lp.take_reply(play, play.handle)
        before = (play.phase, play.seat, play.taken)
        with self.assertRaises(lp.LocalPlayError) as raised:
            lp.pass_result_reply(play, play.handle)
        self.assertEqual(raised.exception.code, "wrongPhase")
        self.assertEqual((play.phase, play.seat, play.taken), before)

    def test_pass_result_requires_take(self):
        """没接手不能 pass（否则等于跳过"看自己的结论"这一步）。"""
        play = self._reached_result()
        with self.assertRaises(lp.LocalPlayError):
            lp.pass_result_reply(play, play.handle)
        self.assertEqual(play.phase, "result", "状态不变")

    def test_stale_handle_cannot_pass(self):
        play = self._reached_result()
        old = play.handle
        lp.take_reply(play, old)
        lp.pass_result_reply(play, old)
        with self.assertRaises(lp.LocalPlayError) as raised:
            lp.pass_result_reply(play, old)
        self.assertEqual(raised.exception.code, "staleHandle")

    def test_repeated_view_keeps_seat_and_rows(self):
        """契约 `read`：`view` 与**重复** `view` 保持同一座位与同一结果。"""
        play = self._reached_result()
        lp.take_reply(play, play.handle)
        seat = play.seat
        one = lp.view_reply(play, play.handle, result_rows=[{"label": "x",
                                                             "value": 1}])
        two = lp.view_reply(play, play.handle, result_rows=[{"label": "x",
                                                             "value": 1}])
        self.assertEqual(seat, play.seat, "重复 view 不换人")
        self.assertEqual(one["resultRows"], two["resultRows"])
