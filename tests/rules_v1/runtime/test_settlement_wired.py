"""EC-04 结果控制提交：区域间净额结算接入运行时。"""
from __future__ import annotations

import unittest
from dataclasses import replace

from rules_v1.domain import match as match_domain
from rules_v1.domain.errors import BusinessFailure
from rules_v1.model.instance import MatchState
from rules_v1.model.representations import CompiledPackage
from rules_v1.runtime.match_runtime import MatchRuntime
from rules_v1.runtime.settlement import SettlementLeg


def compiled() -> CompiledPackage:
    return CompiledPackage(
        schemaVersion="0.1.9", semanticVersion="1.0.0", packageId="pkg",
        authorDigest="d", compilerVersion="t",
        methodBindings=(),
        flowIndex={"main": {"id": "main", "states": ["s1"]}},
    )


def runtime() -> MatchRuntime:
    state = MatchState(match_id="m", package_ref="pkg",
                       semantic_version="1.0.0", lifecycle="active",
                       players=("p1", "p2"))
    state = match_domain.create_region(state, "A", "camp")
    state = match_domain.create_region(state, "B", "camp")
    state = match_domain.create_region(state, "C", "camp")
    regions = dict(state.regions)
    regions["A"] = replace(regions["A"], balances={"gold": 10})
    regions["B"] = replace(regions["B"], balances={"gold": 5})
    regions["C"] = replace(regions["C"], balances={"gold": 0})
    return MatchRuntime(state=replace(state, regions=regions), compiled=compiled())


def gold(rt: MatchRuntime, region: str) -> int:
    return rt.state.region(region).balances.get("gold", 0)


class TestSettlementWired(unittest.TestCase):
    """结算接入主链：净额、原子，失败保持前态。"""

    def test_simple_transfer_updates_both_balances(self):
        rt = runtime()
        rt.settle([SettlementLeg(payer="A", payee="B", kind="gold", amount=4)])
        self.assertEqual(gold(rt, "A"), 6)
        self.assertEqual(gold(rt, "B"), 9)
        self.assertEqual(rt.revision, 1)

    def test_chain_settlement_is_allowed(self):
        """B 用从 A 收到的资源付给 C —— 净额结算允许链式。"""
        rt = runtime()
        rt.settle([
            SettlementLeg(payer="A", payee="B", kind="gold", amount=5),
            SettlementLeg(payer="B", payee="C", kind="gold", amount=5),
        ])
        self.assertEqual(gold(rt, "A"), 5)
        self.assertEqual(gold(rt, "B"), 5)
        self.assertEqual(gold(rt, "C"), 5)

    def test_insufficient_balance_keeps_everything_unchanged(self):
        rt = runtime()
        before = (rt.state, rt.revision)
        with self.assertRaises(BusinessFailure):
            rt.settle([SettlementLeg(payer="C", payee="A", kind="gold", amount=3)])
        self.assertEqual(rt.state, before[0])
        self.assertEqual(rt.revision, before[1])

    def test_invalid_leg_rolls_back_revision_too(self):
        """结算段失败时 revision 也必须回滚，不能出现「余额未变、revision 已变」。"""
        rt = runtime()
        before_revision = rt.revision
        with self.assertRaises(BusinessFailure):
            rt.settle([
                SettlementLeg(payer="A", payee="B", kind="gold", amount=2),
                SettlementLeg(payer="C", payee="A", kind="gold", amount=99),
            ])
        self.assertEqual(rt.revision, before_revision)
        self.assertEqual(gold(rt, "A"), 10)
        self.assertEqual(gold(rt, "B"), 5)

    def test_self_payment_is_rejected(self):
        rt = runtime()
        with self.assertRaises(BusinessFailure):
            rt.settle([SettlementLeg(payer="A", payee="A", kind="gold", amount=1)])
        self.assertEqual(gold(rt, "A"), 10)

    def test_non_positive_amount_is_rejected(self):
        rt = runtime()
        for amount in (0, -5):
            with self.subTest(amount=amount):
                with self.assertRaises(BusinessFailure):
                    rt.settle([SettlementLeg(payer="A", payee="B",
                                             kind="gold", amount=amount)])

    def test_unknown_region_is_rejected(self):
        rt = runtime()
        with self.assertRaises(BusinessFailure):
            rt.settle([SettlementLeg(payer="A", payee="Z", kind="gold", amount=1)])

    def test_uninvolved_region_is_untouched(self):
        rt = runtime()
        rt.settle([SettlementLeg(payer="A", payee="B", kind="gold", amount=1)])
        self.assertEqual(gold(rt, "C"), 0)

    def test_empty_legs_is_rejected(self):
        rt = runtime()
        with self.assertRaises(BusinessFailure):
            rt.settle([])


if __name__ == "__main__":
    unittest.main()
