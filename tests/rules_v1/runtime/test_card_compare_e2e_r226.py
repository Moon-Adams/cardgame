"""R226 / PLAN 89：**作者入口生成的比点图 → 编译 → 真执行**，端到端。

521/522 都明确写过「**没跑**端到端：页面生成的图 → 编译 → 真执行」。
本测试补这一条：用 `applyCardCompare` **产出的完全相同的形状**
（`queryId` → 两个 `read` + 一个 `gt` + 一条出口，`basis=committed_state`），
走真实 `compile_package` → `initialize_match` → `advance_by_config`。

证明的是：**作者从页面点出来的图，内核真的吃得下、并且按 8/5 与 8/9 分别推进/不推进。**
"""

from __future__ import annotations

import sys
import unittest

sys.path.insert(0, "python")
sys.path.insert(0, "tools")

from rules_v1.compiler.compile import compile_package  # noqa: E402
from rules_v1.model.instance import MatchState  # noqa: E402
from rules_v1.model.representations import (  # noqa: E402
    AuthorPackage, Definition, export_compiled)
from rules_v1.runtime.init import initialize_match  # noqa: E402
from rules_v1.runtime.match_runtime import MatchRuntime  # noqa: E402

QUERY_ID = "cmpLeftWins"


def generated_query(left: str, right: str, field: str,
                    flow_id: str, state_id: str, target: str) -> dict:
    """**与 `cardForm.applyCardCompare` 逐字段一致**的产出（形状照抄 521 的实现）。"""
    return {
        "id": QUERY_ID,
        "expression": {
            "basis": "committed_state",
            "nodes": [
                {"id": f"{QUERY_ID}_l", "kind": "read",
                 "type": {"type": "integer"},
                 "readFrom": left, "readField": field},
                {"id": f"{QUERY_ID}_r", "kind": "read",
                 "type": {"type": "integer"},
                 "readFrom": right, "readField": field},
                {"id": f"{QUERY_ID}_gt", "kind": "tool",
                 "type": {"type": "bool"}, "tool": "gt",
                 "args": [{"param": "a", "from": f"{QUERY_ID}_l"},
                          {"param": "b", "from": f"{QUERY_ID}_r"}]},
            ],
            "exits": [{
                "id": f"{QUERY_ID}_true", "flow": flow_id,
                "state": state_id, "condition": f"{QUERY_ID}_gt",
                "target": target,
            }],
        },
    }


def build(doc: dict) -> AuthorPackage:
    return AuthorPackage(
        schemaVersion="0.2.5", semanticVersion="0.2.5",
        packageId="pkg-e2e", revision=1,
        definitions=tuple(
            Definition(kind=str(one.get("kind", "") or ""),
                       id=str(one.get("id", "") or ""),
                       body=one.get("body"))
            for one in (doc.get("definitions") or ())
        ),
        flows=tuple(doc.get("flows") or ()),
        queries=tuple(doc.get("queries") or ()),
        initialSetup=doc.get("initialSetup"),
    )


def authored_doc(right_rank: int | None = None) -> dict:
    """作者视角的完整包：两牌 + 摆放 + 页面生成的比点查询。"""
    right: dict = {"id": "right", "definitionId": "playingCard"}
    if right_rank is not None:
        right["values"] = {"rank": right_rank}
    return {
        "schemaVersion": "0.2.5", "semanticVersion": "0.2.5",
        "definitions": [
            {"kind": "material", "id": "playingCard",
             "body": {"cardAttributes": {
                 "rank": {"type": "integer", "default": 5}}}},
            {"kind": "region", "id": "table"},
        ],
        "flows": [{"id": "main", "states": ["s1", "s2"]}],
        "initialSetup": {
            "cards": [
                {"id": "left", "definitionId": "playingCard",
                 "values": {"rank": 8}},
                right,
            ],
            "placements": [
                {"member": "left", "region": "table"},
                {"member": "right", "region": "table"},
            ],
        },
        "queries": [generated_query("left", "right", "rank", "main", "s1", "s2")],
    }


def play(right_rank: int | None = None):
    package = build(authored_doc(right_rank))
    compiled, diagnostics = compile_package(package, {}, {})
    assert compiled is not None, [d.message for d in diagnostics]
    index = export_compiled(compiled)["cardIndex"]
    result = initialize_match(package, "m1", card_index=index)
    return MatchRuntime(compiled=compiled, state=result.state)


class GeneratedCompareEndToEndTest(unittest.TestCase):
    def test_generated_query_compiles(self):
        """**作者点出来的图必须能编译**（这一条 521 只用 TS 单测验过形态）。"""
        compiled, diagnostics = compile_package(
            build(authored_doc()), {}, {})
        self.assertIsNotNone(
            compiled,
            "作者入口生成的图被拒：" + str([d.message for d in diagnostics])[:400])

    def test_card_index_is_complete(self):
        compiled, _ = compile_package(build(authored_doc()), {}, {})
        index = export_compiled(compiled)["cardIndex"]
        self.assertEqual(index["instances"]["left"]["initialValues"],
                         {"rank": 8})
        self.assertEqual(index["instances"]["right"]["initialValues"],
                         {"rank": 5})

    def test_eight_beats_five_and_moves_to_s2(self):
        """**8 > 5 → 真的从 s1 走到 s2**。"""
        rt = play()
        batch = rt.advance_by_config(rt.condition_values(), "main")
        self.assertEqual(rt.flow_states.get("main"), "s2",
                         f"没走到 s2：{dict(rt.flow_states)} / "
                         f"{getattr(batch, 'kind', '')}")
        self.assertEqual(getattr(batch, "kind", ""), "awarded",
                         str(getattr(batch, "outcome", "")))

    def test_eight_loses_to_nine_and_stays(self):
        """**8 < 9 → 不推进**。"""
        rt = play(9)
        rt.advance_by_config(rt.condition_values(), "main")
        self.assertEqual(rt.flow_states.get("main"), "s1",
                         f"不该推进：{dict(rt.flow_states)}")

    def test_eight_ties_eight_and_stays(self):
        """**8 == 8 → 不推进**（`gt` 严格大于）。"""
        rt = play(8)
        rt.advance_by_config(rt.condition_values(), "main")
        self.assertEqual(rt.flow_states.get("main"), "s1",
                         f"平局不该推进：{dict(rt.flow_states)}")

    def test_explicit_zero_reaches_the_comparison(self):
        """显式 0 一路传到比点：0 > 5 为假 → 不动。"""
        package = build(authored_doc())
        package = AuthorPackage(
            schemaVersion=package.schemaVersion,
            semanticVersion=package.semanticVersion,
            packageId=package.packageId, revision=package.revision,
            definitions=package.definitions, flows=package.flows,
            queries=package.queries,
            initialSetup={"cards": [
                {"id": "left", "definitionId": "playingCard",
                 "values": {"rank": 0}},
                {"id": "right", "definitionId": "playingCard"},
            ], "placements": [
                {"member": "left", "region": "table"},
                {"member": "right", "region": "table"},
            ]},
        )
        compiled, diagnostics = compile_package(package, {}, {})
        self.assertIsNotNone(compiled, [d.message for d in diagnostics])
        index = export_compiled(compiled)["cardIndex"]
        self.assertEqual(index["instances"]["left"]["initialValues"],
                         {"rank": 0})
        result = initialize_match(package, "m1", card_index=index)
        rt = MatchRuntime(compiled=compiled, state=result.state)
        rt.advance_by_config(rt.condition_values(), "main")
        self.assertEqual(rt.flow_states.get("main"), "s1",
                         "0 > 5 为假，不该推进")


class ExternalValuesCannotOverrideTest(unittest.TestCase):
    """**R227/89**：C 227 报「普通执行仍接受外部点数」。

    调用方塞一份 8/5 给 `advance_by_config`，不能让它绕过本局状态——
    实例 id 是本局身份，它的值只能来自本局。
    """

    def test_external_points_do_not_override_the_match(self):
        """本局是 8/9（不该推进），外部塞 8/5（该推进）→ **必须不推进**。"""
        rt = play(9)
        spoofed = {"left": {"rank": 8}, "right": {"rank": 5}}
        rt.advance_by_config(spoofed, "main")
        self.assertEqual(
            rt.flow_states.get("main"), "s1",
            "外部点数把 8/9 改成了 8/5 —— 本局值没被优先")

    def test_external_points_cannot_block_a_real_win(self):
        """本局是 8/5（该推进），外部塞 8/9（不该推进）→ **仍然推进**。"""
        rt = play()
        spoofed = {"left": {"rank": 8}, "right": {"rank": 9}}
        rt.advance_by_config(spoofed, "main")
        self.assertEqual(
            rt.flow_states.get("main"), "s2",
            "外部点数挡住了本局真实的分胜")

    def test_non_card_objects_still_come_from_the_caller(self):
        """**不是卡牌实例的对象**仍按调用方给的走（区域值通路不受影响）。"""
        rt = play(9)
        spoofed = {"table": {"members": ("left", "right")},
                   "left": {"rank": 8}, "right": {"rank": 5}}
        rt.advance_by_config(spoofed, "main")
        # 卡牌被本局覆盖（8/9 → 不推进），table 由调用方给
        self.assertEqual(rt.flow_states.get("main"), "s1")

    def test_missing_bucket_cannot_be_filled_by_the_caller(self):
        """**R228 缺桶场景**：本局**没有**该实例的桶时，外来值也不能顶上去。

        C 228 第 4 条点名我 525 的做法：「只遍历仍存在的本局桶，**无法保护缺桶场景**」。
        这里把本局 `cardValues` 整个清空，再塞一份 8/5 进去 ——
        按 C 的要求「缺桶按已有读取失败诊断退出」，**不该**因此判定成功。
        """
        package = build(authored_doc())
        compiled, _ = compile_package(package, {}, {})
        index = export_compiled(compiled)["cardIndex"]
        package_no_values = AuthorPackage(
            schemaVersion=package.schemaVersion,
            semanticVersion=package.semanticVersion,
            packageId=package.packageId, revision=package.revision,
            definitions=package.definitions, flows=package.flows,
            queries=package.queries, initialSetup=package.initialSetup)
        result = initialize_match(package_no_values, "m1", card_index=index)
        # **把本局卡牌值清空** —— 模拟"缺桶"
        state = MatchState(match_id="m1", package_ref={},
                           semantic_version="1.0.0", cardValues={},
                           regions=result.state.regions,
                           placements=result.state.placements,
                           lifecycle="active")
        rt = MatchRuntime(compiled=compiled, state=state)
        before = dict(rt.flow_states)
        # 外来值塞 8/5（若被采用就会推进到 s2）
        rt.advance_by_config({"left": {"rank": 8},
                              "right": {"rank": 5}}, "main")
        self.assertEqual(
            rt.flow_states, before,
            "缺桶时外来点数把判定推上去了 —— 卡牌字段没被彻底移除")


if __name__ == "__main__":
    unittest.main()
