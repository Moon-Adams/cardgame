"""E01a 作者工程编译、目录版本与定位回归。"""
from __future__ import annotations

import base64
import copy
import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "python"))

from native_author import rules_assembly as ra  # noqa: E402
from native_author import rules_document as rd  # noqa: E402


def _project(version: str) -> dict:
    project = rd.new_rules_project()
    project["document"]["schemaVersion"] = version
    project["document"]["flows"] = [{"id": "main", "states": ["start"], "entry": "start"}]
    return project


def _graph() -> dict:
    return {
        "basis": "committed_state",
        "nodes": [
            {"id": "values", "kind": "constant",
             "type": {"type": "bounded_set", "itemType": "integer"},
             "literal": {"type": "bounded_set", "value": [3, 5, 7]}},
            {"id": "step", "kind": "constant", "type": {"type": "integer"},
             "literal": {"type": "integer", "value": 2}},
            {"id": "check", "kind": "tool", "type": {"type": "bool"},
             "tool": "consecutive_numeric",
             "args": [{"param": "values", "from": "values"},
                      {"param": "step", "from": "step"}],
             "source": {"document": "rules.json", "line": 12, "column": 9}},
        ],
    }


def _attach_snapshot(project: dict, *, methods: tuple[str, ...] = (),
                     image: bytes | None = None) -> None:
    package = {
        "format": "cardgame-material-package", "formatVersion": "1.0.0",
        "packageId": "media", "revision": 0, "materials": [],
        "files": [], "assets": [],
        "dependencies": {"definitions": [], "markers": [], "events": [],
                         "methods": list(methods)},
    }
    if image is not None:
        record = {
            "packagePath": "assets/card.png", "mediaType": "image/png",
            "contentDigest": "sha256:" + hashlib.sha256(image).hexdigest(),
        }
        package["files"] = [dict(record, dataBase64=base64.b64encode(image).decode("ascii"))]
        package["assets"] = [dict(record, assetId="card-image")]
    project["materialImports"].append(
        rd.build_snapshot(package, "8ef219c0-7c55-4aee-8cc1-3fa3aa1cb452"))


class MethodCatalogTests(unittest.TestCase):
    def test_available_catalogs_match_exact_release_file(self) -> None:
        expected_routes = {
            **{f"0.1.{index}": f"0.1.{index}" for index in range(10)},
            **{f"0.2.{index}": "0.1.9" for index in range(7)},
            "0.2.9": "0.2.9", "0.2.11": "0.2.11",
        }
        self.assertEqual(set(expected_routes), set(rd.SUPPORTED_SCHEMA_VERSIONS))
        for author_version, expected in expected_routes.items():
            with self.subTest(version=author_version):
                catalog, actual = ra.catalog_for_version(author_version)
                self.assertEqual(actual, expected)
                path = rd.RULES_V1_SCHEMA_ROOT / expected / "method-catalog.json"
                original = json.loads(path.read_text(encoding="utf-8"))
                if expected in {"0.1.0", "0.1.1", "0.1.2", "0.1.3", "0.1.4", "0.1.5"}:
                    for method in original["methods"]:
                        if "delegatedCalls" in method:
                            method["delegatedCalls"] = [
                                {"methodId": target} if isinstance(target, str) else target
                                for target in method["delegatedCalls"]
                            ]
                self.assertEqual(catalog, original)

    def test_versions_outside_author_allowlist_do_not_fall_back(self) -> None:
        for version in ("0.2.7", "0.2.8", "0.2.10", "9.0.0", "", None):
            with self.subTest(version=version):
                with self.assertRaises(ValueError):
                    ra.catalog_for_version(version)
        result = ra.compile_project(_project("0.2.8"))
        self.assertFalse(result.ok)
        self.assertEqual(result.diagnostics[0]["fieldPath"], "$.document.schemaVersion")
        self.assertEqual(result.catalog_version, "")

    def test_legacy_string_delegations_compile_with_target_id(self) -> None:
        result = ra.compile_project(_project("0.1.0"))
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(result.catalog_version, "0.1.0")
        by_method = {item["methodId"]: item for item in result.catalog["methods"]}
        self.assertIn({"methodId": "Z.TRANSFER"}, by_method["T.PLACE"]["delegatedCalls"])

        frozen = rd.RULES_V1_SCHEMA_ROOT / "0.1.0" / "method-catalog.json"
        raw = json.loads(frozen.read_text(encoding="utf-8"))
        self.assertIn("Z.TRANSFER", next(item["delegatedCalls"] for item in raw["methods"]
                                        if item["methodId"] == "T.PLACE"))

    def test_0_1_2_uses_frozen_author_schema(self) -> None:
        result = ra.compile_project(_project("0.1.2"))
        self.assertFalse(result.ok)
        self.assertEqual(result.diagnostics[0]["fieldPath"], "$.document.schemaVersion")
        self.assertIn("0.1.2", result.diagnostics[0]["message"])


class CompileProjectTests(unittest.TestCase):
    def test_save_and_reopen_draft_without_flow_keeps_compile_error(self) -> None:
        project = _project("0.1.9")
        del project["document"]["flows"]

        def write_text(path: Path, text: str) -> tuple[bool, str]:
            path.write_text(text, encoding="utf-8")
            return True, ""

        with tempfile.TemporaryDirectory() as directory:
            draft = Path(directory) / "draft.json"
            saved = rd.save_rules_project(project, draft, writer=write_text)
            self.assertTrue(saved.ok, saved.diagnostics)
            reopened = rd.read_rules_project(draft.read_text(encoding="utf-8"))
            self.assertTrue(reopened.ok, reopened.diagnostics)
        compiled = ra.compile_project(reopened.package)
        self.assertFalse(compiled.ok)
        self.assertEqual(compiled.diagnostics[0]["code"], "NATIVE-COMPILE-FLOW-ENTRY")
        self.assertEqual(compiled.diagnostics[0]["fieldPath"], "$.document.flows")
        self.assertEqual(compiled.summary, {})

    def test_summary_matches_i1_with_assembled_snapshot_and_is_repeatable(self) -> None:
        project = ra.load_sample_project()
        original = copy.deepcopy(project)
        result = ra.compile_project(project)
        self.assertTrue(result.ok, result.diagnostics)
        self.assertIn("black", {item["id"] for item in result.document["definitions"]})
        self.assertEqual(result.catalog_version, "0.2.9")
        self.assertEqual(result.diagnostics, [])
        self.assertEqual(project, original)
        reread = rd.read_rules_project(json.dumps(project))
        self.assertTrue(reread.ok, reread.diagnostics)
        self.assertEqual(ra.compile_project(reread.package), result)

        from native_author.game_export import project_digest
        from compile_run_driver import build_package, describe_compiled
        from rules_v1.compiler import compile_package

        compiled, problems = compile_package(build_package(result.document), result.catalog, {})
        self.assertEqual(problems, [])
        self.assertEqual(result.summary, describe_compiled(compiled))
        self.assertEqual(result.summary["authorDigest"], compiled.authorDigest)
        self.assertEqual(result.project_digest, project_digest(project))

    def test_asset_only_edit_changes_project_digest_without_changing_compiler_digest(self) -> None:
        projects = [_project("0.2.9"), _project("0.2.9")]
        black_pixel = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAAAAAA6fptVAAAACklEQVR4nGNgAAAAAgABSK+kcQAAAABJRU5ErkJggg=="
        white_pixel = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAAAAAA6fptVAAAACklEQVR4nGP4DwABAQEAsTj2FAAAAABJRU5ErkJggg=="
        _attach_snapshot(projects[0], image=base64.b64decode(black_pixel))
        _attach_snapshot(projects[1], image=base64.b64decode(white_pixel))
        first, second = (ra.compile_project(project) for project in projects)
        self.assertTrue(first.ok, first.diagnostics)
        self.assertTrue(second.ok, second.diagnostics)
        self.assertNotEqual(first.project_digest, second.project_digest)
        self.assertNotEqual(first.document["assets"], second.document["assets"])
        self.assertEqual(first.summary["authorDigest"], second.summary["authorDigest"])

        projects[1]["document"]["revision"] += 1
        revised = ra.compile_project(projects[1])
        self.assertTrue(revised.ok, revised.diagnostics)
        self.assertNotEqual(second.project_digest, revised.project_digest)
        self.assertNotEqual(second.summary["authorDigest"], revised.summary["authorDigest"])

    def test_snapshot_method_dependency_keeps_exact_missing_catalog_error(self) -> None:
        project = _project("0.2.6")
        self.assertTrue(ra.compile_project(project).ok)
        _attach_snapshot(project, methods=("M.INIT",))
        result = ra.compile_project(project)
        self.assertFalse(result.ok)
        self.assertEqual(result.diagnostics[0]["fieldPath"],
                         "$.materialImports[0].dependencies.methods[0]")
        self.assertIn("没有 method-catalog.json", result.diagnostics[0]["message"])
        self.assertEqual((result.document, result.catalog, result.summary), ({}, {}, {}))

    def test_tool_version_keeps_precise_author_node_and_i1_sources(self) -> None:
        for version in ("0.2.1", "0.2.5", "0.2.6", "0.2.9", "0.2.11"):
            with self.subTest(version=version):
                project = _project(version)
                project["document"]["queries"] = [{"id": "sequence", "expression": _graph()}]
                result = ra.compile_project(project)
                self.assertTrue(result.ok, result.diagnostics)
                self.assertEqual(result.summary["expressions"][0]["id"], "sequence")

        project = _project("0.2.0")
        project["document"]["queries"] = [{"id": "sequence", "expression": _graph()}]
        result = ra.compile_project(project)
        self.assertFalse(result.ok)
        localized = result.diagnostics[0]
        self.assertEqual(localized["code"], "NATIVE-COMPILE-TOOL")
        self.assertIn("0.2.0", localized["message"])
        self.assertIn("consecutive_numeric", localized["message"])
        self.assertEqual(localized["source"], {
            "definitionId": "sequence", "nodePath": "check",
            "fieldPath": "$.document.queries[0].expression.nodes[2].tool",
        })
        self.assertEqual(localized["span"], {"document": "rules.json", "line": 12, "column": 9})
        self.assertTrue(any(item["code"] == "COMPILE-007"
                            and item["source"]["definitionId"] == "sequence"
                            and item["source"]["fieldPath"] == "expression"
                            for item in result.diagnostics))


if __name__ == "__main__":
    unittest.main()
