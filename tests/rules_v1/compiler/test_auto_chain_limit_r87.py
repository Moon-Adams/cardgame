"""87 / 0.2.11：`autoChainStepLimit` 的编译链路与边界。

契约（`reports/codex/workflow/20261130-87-budget-contract/budget.md`）：

- 作者包顶层**可选** `autoChainStepLimit`，值必须是**正整数**；省略时
  **编译补 1000**；0.2.11 的编译产物 `autoChainStepLimit` 是**必填**；
- `0`、负数、布尔、字符串、分数 → **字段诊断**，编译不通过；
- 旧版本出现该字段 → **显式升级**错误。
"""
from __future__ import annotations

import sys
import unittest

sys.path.insert(0, "python")
sys.path.insert(0, "tools")
sys.stdout.reconfigure(encoding="utf-8")

from rules_v1.compiler.compile import compile_package  # noqa: E402
from rules_v1.model.representations import (  # noqa: E402
    AuthorPackage, Definition, export_compiled)


def _build(limit, version: str = "0.2.11") -> AuthorPackage:
    return AuthorPackage(
        schemaVersion=version, semanticVersion=version,
        packageId="p87", revision=1,
        definitions=(Definition(kind="region", id="table", body=None),),
        flows=({"id": "main", "states": ["s1"]},),
        events=(), invocations=(), queries=(),
        initialSetup={"cards": [], "players": [], "regions": []},
        autoChainStepLimit=limit,
    )


def _problem(limit, version: str = "0.2.11") -> str | None:
    """编译一次；成功返回 `None`，失败返回第一条诊断的 message。"""
    compiled, diagnostics = compile_package(_build(limit, version), {}, {})
    if compiled is not None:
        return None
    assert diagnostics, "失败必须带诊断"
    return str(getattr(diagnostics[0], "message", ""))


class TestOmittedDefaultsToOneThousand(unittest.TestCase):
    """省略 → 编译补 1000（作者与产物两侧都对得上）。"""

    def test_omitted_compiles_to_one_thousand(self):
        compiled, diagnostics = compile_package(_build(None), {}, {})
        self.assertEqual(diagnostics, [])
        self.assertIsNotNone(compiled)
        self.assertEqual(compiled.autoChainStepLimit, 1000)
        # 产物（对外 JSON）也必须是 1000 —— 0.2.11 的 compiled schema 必填
        self.assertEqual(export_compiled(compiled)["autoChainStepLimit"], 1000)

    def test_explicit_value_is_carried_through(self):
        for value in (1, 7, 5000):
            compiled, _ = compile_package(_build(value), {}, {})
            self.assertEqual(compiled.autoChainStepLimit, value)
            self.assertEqual(export_compiled(compiled)["autoChainStepLimit"],
                             value)


class TestIllegalValuesAreDiagnosed(unittest.TestCase):
    """0 / 负数 / 布尔 / 字符串 / 分数 都要给**字段诊断**。"""

    def test_zero_is_rejected(self):
        message = _problem(0)
        self.assertIsNotNone(message)
        self.assertIn("autoChainStepLimit", message)
        self.assertIn("至少 1", message)

    def test_negative_is_rejected(self):
        message = _problem(-3)
        self.assertIsNotNone(message)
        self.assertIn("至少 1", message)

    def test_bool_is_not_integer(self):
        """`True` 是 `int` 的实例，但**不是**合法步数 —— 必须单独拒。"""
        message = _problem(True)
        self.assertIsNotNone(message)
        self.assertIn("bool", message)

    def test_string_is_rejected(self):
        message = _problem("9")
        self.assertIsNotNone(message)
        self.assertIn("str", message)

    def test_fraction_is_rejected(self):
        message = _problem(1.5)
        self.assertIsNotNone(message)
        self.assertIn("float", message)

    def test_diagnostic_points_at_the_field(self):
        compiled, diagnostics = compile_package(_build(0), {}, {})
        self.assertIsNone(compiled)
        # NegotiatedSource/SourceRef 是**对象**，不是 dict
        source = getattr(diagnostics[0], "source", None)
        field_path = getattr(source, "fieldPath", None)
        self.assertEqual(field_path, "autoChainStepLimit",
                         f"诊断要点到字段，实际 {field_path!r}")


class TestVersionGate(unittest.TestCase):
    """旧版本出现该字段要**显式升级**，不被静默忽略。"""

    def test_older_version_with_the_field_is_rejected(self):
        message = _problem(5, "0.2.9")
        self.assertIsNotNone(message)
        self.assertIn("0.2.11", message)

    def test_older_version_without_the_field_is_unchanged(self):
        """旧版本**不带**这个字段时行为不变（产物里也不出现它）。"""
        compiled, diagnostics = compile_package(_build(None, "0.2.9"), {}, {})
        self.assertEqual(diagnostics, [])
        self.assertIsNone(compiled.autoChainStepLimit)
        self.assertNotIn("autoChainStepLimit", export_compiled(compiled))


class TestInheritedCapabilities(unittest.TestCase):
    """0.2.11 要**继承** 0.2.9 的卡牌/物料与 0.2.4 起的 quota/trigger 能力。

    （新增版本忘了加进能力门，会表现为"旧契约不能承载…"——同一个 bug 已经
    在 0.2.5/0.2.6/0.2.9 上各出现过一次。）
    """

    def test_card_capability_is_inherited(self):
        package = _build(1)
        package = AuthorPackage(
            schemaVersion="0.2.11", semanticVersion="0.2.11",
            packageId="p87", revision=1,
            definitions=(Definition(kind="region", id="table", body=None),),
            flows=({"id": "main", "states": ["s1"]},),
            events=({"id": "e", "flowId": "main", "binding": {"state": "s1"},
                     "control": {"transition": "s1"}, "priority": 1,
                     "segments": {"paymentInvocationIds": [],
                                  "resultInvocationIds": []},
                     "quota": {"max": 1}},),
            invocations=(), queries=(),
            initialSetup={"cards": [], "players": [], "regions": []},
            autoChainStepLimit=1,
        )
        compiled, diagnostics = compile_package(package, {}, {})
        self.assertEqual(
            [(getattr(d, "code", None), str(getattr(d, "message", ""))[:60])
             for d in diagnostics], [],
            "0.2.11 应继承 quota 能力")
        self.assertIsNotNone(compiled)


if __name__ == "__main__":
    unittest.main()
