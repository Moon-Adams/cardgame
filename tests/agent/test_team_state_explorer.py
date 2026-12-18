"""Behavior tests for the independent explicit-graph team tool."""
import copy
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from tools.team_state_explorer import analyze_model

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests/fixtures/teamwork"


def graph(kinds, edges=(), initial=None):
    return {"format": "team-state-graph/v1", "initial": initial or ["0"],
            "states": [{"id": str(i), "kind": kind} for i, kind in enumerate(kinds)],
            "transitions": [{"source": str(a), "target": str(b), "event": event} for a, b, event in edges]}


class ExplorerTests(unittest.TestCase):
    def test_fixtures(self):
        good = analyze_model(json.loads((FIXTURES / "pause_vote_valid.json").read_text(encoding="utf-8")))
        self.assertEqual((good["status"], good["complete"], good["explored_states"], good["explored_transitions"]), ("passed", True, 3, 4))
        bad = analyze_model(json.loads((FIXTURES / "cancel_vote_invalid.json").read_text(encoding="utf-8")))
        self.assertEqual(bad["status"], "failed")
        self.assertEqual(bad["counterexample"]["states"], ["voting", "cancelled", "late_vote"])
        self.assertEqual(bad["counterexample"]["events"], ["cancel", "vote"])

    def test_initial_checked_at_depth_zero(self):
        model = graph(["active"])
        result = analyze_model(model, max_depth=0)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["counterexample"], {"states": ["0"], "events": [], "reason": "active_without_outgoing_transition"})
        for kind in ("waiting", "terminal"):
            self.assertEqual(analyze_model(graph([kind]), max_depth=0)["status"], "passed")

    def test_exact_bounds_and_cycles(self):
        model = graph(["active", "waiting"], [(0, 1, "go"), (1, 0, "back")])
        self.assertEqual(analyze_model(model, max_depth=1, max_states=2)["status"], "passed")
        for bounds in ({"max_depth": 0}, {"max_states": 1}):
            result = analyze_model(model, **bounds)
            self.assertEqual((result["status"], result["complete"]), ("inconclusive", False))
        self.assertEqual(analyze_model(graph(["active"], [(0, 0, "loop")]), max_depth=0, max_states=1)["status"], "passed")

    def test_failure_wins_over_truncation(self):
        model = graph(["waiting", "active", "terminal"], [(0, 2, "go")], ["0", "1"])
        result = analyze_model(model, max_depth=0)
        self.assertEqual((result["status"], result["complete"]), ("failed", False))
        self.assertEqual(result["counterexample"]["states"], ["1"])

    def test_multi_initial_budget_does_not_scan_unexplored_violations(self):
        model = graph(["waiting", "active"], initial=["0", "1"])
        result = analyze_model(model, max_states=1)
        self.assertEqual((result["status"], result["explored_states"]), ("inconclusive", 1))
        model["initial"].reverse()
        self.assertEqual(analyze_model(model, max_states=1)["status"], "failed")
        model["initial"] = ["0", "0"]
        with self.assertRaises(ValueError):
            analyze_model(model, max_states=1)

    def test_shortest_path_across_initials_and_unreachable_violation(self):
        model = graph(["waiting", "waiting", "waiting", "terminal", "active"],
                      [(0, 1, "long"), (1, 3, "end"), (2, 3, "short")], ["0", "2"])
        model["states"][3]["violations"] = ["bad"]
        result = analyze_model(model)
        self.assertEqual(result["counterexample"]["states"], ["2", "3"])
        self.assertEqual(result["counterexample"]["events"], ["short"])
        model["states"][3]["violations"] = []
        self.assertEqual(analyze_model(model)["status"], "passed")

    def test_does_not_mutate_input(self):
        model = graph(["waiting"])
        original = copy.deepcopy(model)
        self.assertEqual(analyze_model(model), analyze_model(model))
        self.assertEqual(model, original)

    def test_model_identity_and_assumptions_are_reproducible(self):
        model = graph(["waiting"])
        model["assumptions"] = ["External input remains available", "等待"]
        result = analyze_model(model)
        self.assertEqual(result["model_format"], "team-state-graph/v1")
        self.assertEqual(result["assumptions"], model["assumptions"])
        self.assertIsNot(result["assumptions"], model["assumptions"])
        canonical = json.dumps(model, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
        self.assertEqual(result["model_sha256"], hashlib.sha256(canonical).hexdigest())
        reordered = dict(reversed(list(model.items())))
        reordered["states"] = [dict(reversed(list(state.items()))) for state in model["states"]]
        self.assertEqual(result["model_sha256"], analyze_model(reordered)["model_sha256"])
        self.assertEqual(result["model_sha256"], analyze_model(model, max_depth=0)["model_sha256"])
        model["assumptions"].append("Additional assumption")
        self.assertNotEqual(result["model_sha256"], analyze_model(model)["model_sha256"])
        self.assertEqual(result["assumptions"], ["External input remains available", "等待"])
        self.assertEqual(analyze_model(graph(["waiting"]))["assumptions"], [])

    def test_invalid_models_raise_value_error(self):
        base = graph(["waiting"])
        cases = [None, [], {}, dict(base, extra=1), dict(base, initial=[]), dict(base, initial=["missing"]),
                 dict(base, format="v2"), dict(base, assumptions="text"), dict(base, states=base["states"] * 2),
                 dict(base, states=[{"id": "0", "kind": []}]),
                 dict(base, states=[{"id": "0", "kind": "waiting", "violations": [True]}]),
                 dict(base, transitions=[{"source": "0", "target": "absent", "event": "go"}]),
                 dict(base, transitions=[{"source": "0", "target": "0", "event": "go", "guard": True}]),
                 graph(["terminal"], [(0, 0, "go")]), dict(base, initial=["x" * 257]),
                 dict(base, states=base["states"] * 10001), dict(base, transitions=[{}] * 50001)]
        for model in cases:
            with self.subTest(model_type=type(model).__name__), self.assertRaises(ValueError):
                analyze_model(model)

    def test_invalid_bounds(self):
        for name, values in (("max_depth", [True, -1, 1001, 1.5, "1"]), ("max_states", [False, 0, 10001, 1.5, "1"])):
            for value in values:
                with self.subTest(name=name, value=value), self.assertRaises(ValueError):
                    analyze_model(graph(["waiting"]), **{name: value})

    def test_cli_exit_codes_and_duplicate_keys(self):
        cases = [(FIXTURES / "pause_vote_valid.json", [], 0, "passed"),
                 (FIXTURES / "cancel_vote_invalid.json", [], 1, "failed"),
                 (FIXTURES / "pause_vote_valid.json", ["--max-depth", "0"], 3, "inconclusive"),
                 (FIXTURES / "pause_vote_valid.json", ["--max-states", "0"], 2, "invalid")]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "duplicate.json"
            path.write_text('{"format":"team-state-graph/v1","format":"team-state-graph/v1"}', encoding="utf-8")
            cases.append((path, [], 2, "invalid"))
            large = Path(directory) / "large.json"
            large.write_bytes(b" " * (8 * 1024 * 1024 + 1))
            cases.append((large, [], 2, "invalid"))
            for path, args, code, status in cases:
                with self.subTest(status=status, args=args):
                    proc = subprocess.run([sys.executable, "-B", str(ROOT / "tools/team_state_explorer.py"), str(path), *args], capture_output=True, text=True, check=False)
                    self.assertEqual(proc.returncode, code, proc.stderr)
                    self.assertEqual(json.loads(proc.stdout)["status"], status)
                    self.assertEqual(proc.stderr, "")


if __name__ == "__main__":
    unittest.main()
