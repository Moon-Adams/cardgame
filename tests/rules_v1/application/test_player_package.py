"""P01 exercises the released Qt exports and offline package diagnostics."""
import base64
from copy import deepcopy
from dataclasses import asdict
import hashlib
import json
from pathlib import Path
import unittest

from rules_v1.application.player_package import PlayerPackageError, load_player_package
from rules_v1.compiler import compile_package
from rules_v1.model.loader import load_method_catalog, schema_dir_for_version


LG1 = Path(__file__).resolve().parents[3] / "reports/codex/initial-demo/lg1"
EXPORTS = LG1 / "exports"
IMAGE_PACKAGE = LG1 / "c/lg1-desktop/package/game.json"


def _encode(value):
    return json.dumps(value, ensure_ascii=False).encode("utf-8")


class PlayerPackageTests(unittest.TestCase):
    def assert_rejected(self, raw, code, path):
        with self.assertRaises(PlayerPackageError) as raised:
            load_player_package(raw)
        error = raised.exception
        self.assertIsInstance(error, ValueError)
        self.assertEqual((error.code, error.path), (code, path))
        self.assertTrue(error.message)

    def test_all_eight_qt_rule_exports_match_author_compiler_digest(self):
        manifest = json.loads((EXPORTS / "index.json").read_bytes())
        self.assertEqual(len(manifest), 8)
        for sample in manifest:
            with self.subTest(sample=sample["sample"]):
                raw = (EXPORTS / (sample["sample"] + ".json")).read_bytes()
                package = load_player_package(raw)
                author = package.authorPackage
                self.assertEqual(author.schemaVersion, sample["schema"])
                self.assertEqual(author.semanticVersion, sample["schema"])
                self.assertEqual(package.packageDigest, "sha256:" + sample["fileSha256"])
                self.assertIn(sample["entry"], package.entryEventIds)
                self.assertEqual(package.assets, {})
                catalog = load_method_catalog(schema_dir_for_version(author.schemaVersion))
                compiled, diagnostics = compile_package(author, catalog, {})
                self.assertIsNotNone(compiled, diagnostics)
                self.assertEqual(compiled.authorDigest, sample["compiledDigest"])

    def test_display_binding_must_resolve_each_named_face_level(self):
        for field in ("definitionRef/id", "formId", "faceId"):
            with self.subTest(field=field):
                container = json.loads(IMAGE_PACKAGE.read_bytes())
                appearance = container["document"]["presentation"]["elements"][0]["binding"]["appearance"]
                if field == "definitionRef/id":
                    appearance["definitionRef"]["id"] = "missing"
                else:
                    appearance[field] = "missing"
                self.assert_rejected(_encode(container), "INVALID_ASSET_REFERENCE",
                                     "/document/presentation/elements/0/binding/appearance/" + field)

    def test_packaged_image_and_typed_presentation_reach_compiler(self):
        raw = IMAGE_PACKAGE.read_bytes()
        package = load_player_package(raw)
        record = json.loads(raw)["files"][0]
        image = base64.b64decode(record["dataBase64"])
        self.assertEqual(package.assets, {"pawn-front": image})
        self.assertEqual(package.packageDigest, "sha256:" + hashlib.sha256(raw).hexdigest())
        self.assertEqual((package.entryFlowId, package.entryState, package.entryEventIds),
                         ("S", "S_wait", ("play",)))
        self.assertIs(package.presentation, package.authorPackage.presentation)
        self.assertEqual(package.presentation.elements[0].binding["invocationSpecId"], "reveal")
        self.assertEqual(asdict(package.authorPackage.assets[0])["contentDigest"], record["contentDigest"])
        catalog = load_method_catalog(schema_dir_for_version(package.authorPackage.schemaVersion))
        compiled, diagnostics = compile_package(package.authorPackage, catalog, {})
        self.assertIsNotNone(compiled, diagnostics)

    def test_raw_byte_digest_distinguishes_whitespace(self):
        raw = (EXPORTS / "ordinary.json").read_bytes()
        package = load_player_package(raw)
        changed = load_player_package(b" " + raw)
        self.assertEqual(package.authorPackage, changed.authorPackage)
        self.assertNotEqual(package.packageDigest, changed.packageDigest)

    def test_two_ids_can_share_file_and_reference_through_distinct_styles(self):
        bag = json.loads(IMAGE_PACKAGE.read_bytes())
        document = bag["document"]
        alias = dict(document["assets"][0], assetId="layout-front")
        document["assets"].append(alias)
        document["presentation"]["elements"][0]["style"]["imageAssetId"] = "layout-front"
        self.assertEqual(len(bag["files"]), 1)
        contents = load_player_package(_encode(bag)).assets
        self.assertEqual(set(contents), {"pawn-front", "layout-front"})
        self.assertEqual(contents["pawn-front"], contents["layout-front"])

    def test_multiple_entry_bindings_keep_source_order_and_scope(self):
        document = json.loads((EXPORTS / "G02.json").read_bytes())
        document["flows"].append({"id": "other", "states": ["S_wait"]})
        document["events"].insert(0, dict(document["events"][0], flowId="other", id="otherMove"))
        package = load_player_package(_encode(document))
        self.assertEqual((package.entryFlowId, package.entryState), ("game", "S_wait"))
        self.assertEqual(package.entryEventIds, ("move", "arrive", "respond"))

    def test_bad_json_versions_and_author_shapes_report_source_pointer(self):
        for raw in (b"\xff", b'{"schemaVersion":"0.2.11", "schemaVersion":"0.2.12"}',
                    b'{"revision":NaN}', b'{"revision":1e400}', rb'{"packageId":"\udfff"}'):
            with self.subTest(raw=raw):
                self.assert_rejected(raw, "INVALID_JSON", "")
        plain = json.loads((EXPORTS / "ordinary.json").read_bytes())
        self.assert_rejected(_encode(dict(plain, schemaVersion="0.2.9")),
                             "UNSUPPORTED_VERSION", "/schemaVersion")
        self.assert_rejected(_encode(dict(plain, semanticVersion="0.2.12")),
                             "UNSUPPORTED_VERSION", "/semanticVersion")
        self.assert_rejected(_encode(dict(plain, revision=True)), "INVALID_PACKAGE", "/revision")
        bag = json.loads(IMAGE_PACKAGE.read_bytes())
        self.assert_rejected(_encode(dict(bag, formatVersion="2.0.0")),
                             "UNSUPPORTED_VERSION", "/formatVersion")
        bag["document"]["schemaVersion"] = "0.2.13"
        self.assert_rejected(_encode(bag), "UNSUPPORTED_VERSION", "/document/schemaVersion")

    def test_rejects_bad_base64_digest_and_mislabeled_image(self):
        source = json.loads(IMAGE_PACKAGE.read_bytes())
        cases = [
            ({"dataBase64": "???!"}, "/files/0/dataBase64"),
            ({"contentDigest": "sha256:" + "f" * 64}, "/files/0/contentDigest"),
            ({"mediaType": "image/jpeg"}, "/files/0/mediaType"),
            ({"mediaType": "text/html"}, "/files/0/mediaType"),
        ]
        for patch, path in cases:
            with self.subTest(patch=patch):
                bag = deepcopy(source)
                bag["files"][0].update(patch)
                self.assert_rejected(_encode(bag), "INVALID_FILE", path)

    def test_files_and_declarations_must_agree(self):
        source = json.loads(IMAGE_PACKAGE.read_bytes())
        self.assert_rejected(_encode(dict(source, files=[])),
                             "INVALID_ASSET", "/document/assets/0/packagePath")
        duplicate = deepcopy(source)
        duplicate["files"].append(duplicate["files"][0])
        self.assert_rejected(_encode(duplicate), "INVALID_FILE", "/files/1/packagePath")
        extra = deepcopy(source)
        extra["files"].append(dict(extra["files"][0], packagePath="assets/extra.png"))
        self.assert_rejected(_encode(extra), "INVALID_FILE", "/files/1/packagePath")
        for field, value in (("mediaType", "image/jpeg"), ("contentDigest", "sha256:" + "f" * 64)):
            invalid = deepcopy(source)
            invalid["document"]["assets"][0][field] = value
            self.assert_rejected(_encode(invalid), "INVALID_ASSET", f"/document/assets/0/{field}")
        duplicate_id = deepcopy(source)
        duplicate_id["document"]["assets"].append(duplicate_id["document"]["assets"][0])
        self.assert_rejected(_encode(duplicate_id), "INVALID_ASSET", "/document/assets/1/assetId")

    def test_missing_material_face_and_layout_assets_are_precise(self):
        bag = json.loads(IMAGE_PACKAGE.read_bytes())
        document = bag["document"]
        definitions = document["definitions"]
        index = next(i for i, row in enumerate(definitions) if row["id"] == "token")
        face_style = definitions[index]["body"]["appearance"]["forms"][0]["faces"][0]["style"]
        face_style["imageAssetId"] = "missing"
        self.assert_rejected(
            _encode(bag), "INVALID_ASSET_REFERENCE",
            f"/document/definitions/{index}/body/appearance/forms/0/faces/0/style/imageAssetId")
        face_style["imageAssetId"] = "pawn-front"
        document["presentation"]["elements"][0]["style"]["imageAssetId"] = "missing"
        self.assert_rejected(_encode(bag), "INVALID_ASSET_REFERENCE",
                             "/document/presentation/elements/0/style/imageAssetId")

    def test_missing_wrong_or_ambiguous_opening_is_rejected(self):
        source = json.loads((EXPORTS / "ordinary.json").read_bytes())
        without = deepcopy(source)
        del without["initialSetup"]["flowStart"]
        self.assert_rejected(_encode(without), "INVALID_ENTRY", "/initialSetup/flowStart")
        for field, value in (("flowId", "missing"), ("entryState", "missing"),
                             ("entryState", "S_done"), ("version", "flow-start/99")):
            invalid = deepcopy(source)
            invalid["initialSetup"]["flowStart"][field] = value
            self.assert_rejected(_encode(invalid), "INVALID_ENTRY", "/initialSetup/flowStart/" + field)
        wrong_flow = deepcopy(source)
        wrong_flow["events"][0]["flowId"] = "other"
        self.assert_rejected(_encode(wrong_flow), "INVALID_ENTRY", "/initialSetup/flowStart/entryState")
        duplicate = deepcopy(source)
        duplicate["events"].append(dict(duplicate["events"][0], flowId="other"))
        self.assert_rejected(_encode(duplicate), "INVALID_ENTRY", "/events/0/id")

    def test_invalid_start_event_reference_is_located_by_index(self):
        bag = json.loads(IMAGE_PACKAGE.read_bytes())
        bag["document"]["initialSetup"]["flowStart"]["states"][0]["enterEvents"] = ["e.[x]/~"]
        self.assert_rejected(_encode(bag), "INVALID_ENTRY",
                             "/document/initialSetup/flowStart/states/0/enterEvents/0")

    def test_malformed_opening_input_round_is_a_player_diagnostic(self):
        document = json.loads((EXPORTS / "G03.json").read_bytes())
        document["flows"][0]["inputRounds"][0]["participantRefs"] = [{"id": "p1"}]
        self.assert_rejected(_encode(document), "INVALID_ENTRY", "/flows/0/inputRounds/0/participantRefs")


if __name__ == "__main__":
    unittest.main()
