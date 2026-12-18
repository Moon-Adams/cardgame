"""P02 opens Qt exports in the formal runtime and its own SQLite authority."""
from contextlib import closing
from pathlib import Path
import json
import tempfile
import unittest
from unittest.mock import patch
from uuid import UUID

from rules_v1.application.player_package import PlayerPackageError
from rules_v1.application.player_service import PlayerService, PlayerServiceError
from rules_v1.application.service import MatchService
from rules_v1.runtime.store import SQLiteStore


_LG1 = Path(__file__).resolve().parents[3] / "reports/codex/initial-demo/lg1"
_EXPORTS = _LG1 / "exports"
_IMAGE_PACKAGE = _LG1 / "c/lg1-desktop/package/game.json"


def _sample(name="ordinary"):
    return (_EXPORTS / f"{name}.json").read_bytes()


def _encode(document):
    return json.dumps(document, ensure_ascii=False).encode("utf-8")


class PlayerServiceTests(unittest.TestCase):
    def setUp(self):
        self.store = SQLiteStore()
        self.addCleanup(self.store.close)
        self.service = PlayerService(self.store)

    def assert_service_error(self, code, path, operation, *args):
        with self.assertRaises(PlayerServiceError) as received:
            operation(*args)
        error = received.exception
        self.assertEqual((error.code, error.path), (code, path))
        self.assertTrue(error.message)

    def test_released_samples_reach_their_real_first_window(self):
        expected = {
            "ordinary": ("S", "S_wait", "action"),
            "action": ("S", "S_wait", "action"),
            "G01": ("S", "S_wait", "action"),
            "G02": ("game", "S_wait", "action"),
            "G03": ("game", "bid", "input"),
            "G04": ("turn", "ATurn", "input"),
            "G05": ("table", "receive", "action"),
            "G06": ("game", "night", "input"),
        }
        manifest = json.loads((_EXPORTS / "index.json").read_bytes())
        for row in manifest:
            with self.subTest(sample=row["sample"]):
                match = self.service.create(_sample(row["sample"]))
                runtime = match.runtime
                self.assertEqual(runtime.compiled.authorDigest, row["compiledDigest"])
                self.assertEqual((match.cursor.flow_id, match.cursor.state_id, match.cursor.phase),
                                 expected[row["sample"]])
                self.assertEqual(runtime.flow_instance(match.cursor.flow_id), match.cursor.source_instance)
                self.assertEqual(self.store.latest_revision(match.match_id), runtime.revision)
                self.assertEqual(len(match.seats), len(runtime.state.players))
                self.assertNotEqual(match.take_token, match.recovery_token)
                self.assertEqual(set(match.neutral()), {"seatLabel", "progress", "handoffId"})
                self.assertEqual(match.neutral()["handoffId"], match.cursor.handoff_id)
                if match.cursor.phase == "input":
                    self.assertEqual(match.cursor.window_id, runtime.input_round.round_id)
                    self.assertFalse(runtime.input_round.responses)
                    self.assertFalse(runtime.input_round.locked)
                    self.assertTrue(match.cursor.eligible_players)

    def test_initial_placements_and_noncard_instances_come_from_authored_setup(self):
        action = self.service.create(_sample("action"))
        self.assertEqual(action.runtime.state.cardValues["C9"]["rank"], 9)
        self.assertEqual(action.runtime.state.placements["C9"].region_id, "H")
        self.assertEqual(action.runtime.state.placements["C9"].facing, "face_up")
        self.assertEqual(action.runtime.region_records, ())
        branch = self.service.create(_sample("G02"))
        declarations = branch.package.authorPackage.initialSetup
        for instance in declarations["materials"]:
            self.assertEqual(branch.runtime.state.material_instances[instance["id"]], instance["definitionId"])
        for placement in declarations["placements"]:
            self.assertEqual(branch.runtime.state.placements[placement["member"]].region_id,
                             placement["region"])
        self.assertEqual(branch.runtime.region_records, ())
        self.assertEqual(branch.package.entryEventIds, ("move", "arrive", "respond"))

    def test_sqlite_reopen_restores_role_assignment_rng_and_input_without_replay(self):
        with tempfile.TemporaryDirectory() as folder:
            path = str(Path(folder) / "player.sqlite")
            with closing(SQLiteStore(path)) as store:
                initial = PlayerService(store).create(_sample("G06"))
                self.assertEqual(initial.cursor.state_id, "night")
                self.assertEqual([record.eventId for record in initial.runtime.region_records], ["assign"])
                roles = initial.runtime.state.role_data["roles"]["assignments"]
                self.assertEqual({row["player"] for row in roles}, set(initial.runtime.state.players))
                self.assertTrue(initial.runtime.state.role_data["markers"])
            with closing(SQLiteStore(path)) as store:
                reopened = PlayerService(store)
                with patch("rules_v1.runtime.match_runtime.MatchRuntime.start_flow",
                           side_effect=AssertionError("opening ran during restore")):
                    restored = reopened.restore(initial.match_id)
                self.assertEqual(restored.runtime.state, initial.runtime.state)
                self.assertEqual(restored.runtime.region_records, initial.runtime.region_records)
                self.assertEqual(restored.runtime.rng.getstate(), initial.runtime.rng.getstate())
                self.assertEqual(restored.runtime.host, initial.runtime.host)
                self.assertEqual(restored.runtime.flow_start_progress, initial.runtime.flow_start_progress)
                self.assertEqual(restored.runtime.input_round.to_payload(),
                                 initial.runtime.input_round.to_payload())
                self.assertEqual(restored.cursor, initial.cursor)
                self.assertEqual(restored.neutral(), initial.neutral())
                self.assertEqual(restored.take_token, initial.take_token)
                self.assertEqual(restored.recovery_token, initial.recovery_token)
                new = reopened.create(_sample("G06"))
                self.assertNotEqual(initial.match_id, new.match_id)
                self.assertEqual(store.load_snapshot(initial.match_id)["role_data"],
                                 initial.runtime.state.role_data)

    def test_formal_matches_and_qt_author_debug_have_distinct_identity(self):
        from region_event_session import RegionEventSessionManager

        raw = _sample()
        first = self.service.create(raw)
        second = self.service.create(raw)
        author_debug = RegionEventSessionManager()
        reply = author_debug.open({"package": json.loads(raw), "planSource": "author",
                                   "entries": [{"eventId": "play"}], "flowId": "S"})
        self.assertTrue(reply["ok"], reply)
        debug = author_debug.sessions[reply["sessionId"]]
        self.assertEqual(len({first.match_id, second.match_id, debug.match_id}), 3)
        self.assertEqual(first.package.packageDigest, second.package.packageDigest)
        for match in (first, second):
            self.assertEqual(match.runtime.state.match_id, match.match_id)
            self.assertEqual(match.runtime.host.lifecycle.match_id, match.match_id)
            self.assertEqual({region.match_id for region in match.runtime.state.regions.values()},
                             {match.match_id})
        self.assert_service_error("MATCH_NOT_FOUND", "/matchId", self.service.restore, debug.match_id)

    def test_initial_sqlite_write_failure_rolls_back_snapshot_and_publication(self):
        previous = self.service.create(_sample())
        self.store.conn.execute(
            "CREATE TRIGGER fail_new_extras BEFORE INSERT ON commit_extras "
            "BEGIN SELECT RAISE(ABORT, 'P02 injected failure after snapshot'); END"
        )
        self.assert_service_error("CREATE_FAILED", "", self.service.create, _sample("G06"))
        self.assertEqual(set(self.service.matches), {previous.match_id})
        for table in ("snapshots", "commit_extras"):
            ids = self.store.conn.execute(f"SELECT match_id FROM {table}").fetchall()
            self.assertEqual(ids, [(previous.match_id,)])
        restored = PlayerService(self.store).restore(previous.match_id)
        self.assertEqual(restored.cursor, previous.cursor)
        self.store.conn.execute("DROP TRIGGER fail_new_extras")
        self.assertNotEqual(self.service.create(_sample()).match_id, previous.match_id)

    def test_bad_setup_and_bad_package_do_not_replace_usable_match(self):
        previous = self.service.create(_sample())
        bag = json.loads(_IMAGE_PACKAGE.read_bytes())
        bag["document"]["initialSetup"]["placements"][0]["region"] = "missing"
        self.assert_service_error("INITIAL_SETUP_FAILED", "/document/initialSetup",
                                  self.service.create, _encode(bag))
        broken = json.loads(_sample())
        broken["schemaVersion"] = "0.2.99"
        with self.assertRaises(PlayerPackageError):
            self.service.create(_encode(broken))
        self.assertEqual(set(self.service.matches), {previous.match_id})
        self.assertEqual(self.store.load_snapshot(previous.match_id)["match_id"], previous.match_id)
        self.assertEqual(self.store.conn.execute("SELECT COUNT(*) FROM snapshots").fetchone(), (1,))

    def test_ambiguous_locked_state_does_not_choose_a_first_event(self):
        doc = json.loads(_sample("G06"))
        doc["events"].append({"id": "other", "flowId": "game", "binding": {"state": "setup"}, "priority": 500,
                              "segments": {"paymentInvocationIds": [], "resultInvocationIds": []}})
        self.assert_service_error("OPENING_FAILED", "/initialSetup/flowStart",
                                  self.service.create, _encode(doc))
        self.assertEqual(self.service.matches, {})
        self.assertEqual(self.store.conn.execute("SELECT COUNT(*) FROM snapshots").fetchone(), (0,))

    def test_match_id_collision_does_not_replace_previous_even_with_higher_revision(self):
        first = self.service.create(_sample())
        with patch("rules_v1.application.player_service.uuid4", return_value=UUID(first.match_id[3:])):
            self.assert_service_error("CREATE_FAILED", "", PlayerService(self.store).create, _sample("G06"))
        self.assertEqual(self.store.latest_revision(first.match_id), first.runtime.revision)
        self.assertEqual(PlayerService(self.store).restore(first.match_id).package.packageDigest,
                         first.package.packageDigest)

    def test_media_package_bytes_are_recovered_and_digest_mismatch_is_rejected(self):
        match = self.service.create(_IMAGE_PACKAGE.read_bytes())
        restored = PlayerService(self.store).restore(match.match_id)
        self.assertEqual(restored.package.assets, match.package.assets)
        self.assertEqual(len(restored.package.assets), 1)
        metadata = self.store.load_extras(match.match_id)
        metadata["packageDigest"] = "sha256:" + "a" * 64
        with self.store.conn:
            self.store.conn.execute("UPDATE commit_extras SET payload = ? WHERE match_id = ?",
                                    (json.dumps(metadata), match.match_id))
        fresh = PlayerService(self.store)
        self.assert_service_error("RESTORE_FAILED", "/matchId", fresh.restore, match.match_id)
        self.assertEqual(fresh.matches, {})

    def test_match_service_legacy_calls_keep_default_ids_and_formal_override_is_additive(self):
        match = self.service.create(_sample())
        legacy = MatchService()
        compiled, state = match.runtime.compiled, match.runtime.state
        first = legacy.create_match(compiled, state)
        overridden = legacy.create_match(compiled, state, match_id=match.match_id)
        second = legacy.create_match(compiled, state)
        self.assertEqual((first, second), (compiled.packageId + "-1", compiled.packageId + "-2"))
        self.assertEqual(overridden, match.match_id)
        self.assertEqual(legacy.matches[overridden].state.match_id, match.match_id)


if __name__ == "__main__":
    unittest.main()
