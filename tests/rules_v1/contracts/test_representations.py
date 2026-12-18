"""QA-T01-01 类型交付验收：四种表示与 S07 视图类型可从 Python 公开入口导入。"""
from __future__ import annotations

import unittest

import rules_v1.model as model


class TestRepresentationTypes(unittest.TestCase):
    def test_author_package_importable(self):
        self.assertTrue(hasattr(model, "AuthorPackage"))
        self.assertTrue(hasattr(model, "CompiledPackage"))

    def test_view_presentation_importable(self):
        self.assertTrue(hasattr(model, "PlayerView"))
        self.assertTrue(hasattr(model, "Presentation"))
        self.assertTrue(hasattr(model, "Element"))
        self.assertTrue(hasattr(model, "Asset"))

    def test_snapshot_record_importable(self):
        self.assertTrue(hasattr(model, "MatchSnapshot"))
        self.assertTrue(hasattr(model, "RuntimeRecord"))

    def test_construct(self):
        pkg = model.AuthorPackage(schemaVersion="0.1.0", semanticVersion="1.0.0",
                                  packageId="pkg", revision=0)
        self.assertEqual(pkg.packageId, "pkg")
        snap = model.MatchSnapshot(matchId="m1", packageRef={}, semanticVersion="1.0.0",
                                   revision=0, lifecycle="playing")
        self.assertEqual(snap.matchId, "m1")


if __name__ == "__main__":
    unittest.main()
