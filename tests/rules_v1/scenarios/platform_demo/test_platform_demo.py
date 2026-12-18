"""Play the Qt-authored Lighthouse Bid files through the formal player protocol."""
from base64 import b64encode
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from native_author.game_export import CheckedExport, export_game, project_digest
from native_author.rules_assembly import assemble_project
from native_author.rules_document import read_rules_project, save_rules_project
from player_worker import handle_request
from rules_v1.application.player_service import PlayerService
from rules_v1.runtime.store import SQLiteStore
from tests.rules_v1.scenarios.platform_demo.scenario import make_project


def _write_text(path, text):
    # Inject the filesystem writer so the scenario can run without a Qt process.
    path.write_text(text, encoding="utf-8")
    return True


class LighthouseBidTests(unittest.TestCase):
    def test_variant_changes_only_bid_direction(self):
        expected = make_project()
        decision = next(event for event in expected["document"]["events"] if event["id"] == "resolveBid")
        direction = next(node for node in decision["condition"]["graph"]["nodes"] if node["id"] == "lowestWins")
        self.assertIs(direction["literal"]["value"], False)
        direction["literal"]["value"] = True
        self.assertEqual(make_project(variant=True), expected)

    def test_player_bids_and_rule_change_determine_real_final_score(self):
        cases = (
            (False, (2, 1), "p1", (2, -2)),
            (True, (2, 1), "p2", (-2, 2)),
            (False, (1, 2), "p2", (-2, 2)),
            (False, (1, 1), "p1", (2, -2)),
        )
        for variant, bids, winner, totals in cases:
            with self.subTest(variant=variant, bids=bids), TemporaryDirectory() as folder:
                self.play(Path(folder), variant, bids, winner, totals)

    def test_author_prompt_is_only_shown_on_its_own_action(self):
        with TemporaryDirectory() as folder:
            self.play(Path(folder), False, (2, 1), "p1", (2, -2),
                      prompt={"action": "选择出价", "field": "灯油数量"})

    def play(self, folder, variant, bids, winner, totals, prompt=None):
        path = folder / "lighthouse.rules.json"
        source = make_project(variant)
        if prompt:
            source["document"]["flows"][0]["inputRounds"][0]["collection"]["prompt"] = prompt
        saved = save_rules_project(source, path, writer=_write_text)
        self.assertTrue(saved.ok, saved.diagnostics)
        reopened = read_rules_project(path.read_text(encoding="utf-8"))
        self.assertTrue(reopened.ok, reopened.diagnostics)
        project = reopened.package
        checked = assemble_project(project, include_dependencies=True)
        self.assertTrue(checked.ok, checked.diagnostics)
        exported = export_game(project, folder / "game.json", CheckedExport(project_digest(project), checked),
                               writer=_write_text)
        self.assertTrue(exported.ok, exported.diagnostics)

        database = folder / "match.sqlite"
        game = {"version": "player-platform/1"}
        store = SQLiteStore(str(database))
        service = PlayerService(store)

        def command(operation, request_id, **fields):
            reply = handle_request(service, dict(game, operation=operation, requestId=request_id, **fields))
            self.assertIsNotNone(reply)
            self.assertTrue(reply["ok"], reply.get("error"))
            return reply

        def take(waiting, seat, name):
            reply = command("take", name, takeToken=waiting["takeToken"])
            self.assertEqual(reply["view"]["observerRef"]["instanceId"], seat)
            return reply

        def submit(view, request_id, arguments=None):
            action, = view["actions"]
            return dict(game, operation="submit", requestId=request_id, seatToken=view["seatToken"],
                        actionId=action["actionId"], windowId=action["windowId"], arguments=arguments or {},
                        **{k: view["view"][k] for k in ("revision", "viewGeneration", "snapshotId")})

        def expect(request):
            reply = handle_request(service, request)
            self.assertTrue(reply["ok"], reply.get("error"))
            return reply

        def check_turn(view, own, private, available, hidden):
            object_ids = {entry["ref"]["instanceId"] for entry in view["view"]["visibleObjects"]}
            self.assertIn(own, object_ids)
            self.assertNotIn(private, object_ids)
            region_ids = {entry["ref"]["instanceId"] for entry in view["view"]["visibleRegions"]}
            self.assertIn("board", region_ids)
            controls = {item["id"]: item for item in view["layout"]["elements"]}
            self.assertIn("board", controls)
            self.assertIn(available, controls)
            self.assertNotIn(hidden, controls)
            return tuple(controls[available][key] for key in ("x", "y", "width", "height", "zIndex"))

        try:
            start = command("create", "start", packageBase64=b64encode(exported.path.read_bytes()).decode("ascii"))
            game.update(start["game"])
            first = take(start, "p1", "take-east")
            east_control = check_turn(first, "eastReserve", "westReserve", "eastControl", "westControl")
            second = take(expect(submit(first, "place-east")), "p2", "take-west")
            west_control = check_turn(second, "westReserve", "eastReserve", "westControl", "eastControl")
            self.assertEqual(east_control, west_control)

            waiting = expect(submit(second, "place-west"))
            self.assertEqual((waiting["phase"], waiting["screen"]["progress"]), ("handoff", "0/2"))
            bid_east = take(waiting, "p1", "take-bid-east")
            if prompt:
                self.assertNotIn(prompt["action"], str(first))
                self.assertNotIn(prompt["field"], str(waiting))
                action, = bid_east["actions"]
                self.assertEqual(action["label"], prompt["action"])
                self.assertEqual(action["fields"][0]["label"], prompt["field"])
                self.assertEqual(action["fields"][0]["parameterId"], "oil")
            request = submit(bid_east, "bid-east", {"oil": bids[0]})
            invalid = handle_request(service, {**request, "requestId": "bad-bid", "arguments": {"oil": 4}})
            self.assertFalse(invalid["ok"])
            partial = expect(request)
            self.assertEqual((partial["phase"], partial["screen"]["progress"]), ("handoff", "1/2"))
            self.assertTrue({"actions", "layout", "view"}.isdisjoint(partial))

            store.close()
            store = SQLiteStore(str(database))
            service = PlayerService(store)
            self.assertEqual(expect(request), partial)
            bid_west = take(partial, "p2", "take-bid-west")
            denied = handle_request(service, dict(game, operation="view", requestId="old-seat",
                                                  seatToken=bid_east["seatToken"]))
            self.assertEqual(denied["error"]["code"], "NOT_AVAILABLE")
            for record in bid_west["view"]["visibleRecords"]:
                self.assertNotIn("oil", {field["fieldId"] for field in record["fields"]})

            next_view = expect(submit(bid_west, "bid-west", {"oil": bids[1]}))
            self.assertEqual(next_view["phase"], "playing")
            close_window = {**next_view, "seatToken": bid_west["seatToken"]}
            match = service.restore(game["matchId"])
            self.assertEqual(len(match.runtime.state.score_history), 1)
            stage = close_window["view"]["result"]
            self.assertEqual(stage["phase"], "intermediate")
            self.assertEqual({f["fieldId"]: f["value"] for f in stage["fields"]},
                             {"roundDelta:p1": totals[0], "roundDelta:p2": totals[1]})
            self.assertEqual({item["id"] for item in close_window["layout"]["elements"] if item["kind"] == "button"},
                             {"closeControl"})

            close = submit(close_window, "close")
            result = expect(close)
            self.assertEqual((result["phase"], result["actions"]), ("result", []))
            scores = {field["fieldId"]: field["value"] for field in result["view"]["result"]["fields"]}
            self.assertEqual(scores["winner"], winner)
            self.assertEqual((scores["total:p1"], scores["total:p2"]), totals)
            self.assertEqual((scores["roundDelta:p1"], scores["roundDelta:p2"]), totals)
            self.assertEqual((scores["rank:p1"], scores["rank:p2"]), (1, 2) if winner == "p1" else (2, 1))

            store.close()
            store = SQLiteStore(str(database))
            service = PlayerService(store)
            self.assertEqual(expect(close), result)
            match = service.restore(game["matchId"])
            self.assertEqual(len(match.runtime.state.score_history), 1)
            self.assertTrue(match.runtime.state.ending["sealed"])
            archived = sum(record.eventId == "archiveModel" for record in match.runtime.region_records)
            self.assertEqual(archived, 1)
        finally:
            store.close()
