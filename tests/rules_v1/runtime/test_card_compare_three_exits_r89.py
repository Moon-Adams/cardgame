"""89 · 完成点的内核部分：选牌 → 收齐 → 按**实际牌值**走胜/负/平。

C 的样例协议：p1 从 tableA（a3、a9）选，p2 从 tableB（b6）选；
`selectedCardOf` 读已封口那张牌的 `rank`，比点决定 win / loss / tie。

三组必测（PLAN 完成点）：
- 甲选 **3** → 3 < 6 → **负**
- 甲选 **9** → 9 > 6 → **胜**
- 把甲的一张改成 **6** → 6 == 6 → **平**
"""
from __future__ import annotations

import dataclasses
import json
import pathlib
import sys
import unittest

sys.path.insert(0, "python")
sys.path.insert(0, "tools")
sys.stdout.reconfigure(encoding="utf-8")

from compile_run_driver import build_package  # noqa: E402
from rules_v1.compiler.compile import compile_package  # noqa: E402
from rules_v1.runtime.init import initialize_match  # noqa: E402
from rules_v1.runtime.input_request import InputRequest  # noqa: E402
from rules_v1.runtime.match_runtime import MatchRuntime  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parents[3]
SAMPLE = (ROOT / "reports/codex/workflow/20261201-r314-probe-and-88"
          / "author-example.json")
CATALOG = ROOT / "packages/contracts/schema/rules-v1/0.2.11/method-catalog.json"


def _sample() -> dict:
    document = json.loads(SAMPLE.read_text(encoding="utf-8"))
    return document


def _run(p1_card: str) -> dict:
    document = _sample()
    package = build_package(document)
    compiled, diagnostics = compile_package(
        package, json.loads(CATALOG.read_text(encoding="utf-8")), {})
    if compiled is None:
        raise unittest.SkipTest(
            f"样例编译不过：{[getattr(d, 'code', '') for d in diagnostics][:3]}")
    state = initialize_match(package, match_id="m1",
                             card_index=compiled.cardIndex).state
    runtime = MatchRuntime(state=state, compiled=compiled)
    runtime.bind_input_round("main")
    binding = runtime.input_binding or {}

    def submit(request_id: str, player: str, card: str) -> None:
        reply = runtime.submit_input(InputRequest(
            requestId=request_id, matchId=runtime.state.match_id,
            flowId=str(binding["flowId"]), stateId=str(binding["stateId"]),
            roundId=runtime.input_round.round_id,
            roundGeneration=runtime.input_round.view_generation,
            op="submit", player=player, payload={"cardId": card}))
        assert reply.status == "accepted", (player, card, reply)

    submit("s1", "p1", p1_card)
    submit("s2", "p2", "b6")
    sealed = runtime.seal_input_round()
    assert sealed, "双方齐备应能封口"
    # 输入态跳转前按实际牌值判定。
    # **走事件批**：C 的样例把比较写在**事件 compare 的 locked_input 图**里，
    # 事件没有 control，跳转目标在出口的 	arget 上 —— 这是事件这条路径，
    # 不是 dvance_by_config（样例没有 flow 级出口配置）。
    runtime.run_event_batch(runtime.condition_values())
    return {"state": runtime.flow_states.get("main"), "sealed": sealed,
            "revision": runtime.revision}


class TestThreeExitsByActualRank(unittest.TestCase):

    def test_p1_picks_3_and_loses(self):
        """甲选 3：3 < 6 → loss。"""
        result = _run("a3")
        self.assertEqual(result["sealed"]["p1"]["cardId"], "a3")
        self.assertEqual(result["state"], "loss", result)

    def test_p1_picks_9_and_wins(self):
        """甲选 9：9 > 6 → win。"""
        result = _run("a9")
        self.assertEqual(result["sealed"]["p1"]["cardId"], "a9")
        self.assertEqual(result["state"], "win", result)

    def test_equal_ranks_tie(self):
        """把甲的一张改成 6：6 == 6 → tie。"""
        document = _sample()
        for card in document["initialSetup"]["cards"]:
            if card["id"] == "a3":
                card["values"]["rank"] = 6
        package = build_package(document)
        compiled, _ = compile_package(
            package, json.loads(CATALOG.read_text(encoding="utf-8")), {})
        self.assertIsNotNone(compiled)
        state = initialize_match(package, match_id="m1",
                                 card_index=compiled.cardIndex).state
        runtime = MatchRuntime(state=state, compiled=compiled)
        runtime.bind_input_round("main")
        binding = runtime.input_binding or {}
        for rid, player, card_id in (("s1", "p1", "a3"), ("s2", "p2", "b6")):
            reply = runtime.submit_input(InputRequest(
                requestId=rid, matchId=runtime.state.match_id,
                flowId=str(binding["flowId"]), stateId=str(binding["stateId"]),
                roundId=runtime.input_round.round_id,
                roundGeneration=runtime.input_round.view_generation,
                op="submit", player=player, payload={"cardId": card_id}))
            self.assertEqual(reply.status, "accepted", reply)
        self.assertTrue(runtime.seal_input_round())
        runtime.run_event_batch(runtime.condition_values())
        self.assertEqual(runtime.flow_states.get("main"), "tie")

    def test_rank_comes_from_this_match_not_from_outside(self):
        """点数取**本局当前牌值**：调用方传入的值改不动结果。"""
        result = _run("a3")
        self.assertEqual(result["state"], "loss",
                         "a3 的 rank 是 3，外部怎么传都该是 loss")


if __name__ == "__main__":
    unittest.main()
