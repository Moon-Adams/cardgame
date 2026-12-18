"""Protocol tests, including a real fixed-profile subprocess."""
import io
import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tools import team_mcp as mcp


def init(version="2025-06-18"):
    return {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": version, "capabilities": {}, "clientInfo": {"name": "test", "version": "1"}}}


def call(name, args):
    return {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": name, "arguments": args}}


class ProtocolTests(unittest.TestCase):
    def setUp(self):
        self.server = mcp.Server()
        self.server.handle(init())
        self.server.handle({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def test_negotiation_and_capabilities(self):
        for version in (*mcp.VERSIONS, "future"):
            result = mcp.Server().handle(init(version))["result"]
            self.assertEqual(result["protocolVersion"], version if version in mcp.VERSIONS else mcp.VERSIONS[0])
            self.assertEqual(result["capabilities"], {"tools": {}})

    def test_handshake(self):
        server = mcp.Server()
        self.assertIn("error", server.handle(call("team_list_checks", {})))
        server.handle(init())
        self.assertIn("error", server.handle(call("team_list_checks", {})))

    def test_unknown_and_parameters(self):
        for request in (call("unknown", {}), call("team_list_checks", {"role": "B"}),
                        call("team_run_check", {"name": "contracts-v1; whoami"}),
                        call("team_analyze_state_graph", {"model": "file.json"}),
                        call("team_analyze_state_graph", {"model": {}, "max_depth": True})):
            self.assertEqual(self.server.handle(request)["error"]["code"], -32602)
        self.assertEqual(self.server.handle({"jsonrpc": "2.0", "id": 8, "method": "resources/list"})["error"]["code"], -32601)

    def test_notifications_and_invalid_requests(self):
        for method in ("unknown", "notifications/cancelled", "tools/call"):
            self.assertIsNone(self.server.handle({"jsonrpc": "2.0", "method": method}))
        for value in ([], {}, None, {"jsonrpc": "2.0", "id": True, "method": "ping"}):
            self.assertEqual(self.server.handle(value)["error"]["code"], -32600)

    def test_failure_preserves_scope(self):
        result = {"status": "failed", "scope": "test scope", "limitations": "test limits"}
        with patch.object(mcp.team_checks, "run_check", return_value=result):
            response = self.server.handle(call("team_run_check", {"name": "contracts-v1"}))["result"]
        self.assertTrue(response["isError"])
        self.assertEqual(json.loads(response["content"][0]["text"]), result)

    def test_graph_validation_and_bounds(self):
        response = self.server.handle(call("team_analyze_state_graph", {"model": {}}))["result"]
        self.assertTrue(response["isError"])
        for key, value in (("max_depth", 1001), ("max_states", 10001), ("max_states", 0)):
            self.assertEqual(self.server.handle(call("team_analyze_state_graph", {"model": {}, key: value}))["error"]["code"], -32602)

    def test_internal_error_recovery(self):
        with patch.object(mcp.team_checks, "describe", side_effect=RuntimeError("private detail")):
            result = self.server.handle(call("team_list_checks", {}))
        self.assertEqual(result["error"], {"code": -32603, "message": "Internal error"})
        self.assertIn("result", self.server.handle(call("team_list_checks", {})))

    def test_bad_lines_recover(self):
        source = io.BytesIO(b'{"x":1,"x":2}\n' + b'\xff\n' + b'{"x":NaN}\n' + b' ' * (mcp.MAX_LINE_BYTES + 3) + b'\n' + b'{"jsonrpc":"2.0","id":9,"method":"ping"}\n')
        sink = io.BytesIO()
        mcp.serve(source, sink)
        responses = [json.loads(line) for line in sink.getvalue().splitlines()]
        self.assertEqual([r["error"]["code"] for r in responses[:-1]], [-32700] * 4)
        self.assertEqual(responses[-1]["result"], {})

    def test_initialized_metadata_validation(self):
        server = mcp.Server()
        server.handle(init())
        for value in (None, False, "bad", []):
            self.assertIsNone(server.handle({"jsonrpc": "2.0", "method": "notifications/initialized", "params": {"_meta": value}}))
            self.assertFalse(server.ready)
        self.assertIsNone(server.handle({"jsonrpc": "2.0", "method": "notifications/initialized", "params": {"_meta": {"custom": "ok"}}}))
        self.assertTrue(server.ready)
        self.assertEqual(server.handle(call("team_list_checks", {"_meta": {}}))["error"]["code"], -32602)

    def test_real_subprocess_metadata(self):
        initialize = init()
        initialize["params"]["_meta"] = {"custom": "client"}
        good = [initialize,
                {"jsonrpc": "2.0", "method": "notifications/initialized", "params": {"_meta": {}}},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {"_meta": {}}},
                call("team_list_checks", {}),
                {"jsonrpc": "2.0", "id": 4, "method": "ping", "params": {"_meta": {}}}]
        good[3]["params"]["_meta"] = {"progressToken": "progress-1", "role": "B"}
        bad = []
        for i, method in enumerate(("initialize", "tools/list", "tools/call", "ping"), 10):
            for j, value in enumerate((None, False, "bad", [])):
                bad.append({"jsonrpc": "2.0", "id": i * 10 + j, "method": method, "params": {"_meta": value}})
        recovery = {"jsonrpc": "2.0", "id": 99, "method": "ping"}
        proc = subprocess.run([sys.executable, "-B", "tools/team_mcp.py"], cwd=ROOT,
                              input="".join(json.dumps(m) + "\n" for m in good + bad + [recovery]),
                              capture_output=True, text=True, encoding="utf-8", timeout=10)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        responses = [json.loads(line) for line in proc.stdout.splitlines()]
        self.assertEqual(len(responses), 21)  # no initialized/progress notification
        for response in responses[:4]:
            self.assertIn("result", response)
        self.assertEqual([r["error"]["code"] for r in responses[4:-1]], [-32602] * 16)
        self.assertEqual(responses[-1]["result"], {})

    def test_real_subprocess_contracts(self):
        messages = [init(), {"jsonrpc": "2.0", "method": "notifications/initialized"},
                    {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, call("team_run_check", {"name": "contracts-v1"})]
        proc = subprocess.run([sys.executable, "-B", "tools/team_mcp.py"], cwd=ROOT,
                              input="".join(json.dumps(m) + "\n" for m in messages), capture_output=True,
                              text=True, encoding="utf-8", timeout=150)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        responses = [json.loads(line) for line in proc.stdout.splitlines()]
        self.assertEqual(len(responses), 3)
        self.assertEqual(len(responses[1]["result"]["tools"]), 3)
        self.assertFalse(responses[2]["result"]["isError"])
        self.assertEqual(json.loads(responses[2]["result"]["content"][0]["text"])["status"], "passed")


if __name__ == "__main__":
    unittest.main()
