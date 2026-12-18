"""E01b regressions for named author references and real card-cycle execution."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from python.author_agent.cycle_play import Match
from python.native_author import rules_definitions as definitions
from python.native_author import rules_document as document


SAMPLE = (Path(__file__).resolve().parents[2] / "python" / "native_author"
          / "examples" / "high-card.json")


class DefinitionReferences(TestCase):
    def load_sample(self):
        result = document.read_rules_project(SAMPLE.read_text(encoding="utf-8"))
        self.assertTrue(result.ok, result.diagnostics)
        return result.package

    def rename(self, project, kind, old, new):
        original = deepcopy(project)
        usages = definitions.usage_of(project, old)
        result = definitions.edit_definition(project, kind, old, {"toId": new}, "rename")
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(project, original)
        self.assertEqual(result.detail["renamed"], usages)
        return result.package

    def test_rename_high_card_round_trip_and_run(self):
        project = self.load_sample()
        project["document"]["metadata"]["name"] = "甲"
        old_card_id = project["document"]["initialSetup"]["cards"][0]["id"]
        project["document"]["initialSetup"]["cards"][0]["id"] = "比大小_甲"
        self.assertEqual(project["document"]["initialSetup"]["placements"][0]["member"],
                         old_card_id)
        project["document"]["initialSetup"]["placements"][0]["member"] = "比大小_甲"
        snapshot = deepcopy(project["materialImports"])

        for kind, old, new in [
            ("region", "比大小_甲", "甲方手牌计分"),
            ("region", "比大小_乙", "乙方手牌计分"),
            ("region", "比大小_牌堆", "发牌堆"),
            ("region", "比大小_弃牌", "回收堆"),
            ("player", "甲", "甲方"),
        ]:
            project = self.rename(project, kind, old, new)

        with TemporaryDirectory() as directory:
            target = Path(directory) / "比大小-改名.json"
            saved = document.save_rules_project(project, target)
            self.assertTrue(saved.ok, saved.diagnostics)
            result = document.read_rules_project(target.read_text(encoding="utf-8"))
            self.assertTrue(result.ok, result.diagnostics)
        reopened = result.package
        self.assertEqual(reopened["materialImports"], snapshot)

        doc = reopened["document"]
        self.assertEqual(doc["metadata"]["name"], "甲")
        self.assertEqual(doc["initialSetup"]["cards"][0]["id"], "比大小_甲")
        self.assertEqual(doc["initialSetup"]["placements"][0],
                         {"member": "比大小_甲", "region": "发牌堆", "facing": "face_down"})
        row = doc["flows"][0]["inputRounds"][0]
        self.assertEqual(row["participantRefs"], ["甲方", "乙"])
        self.assertEqual(row["cardChoice"]["regionByPlayer"],
                         {"甲方": "甲方手牌计分", "乙": "乙方手牌计分"})
        self.assertEqual(doc["events"][0]["condition"]["graph"]["nodes"][0]["readFrom"],
                         {"selectedCardOf": "甲方", "inputField": "cardId"})
        self.assertEqual([one["regionId"] for one in doc["resultViews"][0]["fields"]],
                         ["甲方手牌计分", "乙方手牌计分"])
        match = Match(reopened, "比大小")
        try:
            for _ in range(32):
                row = match.next_round()
                self.assertEqual([one["player"] for one in row["cards"]], ["甲方", "乙"])
                self.assertEqual(set(row["scores"]), {"甲方手牌计分", "乙方手牌计分"})
                if row["ended"]:
                    break
            self.assertTrue(match.ended)
            self.assertEqual(max(row["scores"].values()), 3)
        finally:
            match.close()

    def test_conflicting_player_map_key_keeps_draft(self):
        project = self.load_sample()
        choice = project["document"]["flows"][0]["inputRounds"][0]["cardChoice"]
        choice["regionByPlayer"]["甲方"] = "比大小_弃牌"
        before = deepcopy(project)
        result = definitions.edit_definition(project, "player", "甲", {"toId": "甲方"},
                                             "rename")
        self.assertFalse(result.ok)
        self.assertIsNone(result.package)
        self.assertEqual(result.diagnostics[0].path,
                         "$.document.flows[0].inputRounds[0].cardChoice.regionByPlayer['甲']")
        self.assertEqual(project, before)

    def test_delete_checks_typed_reference_and_ignores_same_named_instance(self):
        project = self.load_sample()
        before = deepcopy(project)
        blocked = definitions.edit_definition(project, "region", "比大小_弃牌",
                                              operation="remove")
        self.assertFalse(blocked.ok)
        self.assertIn("flows[0].cardCycle.discard", str(blocked.diagnostics[0]))
        self.assertEqual(project, before)
        instance_name = project["document"]["initialSetup"]["cards"][0]["id"]
        created = definitions.edit_definition(project, "region", instance_name, {"capacity": 1})
        self.assertTrue(created.ok, created.diagnostics)
        removed = definitions.edit_definition(created.package, "region", instance_name,
                                              operation="remove")
        self.assertTrue(removed.ok, removed.diagnostics)
        self.assertEqual(removed.package, before)

    def test_method_parameter_references_preserve_member_ids_and_draft_shape(self):
        project = self.load_sample()
        doc = project["document"]
        doc["invocations"].append({
            "id": "move",
            "eventId": "比大小_settle_eq",
            "receiverBinding": {"kind": "region", "instanceId": "比大小_牌堆"},
            "methodBinding": {"methodId": "Z.TRANSFER"},
            "parameters": [
                {"members": ["比大小_弃牌"]},
                {"target": {"region": "比大小_弃牌"}},
            ],
        })
        amended = self.rename(project, "region", "比大小_弃牌", "回收堆")
        self.assertEqual(amended["document"]["invocations"][-1]["parameters"], [
            {"members": ["比大小_弃牌"]},
            {"target": {"region": "回收堆"}},
        ])

    def test_legacy_transfer_uses_compiler_catalog(self):
        fixture = SAMPLE.parent / "legacy" / "demo-method.json"
        for version in ("0.1.0", "0.1.1", "0.1.5", "0.1.9", "0.2.0", "0.2.6"):
            with self.subTest(version=version):
                project = document.read_rules_project(fixture.read_text(encoding="utf-8")).package
                doc = project["document"]
                doc.update(schemaVersion=version, semanticVersion=version)
                doc.pop("queries")
                doc["definitions"].append(dict(kind="region", id="out"))
                move = doc["invocations"][0]
                move["methodBinding"]["methodId"] = "Z.TRANSFER"
                move["parameters"] = [{"members": ["b"]}, {"target": {"region": "out"}}]
                self.assertFalse(definitions.edit_definition(
                    project, "region", "out", operation="remove").ok)
                updated = self.rename(project, "region", "out", "discard")
                self.assertEqual(updated["document"]["invocations"][0]["parameters"],
                                 [{"members": ["b"]}, {"target": {"region": "discard"}}])

    def test_frozen_snapshot_reference_blocks_rename_and_remove(self):
        project = self.load_sample()
        material_package = document._snapshot_as_package(project["materialImports"][0], "1.0.0")
        material_package["dependencies"]["definitions"] = ["比大小_弃牌"]
        project["materialImports"][0] = document.build_snapshot(material_package)
        self.assertFalse(document.validate_rules_project(project))
        before = deepcopy(project)

        renamed = definitions.edit_definition(project, "region", "比大小_弃牌",
                                              {"toId": "回收堆"}, "rename")
        self.assertFalse(renamed.ok)
        self.assertEqual(renamed.diagnostics[0].path,
                         "$.materialImports[0].dependencies.definitions[0]")
        removed = definitions.edit_definition(project, "region", "比大小_弃牌", operation="remove")
        self.assertFalse(removed.ok)
        self.assertIn("materialImports[0].dependencies.definitions[0]", str(removed.diagnostics[0]))
        self.assertEqual(project, before)
