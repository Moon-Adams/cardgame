"""Check historical lookup precedence and explicit deletion results."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
from repository_paths import lookup


class HistoricalPathsTests(unittest.TestCase):
    manifest = {"entries": [
        {"source": "docs/04.md", "action": "archive", "destination": "archive/legacy-runtime/docs/04.md", "reason": "old contract"},
        {"source": "old/copy.zip", "action": "delete", "destination": None, "reason": "duplicate", "duplicate_of": "archive/kept.zip"},
    ]}

    def test_historical_contract_resolves_to_archive(self):
        self.assertEqual(lookup("docs\\04.md", self.manifest)["destination"], "archive/legacy-runtime/docs/04.md")

    def test_deleted_duplicate_keeps_reference(self):
        result = lookup("old/copy.zip", self.manifest)
        self.assertIsNone(result["destination"])
        self.assertEqual(result["duplicate_of"], "archive/kept.zip")

    def test_missing_file_is_explicit(self):
        with self.assertRaises(ValueError):
            lookup("unknown.md", self.manifest)

    def test_absolute_and_parent_paths_rejected(self):
        for value in ("../docs/04.md", "C:/docs/04.md", "/docs/04.md", "docs/../../x", ""):
            with self.subTest(value=value), self.assertRaises(ValueError):
                lookup(value, self.manifest)
