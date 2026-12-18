"""R248 / 89 第 4 项：`resets` 的**重置值**要符合字段声明类型与值域。

契约第 3 条：「`resets` 按具体 invocation ID **给重置值**，该调用在作者配置的支付或
结果段达到时执行」「编译时核…**允许的 reset 操作及值域**」。

579 只做了"resets 必须是对象、调用 id 非空不含空白"，**重置值本身没校验** ——
也就是说 `{"uses": {"recycleUses": "abc"}}` 能给一个 integer 字段配一个字符串重置值并编译通过。
本轮把它接上。
"""

from __future__ import annotations

import sys
import unittest

sys.path.insert(0, "python")
sys.path.insert(0, "tools")

from rules_v1.compiler.compile import compile_package  # noqa: E402
from rules_v1.model.representations import AuthorPackage, Definition  # noqa: E402


# **R265**：`resets` 的 invocation 必须真实存在，且该方法要"运行端已接入"。
# 这里用运行端真的接了的方法（`EXECUTABLE_METHODS` 里的 `Z.FACE`）。
# **R284 / C 251 工单第 3 条**：`resets` 的 invocation 必须**真的绑定本字段的重置** ——
# `methodId == "H.WRITE"`、`receiverBinding.kind == "material"`、
# `instanceId` 解析到**本定义**的牌、`parameters.fieldPath` 命中字段、
# `operation == "reset"`、字段 `writes["H.WRITE"]` 含 `reset`、所属事件段列出该 id。
# 这些值域测试**直接走 `_check_cards`**（不经 `_check_invocations`），
# 因为 `H.WRITE` 尚未接进运行端 `EXECUTABLE_METHODS` —— 工单原话
# 「用 249 的单牌样例走 `_check_cards`、真实目录」。
CAT = {"methods": [{"methodId": "H.WRITE", "receiverKind": "material",
                    "name": "H.WRITE"},
                   {"methodId": "Z.FACE", "receiverKind": "table",
                    "name": "Z.FACE"}]}


def compile_package(package, catalog, _extra):
    """**本地遮蔽**：只跑 `_check_cards`，绕开 `_check_invocations`。

    原因：`H.WRITE` 不在运行端已接入清单里，`_check_invocations` 会先拒掉，
    而本文件要验的是**卡牌字段的 `resets` 值域**，不是方法接入状态。
    """
    from rules_v1.compiler.compile import _check_cards
    diagnostics: list = []
    _check_cards(package, diagnostics, method_catalog=catalog)
    return None, diagnostics

def messages(diagnostics):
    return " ".join(d.message for d in diagnostics)


def build(attributes, version="0.2.6") -> AuthorPackage:
    """每个 `resets` 键对应一个**真正绑定**本字段重置的 `H.WRITE` 调用。"""
    # 工单原话「只替换调用及归属」：让每个 resets 的键都对应一个
    # 真正绑定该字段重置的 H.WRITE 调用（id 沿用测试里写的那个键）。
    # 归属也一并补齐：字段的 `writes["H.WRITE"]` 要含 `reset`
    # （**不动类型与值域断言** —— 只补调用与归属）。
    attrs = {}
    if isinstance(attributes, dict):
        for fname, decl in attributes.items():
            if not isinstance(decl, dict):
                attrs[fname] = decl
                continue
            one = dict(decl)
            if isinstance(one.get("resets"), dict) and one["resets"]:
                writes = dict(one.get("writes") or {})
                writes["H.WRITE"] = ["reset"]
                one["writes"] = writes
            attrs[fname] = one
    attributes = attrs
    calls = []
    if isinstance(attributes, dict):
        for fname, decl in attributes.items():
            if not isinstance(decl, dict):
                continue
            resets = decl.get("resets")
            if not isinstance(resets, dict):
                continue
            for call_id in resets:
                calls.append({
                    "id": str(call_id),
                    "methodBinding": {"methodId": "H.WRITE"},
                    "receiverBinding": {"kind": "material",
                                         "instanceId": "left"},
                    "parameters": {"fieldPath": str(fname),
                                    "operation": "reset"},
                    "flowId": "main", "eventId": "ev1",
                })
    return AuthorPackage(
        schemaVersion=version, semanticVersion=version,
        packageId=f"pkg-reset-{version}", revision=1,
        definitions=(
            Definition(kind="material", id="playingCard",
                       body={"cardAttributes": attributes}),
            Definition(kind="region", id="table"),
        ),
        flows=({"id": "main", "states": ["s1"]},),
        invocations=tuple(calls),
        events=({"id": "ev1", "flowId": "main",
                 "binding": {"state": "s1"}, "priority": 1,
                 "segments": {"paymentInvocationIds": [],
                              "resultInvocationIds":
                                  [c["id"] for c in calls]},
                 "control": {"transition": "s1"}},),
        initialSetup={
            "cards": [{"id": "left", "definitionId": "playingCard"}],
            "placements": [{"member": "left", "region": "table"}],
        },
    )


class ResetsValueTypeTest(unittest.TestCase):
    def test_integer_reset_ok(self):
        attrs = {"uses": {"type": "integer", "default": 1,
                          "resets": {"recycleUses": 3}}}
        _c, diagnostics = compile_package(build(attrs), CAT, {})
        self.assertEqual(diagnostics, [], f"合法重置值被拒：{diagnostics}")

    def test_integer_reset_wrong_type_rejected(self):
        attrs = {"uses": {"type": "integer", "default": 1,
                          "resets": {"recycleUses": "abc"}}}
        _c, diagnostics = compile_package(build(attrs), CAT, {})
        joined = messages(diagnostics)
        self.assertIn("必须是整数", joined,
                      f"没拒绝字符串重置值：{joined}")
        self.assertIn("recycleUses", joined, f"没定位到调用 id：{joined}")

    def test_integer_reset_bool_rejected(self):
        """布尔不算整数（与 default/覆盖两侧的纪律一致）。"""
        attrs = {"uses": {"type": "integer", "default": 1,
                          "resets": {"recycleUses": True}}}
        _c, diagnostics = compile_package(build(attrs), CAT, {})
        self.assertIn("必须是整数", messages(diagnostics))

    def test_integer_reset_out_of_range_rejected(self):
        attrs = {"uses": {"type": "integer", "default": 1,
                          "integerMin": 1, "integerMax": 5,
                          "resets": {"recycleUses": 99}}}
        _c, diagnostics = compile_package(build(attrs), CAT, {})
        joined = messages(diagnostics)
        self.assertIn("不在声明范围", joined, f"没拒绝越界重置值：{joined}")

    def test_bool_reset_ok_and_wrong_type_rejected(self):
        ok = {"high": {"type": "bool", "default": True,
                       "resets": {"flipToLow": False}}}
        _c, diagnostics = compile_package(build(ok), CAT, {})
        self.assertEqual(diagnostics, [], f"合法 bool 重置被拒：{diagnostics}")
        bad = {"high": {"type": "bool", "default": True,
                        "resets": {"flipToLow": "no"}}}
        _c2, diagnostics2 = compile_package(build(bad), CAT, {})
        self.assertIn("必须是布尔", messages(diagnostics2))

    def test_enum_reset_ok_and_outside_choices_rejected(self):
        ok = {"suit": {"type": "enum", "default": "spade",
                       "enumValues": ["spade", "heart"],
                       "resets": {"shuffle": "heart"}}}
        _c, diagnostics = compile_package(build(ok), CAT, {})
        self.assertEqual(diagnostics, [], f"合法 enum 重置被拒：{diagnostics}")
        bad = {"suit": {"type": "enum", "default": "spade",
                        "enumValues": ["spade", "heart"],
                        "resets": {"shuffle": "diamond"}}}
        _c2, diagnostics2 = compile_package(build(bad), CAT, {})
        self.assertIn("enum", messages(diagnostics2))

    def test_field_with_bad_decl_does_not_double_report(self):
        """字段声明本身已报错时，不再对它的 resets 重复报错。"""
        # **R258 起** `ref` 是合法类型，不能再拿它当"坏声明"；
        # 改用一个确实不支持的 type。
        attrs = {"bad": {"type": "nonsense", "default": 1,
                         "resets": {"x": "whatever"}}}
        _c, diagnostics = compile_package(build(attrs), CAT, {})
        joined = messages(diagnostics)
        # 只应报"类型只支持"，不应再报 resets 的类型错
        self.assertIn("类型只支持", joined)
        self.assertNotIn("resets[x] 必须是", joined,
                         f"对已报错字段又报了 resets：{joined}")


if __name__ == "__main__":
    unittest.main()
