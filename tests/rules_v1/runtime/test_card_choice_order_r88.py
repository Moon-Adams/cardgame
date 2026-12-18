"""验「先乙后甲」的顺序：自动比较是否同样成立。

R346 的自动比较我只用「先甲后乙」验过。反过来时，最后一次提交的是**甲**，
`waiting.complete` 与自动比较走的是另一条路径 —— 不能假定对称。

**对称性不是免费的**：很多"收齐"判断会假设"最后一个是列表末尾那位"。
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
SAMPLE = (ROOT / "reports/codex/workflow/20261201-r314-probe-and-88"
          / "author-example.json")


def _session():
    document = json.loads(SAMPLE.read_text(encoding="utf-8"))
    manager = RegionEventSessionManager()
    opened = manager.open({
        "package": document, "planSource": "author",
        "entries": [], "selections": [],
    })
    if not opened.get("ok"):
        raise unittest.SkipTest(f"打不开：{opened.get('error')}")
    return manager, opened["sessionId"], opened["waiting"]


class TestSubmissionOrder(unittest.TestCase):

    def _run_order(self, first, second):
        manager, session_id, held = _session()

        def submit(request_id, player, card):
            return manager.command(session_id, request_id, "submitCardChoice", {
                "flowId": "main", "player": player, "cardId": card,
                "roundId": held["roundId"],
                "roundGeneration": held["roundGeneration"],
            })

        one = submit("s1", first[0], first[1])
        waiting_one = one.get("waiting") or {}
        self.assertEqual(waiting_one.get("complete"), False,
                         f"只交一人不该 complete：{waiting_one}")
        two = submit("s2", second[0], second[1])
        waiting_two = two.get("waiting") or {}
        # **判据**：第二次提交后必须 complete，且顺序不影响结算
        self.assertEqual(waiting_two.get("complete"), True,
                         f"收齐后应 complete：{waiting_two}")
        done = manager.command(session_id, "cmp", "chooseAndCompare", {
            "flowId": "main",
            "roundId": held["roundId"],
            "roundGeneration": held["roundGeneration"],
        })
        return done.get("exit"), (two.get("inputReceipt") or {}).get("status")

    def test_p1_then_p2_gives_loss(self):
        exit_, status = self._run_order(("p1", "a3"), ("p2", "b6"))
        self.assertEqual(status, "accepted")
        self.assertEqual(exit_, "loss")

    def test_p2_then_p1_gives_loss_too(self):
        """**顺序反过来，结算必须一样**（甲仍是 a3、乙仍是 b6）。"""
        exit_, status = self._run_order(("p2", "b6"), ("p1", "a3"))
        self.assertEqual(status, "accepted")
        self.assertEqual(exit_, "loss",
                         "提交顺序不该改变比点结果")

    def test_p2_then_p1_win_when_a9(self):
        exit_, _ = self._run_order(("p2", "b6"), ("p1", "a9"))
        self.assertEqual(exit_, "win")


if __name__ == "__main__":
    unittest.main()
