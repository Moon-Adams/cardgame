"""分派表：Z.FLIP_BATCH / Z.ORDER / Z.ADJUST / Z.SPATIAL 真的能执行。

背景：这四个的 domain 函数早已存在并被测试覆盖，但**没有进 `_method_handlers()`**，
于是作者配了方法也永远调不到——「运行端为静态绑定路径」的实质。

接线时还暴露了一个结构性缺陷：`_resolve_params` 把 transfer 的参数形状
（必须有 `members`/`target`）硬编码进了**所有方法的公共前置校验**，
因此任何其它方法都过不了门。现已拆成「通用声明校验 + 方法特有校验」。
"""
from __future__ import annotations

import unittest

from rules_v1.compiler import compile_package
from rules_v1.domain.match import create_region, insert_unplaced
from rules_v1.model.instance import MatchState
from rules_v1.model.loader import load_method_catalog
from rules_v1.model.representations import AuthorPackage, Definition
from rules_v1.runtime.match_runtime import InvocationRequest, MatchRuntime

CATALOG = load_method_catalog()


def build(method_id: str, parameters=()) -> object:
    invocation = {
        "id": "inv1", "flowId": "main", "eventId": "ev1",
        "receiverBinding": {"instanceId": "table", "kind": "region"},
        "methodBinding": {"methodId": method_id},
        "parameters": list(parameters),
    }
    package = AuthorPackage(
        schemaVersion="0.2.0", semanticVersion="0.2.0",
        packageId="dispatch", revision=1,
        definitions=(Definition(kind="region", id="table",
                                fields=("members", "balances", "stocks")),),
        flows=({"id": "main", "states": ["s1", "s2"]},),
        invocations=(invocation,),
        events=({"id": "ev1", "priority": 1, "flowId": "main",
                 "binding": {"state": "s1"},
                 "control": {"transition": "s2"}},),
    )
    compiled, diagnostics = compile_package(package, CATALOG, {})
    assert not diagnostics, [d.message for d in diagnostics]
    return compiled


def scene() -> MatchState:
    """一个含 3 张正面朝上牌、容量 10 的有序区域。"""
    state = MatchState(match_id="m", package_ref="dispatch",
                       semantic_version="0.2.0", lifecycle="running")
    state = create_region(state, "table", "table",
                          capacities={"members": 10}, ordered=True)
    for member in ("a", "b", "c"):
        state = insert_unplaced(state, member, "table", facing="face_up")
    return state


def submit(method_id: str, parameters=(), params=None):
    runtime = MatchRuntime(state=scene(), compiled=build(method_id, parameters))
    runtime.enter_state("main", "s1")
    request = InvocationRequest(
        requestId="r1", matchId="m", stateInstance=runtime.state_instance,
        invocationSpecId="inv1", batchId="b1",
        inputVersion=runtime.revision, viewGeneration=runtime.revision,
        params=params or {})
    return runtime, runtime.submit_invocation(request)


class TestCatalogGrew(unittest.TestCase):
    def test_the_four_methods_are_wired(self):
        wired = MatchRuntime(state=scene(), compiled=build(
            "Z.TRANSFER",
            [{"members": ["a"]}, {"target": "other"}]))._method_handlers()
        for method in ("Z.TRANSFER", "Z.FLIP_BATCH", "Z.ORDER",
                       "Z.ADJUST", "Z.SPATIAL"):
            self.assertIn(method, wired)


class TestFlipBatch(unittest.TestCase):
    def test_flips_only_the_named_members(self):
        runtime, receipt = submit(
            "Z.FLIP_BATCH", [{"members": ["a", "b"]}, {"facing": "face_down"}])
        self.assertEqual(receipt.status, "accepted", receipt.publicReason)
        self.assertEqual(runtime.state.placements["a"].facing, "face_down")
        self.assertEqual(runtime.state.placements["b"].facing, "face_down")
        self.assertEqual(runtime.state.placements["c"].facing, "face_up")

    def test_empty_members_is_rejected(self):
        # members **存在但为空**：编译期看的是齐全，运行端才判非空
        runtime, receipt = submit("Z.FLIP_BATCH",
                                  [{"members": []}, {"facing": "face_down"}])
        self.assertEqual(receipt.status, "rejected")
        self.assertIn("needs members", receipt.publicReason)


class TestOrder(unittest.TestCase):
    def test_reorders_the_region(self):
        runtime, receipt = submit("Z.ORDER", [{"order": ["c", "a", "b"]}])
        self.assertEqual(receipt.status, "accepted", receipt.publicReason)
        self.assertEqual(list(runtime.state.regions["table"].members),
                         ["c", "a", "b"])

    def test_non_permutation_is_rejected(self):
        """少一个成员就拒绝：否则会静默丢牌。

        参数名用**正式目录的 `order`**：此前这里写 `members` 能侥幸通过，
        是因为运行端做了兼容；编译期按目录检查时才暴露名字不对。
        """
        runtime, receipt = submit("Z.ORDER", [{"order": ["a", "b"]}])
        self.assertEqual(receipt.status, "rejected")
        self.assertIn("permutation", receipt.publicReason)
        self.assertEqual(list(runtime.state.regions["table"].members),
                         ["a", "b", "c"])


class TestAdjust(unittest.TestCase):
    def test_adds_to_a_balance(self):
        runtime, receipt = submit(
            "Z.ADJUST", [{"kind": "balance"}, {"key": "gold"}, {"delta": 5}])
        self.assertEqual(receipt.status, "accepted", receipt.publicReason)
        self.assertEqual(dict(runtime.state.regions["table"].balances)["gold"], 5)

    def test_unknown_kind_is_rejected(self):
        runtime, receipt = submit(
            "Z.ADJUST", [{"kind": "nope"}, {"key": "gold"}, {"delta": 1}])
        self.assertEqual(receipt.status, "rejected")
        self.assertIn("unsupported kind", receipt.publicReason)

    def test_non_integer_delta_is_rejected(self):
        runtime, receipt = submit(
            "Z.ADJUST", [{"kind": "balance"}, {"key": "gold"}, {"delta": "5"}])
        self.assertEqual(receipt.status, "rejected")
        self.assertIn("integer", receipt.publicReason)


class TestUnwiredStillRefuses(unittest.TestCase):
    def test_a_catalog_method_without_handler_is_rejected(self):
        """目录里有、运行端没接的方法必须在**执行前**被拒。

        R35-03：拒绝点已前移到**编译期**——该方法现在连产物都生成不了，
        因此这里断言的是编译诊断，而不是运行时的 `not wired`。
        运行时那道 `not wired` 仍然保留，作为防御性兜底。
        """
        inv = {"id": "inv1", "flowId": "main", "eventId": "ev1",
               "receiverBinding": {"instanceId": "table", "kind": "region"},
               "methodBinding": {"methodId": "Z.VIEW"},
               "parameters": []}
        package = AuthorPackage(
            schemaVersion="0.2.0", semanticVersion="0.2.0",
            packageId="dispatch", revision=1,
            definitions=(Definition(kind="region", id="table",
                                    fields=("members", "balances", "stocks")),),
            flows=({"id": "main", "states": ["s1", "s2"]},),
            invocations=(inv,),
            events=({"id": "ev1", "priority": 1, "flowId": "main",
                     "binding": {"state": "s1"},
                     "control": {"transition": "s2"}},),
        )
        _, diagnostics = compile_package(package, CATALOG, {})
        self.assertTrue(diagnostics, "未接入方法应产生编译诊断")
        self.assertTrue(any("尚未接入" in d.message for d in diagnostics),
                        [d.message for d in diagnostics])


class TestParamBindingIsMethodAware(unittest.TestCase):
    """回归：公共前置校验不能再假定 transfer 的参数形状。"""

    def test_a_non_transfer_method_passes_the_common_gate(self):
        runtime, receipt = submit("Z.ADJUST",
                                  [{"kind": "balance"}, {"key": "gold"},
                                   {"delta": 1}])
        self.assertNotIn("fixed members binding", receipt.publicReason)
        self.assertEqual(receipt.status, "accepted", receipt.publicReason)

    def test_undeclared_param_is_still_rejected(self):
        runtime, receipt = submit(
            "Z.ADJUST", [{"kind": "balance"}, {"key": "gold"}, {"delta": 1}],
            params={"surprise": 1})
        self.assertEqual(receipt.status, "rejected")
        self.assertIn("undeclared parameter", receipt.publicReason)

    def test_mismatched_fixed_binding_is_rejected(self):
        runtime, receipt = submit(
            "Z.ADJUST", [{"kind": "balance"}, {"key": "gold"}, {"delta": 1}],
            params={"delta": 99})
        self.assertEqual(receipt.status, "rejected")
        self.assertIn("does not match fixed binding", receipt.publicReason)


class TestReceiverComesFromTheBinding(unittest.TestCase):
    def test_receiver_is_read_from_the_binding_not_params(self):
        runtime, receipt = submit("Z.ORDER", [{"order": ["a", "b", "c"]}])
        self.assertEqual(receipt.status, "accepted", receipt.publicReason)

    def test_undeclared_receiver_param_is_rejected(self):
        """`receiver` 不在固定绑定里时，通用声明校验先拒（也是一层保护）。"""
        runtime, receipt = submit("Z.ORDER", [{"order": ["a", "b", "c"]}],
                                  params={"receiver": "elsewhere"})
        self.assertEqual(receipt.status, "rejected")
        self.assertIn("undeclared parameter", receipt.publicReason)

    def test_mismatched_receiver_is_rejected_against_the_binding(self):
        """声明了 `receiver` 但与绑定的固定区域不一致 → 处理器层再拒。

        这层存在的原因：避免「看起来调 A 实际写了 B」。
        """
        runtime, receipt = submit(
            "Z.ORDER", [{"order": ["a", "b", "c"]}, {"receiver": "elsewhere"}],
            params={"receiver": "elsewhere"})
        self.assertEqual(receipt.status, "rejected")
        self.assertIn("declared binding", receipt.publicReason)


if __name__ == "__main__":
    unittest.main()
