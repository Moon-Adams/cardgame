import json
from pathlib import Path
from types import SimpleNamespace
import unittest

from region_event_session import RegionEventSessionManager
from rules_v1.runtime import quota_resolution


ROOT = Path(__file__).resolve().parents[3]
BASELINE = ROOT / "reports" / "codex" / "TASK-00-15" / "20261130-round277" / "default-author.json"
MATCH = "match-7"


def _candidate(candidate_id, source="main#1", *, order=0, conflicts=False):
    return SimpleNamespace(candidate_id=candidate_id, flow_id="main", source_instance=source,
                           key=(f"rec-{candidate_id}", "event", source), priority=5, order=order,
                           depends=(source,), exits=(source,) if conflicts else ())


def _checkpoint(*candidates):
    return SimpleNamespace(candidates=candidates, flow_states=(("main", "ready"),))


def _resolve(checkpoint, quota, *, owner_of=None, match_scope=False, **options):
    event = {"quota": quota, "binding": {"state": "ready"}}
    if match_scope:
        event["subscriptionScope"] = "match"
    return quota_resolution.resolve_quotas(
        checkpoint=checkpoint, event_index={"event": event}, match_id=MATCH,
        owner_of=owner_of, **options,
    )


class QuotaBindingTests(unittest.TestCase):
    def test_default_bound_period_rejects_missing_instance_and_match_subscription_keeps_shared_key(self):
        missing_state = _checkpoint(_candidate("pending", ""))
        resolved, problems = _resolve(missing_state, {"max": 1})
        self.assertEqual(resolved, [])
        self.assertIn("state", problems[0])
        self.assertIn("pending", problems[0])

        def no_owner_call(candidate):
            self.fail(f"共享额度无需读候选 {candidate.candidate_id} 的玩家")

        resolved, problems = _resolve(missing_state, {"max": 1}, match_scope=True, owner_of=no_owner_call)
        self.assertEqual(problems, ())
        key = resolved[0].key
        self.assertEqual((key.period_kind, key.period_instance, key.owner_id), ("match", MATCH, ""))

    def test_explicit_flow_lifetime_follows_runtime_instance_not_state_or_definition_id(self):
        first_state = _checkpoint(_candidate("first", "main#5"))
        second_state = _checkpoint(_candidate("second", "main#6"))
        quota = {"max": 1, "period": "flow"}
        first, problems = _resolve(first_state, quota, flow_lifetimes={"main": "match-7:flow:3"})
        self.assertEqual(problems, ())
        same, _ = _resolve(second_state, quota, flow_lifetimes={"main": "match-7:flow:3"})
        reopened, _ = _resolve(second_state, quota, flow_lifetimes={"main": "match-7:flow:4"})
        self.assertEqual(first[0].key, same[0].key)
        self.assertNotEqual(first[0].key, reopened[0].key)
        self.assertEqual(first[0].key.period_instance, "match-7:flow:3")
        resolved, problems = _resolve(first_state, quota, flow_lifetimes={})
        self.assertEqual(resolved, [])
        self.assertIn("flow", problems[0])

    def test_period_requires_real_round_generation(self):
        checkpoint = _checkpoint(_candidate("round"))
        quota = {"max": 1, "period": {"roundId": "pick"}}
        first, problems = _resolve(checkpoint, quota, round_instances={"pick": "pick#1"})
        self.assertEqual(problems, ())
        second, _ = _resolve(checkpoint, quota, round_instances={"pick": "pick#2"})
        self.assertNotEqual(first[0].key, second[0].key)
        self.assertEqual(first[0].key.period_instance, "pick#1")
        for capture in ({}, {"pick": 1}, {"pick": " "}):
            with self.subTest(capture=capture):
                resolved, problems = _resolve(checkpoint, quota, round_instances=capture)
                self.assertEqual(resolved, [])
                self.assertIn("pick", problems[0])

    def test_single_players_require_exactly_one_real_player(self):
        checkpoint = _checkpoint(_candidate("pending"))
        for owner in ("actor", "proposer", {"playerExpr": "who"}):
            quota = {"max": 1, "owner": owner}
            for raw in ((), ("p1", "p2"), ("p1", "p1"), "p1", (None,), ("other-match-player",)):
                with self.subTest(owner=owner, raw=raw):
                    resolved, problems = _resolve(checkpoint, quota, owner_of=lambda _: raw,
                                                  valid_players=("p1", "p2"))
                    self.assertEqual(resolved, [])
                    self.assertIn("pending", problems[0])
                    self.assertIn("玩家", problems[0])
            resolved, problems = _resolve(checkpoint, quota, owner_of=lambda _: ("p2",),
                                          valid_players=("p1", "p2"))
            self.assertEqual(problems, ())
            self.assertEqual([key.owner_id for key in resolved[0].keys], ["p2"])

    def test_invalid_config_or_joint_result_cannot_become_shared(self):
        checkpoint = _checkpoint(_candidate("pending"))
        for quota in (None, {"max": 1, "owner": None}, {"max": 1, "period": None},
                      {"max": 1, "owner": {"playerExpr": "x", "playersExpr": "y"}},
                      {"max": 1, "owner": "other"}):
            with self.subTest(quota=quota):
                resolved, problems = _resolve(checkpoint, quota, owner_of=lambda _: ("p1",))
                self.assertEqual(resolved, [])
                self.assertIn("pending", problems[0])
        for raw in ((None,), ("p1", " "), ("p1", "foreign"), "p1", ()):
            with self.subTest(raw=raw):
                resolved, problems = _resolve(
                    checkpoint, {"max": 1, "owner": {"playersExpr": "team"}},
                    owner_of=lambda _: raw, valid_players=("p1", "p2"),
                )
                self.assertEqual(resolved, [])
                self.assertIn("playersExpr(team)", problems[0])

    def test_joint_blocker_is_reported_and_other_eligible_candidate_does_not_spend_randomness(self):
        both = _candidate("team", conflicts=True)
        single = _candidate("solo", order=1, conflicts=True)
        checkpoint = _checkpoint(both, single)
        owners = {"team": ("p1", "p2", "p1"), "solo": ("p1",)}
        resolutions, problems = _resolve(
            checkpoint, {"max": 1, "owner": {"playersExpr": "team"}},
            owner_of=lambda candidate: owners[candidate.candidate_id], valid_players=("p1", "p2"),
        )
        self.assertEqual(problems, ())
        self.assertEqual([key.owner_id for key in resolutions[0].keys], ["p1", "p2"])
        used = {("event", "state", "main#1", "p2"): 1}
        plan = quota_resolution.arbitrate(checkpoint=checkpoint, resolutions=resolutions, used=used,
                                         draw_source=None)
        team, solo = plan.items
        self.assertEqual(team.status, "over_quota")
        self.assertEqual((team.quota_key.owner_id, team.quota_used_before, team.quota_used_after), ("p2", 1, 1))
        self.assertEqual(solo.status, "picked")
        self.assertEqual(quota_resolution.consumed_by(plan, resolutions), {("event", "state", "main#1", "p1"): 1})
        self.assertEqual(used, {("event", "state", "main#1", "p2"): 1})

    def test_real_debug_record_without_actor_does_not_spend_quota_in_both_versions(self):
        for version in ("0.2.11", "0.2.12"):
            with self.subTest(version=version):
                doc = json.loads(BASELINE.read_text(encoding="utf-8"))
                doc["schemaVersion"] = doc["semanticVersion"] = version
                doc["initialSetup"] = {
                    "players": ["p1"],
                    "placements": [{"member": member, "region": "table"} for member in ("a", "b", "c")],
                }
                next(event for event in doc["events"] if event["id"] == "ev2")["quota"] = {
                    "max": 1, "owner": "actor",
                }
                manager = RegionEventSessionManager()
                opened = manager.open({"package": doc, "planSource": "author",
                                       "entries": [{"eventId": "ev1"}]})
                self.assertTrue(opened["ok"], opened)
                sid = opened["sessionId"]
                stepped = manager.command(sid, "step", "step", {})
                self.assertTrue(stepped["regionCommitRecords"], stepped)
                frozen = manager.freeze_region_checkpoint(sid, "freeze")
                self.assertEqual(frozen["status"], "frozen", frozen)
                self.assertEqual(len(frozen["checkpoint"]["candidates"]), 1)
                session = manager.sessions[sid]
                prior = (session.runtime.revision, session.runtime.rng.getstate(),
                         tuple(session.port.pending_events))
                result = manager.arbitrate_region_checkpoint(sid, "arbitrate",
                                                             frozen["checkpoint"]["checkpointId"])
                self.assertFalse(result["ok"], result)
                self.assertEqual(result["diagnostics"][0]["code"], "quota_source_missing")
                self.assertEqual(session.quota_used, {})
                self.assertEqual((session.runtime.revision, session.runtime.rng.getstate(),
                                  tuple(session.port.pending_events)), prior)
