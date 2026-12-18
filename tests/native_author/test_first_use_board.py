"""First-use board preparation through the native movement editor."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from python.author_agent.creation import edit
from python.native_author.first_use_board import prepare_board
from python.native_author.material_document import empty_material_package, write_material_package
from python.native_author.movement_dialog import MovementDialog, MovementRouteForm
from python.native_author.movement_rules import location_ids, routes
from python.native_author.rules_document import import_material_snapshot
from python.native_author.rules_locations import map_instance_ids
from python.native_author.rules_window import RulesWindow

from .test_movement_dialog import movement_project


def blank_project():
    return edit({}, "new_project", {"package_id": "new-board", "schema_version": "0.2.12"})


class FirstUseBoardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_create_preview_cancel_then_adopt_and_reopen(self):
        window = RulesWindow()
        self.addCleanup(window.close)
        self.addCleanup(window._mark_clean)
        original = blank_project()
        window._adopt_agent(original)

        def configure_board(box):
            box.board.setText("主棋盘")
            box.locations.setPlainText("广场\n桥\n港口")
            self.assertIn("主棋盘-模板", box.template_hint.text())
            self.assertEqual(box.region_preview.toPlainText().splitlines(),
                             ["主棋盘-广场", "主棋盘-桥", "主棋盘-港口"])
            box.accept()
            self.assertIsNotNone(box.value, box.notice.text())
            return box.result()

        def prepare(dialog, *, cancel):
            self.assertTrue(dialog.new_board_button.isEnabled())
            self.assertFalse(dialog.actions["routes"][0].isEnabled())
            with patch("python.native_author.movement_dialog.BoardSetupDialog.exec", new=configure_board):
                dialog.new_board_button.click()
            self.assertTrue(dialog.actions["routes"][0].isEnabled())
            self.assertEqual(map_instance_ids(dialog.draft), ["主棋盘"])
            self.assertIs(window.applied, original)
            if cancel:
                dialog.reject()
            else:
                dialog.accept()
                self.assertTrue(dialog.changed, dialog.status.text())
            return dialog.result()

        with patch("python.native_author.movement_dialog.MovementDialog.exec",
                   new=lambda dialog: prepare(dialog, cancel=True)):
            window.movement_editor_button.click()
        self.assertIs(window.applied, original)

        with patch("python.native_author.movement_dialog.MovementDialog.exec",
                   new=lambda dialog: prepare(dialog, cancel=False)):
            window.movement_editor_button.click()
        self.assertEqual(location_ids(window.applied, "主棋盘"), ["广场", "桥", "港口"])
        window.undo_button.click()
        self.assertEqual(window.applied, original)
        window.redo_button.click()
        with TemporaryDirectory() as directory:
            target = Path(directory) / "board.json"
            self.assertTrue(window._save_to(target))
            self.assertTrue(window.open_project(target))
            self.assertEqual(location_ids(window.applied, "主棋盘"), ["广场", "桥", "港口"])
            reopened = MovementDialog(window.applied)
            self.addCleanup(reopened.deleteLater)
            self.assertTrue(reopened.append_board_button.isEnabled())

    def test_create_append_and_continue_to_route_with_selected_regions(self):
        original = movement_project()
        baseline = deepcopy(original)
        dialog = MovementDialog(original)
        self.addCleanup(dialog.deleteLater)

        def create_board(box):
            box.board.setText("环岛")
            box.locations.setPlainText("港口\n桥")
            box.accept()
            self.assertIsNotNone(box.value, box.notice.text())
            return box.result()

        def append_stop(box):
            box.board.setCurrentText("环岛")
            box.locations.setPlainText("总站")
            self.assertEqual(box.region_preview.toPlainText(), "环岛-总站")
            box.accept()
            self.assertIsNotNone(box.value, box.notice.text())
            return box.result()

        with patch("python.native_author.movement_dialog.BoardSetupDialog.exec", new=create_board):
            dialog.new_board_button.click()
        with patch("python.native_author.movement_dialog.BoardSetupDialog.exec", new=append_stop):
            dialog.append_board_button.click()

        def route_board(form):
            self.assertEqual(form.map.currentData(), "环岛")
            self.assertEqual([region.currentData() for region, _ in form.stops.values()],
                             ["环岛-港口", "环岛-桥", "环岛-总站"])
            form.pieces.item(0).setCheckState(Qt.CheckState.Checked)
            form.accept()
            self.assertTrue(hasattr(form, "edit"), form.status.text())
            return form.result()

        with patch("python.native_author.movement_dialog.MovementRouteForm.exec", new=route_board):
            dialog.actions["routes"][0].click()
        self.assertEqual(len(routes(dialog.draft)), 1, dialog.status.text())
        dialog.accept()
        self.assertTrue(dialog.changed, dialog.status.text())
        self.assertEqual(routes(dialog.project)[0]["mapId"], "环岛")
        self.assertEqual(original, baseline)
        self.assertEqual(location_ids(dialog.project, "board"), ["start", "one", "two"])
        refused = prepare_board(dialog.project, "环岛", ["末站"], extend=True)
        self.assertFalse(refused.ok)

    def test_duplicate_board_or_generated_region_preserves_original(self):
        original = movement_project()
        original["document"]["definitions"].append({"kind": "region", "id": "东区-入口"})
        baseline = deepcopy(original)
        conflict = prepare_board(original, "board", ["入口", "出口"])
        self.assertFalse(conflict.ok)
        self.assertIn("已存在", conflict.diagnostics[0].message)
        conflict = prepare_board(original, "东区", ["入口", "出口"], capacity=4)
        self.assertFalse(conflict.ok)
        self.assertIn("东区-入口", conflict.diagnostics[0].message)
        self.assertEqual(original, baseline)
        successful = prepare_board(original, "东区", ["入口", "出口"])
        self.assertTrue(successful.ok, successful.diagnostics)
        self.assertEqual(location_ids(successful.package, "东区"), ["入口", "出口"])

    def test_routes_can_fill_missing_regions_for_an_imported_map_without_changing_it(self):
        source = movement_project()
        declarations = source["document"]["definitions"]
        definition = next(item for item in declarations if item["id"] == "map-template")
        declarations.remove(definition)
        materials = empty_material_package("external-board", 0)
        materials["materials"].append(definition)
        imported = import_material_snapshot(source, write_material_package(materials))
        self.assertTrue(imported.ok, imported.diagnostics)
        original = deepcopy(imported.project)
        dialog = MovementDialog(imported.project)
        self.addCleanup(dialog.deleteLater)
        self.assertFalse(dialog.append_board_button.isEnabled())
        event_id = original["document"]["events"][0]["id"]

        def configure_route(form, *, cancel=False):
            first_region, first_event = form.stops["start"]
            first_region.setCurrentIndex(first_region.findData("H"))
            first_event.setCurrentIndex(first_event.findData(event_id))
            form.pieces.item(0).setCheckState(Qt.CheckState.Checked)

            def choose_regions(box):
                self.assertEqual(box.preview.toPlainText().splitlines(), ["one → board-one", "two → board-two"])
                box.accept()
                return box.result()

            with patch("python.native_author.movement_dialog.RouteRegionDialog.exec", new=choose_regions):
                form.fill_regions_button.click()
            self.assertEqual([region.currentData() for region, _ in form.stops.values()],
                             ["H", "board-one", "board-two"])
            self.assertEqual(form.stops["start"][1].currentData(), event_id)
            self.assertFalse(form.fill_regions_button.isEnabled())
            if cancel:
                form.reject()
            else:
                form.accept()
                self.assertTrue(hasattr(form, "edit"), form.status.text())
            return form.result()

        with patch("python.native_author.movement_dialog.MovementRouteForm.exec",
                   new=lambda form: configure_route(form, cancel=True)):
            dialog.actions["routes"][0].click()
        self.assertEqual(dialog.draft, original)

        with patch("python.native_author.movement_dialog.MovementRouteForm.exec", new=configure_route):
            dialog.actions["routes"][0].click()
        dialog.accept()
        self.assertTrue(dialog.changed, dialog.status.text())
        self.assertEqual(dialog.project["materialImports"], original["materialImports"])
        self.assertEqual(routes(dialog.project)[0]["stops"], [
            {"locationId": "start", "regionId": "H", "eventId": event_id},
            {"locationId": "one", "regionId": "board-one"},
            {"locationId": "two", "regionId": "board-two"},
        ])
        self.assertEqual(imported.project, original)

    def test_new_routes_suggest_distinct_names_and_keep_manual_choices(self):
        project = movement_project()
        doc = project["document"]
        template = next(row for row in doc["definitions"] if row["id"] == "map-template")
        template["body"]["map"]["locations"] = ["board-two", "start", "one", "two", "occupied"]
        doc["definitions"].extend({"kind": "region", "id": name}
                                  for name in ("start", "board-start", "one", "board-two", "occupied"))
        other = prepare_board(project, "other", ["entry", "exit"])
        self.assertTrue(other.ok, other.diagnostics)
        source = other.package
        setup = source["document"]["initialSetup"]
        setup["movementRules"] = {"version": "movement/1", "routes": [
            {"mapId": "other", "ring": False, "pieces": ["blue"],
             "stops": [{"locationId": "entry", "regionId": "occupied"},
                       {"locationId": "exit", "regionId": "R_two"}]},
        ]}
        spare = prepare_board(source, "spare", ["entry", "exit"])
        self.assertTrue(spare.ok, spare.diagnostics)
        project = spare.package

        def selected(form):
            return {location: region.currentData() for location, (region, _) in form.stops.items()}

        form = MovementRouteForm(project, preferred_board="board")
        self.addCleanup(form.deleteLater)
        self.assertEqual(selected(form), {"board-two": None, "start": "board-start", "one": "one",
                                          "two": "board-two", "occupied": None})
        start = form.stops["start"][0]
        start.setCurrentIndex(start.findData("H"))
        one = form.stops["one"][0]
        one.setCurrentIndex(one.findData(None))
        form.map.setCurrentIndex(form.map.findData("spare"))
        form.map.setCurrentIndex(form.map.findData("board"))
        self.assertEqual(selected(form), {"board-two": None, "start": "H", "one": None,
                                          "two": "board-two", "occupied": None})

        saved = {"mapId": "board", "ring": True, "pieces": ["red"],
                 "stops": [{"locationId": "start", "regionId": "H"}]}
        edit = MovementRouteForm(project, saved)
        self.addCleanup(edit.deleteLater)
        self.assertEqual(selected(edit), {"board-two": None, "start": "H", "one": None,
                                          "two": None, "occupied": None})
