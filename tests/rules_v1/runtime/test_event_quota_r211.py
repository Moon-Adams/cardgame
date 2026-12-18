"""R211 / PLAN 86 第 1 步：`event.quota` 的**形状与版本门**（0.2.4 候选）。

契约（B 已发布 `frozen=false`，DS 不改 schema）：
- `quota` 可省（= **不限次**，不是 0）；
- `max` 必填、**非负整数**，`0` 合法但始终超限；
- `period` 省略 = 状态事件本实状态实例 / 全局事件本局；
- `owner` 省略 = 本事件共享。

**版本纪律**：`quota` 只在 0.2.4 合法；旧版出现 quota 必须**显式升级**，不静默执行。
"""

from __future__ import annotations

import json
import pathlib
import sys
import unittest

sys.path.insert(0, "python")
sys.path.insert(0, "tools")

from compile_run_driver import build_package  # noqa: E402
from rules_v1.compiler import compile_package  # noqa: E402
from rules_v1.model.loader import load_method_catalog  # noqa: E402

BASE = json.loads(pathlib.Path(
    "reports/deepseek/_fixture_r202_batch.json").read_text(encoding="utf-8"))


def compile_with(quota=..., version="0.2.4", event_index=0,
                 declare_query=None, input_rounds=None):
    """在 `BASE` 的事件上挂/去掉 quota 再编译。

    `quota=...`（省略号）表示**不动**；`quota=None` 表示挂**显式 null**。
    `declare_query` / `input_rounds` 用于**真实声明**可引用目标 ——
    R212 之后引用必须指向真实声明，不能再写不存在的 `q1`/`r1`。
    """
    doc = json.loads(json.dumps(BASE))
    doc["schemaVersion"] = version
    doc["semanticVersion"] = version
    event = doc["events"][event_index]
    if quota is ...:
        event.pop("quota", None)
    else:
        event["quota"] = quota
    if declare_query is not None:
        queries = list(doc.get("queries") or [])
        # **R213-QUOTAREF01**：可引用的是**真的被编译成表达式**的条目 ——
        # 键名必须是 `expression`（`graph` 不是编译器读取的载荷）。
        queries.append({"id": declare_query,
                        "expression": json.loads(json.dumps(
                            doc["events"][0]["condition"]["graph"]))})
        doc["queries"] = queries
    if input_rounds is not None:
        # 轮参与者必须是**已定义的 player**；夹具只有 material，这里补一个真实玩家
        doc["definitions"] = list(doc["definitions"]) + [
            {"kind": "player", "id": "p1"}]
        doc["flows"][0]["inputRounds"] = [
            {"id": one, "mode": "all", "stateId": "s1",
             "participantRefs": ["p1"]}
            for one in input_rounds]
    return compile_package(build_package(doc), load_method_catalog(), {})


def codes(diagnostics):
    return [d.code for d in diagnostics]


class PositiveTest(unittest.TestCase):
    def test_minimal_quota_compiles(self):
        compiled, diagnostics = compile_with({"max": 1})
        self.assertIsNotNone(compiled, codes(diagnostics)[:3])
        # **eventIndex 保 quota**（86 裁决要读）
        self.assertEqual(compiled.eventIndex["ev1"]["quota"], {"max": 1})

    def test_omitted_quota_means_unlimited(self):
        compiled, diagnostics = compile_with(...)
        self.assertIsNotNone(compiled, codes(diagnostics)[:3])
        self.assertNotIn("quota", compiled.eventIndex["ev1"])

    def test_max_zero_is_legal_but_always_over(self):
        """`max:0` **合法**（0 始终超限是运行期语义，不是编译错误）。"""
        compiled, diagnostics = compile_with({"max": 0})
        self.assertIsNotNone(compiled, codes(diagnostics)[:3])
        self.assertEqual(compiled.eventIndex["ev1"]["quota"]["max"], 0)

    def test_period_and_owner_forms(self):
        """形状合法的组合 —— 引用目标都用真实声明（R212/R213/R214）。

        **`playerExpr`/`playersExpr` 不在正例里**：R214 明确它们要
        「尚无玩家值输出绑定」的具名拒绝（见 `QuotaRefTest`）。
        """
        for quota in (
            {"max": 1, "period": "state"},
            {"max": 1, "period": "flow"},
            {"max": 1, "period": "match"},
            {"max": 2, "period": {"roundId": "r1"}},
            {"max": 1, "owner": "actor"},
            {"max": 1, "owner": "proposer"},
            {"max": 1, "period": "match", "owner": "actor"},
        ):
            # 声明 quota 里引用到的目标，否则会被引用检查正当拒绝
            compiled, diagnostics = compile_with(
                quota,
                input_rounds=["r1"] if "r1" in json.dumps(quota) else None)
            self.assertIsNotNone(compiled, f"{quota} 应能编译：{codes(diagnostics)[:2]}")


class QuotaRefTest(unittest.TestCase):
    """**R212-QUOTEREF01**：引用必须指向**真实声明**（不是形状对就行）。"""

    def test_undeclared_player_expr_is_rejected(self):
        """我 211 的旧测试用了不存在的 `q1` —— 那是**负例**。"""
        for key in ("playerExpr", "playersExpr"):
            compiled, diagnostics = compile_with({"max": 1, "owner": {key: "q9"}})
            self.assertIsNone(compiled, f"未声明 {key}=q9 应被拒")
            self.assertIn("COMPILE-010", codes(diagnostics))
            paths = [str(getattr(d.source, "fieldPath", "") or "")
                     for d in diagnostics]
            self.assertTrue(any(f"quota.owner.{key}" in p for p in paths),
                            f"诊断应定位 quota.owner.{key}，实得 {paths[:3]}")

    def test_declared_player_expr_is_rejected_without_output_binding(self):
        """**R214-QUOTAREF01**：有表达式 ≠ 有**玩家值输出**。

        `_check_expressions` 只把条件/查询的**布尔正常出口**绑定到条件与状态流转，
        **不产出"一名玩家"或"玩家集合"这样的值**。所以即使 `q1` 真的被编译成表达式，
        `playerExpr: q1` 也必须**具名拒绝** —— 不能因为有条目就当玩家来源。
        """
        compiled, diagnostics = compile_with(
            {"max": 1, "owner": {"playerExpr": "q1"}}, declare_query="q1")
        self.assertIsNone(compiled, "有表达式不代表有玩家值输出")
        self.assertIn("COMPILE-010", codes(diagnostics))
        text = " ".join(d.message for d in diagnostics)
        self.assertIn("玩家值输出", text)
        paths = [str(getattr(d.source, "fieldPath", "") or "") for d in diagnostics]
        self.assertTrue(any("quota.owner.playerExpr" in p for p in paths),
                        f"诊断应定位 quota.owner.playerExpr，实得 {paths[:3]}")

    def test_players_expr_also_rejected(self):
        compiled, diagnostics = compile_with(
            {"max": 1, "owner": {"playersExpr": "q1"}}, declare_query="q1")
        self.assertIsNone(compiled)
        text = " ".join(d.message for d in diagnostics)
        self.assertIn("玩家集合", text)

    def test_undeclared_round_is_rejected(self):
        """`roundId` 必须是**该事件作用域内**真实声明的轮。"""
        compiled, diagnostics = compile_with(
            {"max": 1, "period": {"roundId": "r9"}})
        self.assertIsNone(compiled, "未声明 r9 应被拒")
        self.assertIn("COMPILE-010", codes(diagnostics))

    def test_declared_round_is_accepted(self):
        compiled, diagnostics = compile_with(
            {"max": 1, "period": {"roundId": "r1"}}, input_rounds=["r1"])
        self.assertIsNotNone(compiled, codes(diagnostics)[:3])

    def test_round_must_be_in_the_events_own_flow(self):
        """**R213-QUOTAREF01**：有 `flowId` 的事件**只查该 flow**。

        别条流程声明的轮**不能**让本事件通过 —— 禁止回退到"所有流程的并集"。
        """
        doc = json.loads(json.dumps(BASE))
        doc["schemaVersion"] = "0.2.4"
        doc["semanticVersion"] = "0.2.4"
        # 主流程**不声明**轮；另一条流程声明 r9
        doc["flows"] = [
            {"id": "main", "states": ["s1", "s2"]},
            {"id": "other", "states": ["t1"],
             "inputRounds": [{"id": "r9", "mode": "all", "stateId": "t1",
                              "participantRefs": ["p1"]}]},
        ]
        doc["definitions"] = list(doc["definitions"]) + [
            {"kind": "player", "id": "p1"}]
        doc["events"][0]["quota"] = {"max": 1, "period": {"roundId": "r9"}}
        compiled, diagnostics = compile_package(
            build_package(doc), load_method_catalog(), {})
        self.assertIsNone(compiled, "别条流程的轮不该让 main 的事件通过")
        self.assertIn("COMPILE-010", codes(diagnostics))

    def test_query_graph_is_not_an_executable_expression(self):
        """**R213**：`queries[].graph` **不是**编译器读取的 `expression`。

        把 `graph` 当"已声明结果"就会放过本不该通过的引用。
        """
        doc = json.loads(json.dumps(BASE))
        doc["schemaVersion"] = "0.2.4"
        doc["semanticVersion"] = "0.2.4"
        doc["queries"] = [{
            "id": "q1",
            # **只有 graph、没有 expression** → 不是可执行表达式
            "graph": json.loads(json.dumps(
                doc["events"][0]["condition"]["graph"])),
        }]
        doc["events"][0]["quota"] = {"max": 1,
                                     "owner": {"playerExpr": "q1"}}
        compiled, diagnostics = compile_package(
            build_package(doc), load_method_catalog(), {})
        self.assertIsNone(compiled, "只有 graph 的查询不该被当成可引用表达式")
        self.assertIn("COMPILE-010", codes(diagnostics))


class VersionGateTest(unittest.TestCase):
    def test_old_version_with_quota_is_explicit_upgrade(self):
        """**旧版本出现 quota → 显式升级错误**（不能静默执行）。"""
        for version in ("0.2.3", "0.2.2", "0.1.9"):
            compiled, diagnostics = compile_with({"max": 1}, version=version)
            self.assertIsNone(compiled, f"{version} 不该接受 quota")
            self.assertIn("COMPILE-009", codes(diagnostics), version)
            text = " ".join(d.message for d in diagnostics)
            self.assertIn("0.2.4", text, f"{version} 的提示应指明升级目标")

    def test_0_2_3_still_accepts_trigger_without_quota(self):
        """0.2.3 仍正常（只多 trigger）—— 不能因为加了 quota 就伤到它。"""
        doc = json.loads(json.dumps(BASE))
        doc["schemaVersion"] = "0.2.3"
        doc["semanticVersion"] = "0.2.3"
        compiled, diagnostics = compile_package(
            build_package(doc), load_method_catalog(), {})
        self.assertIsNotNone(compiled, codes(diagnostics)[:3])


class ShapeTest(unittest.TestCase):
    def test_explicit_null_is_not_omitted(self):
        """**显式 null 不是"省略"**。"""
        compiled, diagnostics = compile_with(None)
        self.assertIsNone(compiled)
        self.assertIn("COMPILE-009", codes(diagnostics))

    def test_max_is_required(self):
        compiled, diagnostics = compile_with({"period": "match"})
        self.assertIsNone(compiled)
        self.assertIn("COMPILE-009", codes(diagnostics))
        self.assertIn("max", " ".join(d.message for d in diagnostics))

    def test_max_rejects_bool_negative_float_string(self):
        for bad in (True, False, -1, 1.5, "1", [], {}):
            compiled, diagnostics = compile_with({"max": bad})
            self.assertIsNone(compiled, f"max={bad!r} 应被拒")
            self.assertIn("COMPILE-009", codes(diagnostics), f"max={bad!r}")

    def test_unknown_quota_field(self):
        compiled, diagnostics = compile_with({"max": 1, "extra": 2})
        self.assertIsNone(compiled)
        self.assertIn("COMPILE-009", codes(diagnostics))

    def test_bad_period(self):
        for bad in ("round", 5, [], {}, {"roundId": ""}, {"roundId": 5},
                    {"roundId": "r1", "x": 1}):
            compiled, diagnostics = compile_with({"max": 1, "period": bad})
            self.assertIsNone(compiled, f"period={bad!r} 应被拒")

    def test_bad_owner(self):
        for bad in ("owner", 5, [], {}, {"playerExpr": ""}, {"playerExpr": 5},
                    {"playerExpr": "q1", "playersExpr": "q2"}):
            compiled, diagnostics = compile_with({"max": 1, "owner": bad})
            self.assertIsNone(compiled, f"owner={bad!r} 应被拒")

    def test_diagnostic_locates_the_field(self):
        """诊断要**定位**到具体字段（作者才知道改哪）。"""
        compiled, diagnostics = compile_with({"max": -3})
        self.assertIsNone(compiled)
        paths = [str(getattr(d.source, "fieldPath", "") or "") for d in diagnostics]
        self.assertTrue(any("quota.max" in p for p in paths),
                        f"诊断应定位到 quota.max，实得 {paths[:3]}")


if __name__ == "__main__":
    unittest.main()
