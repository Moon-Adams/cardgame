"""Qt round-robin authoring from the published estate example."""

from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PySide6.QtWidgets import QApplication, QDialog

from native_author.match_discard_fields import MatchFields
from native_author.rules_document import read_rules_project
from native_author.rules_window import RulesWindow
from native_author.turn_policy_dialog import (
    CardPolicyFields, PropertyTableDialog, SeatBindingsDialog, TurnPolicyDialog, show_turn_policy_editor,
)
from native_author.turn_policy_rules import apply_turn_policy, card_policy_defaults, turn_policy


EXAMPLE = Path(__file__).resolve().parents[2] / "examples" / "rules-v1" / "estate-trade" / "海湾置业·工程.json"


class TurnPolicyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def project(self):
        result = read_rules_project(EXAMPLE.read_text(encoding="utf-8"))
        self.assertTrue(result.ok, result.diagnostics)
        return result.package

    def test_open_steps_and_policy_compiler_reject_unlinked_deeds(self):
        project = self.project()
        original = deepcopy(project)
        existing = turn_policy(project)
        self.assertTrue(apply_turn_policy(project, existing).ok)
        wrong = deepcopy(existing)
        wrong["rules"]["properties"][0]["deedId"] = wrong["rules"]["properties"][1]["deedId"]
        refused = apply_turn_policy(project, wrong)
        self.assertFalse(refused.ok)
        self.assertIn("deedId", refused.diagnostics[0].path)
        self.assertEqual(project, original)

    def test_table_prices_and_player_order_cancel_apply_and_reopen(self):
        source = EXAMPLE.read_bytes()
        window = RulesWindow()
        self.addCleanup(window.close)
        self.addCleanup(window._mark_clean)
        self.assertTrue(window.open_project(EXAMPLE))
        original = deepcopy(window.applied)
        original_rule = turn_policy(original)
        self.assertEqual(window.turn_policy_editor_button.text(), "轮流行动…")
        ref = original_rule["rules"]["properties"][0]
        old_rents = ref["rents"]

        def fees(table):
            self.assertEqual(table.table.rowCount(), len(original_rule["rules"]["properties"]))
            self.assertEqual(table.table.cellWidget(0, 0).currentData(), ref["regionId"])
            table.table.item(0, 4).setText("1，2")
            table.accept()
            self.assertNotEqual(table.result(), QDialog.DialogCode.Accepted)
            self.assertIn("第 1 行", table.notice.text())
            self.assertEqual(table.table.item(0, 4).text(), "1，2")
            rents = [old_rents[0] + 1, *old_rents[1:]]
            table.table.item(0, 4).setText("，".join(map(str, rents)))
            table.table.item(0, 2).setText(str(ref["price"] + 1))
            table.accept()
            self.assertEqual(table.result(), QDialog.DialogCode.Accepted, table.notice.text())
            return table.result()

        def configure(dialog, *, cancel=False):
            dialog.resize(500, 420)
            dialog.show()
            self.app.processEvents()
            self.assertLessEqual(dialog.width(), 500)
            self.assertLessEqual(dialog.height(), 420)
            editor = dialog.editors["estate/1"]
            with patch.object(PropertyTableDialog, "exec", new=fees):
                editor.property_button.click()
            dialog.player_list.setCurrentRow(1)
            dialog._reorder(-1)
            self.assertEqual(window.applied, original)
            if cancel:
                dialog.reject()
            else:
                dialog.confirm.click()
                self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted, dialog.notice.text())
            return dialog.result()

        with patch.object(TurnPolicyDialog, "exec", new=lambda dialog: configure(dialog, cancel=True)):
            self.assertFalse(show_turn_policy_editor(window))
        self.assertEqual(window.applied, original)
        with patch.object(TurnPolicyDialog, "exec", new=configure):
            window.turn_policy_editor_button.click()
        expected = deepcopy(original_rule)
        expected["players"][:2] = reversed(expected["players"][:2])
        seats = {row["playerId"]: row for row in expected["rules"]["seats"]}
        expected["rules"]["seats"] = [seats[player] for player in expected["players"]]
        expected["rules"]["properties"][0]["price"] += 1
        expected["rules"]["properties"][0]["rents"][0] += 1
        self.assertEqual(turn_policy(window.applied), expected)

        window.undo_button.click()
        self.assertEqual(window.applied, original)
        window.redo_button.click()
        with TemporaryDirectory() as folder:
            copy = Path(folder) / "置业试改.json"
            self.assertTrue(window._save_to(copy))
            self.assertTrue(window.open_project(copy))
            dialog = TurnPolicyDialog(window.applied)
            self.addCleanup(dialog.close)
            self.assertEqual(dialog._players(), expected["players"])
            self.assertEqual(dialog.editors["estate/1"].properties, expected["rules"]["properties"])
            self.assertTrue(apply_turn_policy(window.applied, expected).ok)
        self.assertEqual(EXAMPLE.read_bytes(), source)

    def test_defaults_can_find_placed_deeds_while_leaving_prices_to_author(self):
        source = self.project()
        amended = apply_turn_policy(source, None)
        self.assertTrue(amended.ok, amended.diagnostics)
        form = TurnPolicyDialog(amended.package)
        self.addCleanup(form.close)
        fields = form.editors["estate/1"]
        existing = turn_policy(source)["rules"]
        fields.jail.setCurrentIndex(fields.jail.findData(existing["jailRegion"]))
        fields.detain.setCurrentIndex(fields.detain.findData(existing["goToJailRegion"]))

        def examine_seats(dialog):
            self.assertEqual([row["playerId"] for row in dialog.seats], existing_seat_ids)
            for i, seat in enumerate(existing["seats"]):
                picker = dialog.bindings[i]["cashId"]
                picker.setCurrentIndex(picker.findData(seat["cashId"]))
            dialog.accept()
            return dialog.result()

        def examine_properties(dialog):
            self.assertEqual(dialog.table.rowCount(), 0)
            dialog.autoconfigure.click()
            self.assertEqual(dialog.table.rowCount(), len(existing["properties"]))
            self.assertEqual(dialog.table.item(0, 2).text(), "")
            self.assertEqual(dialog.table.item(0, 4).text(), "")
            dialog.autoconfigure.click()
            self.assertEqual(dialog.table.rowCount(), len(existing["properties"]))
            dialog.reject()
            return dialog.result()

        existing_seat_ids = turn_policy(source)["players"]
        with patch.object(SeatBindingsDialog, "exec", new=examine_seats):
            fields.seat_button.click()
        self.assertEqual([seat["cashId"] for seat in fields._seats()],
                         [seat["cashId"] for seat in existing["seats"]])
        with patch.object(PropertyTableDialog, "exec", new=examine_properties):
            fields.property_button.click()
        self.assertEqual(fields.properties, [])

        def fill_prices(dialog):
            dialog.autoconfigure.click()
            by_region = {row["regionId"]: row for row in existing["properties"]}
            for index in range(dialog.table.rowCount()):
                region = dialog.table.cellWidget(index, 0).currentData()
                row = by_region[region]
                for column, key in enumerate(("price", "group", "rents", "buildCosts", "sellValues"), 2):
                    value = row[key]
                    if isinstance(value, list):
                        value = "，".join(map(str, value))
                    dialog.table.item(index, column).setText(str(value))
            dialog.accept()
            self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted, dialog.notice.text())
            return dialog.result()

        with patch.object(PropertyTableDialog, "exec", new=fill_prices):
            fields.property_button.click()
        form.accept()
        self.assertEqual(form.result(), QDialog.DialogCode.Accepted, form.notice.text())
        configured = turn_policy(form.value.package)
        self.assertEqual(configured["rules"]["properties"], existing["properties"])
        self.assertEqual(configured["players"], existing_seat_ids)

    def test_shared_card_parameters_preserve_specific_rules(self):
        project = self.project()
        defaults = card_policy_defaults(project, "match-discard/1")
        fields = CardPolicyFields(project, {**defaults, "extra": "custom"}, None)
        self.addCleanup(fields.close)
        fields.set_players(["C", "A", "B"])
        fields.deck.setCurrentIndex(fields.deck.findData("Q01"))
        fields.discard.setCurrentIndex(fields.discard.findData("Q02"))
        fields.hand_size.setText("4")
        result = fields.read_rules()
        self.assertEqual(result["extra"], "custom")
        self.assertEqual((result["deck"], result["discard"], result["handSize"]), ("Q01", "Q02", 4))
        self.assertEqual([seat["playerId"] for seat in result["seats"]], ["C", "A", "B"])
        dialog = TurnPolicyDialog(project)
        self.addCleanup(dialog.close)
        index = dialog.kind.findData("match-discard/1")
        self.assertGreaterEqual(index, 0)
        self.assertEqual(dialog.kind.itemText(index), "按颜色或牌面接牌")
        dialog.kind.setCurrentIndex(index)
        self.assertIsInstance(dialog.editors["match-discard/1"], MatchFields)
