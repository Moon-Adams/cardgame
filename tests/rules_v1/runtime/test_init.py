"""TASK-11 第三批验收：附着闭包与初始化编排。

覆盖：附着闭包的层序确定性与环拒绝、宿主结束时的子树清理、初始化全量核验后构造
（引用/类型/重复/容量失败均不留部分状态）与成功后的生命周期激活。
未覆盖：规则特定初始化脚本、事件队列、外部通知投递。
"""
from __future__ import annotations

import unittest

from rules_v1.domain import attach as attach_domain
from rules_v1.domain.errors import BusinessFailure
from rules_v1.model.representations import AuthorPackage, Definition
from rules_v1.runtime.init import initialize_match


def _l0_author(**overrides) -> AuthorPackage:
    base = dict(
        schemaVersion="0.1.9", semanticVersion="1.0.0", packageId="pkg-l0", revision=0,
        definitions=[Definition("player", "p1"), Definition("region", "H"),
                     Definition("region", "D"), Definition("material", "C9")],
        initialSetup={"placements": [{"member": "C9", "region": "H"}]},
    )
    base.update(overrides)
    return AuthorPackage(**base)


class TestAttachmentClosure(unittest.TestCase):
    def test_closure_is_transitive_and_deterministic(self):
        attachments = {"b": "a", "c": "a", "d": "b"}
        self.assertEqual(attach_domain.attachment_closure(attachments, "a"), ("b", "c", "d"))
        self.assertEqual(attach_domain.attachment_closure(attachments, "b"), ("d",))
        self.assertEqual(attach_domain.attachment_closure(attachments, "d"), ())

    def test_detach_subtree_removes_whole_closure(self):
        attachments = {"b": "a", "d": "b", "e": "x"}
        remaining, removed = attach_domain.detach_subtree(attachments, "a")
        self.assertEqual(removed, ("b", "d"))
        self.assertEqual(remaining, {"e": "x"})

    def test_corrupt_cycle_rejected(self):
        with self.assertRaises(BusinessFailure):
            attach_domain.attachment_closure({"a": "b", "b": "a"}, "a")


class TestInitializeMatch(unittest.TestCase):
    def test_initializes_from_definitions_and_setup(self):
        result = initialize_match(_l0_author(), match_id="m1")
        self.assertEqual(result.state.lifecycle, "active")
        self.assertEqual(result.state.players, ("p1",))
        self.assertEqual(result.state.member_index(), {"C9": "H"})
        self.assertEqual(sorted(result.state.regions), ["D", "H"])
        self.assertEqual(result.host.instance_id, "inst-1")
        self.assertEqual(result.host.lifecycle, "active")

    def test_unknown_region_rejected_without_state(self):
        author = _l0_author(initialSetup={"placements": [{"member": "C9", "region": "Z"}]})
        with self.assertRaises(BusinessFailure):
            initialize_match(author)

    def test_unknown_member_rejected(self):
        author = _l0_author(initialSetup={"placements": [{"member": "C8", "region": "H"}]})
        with self.assertRaises(BusinessFailure):
            initialize_match(author)

    def test_region_cannot_be_placed(self):
        author = _l0_author(initialSetup={"placements": [{"member": "D", "region": "H"}]})
        with self.assertRaises(BusinessFailure):
            initialize_match(author)

    def test_duplicate_placement_rejected(self):
        author = _l0_author(initialSetup={"placements": [
            {"member": "C9", "region": "H"}, {"member": "C9", "region": "D"}]})
        with self.assertRaises(BusinessFailure):
            initialize_match(author)

    def test_capacity_violation_rejected(self):
        author = _l0_author(
            definitions=[Definition("player", "p1"),
                         Definition("region", "H", body={"capacities": {"members": 0}}),
                         Definition("material", "C9")],
            initialSetup={"placements": [{"member": "C9", "region": "H"}]})
        with self.assertRaises(BusinessFailure):
            initialize_match(author)

    def test_missing_placement_object_rejected(self):
        author = _l0_author(initialSetup={"placements": ["C9"]})
        with self.assertRaises(BusinessFailure):
            initialize_match(author)

    def test_scenario_l0_package_initializes(self):
        """真实共享场景包（scenario-l0.json）也能经同一初始化编排得到初态。"""
        import json
        from pathlib import Path

        path = Path(__file__).resolve().parents[1] / "fixtures" / "contracts" / "scenario-l0.json"
        raw = json.loads(path.read_text("utf-8"))["input"]["authorPackage"]
        author = AuthorPackage(
            schemaVersion=raw["schemaVersion"], semanticVersion=raw["semanticVersion"],
            packageId=raw["packageId"], revision=raw["revision"],
            definitions=tuple(Definition(**d) for d in raw["definitions"]),
            flows=tuple(raw.get("flows", [])), events=tuple(raw.get("events", [])),
            invocations=tuple(raw.get("invocations", [])),
            initialSetup=raw.get("initialSetup"))
        result = initialize_match(author, match_id="m1")
        self.assertEqual(result.state.member_index(), {"C9": "H"})
        self.assertEqual(result.state.players, ("p1",))
        self.assertEqual(result.state.lifecycle, "active")


if __name__ == "__main__":
    unittest.main()
