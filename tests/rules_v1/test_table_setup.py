"""E02a 的开局关系校验与真实建局。"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
import unittest

from rules_v1.compiler.compile import compile_package
from rules_v1.domain.errors import BusinessFailure
from rules_v1.domain.match import arrange_seats
from rules_v1.domain.table_setup import check_table_setup
from rules_v1.model.representations import AuthorPackage, Definition
from rules_v1.runtime.init import initialize_match


PATH = "initialSetup.tableSetup"
PLAYERS = ("甲", "乙", "丙")
REGIONS = ("手牌", "桌面")


def _author() -> AuthorPackage:
    return AuthorPackage(
        schemaVersion="0.2.11",
        semanticVersion="0.2.11",
        packageId="table-setup-test",
        revision=0,
        definitions=(
            *(Definition("player", player) for player in PLAYERS),
            *(Definition("region", region) for region in REGIONS),
            Definition("material", "token", body={"materialKind": "pawn"}),
            Definition("material", "card_template", body={"cardAttributes": {}}),
        ),
        initialSetup={
            "cards": [{"id": "cardA", "definitionId": "card_template"}],
            "materials": [{"id": "pawnA", "definitionId": "token"}],
            "placements": [
                {"member": "pawnA", "region": "桌面", "facing": "face_down"},
                {"member": "cardA", "region": "手牌"},
            ],
            "tableSetup": {
                "version": "table-setup/1",
                "seats": {"甲": "东", "乙": "西"},
                "relations": [
                    {"kind": "region", "id": "手牌", "owner": "甲", "controllers": ["乙"]},
                    {"kind": "material", "id": "pawnA", "owner": None, "controllers": ["乙", "甲"]},
                    {"kind": "material", "id": "cardA", "owner": "乙", "controllers": []},
                ],
            },
        },
    )


class TableSetupCheckTest(unittest.TestCase):
    def assert_issue(self, setup, field, version="0.2.11"):
        issues = check_table_setup(version, setup, iter(PLAYERS), iter(REGIONS))
        self.assertIn(field, [path for path, _ in issues])
        self.assertTrue(all(path.startswith(PATH) and reason for path, reason in issues))

    def test_optional_partial_and_empty_setup(self):
        self.assertEqual(check_table_setup("0.2.10", {}, iter(()), iter(())), [])
        self.assertEqual(check_table_setup("0.2.11", _author().initialSetup,
                                           iter(PLAYERS), iter(REGIONS)), [])
        setup = {"tableSetup": {"version": "table-setup/1", "seats": {}, "relations": []}}
        self.assertEqual(check_table_setup("0.2.11", setup, (), ()), [])
        self.assert_issue(setup, PATH, version="0.2.10")

    def test_top_level_shape_and_required_keys(self):
        self.assert_issue({"tableSetup": None}, PATH)
        self.assert_issue({"tableSetup": {}}, f"{PATH}.seats")
        self.assert_issue({"tableSetup": {}}, f"{PATH}.relations")
        self.assert_issue({"tableSetup": {}}, f"{PATH}.version")
        self.assert_issue({"tableSetup": {"version": None}}, f"{PATH}.version")
        self.assert_issue({"tableSetup": {"unexpected": 1}}, f"{PATH}.unexpected")
        self.assert_issue({"tableSetup": {"seats": []}}, f"{PATH}.seats")
        self.assert_issue({"tableSetup": {"relations": {}}}, f"{PATH}.relations")

    def test_seat_assignment_checks_player_type_and_uniqueness(self):
        variants = [
            ({"未知": "北"}, "未知"),
            ({0: "北"}, "0"),
            ({"甲": "\t "}, "甲"),
            ({"甲": False}, "甲"),
            ({"甲": "东", "乙": "东"}, "乙"),
        ]
        for seats, field in variants:
            with self.subTest(seats=seats):
                setup = _author().initialSetup
                setup["tableSetup"]["seats"] = seats
                self.assert_issue(setup, f"{PATH}.seats.{field}")

    def test_relation_fields_and_cross_references(self):
        row_path = f"{PATH}.relations[0]"
        for changes, suffix in [
            ({"kind": ["region"]}, ".kind"),
            ({"kind": "player"}, ".kind"),
            ({"id": True}, ".id"),
            ({"id": " "}, ".id"),
            ({"id": "不存在"}, ".id"),
            ({"kind": "material", "id": "token"}, ".id"),
            ({"kind": "region", "id": "pawnA"}, ".id"),
            ({"owner": []}, ".owner"),
            ({"owner": "未知"}, ".owner"),
            ({"controllers": "甲"}, ".controllers"),
            ({"controllers": ("甲",)}, ".controllers"),
            ({"controllers": [[]]}, ".controllers[0]"),
            ({"controllers": ["未知"]}, ".controllers[0]"),
            ({"controllers": ["乙", "乙"]}, ".controllers[1]"),
            ({"unknown": 1}, ".unknown"),
        ]:
            with self.subTest(changes=changes):
                setup = _author().initialSetup
                setup["tableSetup"]["relations"][0].update(changes)
                self.assert_issue(setup, row_path + suffix)
        for missing in ("kind", "id", "owner", "controllers"):
            with self.subTest(missing=missing):
                setup = _author().initialSetup
                del setup["tableSetup"]["relations"][0][missing]
                self.assert_issue(setup, f"{row_path}.{missing}")
        setup = _author().initialSetup
        setup["tableSetup"]["relations"] = [None]
        self.assert_issue(setup, row_path)

    def test_duplicate_target_is_rejected_even_with_different_owner(self):
        setup = _author().initialSetup
        first = setup["tableSetup"]["relations"][0]
        setup["tableSetup"]["relations"].append(dict(first, owner="乙"))
        self.assert_issue(setup, f"{PATH}.relations[3].id")


class TableSetupInitTest(unittest.TestCase):
    def test_initializes_relationships_and_derives_reverse_seat_map(self):
        author = _author()
        compiled, issues = compile_package(author, {}, {})
        self.assertIsNotNone(compiled, issues)
        state = initialize_match(
            author, match_id="table-1",
            card_index=compiled.cardIndex, material_index=compiled.materialIndex,
        ).state
        self.assertEqual(state.lifecycle, "active")
        self.assertEqual(state.players, PLAYERS)
        self.assertEqual(state.seats, {"甲": "东", "乙": "西"})
        self.assertEqual(state.seat_players, {"东": "甲", "西": "乙"})
        self.assertEqual(state.member_index(), {"pawnA": "桌面", "cardA": "手牌"})
        self.assertEqual(state.placements["pawnA"].facing, "face_down")
        self.assertEqual(state.owners, {
            ("region", "手牌"): "甲", ("material", "pawnA"): None, ("material", "cardA"): "乙",
        })
        self.assertEqual(state.controllers, {
            ("region", "手牌"): ("乙",), ("material", "pawnA"): ("乙", "甲"),
            ("material", "cardA"): (),
        })
        exchanged = arrange_seats(state, {"甲": "西", "乙": "东"})
        self.assertEqual(exchanged.seats, {"甲": "西", "乙": "东"})
        self.assertEqual(exchanged.seat_players, {"西": "甲", "东": "乙"})
        self.assertEqual(state.seat_players, {"东": "甲", "西": "乙"})
        self.assertEqual(exchanged.owners, state.owners)
        self.assertEqual(exchanged.controllers, state.controllers)

        other = initialize_match(
            author, match_id="table-2",
            card_index=compiled.cardIndex, material_index=compiled.materialIndex,
        ).state
        author.initialSetup["tableSetup"]["relations"][1]["controllers"].clear()
        author.initialSetup["tableSetup"]["seats"]["甲"] = "北"
        self.assertEqual(other.controllers[("material", "pawnA")], ("乙", "甲"))
        self.assertEqual(other.seat_players, {"东": "甲", "西": "乙"})

    def test_runtime_rechecks_authored_data_with_field_paths(self):
        author = _author()
        setup = deepcopy(author.initialSetup)
        setup["tableSetup"]["seats"]["乙"] = "东"
        with self.assertRaises(BusinessFailure) as caught:
            initialize_match(replace(author, initialSetup=setup))
        self.assertEqual(caught.exception.code, "BUSINESS-001")
        self.assertIn(f"{PATH}.seats.乙", caught.exception.message)
        setup["tableSetup"]["seats"]["乙"] = "西"
        setup["tableSetup"]["relations"][1]["id"] = "token"
        with self.assertRaises(BusinessFailure) as caught:
            initialize_match(replace(author, initialSetup=setup))
        self.assertIn(f"{PATH}.relations[1].id", caught.exception.message)

    def test_historical_document_without_table_setup(self):
        author = AuthorPackage(
            schemaVersion="0.2.9",
            semanticVersion="0.2.9",
            packageId="historical",
            revision=0,
            definitions=(Definition("player", "甲"), Definition("region", "桌面"),
                         Definition("material", "token")),
            initialSetup={"placements": [{"member": "token", "region": "桌面"}]},
        )
        state = initialize_match(author).state
        self.assertEqual(state.member_index(), {"token": "桌面"})
        self.assertEqual(state.players, ("甲",))
        self.assertEqual(state.seats, {})
        self.assertEqual(state.seat_players, {})
        self.assertEqual(state.owners, {})
        self.assertEqual(state.controllers, {})
