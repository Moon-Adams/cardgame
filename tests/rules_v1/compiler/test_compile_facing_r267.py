"""R267-1：编译期拒绝非白名单面（`T.CARD_FLIP`），定位到 parameters.facing。"""
from __future__ import annotations

import unittest

from rules_v1.compiler.compile import compile_package
from rules_v1.model.representations import AuthorPackage, Definition


def _pkg(facing) -> AuthorPackage:
    return AuthorPackage(
        schemaVersion="0.2.9", semanticVersion="0.2.9",
        packageId="p1", revision=1,
        definitions=[Definition("material", "card_t",
                                body={"materialKind": "card",
                                      "cardAttributes": {"rank": {
                                          "type": "integer", "default": 3}}})],
        flows=[{"id": "main", "states": ["s1", "s2"]}],
        events=[{"id": "ev1", "flowId": "main", "binding": {"state": "s1"},
                 "control": {"transition": "s2"},
                 "segments": {"paymentInvocationIds": [],
                              "resultInvocationIds": ["flip1"]}}],
        invocations=[{"id": "flip1", "flowId": "main", "eventId": "ev1",
                      "receiverBinding": {"instanceId": "left", "kind": "card"},
                      "methodBinding": {"methodId": "T.CARD_FLIP"},
                      "parameters": [{"facing": facing}]}],
        queries=[],
        initialSetup={"cards": [{"id": "left", "definitionId": "card_t"}],
                      "players": [], "regions": []},
    )


def _catalog() -> dict:
    return {"schemaVersion": "0.2.9", "version": "0.2.9",
            "methods": [{"methodId": "T.CARD_FLIP", "version": "0.2.7",
                         "receiverType": "material",
                         "parameters": [{"name": "facing", "type": "enum"}],
                         "returnType": "object"}],
            "queryConfigs": [], "composeConfigs": []}


class TestCompileFacingWhitelist(unittest.TestCase):
    def test_allowed_facings_compile_clean(self):
        for facing in ("face_up", "face_down"):
            _, diags = compile_package(_pkg(facing), _catalog(), {})
            self.assertFalse(any(d.code == "COMPILE-013" for d in diags), facing)

    def test_sideways_rejected_with_path(self):
        _, diags = compile_package(_pkg("sideways"), _catalog(), {})
        bad = [d for d in diags if d.code == "COMPILE-013"]
        self.assertTrue(bad, "sideways 应被拒绝")
        self.assertIn("parameters.facing", bad[0].message)

    def test_empty_facing_rejected(self):
        _, diags = compile_package(_pkg(""), _catalog(), {})
        self.assertTrue(any(d.code == "COMPILE-013" for d in diags))


if __name__ == "__main__":
    unittest.main()
