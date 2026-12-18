from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from tools import function_catalog as catalog


class FunctionCatalogTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.index = self.root / "cooperation_doc/function-index"
        self.pages = self.index / "modules"
        self.enterContext(patch.multiple(
            catalog, ROOT=self.root, CATALOG=self.index, PAGES=self.pages, PAGE_SIZE=2
        ))
        self.write("cooperation_doc/function-index/descriptions.json", "{}")

    def write(self, name, content):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return path

    def refresh(self, *paths):
        with patch("sys.argv", ["function_catalog.py", *paths]), redirect_stdout(StringIO()):
            catalog.main()

    def test_scoped_refresh_skips_repository_walk_and_matches_full_refresh(self):
        self.write("tools/changed.py", "def one(): pass\ndef two(): pass\ndef three(): pass\n")
        self.write("tools/drop/old.py", "def old(): pass\n")
        self.write("python/unchanged.py", "def unrelated(): pass\n")
        self.refresh()
        self.assertTrue((self.pages / "tools/changed.py.part-02.md").is_file())
        self.assertTrue((self.pages / "tools/drop/old.py.md").is_file())

        self.write("tools/changed.py", "def replaced(): pass\n")
        self.write("tools/plain.py", "VALUE = 1\n")
        self.write("tests/nested/new.py", "def added(): pass\n")
        (self.root / "tools/drop/old.py").unlink()
        (self.root / "tools/drop").rmdir()
        note = self.write("cooperation_doc/function-index/modules/tools/drop/notes.md", "手工记录")
        with (
            patch.object(catalog, "source_files", side_effect=AssertionError("scanned all sources")),
            patch.object(Path, "rglob", side_effect=AssertionError("scanned all pages")),
            patch.object(catalog, "walk_sources", wraps=catalog.walk_sources) as walk,
            patch.object(catalog, "publish", wraps=catalog.publish) as publish,
        ):
            self.refresh("tools/changed.py", "tools/plain.py")
            walk.assert_not_called()
            self.refresh("tools/drop", "tests/nested")
        walk.assert_called_once_with(self.root / "tests/nested")
        self.assertNotIn(self.pages / "python/README.md", [c.args[0] for c in publish.call_args_list])
        self.assertFalse((self.pages / "tools/changed.py.part-02.md").exists())
        self.assertFalse((self.pages / "tools/drop/old.py.md").exists())
        self.assertFalse((self.pages / "tools/drop/README.md").exists())
        self.assertTrue(note.is_file())
        self.assertIn("replaced", (self.pages / "tools/changed.py.md").read_text(encoding="utf-8"))
        self.assertIn("plain.py（无函数，查看源码）", (self.pages / "tools/README.md").read_text(encoding="utf-8"))
        self.assertIn("[nested]", (self.pages / "tests/README.md").read_text(encoding="utf-8"))
        self.assertTrue((self.pages / "tests/nested/new.py.md").is_file())

        (self.root / "tools/changed.py").unlink()
        (self.root / "tools/plain.py").unlink()
        self.refresh("tools/changed.py", "tools/plain.py")
        self.assertFalse((self.pages / "tools/changed.py.md").exists())
        self.assertFalse((self.pages / "tools/README.md").exists())
        self.assertNotIn("[tools]", (self.pages / "README.md").read_text(encoding="utf-8"))

        incremental = {p: p.read_bytes() for p in self.pages.rglob("*.md")}
        self.refresh()
        self.assertEqual(incremental, {p: p.read_bytes() for p in self.pages.rglob("*.md")})

    def test_missing_inventory_rebuilds_baseline_without_parsing_unrelated_source(self):
        self.write("python/one.py", "def one(): pass\n")
        self.write("python/two.py", "def two(): pass\n")
        self.refresh()
        (self.index / "source-inventory.json").unlink()
        changed = self.write("python/one.py", "VALUE = 1\n")
        with patch.object(catalog, "extract", wraps=catalog.extract) as extract:
            self.refresh("python/one.py")
        extract.assert_called_once_with(changed)
        self.assertFalse((self.pages / "python/one.py.md").exists())
        self.assertTrue((self.pages / "python/two.py.md").is_file())
        self.assertTrue((self.index / "source-inventory.json").is_file())


if __name__ == "__main__":
    unittest.main()
