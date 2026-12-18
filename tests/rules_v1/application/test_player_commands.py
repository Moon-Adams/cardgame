"""Host boundary tests. Reopen SQLite from another service between individual clicks."""
from pathlib import Path
import unittest
import json

from player_worker import handle_request
from rules_v1.application.player_service import PlayerService
from rules_v1.runtime.store import SQLiteStore


SAMPLES = Path(__file__).resolve().parents[3] / 'reports/codex/initial-demo/lg1/exports'


class PlayerCommandTests(unittest.TestCase):
    def setUp(self):
        self.store = SQLiteStore()
        self.addCleanup(self.store.close)
        self.service = PlayerService(self.store)

    def request(self, op, request_id, **fields):
        return dict(version="player-platform/1", operation=op, requestId=request_id, **self.addr, **fields)

    def send(self, request, ok=True):
        result = handle_request(self.service, request)
        self.assertIsNotNone(result)
        self.assertEqual(result["ok"], ok, result.get("error"))
        return result

    def start(self, sample):
        m = self.service.create((SAMPLES / (sample + ".json")).read_bytes())
        self.addr = dict(matchId=m.match_id, packageDigest=m.package.packageDigest)
        self.key = m.match_id
        self.recover = self.request("handoff", "recover", recoveryToken=m.recovery_token)
        self.first = self.request("take", "first", takeToken=m.take_token)
        return self.send(self.first)

    def click(self, projection, request_id, **arguments):
        action, view = projection["actions"][0], projection["view"]
        return self.request("submit", request_id, seatToken=projection["seatToken"],
                            arguments=arguments, actionId=action["actionId"], windowId=action["windowId"],
                            **{k:view[k] for k in ("snapshotId","viewGeneration","revision")})

    def test_same_result_roll_and_origin_both_required_for_relocation(self):
        for total, region, expected in [(2, "start", "alternate"), (4, "start", "start"), (2, "middle", "start")]:
            with self.subTest(total=total, region=region):
                doc = json.loads((SAMPLES / "G02.json").read_bytes())
                setup = doc["initialSetup"]
                del setup["branchRules"]
                rule = setup["movementRules"]
                del rule["bindings"]
                rule.update(version="movement/3", guards=[dict(invocationId="roll", rollId="throw",
                                                               total=total, fromRegion=region)])
                move = next(c for c in doc["invocations"] if c["id"] == "roll")
                move.update(methodBinding={"methodId": "T.RELOCATE"}, parameters={"target": {"region": "alternate"}})
                m = self.service.create(json.dumps(doc).encode())
                self.addr = dict(matchId=m.match_id, packageDigest=m.package.packageDigest)
                view = self.send(self.request("take", "take", takeToken=m.take_token))
                command = self.click(view, "roll")
                reply = self.send(command)
                self.service = PlayerService(self.store)
                self.assertEqual(self.send(command), reply)
                runtime = self.service.restore(m.match_id).runtime
                board = runtime.state
                self.assertEqual(any(c["methodId"] == "T.RELOCATE" for c in runtime.region_records[0].calls),
                                 expected == "alternate")
                self.assertEqual(board.placements["blue"].region_id, expected)
                self.assertEqual(len(board.facility_dice["records"]), 1)

    def test_original_click_and_committed_receipt_share_rollback_boundary(self):
        one = self.start("ordinary")
        command = self.click(one, "play")
        before = self.store.latest_revision(self.key)
        self.service = PlayerService(self.store)
        self.assertEqual(self.send(self.first), one)
        for field in ("snapshotId", "windowId", "revision", "viewGeneration", "actionId"):
            value = command[field]
            self.send(dict(command, **{field: value+1 if type(value) is int else value+"!"}), False)
        self.store.conn.execute(
            "CREATE TRIGGER missing BEFORE INSERT ON durable_requests BEGIN SELECT RAISE(IGNORE); END")
        self.assertEqual(self.send(command, False)["error"]["code"], "STORE_FAILED")
        self.assertIsNone(self.store.get_durable_request(self.key,"play"))
        self.assertEqual(self.store.latest_revision(self.key), before)
        self.assertEqual(self.service.restore(self.key).runtime.state.placements["C9"].region_id, "H")
        self.store.conn.execute("DROP TRIGGER missing")
        answer = self.send(command)
        self.service = PlayerService(self.store)
        self.assertEqual(self.send(command), answer)
        self.assertEqual(self.service.restore(self.key).runtime.state.placements["C9"].region_id, "D")
        self.assertEqual(self.send(dict(command,arguments={"other":True}),False)["error"]["code"],"REQUEST_CONFLICT")

    def test_lost_handoff_only_replays_before_the_next_take(self):
        first = self.start("G03")
        click = self.click(first, "bid1", choice=3)
        reply = self.send(click)
        self.assertNotIn("view", reply)
        self.assertEqual(reply["screen"]["progress"],"1/3")
        self.service = PlayerService(self.store)
        self.assertEqual(self.send(click),reply)
        self.assertEqual(self.send(self.recover)["screen"], reply["screen"])
        self.send(self.first, False)
        self.send(self.request("view","old",seatToken=first["seatToken"]),False)
        for i, number in enumerate((1,2),2):
            taken = self.send(self.request("take",f"take{i}",takeToken=reply["takeToken"]))
            self.assertEqual(taken["view"]["observerRef"]["instanceId"],f"p{i}")
            self.send(click,False)
            command = self.click(taken,f"bid{i}",choice=number)
            reply = self.send(command)
            self.service = PlayerService(self.store)
            self.assertEqual(self.send(command),reply)
        self.assertEqual(self.service.restore(self.key).runtime.flow_states["game"], "lead")

    def test_another_service_cannot_reuse_cached_grant(self):
        first = self.start("G03")
        other = PlayerService(self.store)
        view = self.request("view", "old", seatToken=first["seatToken"])
        self.assertTrue(handle_request(other, view)["ok"])
        move = self.click(first, "bid", choice=1)
        reply = self.send(move)
        self.assertEqual(handle_request(other, move), reply)
        self.send(self.request("take", "next", takeToken=reply["takeToken"]))
        for old in (view, move, self.first):
            denied = handle_request(other, old)
            self.assertFalse(denied["ok"])
            self.assertNotIn("view", denied)

    def test_refresh_recovers_only_unclaimed_handoff_without_private_arguments(self):
        seat = self.start("G03")
        command = self.click(seat, "bid", choice=2)
        reply = self.send(command)
        self.service = PlayerService(self.store)
        proof = dict(self.request("recover", "bid", seatToken=seat["seatToken"]), version="player-receipt/1")
        self.assertEqual(self.send(proof), dict(reply, operation="recover", version="player-receipt/1"))
        for wrong in (dict(proof, requestId="other"), dict(proof, seatToken=self.recover["recoveryToken"])):
            self.send(wrong, False)
        self.assertIsNone(handle_request(self.service, dict(proof, arguments={"choice": 2})))
        self.send(self.request("take", "next", takeToken=reply["takeToken"]))
        self.send(proof, False)

    def test_actual_penalty_card_changes_next_seat(self):
        for card, next_player in [("redPlain","B"), ("redTwo","C")]:
            with self.subTest(card=card):
                current = self.start("G04")
                self.send(self.click(current,"illegal",cardId="bad"),False)
                reply = self.send(self.click(current,"card",cardId=card))
                self.assertEqual(reply["screen"]["seatLabel"], next_player)
                self.assertNotIn("view",reply)
                self.service = PlayerService(self.store)
                self.assertEqual(self.send(self.recover)["screen"],reply["screen"])
