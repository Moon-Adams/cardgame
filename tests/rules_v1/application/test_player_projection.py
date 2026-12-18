"""P04 exercises the released rule packages through the formal authority."""
from contextlib import closing
from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
from types import SimpleNamespace
import unittest

from jsonschema import Draft202012Validator
from referencing import Registry, Resource

from rules_v1.application.player_actions import resolve_action
from rules_v1.application.player_projection import project_seat
from rules_v1.application.player_service import PlayerService
from rules_v1.model.identity import ObjectRef
from rules_v1.runtime.store import SQLiteStore


_ROOT = Path(__file__).resolve().parents[3]
_LG1 = _ROOT / "reports/codex/initial-demo/lg1"
_EXPORTS = _LG1 / "exports"
_IMAGE = _LG1 / "c/lg1-desktop/package/game.json"
_CONTRACT = _ROOT / "packages/contracts/schema/rules-v1"


def _package(name):
    return (_EXPORTS / (name + ".json")).read_bytes()


def _dump(payload):
    return json.dumps(payload, ensure_ascii=False).encode("utf-8")


def _seat(match, player=None):
    return ObjectRef(match.match_id, "player", player or match.cursor.eligible_players[0])


def _validator():
    platform = json.loads((_CONTRACT / "player-platform-v1.schema.json").read_bytes())
    view = json.loads((_CONTRACT / "player-view/1/player-view.schema.json").read_bytes())
    registry = Registry().with_resource(view["$id"], Resource.from_contents(view))
    return Draft202012Validator({**platform, "$ref": "#/$defs/reply"}, registry=registry)


class PlayerProjectionTests(unittest.TestCase):
    def create(self, raw):
        with closing(SQLiteStore()) as store:
            return PlayerService(store).create(raw)

    def test_only_visible_regions_and_scored_seats_are_named(self):
        from rules_v1.application.player_projection import _visible_labels
        from tests.rules_v1.scenarios.platform_demo.scenario import make_project
        match = self.create(_dump(make_project()["document"]))
        shot = project_seat(match, _seat(match, "p1"))
        names = shot["layout"]["regionLabels"]
        self.assertEqual(names["eastHold"], "东储灯仓")
        self.assertEqual(names["board"], "公开灯台")
        self.assertNotIn("westHold", names)
        self.assertNotIn("seatLabels", shot["layout"])
        for key, value in (("winner", "p2"), ("total:p2", 3)):
            view = dict(shot["view"], result={"fields": [{"fieldId": key, "value": value}]})
            self.assertEqual(_visible_labels(match, view)["seatLabels"], {"p2": "乙席"})

    def test_published_samples_validate_as_take_and_view(self):
        validator = _validator()
        for name in ("ordinary", "action", "G01", "G02", "G03", "G04", "G05", "G06"):
            with self.subTest(name=name):
                match = self.create(_package(name))
                principal = _seat(match)
                shot = project_seat(match, principal)
                game = {"matchId": match.match_id, "packageDigest": match.package.packageDigest}
                self.assertEqual(shot, project_seat(match, principal))
                for operation in ("view", "take"):
                    token = {"seatToken": "example"} if operation == "take" else {}
                    validator.validate({"version": "player-platform/1", "ok": True, "requestId": "projection",
                                        "operation": operation, "game": game, **shot, **token})

    def test_ordinary_and_expanded_actions_share_saved_canvas_coordinates(self):
        for name, original in (("ordinary", "playCard"), ("action", "reveal")):
            with self.subTest(name=name):
                match = self.create(_package(name))
                seat = _seat(match)
                shot = project_seat(match, seat)
                action, = shot["actions"]
                button, = shot["layout"]["elements"]
                self.assertEqual([button[key] for key in ("x", "y", "width", "height")], [28, 22, 160, 48])
                self.assertEqual(button["actionId"], action["actionId"])
                self.assertEqual(button["label"], "打出 9 点牌")
                self.assertNotIn("binding", button)
                internal = resolve_action(match, seat, action["actionId"], action["windowId"])
                self.assertEqual((internal.kind, internal.event_id, internal.label), ("invocation", "play", original))
                self.assertEqual(internal.runtime_context["stateInstance"], "S_wait")
                self.assertEqual(shot["view"]["availableInvocations"][0]["context"]["stateInstance"],
                                 match.cursor.source_instance)
                self.assertIsNone(resolve_action(match, seat, action["actionId"], "previous-window"))
                self.assertEqual(match.runtime.state.placements["C9"].region_id, "H")

    def test_branch_exposes_actual_calls_only_and_cannot_borrow_their_ids(self):
        match = self.create(_package("G02"))
        one, two = _seat(match, "p1"), _seat(match, "p2")
        shot = project_seat(match, one)
        self.assertEqual([choice["label"] for choice in shot["actions"]], ["throw"])
        self.assertEqual(project_seat(match, two)["actions"], [])
        for choice in shot["actions"]:
            self.assertIsNotNone(resolve_action(match, one, choice["actionId"], choice["windowId"]))
            self.assertIsNone(resolve_action(match, two, choice["actionId"], choice["windowId"]))
        with self.assertRaises(PermissionError):
            project_seat(match, ObjectRef("different-match", "player", "p1"))
        with self.assertRaises(PermissionError):
            project_seat(match, _seat(match, "absent-player"))

    def test_trade_result_does_not_create_fake_flow_control_button(self):
        match = self.create(_package("G01"))
        shot = project_seat(match, _seat(match))
        action, = shot["actions"]
        self.assertEqual(action["label"], "play")
        self.assertEqual(resolve_action(match, _seat(match), action["actionId"], action["windowId"]).kind, "event")
        self.assertTrue(shot["view"]["visibleRegions"])
        self.assertTrue(any(row["kind"] == "trade/1" for row in match.runtime.compiled.readPlans))
        self.assertEqual(match.runtime.compiled.methodBindings[0]["methodBinding"]["methodId"], "F.TRANSITION")

    def test_bid_field_and_penalty_show_only_eligible_inputs(self):
        match = self.create(_package("G03"))
        action, = project_seat(match, _seat(match))["actions"]
        self.assertEqual(action["fields"], [{"parameterId": "choice", "kind": "integer",
                                             "minimum": 0, "maximum": 3}])
        binding = resolve_action(match, _seat(match), action["actionId"], action["windowId"])
        self.assertEqual((binding.kind, binding.invocation_spec_id), ("input", "bidInput"))
        self.assertEqual(binding.runtime_context["roundId"], match.runtime.input_round.round_id)

        match = self.create(_package("G04"))
        action, = project_seat(match, _seat(match, "A"))["actions"]
        cards, colors = action["fields"]
        by_id = [item["ref"]["instanceId"] for item in cards["options"]]
        self.assertEqual(by_id, ["redTwo", "redPlain", "anyFour"])
        self.assertEqual(colors["parameterId"], "newColor")
        self.assertEqual(colors["dependsOn"], "cardId")
        self.assertEqual(colors["optionsByCandidate"], {
            "anyFour": [{"kind": "value", "value": "red"}, {"kind": "value", "value": "blue"}]
        })
        self.assertEqual(project_seat(match, _seat(match, "B"))["actions"], [])

    def test_explicit_observer_rule_cannot_fall_back_to_unrestricted_input(self):
        document = json.loads(_package("G03"))
        document["initialSetup"]["observerRules"] = [
            {"kind": "invocation", "id": "bidInput", "parameterId": "choice",
             "options": [0, 1, 2, 3], "audience": {"kind": "player", "playerId": "p2"}},
        ]
        match = self.create(_dump(document))
        denied = project_seat(match, _seat(match, "p1"))
        self.assertEqual((denied["actions"], denied["view"]["availableInvocations"]), ([], []))
        seat = _seat(match, "p2")
        action, = project_seat(match, seat)["actions"]
        self.assertEqual(resolve_action(match, seat, action["actionId"], action["windowId"]).kind, "observer-input")

    def test_hidden_image_is_absent_from_all_unauthorized_output(self):
        match = self.create(_IMAGE.read_bytes())
        owner = project_seat(match, _seat(match, "甲"))
        other = project_seat(match, _seat(match, "乙"))
        element, = owner["layout"]["elements"]
        self.assertEqual([element[key] for key in ("x", "y", "width", "height")], [52, 32, 172, 54])
        self.assertEqual(element["style"]["imageAssetId"], "pawn-front")
        self.assertEqual(set(owner["layout"]["assets"]["pawn-front"]), {"mediaType", "dataBase64"})
        self.assertEqual(other["layout"]["assets"], {})
        self.assertEqual(other["layout"]["elements"], [])
        self.assertEqual(other["actions"], [])
        encoded = json.dumps(other, ensure_ascii=False)
        for fragment in ("pawn-front", "assets/pawn.png", "靠岸", "打出 9 点牌", "iVBOR"):
            self.assertNotIn(fragment, encoded)

    def test_visible_card_identity_does_not_publish_its_hidden_front(self):
        bag = json.loads(_IMAGE.read_bytes())
        doc = bag["document"]
        del doc["presentation"]
        defs = {row["id"]: row for row in doc["definitions"]}
        defs["nine"]["body"]["appearance"] = deepcopy(defs["token"]["body"]["appearance"])
        doc["initialSetup"]["matchOptions"] = {
            "version": "match-options/1", "regions": {"H": {"visibility": {"front": "owner"}}},
        }
        match = self.create(_dump(bag))
        owner = project_seat(match, _seat(match, "甲"))
        other = project_seat(match, _seat(match, "乙"))
        face, = owner["layout"]["faces"]
        self.assertEqual(face["ref"]["instanceId"], "C9")
        self.assertEqual(face["style"]["imageAssetId"], "pawn-front")
        self.assertEqual(set(owner["layout"]["assets"]), {"pawn-front"})
        self.assertTrue(any(row["ref"]["instanceId"] == "C9" for row in other["view"]["visibleObjects"]))
        self.assertIsNone(other["layout"])

    def test_real_response_window_replaces_ordinary_actions_until_first_answer(self):
        from rules_v1.runtime import response_windows

        match = self.create((_LG1 / "c/response2/first.json").read_bytes())
        runtime = match.runtime
        first = _seat(match, "甲")
        second = _seat(match, "乙")
        prior = project_seat(match, first)
        self.assertTrue(prior["actions"])
        rule = response_windows.rule(runtime, "oldA")
        response_windows.start(runtime, rule, match.cursor.flow_id, match.cursor.source_instance,
                               "opening-action", [])
        window = "response:opening-action"
        for seat in (first, second):
            action, = project_seat(match, seat)["actions"]
            self.assertEqual(action["windowId"], window)
            self.assertEqual(action["fields"][0]["options"],
                             [{"kind": "value", "value": ""}, {"kind": "value", "value": "stop"}])
            self.assertEqual(resolve_action(match, seat, action["actionId"], window).kind, "response")
            self.assertIsNone(resolve_action(match, seat, prior["actions"][0]["actionId"],
                                             match.cursor.window_id))
        response_windows.command(SimpleNamespace(runtime=runtime), "submit",
                                 {"windowId": window, "player": "乙", "eventId": "stop"})
        self.assertEqual(project_seat(match, first)["actions"], [])
        self.assertEqual(project_seat(match, second)["actions"], [])

    def test_two_seats_keep_the_same_coordinates_under_different_author_bindings(self):
        document = json.loads(_package("ordinary"))
        document["definitions"].append({"id": "乙", "kind": "player"})
        document["initialSetup"]["flowStart"]["states"][0]["actors"].append("乙")
        layout = document["presentation"]
        layout["elements"].append(dict(layout["elements"][0], id="go-other"))
        layout["actorVisibility"].append({"elementId": "go-other", "actors": ["乙"]})
        match = self.create(_dump(document))
        a, b = (project_seat(match, _seat(match, player)) for player in ("甲", "乙"))
        (first,), (second,) = a["layout"]["elements"], b["layout"]["elements"]
        self.assertEqual((first["id"], second["id"]), ("go", "go-other"))
        self.assertNotEqual(first["actionId"], second["actionId"])
        geometry = ("x", "y", "width", "height", "zIndex")
        self.assertEqual([first[key] for key in geometry], [second[key] for key in geometry])

    def test_hidden_hand_members_do_not_change_other_seat_projection(self):
        bag = json.loads(_IMAGE.read_bytes())
        bag["document"]["initialSetup"]["matchOptions"] = {
            "version": "match-options/1",
            "regions": {"H": {"visibility": {"identity": "owner", "front": "owner",
                                               "back": "owner", "order": "owner"}}},
        }
        match = self.create(_dump(bag))
        other = _seat(match, "乙")
        shot = project_seat(match, other)
        hand = next(row for row in shot["view"]["visibleRegions"] if row["ref"]["instanceId"] == "H")
        self.assertEqual(hand["count"], 1)
        self.assertNotIn("members", hand)
        self.assertNotIn("C9", json.dumps(shot, ensure_ascii=False))
        rt = match.runtime
        before = rt.state
        rt.state = replace(
            before, regions={**before.regions, "H": replace(before.regions["H"], members=("hidden-other",))},
            placements={"hidden-other": before.placements["C9"]},
            member_kinds={**before.member_kinds, "hidden-other": "card"},
        )
        self.assertEqual(project_seat(match, other), shot)

    def test_role_worlds_differing_only_in_hidden_players_are_wire_equivalent(self):
        match = self.create(_package("G06"))
        board = match.runtime.state
        rows = board.role_data["roles"]["assignments"]
        observer = next(row["player"] for row in rows if row["role"] == "shade")
        view = project_seat(match, _seat(match, observer))
        visible = json.dumps(view, ensure_ascii=False, sort_keys=True)
        self.assertNotIn('"hunter"', visible)
        self.assertNotIn('"seer"', visible)
        secret = deepcopy(board.role_data)
        for row in secret["roles"]["assignments"]:
            row["role"] = {"hunter": "seer", "seer": "hunter"}.get(row["role"], row["role"])
        active = _seat(match, match.cursor.eligible_players[0])
        action, = project_seat(match, active)["actions"]
        self.assertEqual(resolve_action(match, active, action["actionId"], action["windowId"]).kind,
                         "observer-input")
        match.runtime.state = replace(board, role_data=secret)
        self.assertEqual(project_seat(match, _seat(match, observer)), view)


if __name__ == "__main__":
    unittest.main()
