"""Behavioral tests for the fixed team-check command boundary."""
import contextlib
import io
import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import team_checks as checks


class TeamChecksTests(unittest.TestCase):
    def invoke(self, argv):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = checks.main(argv)
        return code, json.loads(output.getvalue())

    def test_list_does_not_execute_and_exposes_scope(self):
        with patch.object(checks.subprocess, "run") as run:
            code, report = self.invoke(["list"])
        self.assertEqual(code, 0)
        self.assertEqual({p["name"] for p in report["checks"]},
                         {"contracts-v1", "contracts-v2", "replay-smoke", "editor-model"})
        self.assertTrue(all(p["scope"] and p["limitations"] for p in report["checks"]))
        self.assertTrue(all(Path(p["cwd"]) == ROOT / "archive" / "legacy-runtime" for p in report["checks"]))
        run.assert_not_called()

    def test_unknown_name_and_shell_text_never_execute(self):
        for name in ("unknown", "contracts-v1; whoami", "../check.py"):
            with self.subTest(name=name), patch.object(checks.subprocess, "run") as run:
                code, result = self.invoke(["run", name])
                self.assertEqual(code, 2)
                self.assertEqual(result["status"], "error")
                self.assertEqual(result["command"], [])
                run.assert_not_called()

    def test_cli_rejects_missing_and_extra_arguments(self):
        for args in ([], ["run"], ["exec", "cmd"], ["run", "contracts-v1", "--root", "elsewhere"], ["list", "extra"]):
            with self.subTest(args=args), patch.object(checks.subprocess, "run") as run:
                self.assertEqual(self.invoke(args)[0], 2)
                run.assert_not_called()

    def test_success_uses_current_python_root_and_no_shell(self):
        with patch.object(checks.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, "ok", "")) as run:
            code, result = self.invoke(["run", "contracts-v2"])
        self.assertEqual(code, 0)
        self.assertEqual(result["status"], "passed")
        self.assertEqual(run.call_args.args[0], [sys.executable, "-B", "tools/validate_contracts_v2.py", "--json"])
        self.assertEqual(run.call_args.kwargs["cwd"], ROOT / "archive" / "legacy-runtime")
        self.assertIs(run.call_args.kwargs["shell"], False)
        self.assertEqual(run.call_args.kwargs["timeout"], checks.TIMEOUT_SECONDS)
        self.assertGreaterEqual(result["duration_seconds"], 0)

    def test_failure_propagates_and_output_is_bounded(self):
        output = "x" * (checks.OUTPUT_TAIL_CHARS + 10)
        with patch.object(checks.subprocess, "run", return_value=subprocess.CompletedProcess([], 7, output, "failure")):
            code, result = self.invoke(["run", "contracts-v1"])
        self.assertEqual(code, 7)
        self.assertEqual(result["exit_code"], 7)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(len(result["output_tail"]), checks.OUTPUT_TAIL_CHARS)
        self.assertTrue(result["output_tail"].endswith("failure"))
        self.assertTrue(result["output_truncated"])

    def test_timeout_is_failure_with_partial_bytes_output(self):
        timeout = subprocess.TimeoutExpired([], 120, output=b"partial", stderr=b"\xff")
        with patch.object(checks.subprocess, "run", side_effect=timeout):
            code, result = self.invoke(["run", "replay-smoke"])
        self.assertEqual(code, 124)
        self.assertEqual(result["status"], "timeout")
        self.assertEqual(result["output_tail"], "partial\ufffd")

    def test_launch_error_is_failure(self):
        with patch.object(checks.subprocess, "run", side_effect=OSError("cannot launch")):
            code, result = self.invoke(["run", "contracts-v1"])
        self.assertEqual(code, 127)
        self.assertEqual(result["error"], "cannot launch")

    def test_node_missing_does_not_execute(self):
        with patch.object(checks.shutil, "which", return_value=None), patch.object(checks.subprocess, "run") as run:
            code, result = self.invoke(["run", "editor-model"])
        self.assertEqual(code, 127)
        self.assertFalse(result["available"])
        run.assert_not_called()

    def test_node_is_resolved_without_shell(self):
        with patch.object(checks.shutil, "which", return_value="C:/Node/node.exe") as which, patch.object(checks.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, "", "")) as run:
            code, _ = self.invoke(["run", "editor-model"])
        self.assertEqual(code, 0)
        which.assert_called_once_with("node")
        self.assertEqual(run.call_args.args[0][0], "C:/Node/node.exe")


if __name__ == "__main__":
    unittest.main()
