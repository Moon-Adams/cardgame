"""89 · 运行期核心：候选查询、越区拒绝、封口复核。

PLAN 第 2 条的三条要求各测一条：
- `card_choices_for(player)` 按该玩家区域成员顺序、只留本局有效牌；
- `submit_input` 越区/失效牌**拒绝**且**保留提交机会**；
- `seal_input_round` **锁前复核**：选择已移出就**退回该玩家重选**，
  其他有效输入保留。
"""
from __future__ import annotations

import json
import pathlib
import sys
import unittest

sys.path.insert(0, "python")
sys.path.insert(0, "tools")
sys.stdout.reconfigure(encoding="utf-8")

from compile_run_driver import build_package  # noqa: E402
from rules_v1.compiler.compile import compile_package  # noqa: E402
from rules_v1.runtime.input_request import InputRequest  # noqa: E402
from rules_v1.runtime.match_runtime import MatchRuntime  # noqa: E402
from rules_v1.runtime.init import initialize_match  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parents[3]
SAMPLE = (ROOT / "reports/codex/workflow/20261201-r314-probe-and-88"
          / "author-example.json")
CATALOG = ROOT / "packages/contracts/schema/rules-v1/0.2.11/method-catalog.json"


def _runtime() -> MatchRuntime:
    document = json.loads(SAMPLE.read_text(encoding="utf-8"))
    compiled, diagnostics = compile_package(
        build_package(document),
        json.loads(CATALOG.read_text(encoding="utf-8")), {})
    if compiled is None:
        raise unittest.SkipTest(
            f"C 的样例还没编译通过：{[getattr(d, 'code', '') for d in diagnostics][:3]}")
    package = build_package(document)
    state = initialize_match(package, match_id="m1",
                             card_index=compiled.cardIndex).state
    runtime = MatchRuntime(state=state, compiled=compiled)
    runtime.bind_input_round("main")
    return runtime


def _request(runtime: MatchRuntime, rid: str, player: str, card: str):
    binding = runtime.input_binding or {}
    return InputRequest(
        requestId=rid, matchId=runtime.state.match_id,
        flowId=str(binding.get("flowId")), stateId=str(binding.get("stateId")),
        roundId=runtime.input_round.round_id,
        roundGeneration=runtime.input_round.view_generation,
        op="submit", player=player, payload={"cardId": card},
    )


class TestCandidates(unittest.TestCase):

    def test_choices_follow_region_order(self):
        runtime = _runtime()
        self.assertEqual(runtime.card_choices_for("p1"), ("a3", "a9"),
                         "p1 应按 tableA 的摆放顺序拿到 a3、a9")
        self.assertEqual(runtime.card_choices_for("p2"), ("b6",),
                         "p2 只有 b6")

    def test_unknown_player_has_no_choices(self):
        runtime = _runtime()
        self.assertEqual(runtime.card_choices_for("nobody"), (),
                         "没参与的玩家没有候选（空就是空，不退回全部牌）")


class TestSubmitValidation(unittest.TestCase):

    def test_cross_region_card_is_rejected(self):
        runtime = _runtime()
        reply = runtime.submit_input(_request(runtime, "r1", "p1", "b6"))
        self.assertEqual(reply.status, "rejected", reply)
        self.assertIn("tableA", reply.publicReason,
                      f"要说清不在你的取牌区：{reply.publicReason}")

    def test_rejection_keeps_the_chance_to_submit(self):
        """被拒**不算提交过** —— 随后交一张合法的还能过。"""
        runtime = _runtime()
        runtime.submit_input(_request(runtime, "r1", "p1", "b6"))
        good = runtime.submit_input(_request(runtime, "r2", "p1", "a3"))
        self.assertEqual(good.status, "accepted", good)

    def test_stale_card_is_rejected(self):
        runtime = _runtime()
        reply = runtime.submit_input(_request(runtime, "r1", "p1", "nope"))
        self.assertEqual(reply.status, "rejected", reply)

    def test_legal_card_is_accepted(self):
        runtime = _runtime()
        reply = runtime.submit_input(_request(runtime, "r1", "p1", "a9"))
        self.assertEqual(reply.status, "accepted", reply)


class TestSealRecheck(unittest.TestCase):

    def test_seal_freezes_both_choices(self):
        runtime = _runtime()
        runtime.submit_input(_request(runtime, "r1", "p1", "a9"))
        runtime.submit_input(_request(runtime, "r2", "p2", "b6"))
        sealed = runtime.seal_input_round()
        self.assertTrue(sealed, "双方齐备应能封口")
        self.assertEqual(sealed["p1"]["cardId"], "a9")
        self.assertEqual(sealed["p2"]["cardId"], "b6")

    def test_seal_sends_back_only_the_stale_player(self):
        """锁前复核：某人选的牌被移出取牌区 → **只退回他**，另一个保留。"""
        runtime = _runtime()
        runtime.submit_input(_request(runtime, "r1", "p1", "a9"))
        runtime.submit_input(_request(runtime, "r2", "p2", "b6"))
        # 把 a9 从 tableA 移走（模拟别的事项把它挪了）。
        # `state.regions` 是**普通字典**、单个区域是**冻结**的 `RegionState`，
        # 所以复制字典 + `dataclasses.replace` 造新区域，不原地改。
        import dataclasses
        regions = dict(runtime.state.regions)
        table = regions["tableA"]
        regions["tableA"] = dataclasses.replace(
            table, members=tuple(one for one in table.members if one != "a9"))
        runtime.state = dataclasses.replace(runtime.state, regions=regions)
        sealed = runtime.seal_input_round()
        self.assertEqual(sealed, {}, "有失效选择时**不该**封口")
        self.assertFalse(runtime.input_sealed)
        # p2 的提交要保留：重新交 p1 的牌后能封口
        runtime.submit_input(_request(runtime, "r3", "p1", "a3"))
        sealed = runtime.seal_input_round()
        self.assertEqual(sealed.get("p1", {}).get("cardId"), "a3",
                         "退回后重选应生效")
        self.assertEqual(sealed.get("p2", {}).get("cardId"), "b6",
                         "另一个人的提交必须保留")


if __name__ == "__main__":
    unittest.main()
