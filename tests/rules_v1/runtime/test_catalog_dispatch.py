"""R28-05：方法按目录分派——加方法不等于接通。

验证三件事：
1. 目录里有的方法（Z.TRANSFER）能执行；
2. 目录里没有的方法**明确报错**，不静默跳过、不假装成功；
3. 目录本身是分派唯一依据（改目录即改行为）。
"""
from __future__ import annotations

import unittest

from rules_v1.domain import match as match_domain
from rules_v1.domain.errors import BusinessFailure
from rules_v1.model.instance import MatchState
from rules_v1.model.representations import CompiledPackage
from rules_v1.runtime.match_runtime import InvocationRequest, MatchRuntime

OBJECTS = ("c1", "c2")


def compiled(method_id: str = "Z.TRANSFER") -> CompiledPackage:
    return CompiledPackage(
        schemaVersion="0.1.9", semanticVersion="1.0.0", packageId="pkg",
        authorDigest="d", compilerVersion="t",
        methodBindings=({"id": "i1", "flowId": "main", "eventId": "e1",
                         "receiverBinding": {"kind": "region", "instanceId": "hand"},
                         "methodBinding": {"methodId": method_id},
                         "parameters": [{"members": list(OBJECTS),
                                         "target": {"region": "discard"}}]},),
        flowIndex={"main": {"id": "main", "states": ["s1", "s2"]}},
        eventIndex={"e1": {"id": "e1", "binding": {"state": "s1"},
                           "control": {"transition": "s2"}}},
    )


def runtime(method_id: str = "Z.TRANSFER") -> MatchRuntime:
    state = MatchState(match_id="m", package_ref="pkg",
                       semantic_version="1.0.0", lifecycle="active",
                       players=("p1",))
    state = match_domain.create_region(state, "hand", "hand")
    state = match_domain.create_region(state, "discard", "discard")
    state = match_domain.insert_unplaced(state, "c1", "hand")
    state = match_domain.insert_unplaced(state, "c2", "hand")
    return MatchRuntime(state=state, compiled=compiled(method_id))


def request(rt: MatchRuntime) -> InvocationRequest:
    return InvocationRequest(requestId="r1", matchId="m",
                             stateInstance=rt.state_instance,
                             invocationSpecId="i1", params={})


class TestCatalogDispatch(unittest.TestCase):
    def test_catalogued_method_executes(self):
        rt = runtime()
        receipt = rt.submit_invocation(request(rt))
        self.assertEqual(receipt.status, "accepted", receipt.publicReason)
        self.assertIn("c1", rt.state.region("discard").members)

    def test_uncatalogued_method_is_rejected_explicitly(self):
        """目录里没有的方法必须报错——不能静默成功或静默跳过。"""
        rt = runtime("Z.NOT_WIRED")
        receipt = rt.submit_invocation(request(rt))
        self.assertEqual(receipt.status, "rejected")
        self.assertIn("not wired", receipt.publicReason)

    def test_rejected_call_leaves_state_untouched(self):
        rt = runtime("Z.NOT_WIRED")
        before = (rt.state, rt.revision, dict(rt.flow_states))
        rt.submit_invocation(request(rt))
        self.assertEqual(rt.state, before[0])
        self.assertEqual(rt.revision, before[1])
        self.assertEqual(dict(rt.flow_states), before[2])

    def test_catalog_is_the_only_dispatch_source(self):
        """把目录里的一项摘掉，同一份配置就不再可执行。"""
        rt = runtime()
        original = rt._method_handlers

        def without_transfer():
            handlers = dict(original())
            handlers.pop("Z.TRANSFER", None)
            return handlers

        rt._method_handlers = without_transfer        # type: ignore[method-assign]
        receipt = rt.submit_invocation(request(rt))
        self.assertEqual(receipt.status, "rejected")
        self.assertIn("not wired", receipt.publicReason)

    def test_missing_method_binding_is_rejected(self):
        rt = runtime()
        invocation = rt._find_invocation("i1")
        self.assertIsNotNone(invocation)
        broken = CompiledPackage(
            schemaVersion=rt.compiled.schemaVersion,
            semanticVersion=rt.compiled.semanticVersion,
            packageId=rt.compiled.packageId,
            authorDigest=rt.compiled.authorDigest,
            compilerVersion=rt.compiled.compilerVersion,
            methodBindings=({"id": "i1", "flowId": "main", "eventId": "e1",
                             "receiverBinding": {"kind": "region",
                                                 "instanceId": "hand"},
                             "parameters": [{"members": list(OBJECTS),
                                             "target": {"region": "discard"}}]},),
            flowIndex=rt.compiled.flowIndex,
            eventIndex=rt.compiled.eventIndex,
        )
        rt.compiled = broken
        receipt = rt.submit_invocation(request(rt))
        self.assertEqual(receipt.status, "rejected")
        self.assertIn("no method binding", receipt.publicReason)

    def test_transfer_still_advances_instance(self):
        """切到目录分派后，原有的实例身份语义不变。"""
        rt = runtime()
        before = rt.flow_instance("main")
        rt.submit_invocation(request(rt))
        self.assertEqual(rt.flow_states["main"], "s2")
        self.assertNotEqual(rt.flow_instance("main"), before)


if __name__ == "__main__":
    unittest.main()
