"""R10-03a 验收：共享建局身份转换（服务与调试器共用）。

覆盖：顶层与区域身份一致、LocationRef 数据类与 JSON mapping 两种空间引用的 mapRef 重绑定、
定义/地点/实例等业务值不变、外局引用拒绝、传入初态保持不变；service.create_match 走同一函数。
"""
from __future__ import annotations

import unittest
from dataclasses import replace

from rules_v1.application.service import MatchService
from rules_v1.domain import match as match_domain
from rules_v1.domain.errors import BusinessFailure
from rules_v1.model.identity import LocationRef, ObjectRef
from rules_v1.model.instance import MatchState


def _state() -> MatchState:
    state = MatchState(match_id="m1", package_ref="pkg", semantic_version="1.0.0")
    state = match_domain.create_region(state, "A", "region-A")
    state = match_domain.create_region(state, "B", "region-B")
    state = match_domain.insert_unplaced(state, "C9", "A")
    return state


class TestRebindMatchId(unittest.TestCase):
    def test_top_level_and_region_identities_follow_new_id(self):
        rebound = match_domain.rebind_match_id(_state(), "m2")
        self.assertEqual(rebound.match_id, "m2")
        self.assertEqual({r.match_id for r in rebound.regions.values()}, {"m2"})
        self.assertEqual(rebound.placements["C9"].region_id, "A")
        self.assertEqual(rebound.regions["A"].definition_id, "region-A")

    def test_original_state_is_not_mutated(self):
        original = _state()
        match_domain.rebind_match_id(original, "m2")
        self.assertEqual(original.match_id, "m1")
        self.assertEqual({r.match_id for r in original.regions.values()}, {"m1"})

    def test_location_ref_dataclass_map_rebound(self):
        state = _state()
        ref = LocationRef(mapRef=ObjectRef(matchId="m1", kind="match", instanceId="map"),
                          locationId="L1")
        state = match_domain.set_region_space(state, "A", ref)
        rebound = match_domain.rebind_match_id(state, "m2")
        space = rebound.regions["A"].space_ref
        self.assertEqual(space.mapRef.matchId, "m2")
        self.assertEqual(space.locationId, "L1")
        self.assertEqual(space.mapRef.instanceId, "map")
        self.assertEqual(state.regions["A"].space_ref.mapRef.matchId, "m1")  # 初态不变

    def test_json_mapping_space_rebound(self):
        state = _state()
        space = {"mapRef": {"matchId": "m1", "kind": "match", "instanceId": "map"},
                 "locationId": "L2"}
        state = match_domain.set_region_space(state, "B", space)
        rebound = match_domain.rebind_match_id(state, "m2")
        updated = rebound.regions["B"].space_ref
        self.assertEqual(updated["mapRef"]["matchId"], "m2")
        self.assertEqual(updated["locationId"], "L2")
        self.assertEqual(state.regions["B"].space_ref["mapRef"]["matchId"], "m1")

    def test_foreign_space_reference_rejected(self):
        state = _state()
        ref = LocationRef(mapRef=ObjectRef(matchId="other", kind="match", instanceId="map"),
                          locationId="L1")
        # set_region_space 本身就拒绝外局引用；再构造绕过写入以验证 rebind 也拒绝
        with self.assertRaises(BusinessFailure):
            match_domain.set_region_space(state, "A", ref)
        forged = replace(state, regions={
            **state.regions,
            "A": replace(state.regions["A"], space_ref=ref),
        })
        with self.assertRaises(BusinessFailure):
            match_domain.rebind_match_id(forged, "m2")


class TestServiceCreateMatch(unittest.TestCase):
    def test_create_match_uses_shared_rebind(self):
        service = MatchService()

        class _Compiled:
            packageId = "pkg"
            flowIndex = {}
            methodBindings = ()
            eventIndex = {}

        match_id = service.create_match(_Compiled(), _state())
        runtime = service.matches[match_id]
        self.assertEqual(runtime.state.match_id, match_id)
        self.assertEqual({r.match_id for r in runtime.state.regions.values()}, {match_id})
        self.assertEqual(runtime.state.placements["C9"].region_id, "A")


if __name__ == "__main__":
    unittest.main()
