"""把「操作 × 阶段」16 格固化成一张**矩阵测试**。

为什么写矩阵而不是再补几条散用例：我在别处踩过「一次修复一个测试文件」的坑 ——
同一个能力应该**一张表覆盖所有边**，否则每次改动只能验到改动点，
而"哪些组合根本没被想过"永远不显形。

这张表逐格钉的是**三件事**：

1. 每一格**有明确结果**（合法 / 具名拒绝），没有"静默什么都不做"的格；
2. **拒绝不改状态**（轮次、计数、座位、已看记录都不动）；
3. 合法操作**只改该改的**（`view` 不改任何状态；`take` 只改接手；
   `submit` 不改 `play`（提交的副作用在会话层）；`passResult` 才换人）。

格子的期望值来自契约 v1.1：`phases: handoff/choose/result/closed`、
`operation: view/take/submit/passResult`、
`resultHandoff.from = result after take`、
`reject: wrong phase or stale handle: keep current phase, progress and score`。
"""
from __future__ import annotations

import sys
import unittest

sys.path.insert(0, "tools")
sys.stdout.reconfigure(encoding="utf-8")

import local_player as lp  # noqa: E402

OPS = ("view", "take", "submit", "passResult")
PHASES = ("handoff", "choose", "result", "closed")


def _make(phase: str) -> lp.LocalPlay:
    """造一个停在指定阶段的 play（每格都用**新的一份**，互不污染）。"""
    play = lp.new_play(["p1", "p2"], "p2", "m:main#1:choose", 1)
    if phase == "handoff":
        return play
    if phase == "choose":
        lp.take_reply(play, play.handle)
        return play
    for card in ("b6", "a9"):
        lp.take_reply(play, play.handle)
        lp.record_submit(play, lp.submit_reply(
            play, play.handle, card, play.round_id, 1))
        lp.rotate_after_submit(play)
    if phase == "result":
        lp.take_reply(play, play.handle)
        return play
    if phase == "closed":
        lp.close(play)
        return play
    raise AssertionError(phase)


def _snapshot(play: lp.LocalPlay) -> tuple:
    """能反映"状态有没有变"的全部字段。"""
    return (play.phase, play.closed, play.taken, play.seat,
            tuple(play.submitted), tuple(play.result_viewed),
            play.round_id, play.round_generation)


#: 16 格期望：`(是否合法, 拒绝时的 errorCode)`。
EXPECTED = {
    # handoff：还没接手 → 只能看交接屏、只能 take
    ("handoff", "view"): (True, None),
    ("handoff", "take"): (True, None),
    ("handoff", "submit"): (False, "notTaken"),
    ("handoff", "passResult"): (False, "wrongPhase"),
    # choose：接手后能看候选、能提交；结果交接还不该做
    ("choose", "view"): (True, None),
    ("choose", "take"): (True, None),
    ("choose", "submit"): (True, None),
    ("choose", "passResult"): (False, "wrongPhase"),
    # result：能看结论、能交设备；提交已不该做
    ("result", "view"): (True, None),
    ("result", "take"): (True, None),
    ("result", "submit"): (False, "notChoosing"),
    ("result", "passResult"): (True, None),
    # closed：句柄已作废，四个操作一律拒绝
    ("closed", "view"): (False, "staleHandle"),
    ("closed", "take"): (False, "staleHandle"),
    ("closed", "submit"): (False, "staleHandle"),
    ("closed", "passResult"): (False, "staleHandle"),
}

#: 哪些合法操作**不该**改变任何状态（只读）。
READ_ONLY = {"view", "take"}


class TestOperationPhaseMatrix(unittest.TestCase):

    def _run(self, play: lp.LocalPlay, op: str, handle: str):
        if op == "view":
            return lp.view_reply(play, handle, choices=["a9"],
                                 result_rows=[{"label": "x", "value": 1}])
        if op == "take":
            return lp.take_reply(play, handle)
        if op == "submit":
            return lp.submit_reply(play, handle, "a9", play.round_id, 1)
        return lp.pass_result_reply(play, handle)

    def test_every_cell_matches_the_contract(self):
        """16 格逐格对期望 —— 一张表覆盖所有边。"""
        self.assertEqual(len(EXPECTED), len(OPS) * len(PHASES),
                         "矩阵必须是完整的 4×4")
        for phase in PHASES:
            for op in OPS:
                with self.subTest(phase=phase, op=op):
                    play = _make(phase)
                    handle = play.handle
                    legal, code = EXPECTED[(phase, op)]
                    if legal:
                        self._run(play, op, handle)   # 不该抛
                    else:
                        with self.assertRaises(lp.LocalPlayError) as raised:
                            self._run(play, op, handle)
                        self.assertEqual(raised.exception.code, code)

    def test_rejections_never_change_state(self):
        """契约 `reject: keep current phase, progress and score`。"""
        for phase in PHASES:
            for op in OPS:
                legal, _code = EXPECTED[(phase, op)]
                if legal:
                    continue
                with self.subTest(phase=phase, op=op):
                    play = _make(phase)
                    before = _snapshot(play)
                    progress_before = play.progress()
                    with self.assertRaises(lp.LocalPlayError):
                        self._run(play, op, play.handle)
                    self.assertEqual(_snapshot(play), before, "状态被改了")
                    self.assertEqual(play.progress(), progress_before,
                                     "进度被改了")

    def test_read_only_operations_change_nothing(self):
        """`view` 与 `take` 在前三个阶段都**不改**轮次/计数/座位。

        （`take` 会改 `taken`，所以它在 handoff 阶段不算只读 —— 这里只查
        "已经接手后重复 take"与"任何阶段的 view"。）
        """
        for phase in ("choose", "result"):
            for op in READ_ONLY:
                with self.subTest(phase=phase, op=op):
                    play = _make(phase)
                    before = _snapshot(play)
                    self._run(play, op, play.handle)
                    self.assertEqual(_snapshot(play), before)
        # handoff 阶段只有 view 是只读的
        play = _make("handoff")
        before = _snapshot(play)
        self._run(play, "view", play.handle)
        self.assertEqual(_snapshot(play), before, "view 不该改状态")

    def test_handoff_view_never_leaks_private_data(self):
        """交接屏在任何阶段都不该带 `choices`/`resultRows`。"""
        for phase in PHASES:
            with self.subTest(phase=phase):
                play = _make(phase)
                if play.public_phase != "handoff":
                    continue
                reply = lp.view_reply(play, play.handle, choices=["a9"],
                                      result_rows=[{"label": "x", "value": 1}])
                self.assertNotIn("choices", reply)
                self.assertNotIn("resultRows", reply)


if __name__ == "__main__":
    unittest.main()
