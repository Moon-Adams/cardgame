"""TASK-05 编译器验收测试（I1：L0 编译 + 关键诊断 + 摘要确定性）。"""
from __future__ import annotations

import unittest
from dataclasses import replace

from rules_v1.model.representations import AuthorPackage, Definition
from rules_v1.compiler import compile_package


def _l0_pkg() -> AuthorPackage:
    return AuthorPackage(
        schemaVersion="0.1.2", semanticVersion="1.0.0", packageId="pkg-l0", revision=0,
        definitions=[Definition("player", "p1"), Definition("region", "H"),
                     Definition("region", "D"), Definition("material", "C9")],
        flows=[{"id": "F", "states": ["S_wait", "S_done"]}],
        events=[{"id": "E", "binding": {"state": "S_wait"}, "priority": 5,
                 "control": {"transition": "S_done"}}],
        invocations=[{"id": "Q",
                      "receiverBinding": {"instanceId": "H"},
                      "methodBinding": {"methodId": "Z.TRANSFER"}}],
    )


def _catalog() -> dict:
    return {
        "schemaVersion": "0.1.2", "version": "0.1.2",
        "methods": [{"methodId": "Z.TRANSFER", "version": "0.1.2",
                     "receiverType": "region", "parameters": [], "returnType": "object"}],
        "queryConfigs": [], "composeConfigs": [],
    }


class TestCompile(unittest.TestCase):
    def test_l0_compiles(self):
        pkg, diags = compile_package(_l0_pkg(), _catalog(), {"maps": ["line"]})
        self.assertIsNotNone(pkg)
        self.assertEqual(diags, [])
        self.assertEqual(pkg.packageId, "pkg-l0")
        self.assertEqual(pkg.definitionIndex["H"], "region")

    def test_bad_receiver(self):
        pkg = replace(_l0_pkg(), invocations=[
            {"id": "Q", "receiverBinding": {"instanceId": "UNDEF"},
             "methodBinding": {"methodId": "Z.TRANSFER"}}])
        _, diags = compile_package(pkg, _catalog(), {})
        self.assertTrue(any(d.code == "COMPILE-001" and "UNDEF" in d.message for d in diags))

    def test_unknown_method(self):
        pkg = replace(_l0_pkg(), invocations=[
            {"id": "Q", "receiverBinding": {"instanceId": "H"},
             "methodBinding": {"methodId": "UNDEF"}}])
        _, diags = compile_package(pkg, _catalog(), {})
        self.assertTrue(any(d.code == "COMPILE-001" and "UNDEF" in d.message for d in diags))

    def test_missing_priority(self):
        pkg = replace(_l0_pkg(), events=[
            {"id": "E", "binding": {"state": "S_wait"},
             "control": {"transition": "S_done"}}])
        _, diags = compile_package(pkg, _catalog(), {})
        self.assertTrue(any(d.code == "COMPILE-004" for d in diags))

    def test_missing_flow_entry(self):
        pkg = replace(_l0_pkg(), flows=[{"id": "F"}])
        _, diags = compile_package(pkg, _catalog(), {})
        self.assertTrue(any(d.code == "COMPILE-002" for d in diags))

    def test_deterministic_digest(self):
        p1, _ = compile_package(_l0_pkg(), _catalog(), {})
        p2, _ = compile_package(_l0_pkg(), _catalog(), {})
        self.assertEqual(p1.authorDigest, p2.authorDigest)

    def test_bad_host(self):
        pkg = replace(_l0_pkg(), definitions=_l0_pkg().definitions + [
            Definition("capability", "cap1", body={"hostRef": {"kind": "bogus"}})])
        _, diags = compile_package(pkg, _catalog(), {})
        self.assertTrue(any(d.code == "COMPILE-003" for d in diags))

    def test_delegation_cycle(self):
        cat = {
            "schemaVersion": "0.1.3", "version": "0.1.3",
            "methods": [
                {"methodId": "A", "version": "0.1.3", "receiverType": "material",
                 "parameters": [], "returnType": "object",
                 "delegatedCalls": [{"methodId": "B"}]},
                {"methodId": "B", "version": "0.1.3", "receiverType": "material",
                 "parameters": [], "returnType": "object",
                 "delegatedCalls": [{"methodId": "A"}]},
            ],
            "queryConfigs": [], "composeConfigs": [],
        }
        _, diags = compile_package(_l0_pkg(), cat, {})
        self.assertTrue(any(d.code == "COMPILE-005" for d in diags))

    def test_acyclic_diamond_not_cycle(self):
        # QA-R3-06：A→B/C，B/C→D 是菱形共享子图，不是环
        cat = {
            "schemaVersion": "0.1.3", "version": "0.1.3",
            "methods": [
                {"methodId": "A", "version": "0.1.3", "receiverType": "material",
                 "parameters": [], "returnType": "object",
                 "delegatedCalls": [{"methodId": "B"}, {"methodId": "C"}]},
                {"methodId": "B", "version": "0.1.3", "receiverType": "material",
                 "parameters": [], "returnType": "object",
                 "delegatedCalls": [{"methodId": "D"}]},
                {"methodId": "C", "version": "0.1.3", "receiverType": "material",
                 "parameters": [], "returnType": "object",
                 "delegatedCalls": [{"methodId": "D"}]},
                {"methodId": "D", "version": "0.1.3", "receiverType": "material",
                 "parameters": [], "returnType": "object"},
            ],
            "queryConfigs": [], "composeConfigs": [],
        }
        _, diags = compile_package(_l0_pkg(), cat, {})
        self.assertFalse(any(d.code == "COMPILE-005" for d in diags))

    def test_self_delegation_cycle(self):
        # QA-T02-03：正式对象格式自委托应报环（M.CREATE_T 委托自身）
        cat = {
            "schemaVersion": "0.1.8", "version": "0.1.8",
            "methods": [
                {"methodId": "M.CREATE_T", "version": "0.1.8", "receiverType": "material",
                 "parameters": [], "returnType": "object",
                 "delegatedCalls": [{"methodId": "M.CREATE_T"}]},
            ],
            "queryConfigs": [], "composeConfigs": [],
        }
        _, diags = compile_package(_l0_pkg(), cat, {})
        self.assertTrue(any(d.code == "COMPILE-005" for d in diags))

    def test_string_delegation_rejected(self):
        # R02：字符串委托项（非对象）应被明确拒绝
        cat = {
            "schemaVersion": "0.1.9", "version": "0.1.9",
            "methods": [
                {"methodId": "M.CREATE_T", "version": "0.1.9", "receiverType": "material",
                 "parameters": [], "returnType": "object",
                 "delegatedCalls": ["M.CREATE_T"]},
            ],
            "queryConfigs": [], "composeConfigs": [],
        }
        _, diags = compile_package(_l0_pkg(), cat, {})
        self.assertTrue(any(d.code == "COMPILE-001" for d in diags))

    def test_unknown_delegation_target_rejected(self):
        # R02：委托目标 MISSING 应被定位为失效引用
        cat = {
            "schemaVersion": "0.1.9", "version": "0.1.9",
            "methods": [
                {"methodId": "M.CREATE_T", "version": "0.1.9", "receiverType": "material",
                 "parameters": [], "returnType": "object",
                 "delegatedCalls": [{"methodId": "MISSING"}]},
            ],
            "queryConfigs": [], "composeConfigs": [],
        }
        _, diags = compile_package(_l0_pkg(), cat, {})
        self.assertTrue(any(d.code == "COMPILE-001" and "MISSING" in d.message for d in diags))

    def test_material_card_receiver(self):
        # QA-R5-01：material 定义 + card 运行引用 + 物料方法 → 通过（物料父类）
        cat = {
            "schemaVersion": "0.1.8", "version": "0.1.8",
            "methods": [
                {"methodId": "T.CARD_FLIP", "version": "0.1.8", "receiverType": "material",
                 "parameters": [], "returnType": "object"},
            ],
            "queryConfigs": [], "composeConfigs": [],
        }
        pkg = replace(_l0_pkg(), invocations=[
            {"id": "Q", "receiverBinding": {"instanceId": "C9", "kind": "card"},
             "methodBinding": {"methodId": "T.CARD_FLIP"}}])
        _, diags = compile_package(pkg, cat, {})
        self.assertFalse(any(d.code == "COMPILE-002" for d in diags))

    def test_current_version_compiles(self):
        # QA-R5-02：当前版本 0.1.8 作者包通过编译器版本门
        pkg = replace(_l0_pkg(), schemaVersion="0.1.8")
        _, diags = compile_package(pkg, _catalog(), {})
        self.assertFalse(any(d.code == "SCHEMA-002" for d in diags))

    def test_field_read(self):
        pkg = replace(_l0_pkg(), definitions=_l0_pkg().definitions + [
            Definition("region", "H2", fields=["members"])],
            queries=[{"reads": [{"definitionId": "H2", "field": "undeclared"}]}])
        _, diags = compile_package(pkg, _catalog(), {})
        self.assertTrue(any(d.code == "COMPILE-006" for d in diags))

    def test_wrong_receiver_kind(self):
        # receiver.kind=card 但方法 Z.TRANSFER receiverType=region → 拒绝
        pkg = replace(_l0_pkg(), invocations=[
            {"id": "Q", "receiverBinding": {"instanceId": "H", "kind": "card"},
             "methodBinding": {"methodId": "Z.TRANSFER"}}])
        _, diags = compile_package(pkg, _catalog(), {})
        self.assertTrue(any(d.code == "COMPILE-002" for d in diags))

    def test_spoofed_receiver_kind(self):
        # QA-R3-04：定义 p1 是 player，receiver 自报 region → 拒绝（不信任自报 kind）
        pkg = replace(_l0_pkg(), invocations=[
            {"id": "Q", "receiverBinding": {"instanceId": "p1", "kind": "region"},
             "methodBinding": {"methodId": "Z.TRANSFER"}}])
        _, diags = compile_package(pkg, _catalog(), {})
        self.assertTrue(any(d.code == "COMPILE-002" for d in diags))

    def test_invalid_envelope(self):
        pkg = replace(_l0_pkg(), schemaVersion="9.9.9", revision=-1)
        _, diags = compile_package(pkg, _catalog(), {})
        self.assertTrue(any(d.code == "SCHEMA-002" for d in diags))
        self.assertTrue(any(d.code == "SCHEMA-001" for d in diags))

    def test_unknown_read(self):
        pkg = replace(_l0_pkg(), queries=[{"reads": [{"definitionId": "MISSING", "field": "secret"}]}])
        _, diags = compile_package(pkg, _catalog(), {})
        self.assertTrue(any(d.code == "COMPILE-001" and "MISSING" in d.message for d in diags))

    def test_body_digest_changes(self):
        # QA-R3-05：定义正文改变 → 摘要改变
        p1, _ = compile_package(_l0_pkg(), _catalog(), {})
        pkg2 = replace(_l0_pkg(), definitions=[Definition("region", "H", body={"capacity": 0})])
        p2, _ = compile_package(pkg2, _catalog(), {})
        self.assertNotEqual(p1.authorDigest, p2.authorDigest)

    def test_event_index_object(self):
        # QA-R3-03：eventIndex 应为 object（dict）
        pkg, _ = compile_package(_l0_pkg(), _catalog(), {})
        self.assertIsInstance(pkg.eventIndex, dict)


class TestInvocationLinks(unittest.TestCase):
    """R8-01：调用→事件→流程→状态的显式联系在编译期校验。"""

    def _l0_with_links(self) -> AuthorPackage:
        return AuthorPackage(
            schemaVersion="0.1.9", semanticVersion="1.0.0", packageId="pkg-l0", revision=0,
            definitions=[Definition("player", "p1"), Definition("region", "H"),
                         Definition("region", "D"), Definition("material", "C9")],
            flows=[{"id": "F", "states": ["S_wait", "S_done"]}],
            events=[{"id": "E", "binding": {"state": "S_wait"}, "priority": 5,
                     "result": [], "control": {"transition": "S_done"}}],
            invocations=[{"id": "Q", "flowId": "F", "eventId": "E",
                          "receiverBinding": {"instanceId": "H"},
                          "methodBinding": {"methodId": "Z.TRANSFER"}}],
        )

    def test_valid_links_compile(self):
        pkg, diags = compile_package(self._l0_with_links(), _catalog(), {})
        self.assertIsNotNone(pkg, [d.message for d in diags])
        self.assertEqual(pkg.flowIndex["F"]["states"], ["S_wait", "S_done"])

    def test_missing_flow_id_diagnosed(self):
        base = self._l0_with_links()
        pkg, diags = compile_package(
            replace(base, invocations=[{**base.invocations[0], "flowId": "MISSING"}]),
            _catalog(), {})
        self.assertIsNone(pkg)
        self.assertTrue(any("MISSING" in d.message for d in diags))

    def test_missing_event_id_diagnosed(self):
        base = self._l0_with_links()
        pkg, diags = compile_package(
            replace(base, invocations=[{**base.invocations[0], "eventId": "MISSING"}]),
            _catalog(), {})
        self.assertIsNone(pkg)
        self.assertTrue(any("MISSING" in d.message for d in diags))

    def test_missing_transition_diagnosed(self):
        base = self._l0_with_links()
        pkg, diags = compile_package(
            replace(base, events=[{**base.events[0], "control": {"transition": "MISSING"}}]),
            _catalog(), {})
        self.assertIsNone(pkg)
        self.assertTrue(any("MISSING" in d.message for d in diags))

    def test_entry_state_outside_flow_diagnosed(self):
        base = self._l0_with_links()
        pkg, diags = compile_package(
            replace(base, events=[{**base.events[0], "binding": {"state": "S_pick"}}]),
            _catalog(), {})
        self.assertIsNone(pkg)
        self.assertTrue(any("S_pick" in d.message for d in diags))


if __name__ == "__main__":
    unittest.main()
