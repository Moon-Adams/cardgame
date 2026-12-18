"""E02a 支付与结果段中的成对余额及库存转移。"""
from __future__ import annotations

import unittest

from region_event_session import RegionEventSessionManager
from rules_v1.runtime.region_segment_execution import RegionMethodCall, execute_region_segments


def _call(identifier, method_id, params, region="source"):
    return {
        "id": identifier, "flowId": "main", "eventId": "ev",
        "receiverBinding": {"kind": "region", "instanceId": region},
        "methodBinding": {"methodId": method_id}, "parameters": params,
    }


def _package(*, stock_cap):
    return {
        "schemaVersion": "0.2.11", "semanticVersion": "0.2.11",
        "packageId": "quantity-methods", "revision": 0,
        "definitions": [
            {"kind": "player", "id": "alice"},
            *({"kind": "region", "id": key, "fields": ["members", "balances", "stocks"]}
              for key in ("source", "target")),
            {"kind": "material", "id": "gold", "body": {"materialKind": "resource"}},
            {"kind": "material", "id": "pawn", "body": {"materialKind": "pawn"}},
        ],
        "flows": [{"id": "main", "states": ["s1", "s2"]}],
        "events": [{"id": "ev", "flowId": "main", "priority": 0, "binding": {"state": "s1"},
                    "control": {"transition": "s2"},
                    "segments": {"paymentInvocationIds": ["cash", "stock"],
                                 "resultInvocationIds": ["transfer-gold", "transfer-pawns"]}}],
        "invocations": [
            _call("cash", "Z.ADJUST", {"kind": "balance", "key": "gold", "delta": 4}),
            _call("stock", "Z.ADJUST", {"kind": "stock", "key": "pawn", "delta": 3}),
            _call("transfer-gold", "Z.QUANTITY",
                  {"resource": "gold", "quantity": 2, "target": {"region": "target"}}),
            _call("transfer-pawns", "Z.STOCK",
                  {"definition": "pawn", "count": 2, "target": {"region": "target"}}),
        ],
        "initialSetup": {"matchOptions": {
            "version": "match-options/1",
            "regions": {
                "source": {"balanceKinds": ["gold"], "stockKinds": ["pawn"]},
                "target": {"balanceKinds": ["gold"], "stockKinds": ["pawn"],
                           "stockCaps": {"pawn": stock_cap},
                           "combinedCapacity": {"limit": 6, "balances": {"gold": 2},
                                                "stocks": {"pawn": 1}}},
            },
        }},
    }


def _open(test, stock_cap):
    manager = RegionEventSessionManager()
    opened = manager.open({"package": _package(stock_cap=stock_cap), "planSource": "author",
                           "entries": [{"eventId": "ev"}]})
    test.assertTrue(opened["ok"], opened)
    session_id = opened["sessionId"]
    return manager, session_id, manager.sessions[session_id].runtime


class SavedQuantityMethods(unittest.TestCase):
    def test_saved_transfers_conserve_each_kind(self):
        manager, session_id, runtime = _open(self, 2)
        report = manager.command(session_id, "step", "step", {})
        self.assertTrue(report["ok"], report)
        self.assertEqual([entry["segment"] for entry in report["regionCommitRecords"]],
                         ["payment", "result"])
        source, target = runtime.state.region("source"), runtime.state.region("target")
        self.assertEqual((source.balances, target.balances), ({"gold": 2}, {"gold": 2}))
        self.assertEqual((source.stocks, target.stocks), ({"pawn": 1}, {"pawn": 2}))
        self.assertEqual(runtime.flow_states["main"], "s2")

    def test_target_capacity_rollback_reverts_all_result_debits_and_credits(self):
        manager, session_id, runtime = _open(self, 1)
        report = manager.command(session_id, "step", "step", {})
        self.assertTrue(report["ok"], report)
        self.assertEqual([entry["segment"] for entry in report["regionCommitRecords"]], ["payment"])
        source, target = runtime.state.region("source"), runtime.state.region("target")
        self.assertEqual((source.balances, target.balances), ({"gold": 4}, {}))
        self.assertEqual((source.stocks, target.stocks), ({"pawn": 3}, {}))
        self.assertEqual(runtime.flow_states["main"], "s1")

    def test_same_region_is_noop_and_does_not_waive_amount_type_or_sufficiency(self):
        manager, session_id, runtime = _open(self, 1)
        manager.command(session_id, "payment", "step", {})
        base = runtime.state
        for amount, expected in ((2, "segments_completed"), (5, "result_error"), (True, "result_error")):
            with self.subTest(amount=amount):
                test_call = RegionMethodCall("Z.QUANTITY", "source",
                                             {"resource": "gold", "quantity": amount,
                                              "target": {"region": "source"}})
                report = execute_region_segments(runtime, [], [test_call])
                self.assertEqual(report.status, expected, report)
                self.assertIs(runtime.state, base)
        stock = RegionMethodCall("Z.STOCK", "source",
                                 {"definition": "gold-impostor", "count": 1, "target": {"region": "target"}})
        self.assertEqual(execute_region_segments(runtime, [], [stock]).status, "result_error")
        self.assertIs(runtime.state, base)


if __name__ == "__main__":
    unittest.main()
