"""Use the same material snapshot during editing and assembly."""
from copy import deepcopy
import unittest

from native_author.facility_rules import FacilityCall, FacilityOrDiceEdit, apply_facility_or_dice
from native_author.material_document import empty_material_package
from native_author.movement_rules import MoveRuleEdit, MovementCall, apply_movement_rules
from native_author.rules_assembly import compile_project
from native_author.rules_document import build_snapshot
from .test_movement_dialog import movement_project, route


class ImportedMovementTests(unittest.TestCase):
    def test_imported_map_and_die_with_a_real_roll_binding(self):
        project = movement_project()
        doc = project["document"]
        materials = empty_material_package("board-game")
        board = next(item for item in doc["definitions"] if item["id"] == "map-template")
        doc["definitions"].remove(board)
        materials["materials"] = [board, {"id": "dice", "kind": "material", "body": {"materialKind": "die"}}]
        project["materialImports"] = [build_snapshot(materials)]
        doc["initialSetup"]["materials"].append({"id": "die", "definitionId": "dice"})
        doc["initialSetup"]["placements"].append({"member": "die", "region": "H"})
        initial = deepcopy(project)
        die = {"instanceId": "die", "faces": [{"id": "one", "value": 1}, {"id": "two", "value": 2}]}
        roll = FacilityCall("move", "result", "T.ROLL", "die", {})
        rolled = apply_facility_or_dice(project, [
            FacilityOrDiceEdit("dice", "die", die, True),
            FacilityOrDiceEdit("calls", "roll", roll, True)])
        self.assertTrue(rolled.ok, rolled.diagnostics)
        move = MovementCall("move", "result", "T.MOVE", "red", {"steps": 1}, {"rollId": "roll"})
        moved = apply_movement_rules(rolled.package, [
            MoveRuleEdit("routes", "board", route(), True), MoveRuleEdit("calls", "walk", move, True)])
        self.assertTrue(moved.ok, moved.diagnostics)
        self.assertEqual(project, initial)
        self.assertEqual(moved.package["materialImports"], initial["materialImports"])
        self.assertEqual(moved.package["document"]["definitions"], initial["document"]["definitions"])
        compiled = compile_project(moved.package)
        self.assertTrue(compiled.ok, compiled.diagnostics)
