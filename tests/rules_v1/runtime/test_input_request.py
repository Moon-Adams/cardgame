"""`input_request` 薄边界的测试：形状与幂等语义（TASK-14 S3）。

这一层只承载形状，判定在 `InputRound` 与 `MatchRuntime`。所以这里测两件事：
1. 两个类型能构造、字段齐、是 frozen（防止被就地改）；
2. `MatchRuntime.submit_input` 的重放/冲突语义（首次回复不被当前轮覆盖）。

未覆盖：跨 HTTP 共享（本片明确不做）、页面呈现（E）。
"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, "python")
sys.path.insert(0, "tools")

from compile_run_driver import build_package  # noqa: E402
from rules_v1.compiler import compile_package  # noqa: E402
from rules_v1.model.instance import MatchState  # noqa: E402
from rules_v1.model.loader import load_method_catalog  # noqa: E402
from rules_v1.runtime.input_request import InputReply, InputRequest  # noqa: E402
from rules_v1.runtime.match_runtime import MatchRuntime  # noqa: E402

REF = Path("reports/codex/TASK-00-15/20261122-round55")


def _runtime() -> MatchRuntime:
    payload = json.loads(
        (REF / "reference-author-package.json").read_text(encoding="utf-8"))
    compiled, diagnostics = compile_package(
        build_package(payload), load_method_catalog(), {"profileId": "probe"})
    assert compiled is not None, [getattr(d, "code", "") for d in diagnostics]
    state = MatchState(match_id="m1", package_ref=payload["packageId"],
                       semantic_version=payload["semanticVersion"],
                       lifecycle="running", players=("p1", "p2"))
    runtime = MatchRuntime(state=state, compiled=compiled)
    runtime.advance_by_config({}, "main")
    return runtime


def _request(request_id: str, player: str, answer: int,
             op: str = "submit", runtime: "MatchRuntime | None" = None,
             ) -> InputRequest:
    """构造一条带**真实轮上下文**的请求（R62-01）。

    轮身份与代次从运行时读取——测试不允许「自动填当前轮」蒙混过关，
    但构造正常用例时应传真实值，否则会被正确拒绝。
    """
    round_id = ""
    generation = None
    if runtime is not None and runtime.input_round is not None:
        round_id = getattr(runtime.input_round, "round_id", "") or ""
        generation = getattr(runtime.input_round, "view_generation", None)
    return InputRequest(requestId=request_id, matchId="m1", flowId="main",
                        stateId="s1", player=player,
                        payload={"answer": answer}, op=op,
                        roundId=round_id, roundGeneration=generation)


class TestShapes(unittest.TestCase):
    def test_request_keeps_all_context_fields(self) -> None:
        request = _request("r1", "p1", 1)
        self.assertEqual(request.flowId, "main")
        self.assertEqual(request.stateId, "s1")
        self.assertEqual(request.player, "p1")
        self.assertEqual(request.payload, {"answer": 1})
        self.assertEqual(request.op, "submit")

    def test_reply_carries_complete_and_sealed(self) -> None:
        reply = InputReply("r1", "accepted", 3, "", True, False)
        self.assertEqual(reply.status, "accepted")
        self.assertTrue(reply.complete)
        self.assertFalse(reply.sealed)

    def test_request_is_frozen(self) -> None:
        request = _request("r1", "p1", 1)
        with self.assertRaises(Exception):
            request.player = "p2"  # type: ignore[misc]


class TestReplay(unittest.TestCase):
    def test_first_reply_is_replayed_not_rebuilt(self) -> None:
        """关键：p1 首次回复是 complete=False；p2 交完后重放 p1 仍是 False。

        若按当前轮重建，重放会报 True——那是错的：作者当时看到的就是 False。
        """
        runtime = _runtime()
        first = runtime.submit_input(_request("r1", "p1", 1, runtime=runtime))
        self.assertFalse(first.complete)
        second = runtime.submit_input(_request("r2", "p2", 2, runtime=runtime))
        self.assertTrue(second.complete)
        replay = runtime.submit_input(_request("r1", "p1", 1, runtime=runtime))
        self.assertFalse(replay.complete, "重放应返回首次回复，不是按当前轮重建")

    def test_same_id_different_content_conflicts(self) -> None:
        runtime = _runtime()
        runtime.submit_input(_request("r1", "p1", 1, runtime=runtime))
        clash = runtime.submit_input(_request("r1", "p1", 999, runtime=runtime))
        self.assertEqual(clash.status, "conflict")

    def test_same_id_different_op_conflicts(self) -> None:
        runtime = _runtime()
        runtime.submit_input(_request("r1", "p1", 1, runtime=runtime))
        clash = runtime.submit_input(_request("r1", "p1", 1, op="withdraw", runtime=runtime))
        self.assertEqual(clash.status, "conflict")

    def test_replay_still_first_after_seal(self) -> None:
        runtime = _runtime()
        runtime.submit_input(_request("r1", "p1", 1, runtime=runtime))
        runtime.submit_input(_request("r2", "p2", 2, runtime=runtime))
        runtime.seal_input_round()
        replay = runtime.submit_input(_request("r1", "p1", 1, runtime=runtime))
        self.assertFalse(replay.complete)


class TestBoundary(unittest.TestCase):
    def test_wrong_state_is_rejected(self) -> None:
        runtime = _runtime()
        bad = InputRequest(requestId="r9", matchId="m1", flowId="main",
                           stateId="s2", player="p1", payload={"answer": 1})
        self.assertEqual(runtime.submit_input(bad).status, "rejected")

    def test_cross_match_is_rejected(self) -> None:
        runtime = _runtime()
        bad = InputRequest(requestId="r8", matchId="other", flowId="main",
                           stateId="s1", player="p1", payload={"answer": 1})
        self.assertEqual(runtime.submit_input(bad).status, "rejected")

    def test_outsider_is_rejected_by_input_round(self) -> None:
        """非参与者由 `InputRound` 拒绝，本层不复制这条规则。"""
        runtime = _runtime()
        outsider = InputRequest(requestId="r10", matchId="m1", flowId="main",
                                stateId="s1", player="p3", payload={"answer": 1})
        self.assertEqual(runtime.submit_input(outsider).status, "rejected")

    def test_no_round_bound_is_rejected(self) -> None:
        payload = json.loads(
            (REF / "reference-author-package.json").read_text(encoding="utf-8"))
        compiled, _ = compile_package(
            build_package(payload), load_method_catalog(), {"profileId": "probe"})
        state = MatchState(match_id="m1", package_ref=payload["packageId"],
                           semantic_version=payload["semanticVersion"],
                           lifecycle="running", players=("p1", "p2"))
        runtime = MatchRuntime(state=state, compiled=compiled)
        # 未推进 → 没有轮
        self.assertEqual(runtime.submit_input(_request("r1", "p1", 1, runtime=runtime)).status,
                         "rejected")


if __name__ == "__main__":
    unittest.main()
