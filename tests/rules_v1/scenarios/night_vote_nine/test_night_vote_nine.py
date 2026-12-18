"""Exercise the actual G06 player export through the formal worker and SQLite."""
from base64 import b64encode
from collections import Counter
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from player_worker import handle_request
from rules_v1.application.player_service import PlayerService
from rules_v1.runtime.secret_roles import SecretRoles
from rules_v1.runtime.store import SQLiteStore
from tests.rules_v1.scenarios.night_vote_nine.scenario import GAME_FOLDER, PLAYER_FILE

SEATS = tuple(f"{index}号" for index in range(1, 10))
FLOW = "月夜轮转"
WOLVES = "狼选人"
SEER = "预言家查验"
PROTECT = "女巫救毒"
POISON = "女巫用毒"
VOTE = "白天投票"
EXPECTED_ROLES = {"狼人": 3, "平民": 3, "预言家": 1, "女巫": 1, "猎人": 1}


def _fields(records):
    return [{field["fieldId"]: field["value"] for field in row["fields"]}
            for row in records if row["eventCode"] == "roles/1"]


class Game:
    def __init__(self, check, seed):
        self.check = check
        self.database = Path(check.enterContext(TemporaryDirectory())) / "match.sqlite"
        self.version = {"version": "player-platform/1"}
        self.identity = {}
        self.store = None
        self.reopen()
        check.addCleanup(self.close)
        data = b64encode((GAME_FOLDER / PLAYER_FILE).read_bytes()).decode("ascii")
        # Inject reproducible random inputs. The rule event still deals and commits all roles.
        source = SimpleNamespace(Random=lambda: Random(seed))
        with patch("rules_v1.application.player_service.random", source):
            self.waiting = self.ok("create", "import", packageBase64=data)
        self.identity = self.waiting["game"]
        self.turn = 0

    def close(self):
        if self.store is not None:
            self.store.close()
            self.store = None

    def reopen(self):
        self.close()
        self.store = SQLiteStore(str(self.database))
        self.service = PlayerService(self.store)

    @property
    def match(self):
        return self.service.restore(self.identity["matchId"])

    @property
    def seats(self):
        data = self.match.runtime.state.role_data["roles"]
        return {row.player: row.role for row in SecretRoles.from_payload(data).assignments}

    def request(self, operation, request_id, **fields):
        return {**self.version, **self.identity, "operation": operation, "requestId": request_id, **fields}

    def dispatch(self, request):
        reply = handle_request(self.service, request)
        self.check.assertIsNotNone(reply, request["operation"])
        return reply

    def ok(self, operation, request_id, **fields):
        reply = self.dispatch(self.request(operation, request_id, **fields))
        self.check.assertTrue(reply["ok"], reply.get("error"))
        return reply

    def take(self, seat):
        wait = self.waiting
        self.check.assertEqual(wait["phase"], "handoff")
        self.check.assertTrue({"view", "actions", "layout", "seatToken"}.isdisjoint(wait))
        self.check.assertEqual(wait["screen"]["seatLabel"], seat)
        active = self.ok("take", f"take-{self.turn}", takeToken=wait["takeToken"])
        self.check.assertEqual(active["view"]["observerRef"]["instanceId"], seat)
        return active

    def submit_request(self, active, **arguments):
        action, = active["actions"]
        stamp = {k: active["view"][k] for k in ("revision", "viewGeneration", "snapshotId")}
        return self.request("submit", f"turn-{self.turn}", seatToken=active["seatToken"],
                            actionId=action["actionId"], windowId=action["windowId"],
                            arguments=arguments, **stamp)

    def submit(self, active, **arguments):
        request = self.submit_request(active, **arguments)
        self.waiting = self.dispatch(request)
        self.check.assertTrue(self.waiting["ok"], self.waiting.get("error"))
        self.turn += 1
        return request

    def visible_records(self, active):
        return _fields(active["view"]["visibleRecords"])

    def assert_roles_private(self, seat, active):
        own = self.seats[seat]
        seen = {record["playerId"]: record["role"] for record in self.visible_records(active)
                if "playerId" in record and "role" in record}
        expected = ({player: "狼人" for player, role in self.seats.items() if role == "狼人"}
                    if own == "狼人" else {seat: own})
        self.check.assertEqual(seen, expected)

    def play_window(self, state, choices, *, label, on_take=None, after_submit=None):
        self.check.assertEqual(self.match.runtime.flow_states[FLOW], state)
        for seat in SEATS:
            active = self.take(seat)
            self.assert_roles_private(seat, active)
            self.check.assertEqual(self.waiting["screen"]["progress"], f"{SEATS.index(seat)}/9")
            action, = active["actions"]
            if seat in choices:
                self.check.assertEqual(action["label"], label)
                field, = action["fields"]
                values = [option["value"] for option in field["options"]]
                self.check.assertEqual(len(values), len(field["optionLabels"]))
                self.check.assertEqual(field["optionLabels"][values.index(0)], "弃权")
                value = choices[seat]
                self.check.assertIn(value, values)
                if on_take:
                    on_take(seat, active)
                request = self.submit(active, seat=value)
            else:
                self.check.assertFalse(action["fields"])
                if on_take:
                    on_take(seat, active)
                request = self.submit(active)
            if after_submit:
                after_submit(seat, request)


def _seat_number(seat):
    return SEATS.index(seat) + 1


class NightVoteNineTests(unittest.TestCase):
    def test_qt_export_imports_and_deals_nine_configured_roles(self):
        game = Game(self, seed=8)
        self.assertEqual(Counter(game.seats.values()), EXPECTED_ROLES)
        self.assertEqual(tuple(game.seats), SEATS)
        self.assertEqual(game.match.runtime.flow_states[FLOW], WOLVES)
        self.assertEqual(game.match.package.entryState, "发身份")
        initial = game.seats
        game.reopen()
        self.assertEqual(game.seats, initial)

    def test_first_night_and_day_use_private_handoffs_and_anonymous_votes(self):
        game = Game(self, seed=8)
        wolves = [seat for seat, role in game.seats.items() if role == "狼人"]
        witch = next(seat for seat, role in game.seats.items() if role == "女巫")
        seer = next(seat for seat, role in game.seats.items() if role == "预言家")
        victim = SEATS[0]

        def wolf_options(seat, active):
            if seat in wolves:
                field, = active["actions"][0]["fields"]
                values = [option["value"] for option in field["options"]]
                self.assertEqual(values, [0] + [_seat_number(p) for p in SEATS if p not in wolves])
                illegal = game.submit_request(active, seat=_seat_number(wolves[0]))
                illegal["requestId"] += "-teammate"
                self.assertEqual(game.dispatch(illegal)["error"]["code"], "INVALID_ARGUMENTS")

        def recover_next(seat, request):
            if seat == wolves[0]:
                neutral = game.waiting
                game.reopen()
                self.assertEqual(game.dispatch(request), neutral)
                rejected = game.dispatch(game.request("view", "previous-seat", seatToken=request["seatToken"]))
                self.assertEqual(rejected["error"]["code"], "NOT_AVAILABLE")

        game.play_window(WOLVES, dict.fromkeys(wolves, _seat_number(victim)), label="狼人选择",
                         on_take=wolf_options, after_submit=recover_next)
        self.assertEqual(game.match.runtime.state.role_data["dead"], [])
        game.play_window(SEER, {seer: _seat_number(wolves[0])}, label="预言家查验")

        def seer_only(seat, active):
            observations = [row for row in game.visible_records(active) if "inspected" in row]
            expected = [{"inspected": wolves[0], "faction": "狼人"}] if seat == seer else []
            self.assertEqual(observations, expected)

        game.play_window(PROTECT, {witch: _seat_number(victim)}, label="女巫救人", on_take=seer_only)
        self.assertEqual(game.match.runtime.state.role_data["dead"], [])
        # With no death and protection chosen, the gun and poison windows are skipped.
        self.assertEqual(game.match.runtime.flow_states[FLOW], VOTE)
        game.play_window(VOTE, {seat: _seat_number(wolves[0]) if seat != wolves[0] else 0
                                for seat in SEATS}, label="白天投票")
        self.assertEqual(game.match.runtime.flow_states[FLOW], WOLVES)
        self.assertEqual(game.match.runtime.state.role_data["dead"], [wolves[0]])
        active = game.take(SEATS[0])
        records = game.visible_records(active)
        self.assertIn({"eliminated": wolves[0]}, records)
        self.assertIn({f"votes:{wolves[0]}": 8, "tie": False, "ballot": 1, "chosen": wolves[0]}, records)
        self.assertFalse(any("responses" in row or "inspected" in row for row in records), records)

    def test_swapping_the_seer_preserves_unentitled_seat_response(self):
        def trace(seed):
            game = Game(self, seed=seed)
            wolves = [seat for seat, role in game.seats.items() if role == "狼人"]
            game.play_window(WOLVES, dict.fromkeys(wolves, 0), label="狼人选择")
            public = game.waiting["screen"]
            active = game.take(SEATS[0])
            action, = active["actions"]
            forced = game.submit_request(active, seat=2)
            error = game.dispatch(forced)["error"]
            self.assertEqual(error["code"], "INVALID_ARGUMENTS")
            view = active["view"]
            observed = (view["phase"], view["visibleObjects"], view["visibleRegions"],
                        view["publicReceipts"], game.visible_records(active), view["result"])
            # An all-abstain wolf round opens neither protection nor retaliation.
            seer = next(seat for seat, role in game.seats.items() if role == "预言家")
            game.play_window(SEER, {seer: 0}, label="预言家查验")
            self.assertEqual(game.match.runtime.flow_states[FLOW], POISON)
            self.assertEqual(game.match.runtime.state.role_data["dead"], [])
            return ({k: v for k, v in public.items() if k != "handoffId"},
                    action["label"], action["fields"], active["layout"], observed, error)

        # Seeds 8 and 154 exchange the seer and a villager. Seat 1 remains a villager.
        self.assertEqual(trace(8), trace(154))
