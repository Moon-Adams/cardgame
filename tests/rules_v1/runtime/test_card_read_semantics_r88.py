"""88 · PLAN 的语义差异判据：改 first 从 p1 读成 p2，两人出不同点数也应走平。

PLAN 原话：「验一次**有语义差异的修改**：改 first 从 p1 读成 p2，第二节点维持
p2，两人提交不同点数也应走平。」

**为什么这条能区分"真生效"与"只是存了"**：
- 原样（first 读 p1、second 读 p2）时，甲出 a3 → **loss**、a9 → **win**；
- 把 first 改成也读 p2 之后，甲的牌值被读成 b6 的 6 → 6 vs 6 → **tie**。

若编辑器只是把改动存进文档、而运行期没真的用它，修改后仍会是 win/loss。
"""
from __future__ import annotations

import copy
import json
import pathlib
import sys
import unittest

sys.path.insert(0, "python")
sys.path.insert(0, "tools")
sys.stdout.reconfigure(encoding="utf-8")

from compile_run_driver import build_package  # noqa: E402
from rules_v1.compiler.compile import compile_package  # noqa: E402
from rules_v1.runtime.match_runtime import MatchRuntime  # noqa: E402
from rules_v1.runtime.init import initialize_match  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parents[3]
SAMPLE = (ROOT / "reports/codex/workflow/20261201-r314-probe-and-88"
          / "author-example.json")
CATALOG = ROOT / "packages/contracts/schema/rules-v1/0.2.11/method-catalog.json"


def _compiled(document: dict):
    compiled, diagnostics = compile_package(
        build_package(document),
        json.loads(CATALOG.read_text(encoding="utf-8")), {})
    if compiled is None:
        raise AssertionError([getattr(d, "message", "") for d in diagnostics])
    return compiled


def _play(document: dict, p1_card: str) -> str:
    """走真实运行：两人提交、封印、事件批，返回流程最终状态。"""
    compiled = _compiled(document)
    runtime = MatchRuntime(
        state=initialize_match(
            build_package(document), match_id="tie", card_index=compiled.cardIndex
        ).state,
        compiled=compiled)
    runtime.bind_input_round("main")
    for player, card in (("p1", p1_card), ("p2", "b6")):
        from rules_v1.runtime.input_request import InputRequest
        round_object = runtime.input_round
        runtime.submit_input(InputRequest(
            requestId=f"{player}-1", matchId=runtime.state.match_id,
            flowId="main", stateId="choose",
            roundId=round_object.round_id,
            roundGeneration=round_object.view_generation,
            op="submit", player=player, payload={"cardId": card}))
    sealed = runtime.seal_input_round()
    assert sealed, "两人齐备后应当封口"
    runtime.run_event_batch(runtime.condition_values())
    return str(runtime.flow_states.get("main") or "")


def _with_first_reading(player: str) -> dict:
    document = copy.deepcopy(json.loads(SAMPLE.read_text(encoding="utf-8")))
    graph = document["events"][0]["condition"]["graph"]
    for node in graph["nodes"]:
        if node.get("kind") == "read" and node.get("id") == "first":
            node["readFrom"] = {"selectedCardOf": player, "inputField": "cardId"}
    return document


class TestSemanticDifference(unittest.TestCase):

    def test_original_readings_give_win_and_loss(self):
        """原样：first 读 p1、second 读 p2 → a3 负、a9 胜。"""
        document = _with_first_reading("p1")
        self.assertEqual(_play(document, "a3"), "loss")
        self.assertEqual(_play(document, "a9"), "win")

    def test_both_reading_p2_gives_tie_even_with_different_cards(self):
        """**PLAN 的判据**：first 也读 p2（=b6，6 点）→ 甲出什么都是平。"""
        document = _with_first_reading("p2")
        self.assertEqual(_play(document, "a3"), "tie",
                         "3 被读成 b6 的 6，6 vs 6 应当平")
        self.assertEqual(_play(document, "a9"), "tie",
                         "9 被读成 b6 的 6，6 vs 6 应当平")

    def test_the_second_node_is_untouched(self):
        """改 first 不能连带改 second（编辑器的"只更新选中节点"）。"""
        document = _with_first_reading("p2")
        graph = document["events"][0]["condition"]["graph"]
        second = [n for n in graph["nodes"] if n.get("id") == "second"][0]
        self.assertEqual(second["readFrom"],
                         {"selectedCardOf": "p2", "inputField": "cardId"})

    def test_three_exits_are_preserved(self):
        """改完读节点后，三个出口仍在。"""
        document = _with_first_reading("p2")
        graph = document["events"][0]["condition"]["graph"]
        targets = [str(exit_.get("target")) for exit_ in graph["exits"]]
        self.assertEqual(targets, ["win", "loss", "tie"])


if __name__ == "__main__":
    unittest.main()
