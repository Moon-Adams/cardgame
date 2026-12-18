"""P08 real worker restarts over the formal SQLite authority."""
from __future__ import annotations

import base64
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest

from rules_v1.runtime.region_commit import _decode


_ROOT = Path(__file__).resolve().parents[3]
_WORKER = _ROOT / "tools/player_worker.py"
_LG1 = _ROOT / "reports/codex/initial-demo/lg1"
_PAID_GAME = _LG1 / "c/response2/first.json"


def _request(operation, request_id, **fields):
    return {"version": "player-platform/1", "operation": operation, "requestId": request_id, **fields}


def _encoded(document):
    return json.dumps(document, ensure_ascii=False).encode("utf-8")


def _response_package():
    doc = json.loads(_PAID_GAME.read_bytes())
    rule = doc["initialSetup"]["responseRules"]["windows"][0]
    rule.update(eventId="play", timing="before", mode="all", players=["乙", "甲"])
    return _encoded(doc)


def _failed_payment_result_package():
    doc = json.loads(_PAID_GAME.read_bytes())
    destination = next(row for row in doc["definitions"] if row["id"] == "D")
    destination["body"]["capacities"]["members"] = 0
    return _encoded(doc)


def _terminal_package(sample):
    # Start with the released transfer and add a real two-point result before M.END.
    doc = json.loads((_LG1 / "exports" / f"{sample}.json").read_bytes())
    event = doc["events"][0]
    finish = next(row for row in doc["invocations"] if row["id"] == "advance")
    finish.update(methodBinding={"methodId": "M.END"}, receiverBinding={"kind": "match", "instanceId": "$match"},
                  parameters={"reason": "normal", "source": event["id"]})
    doc["invocations"].append({
        "id": "tally", "eventId": event["id"], "flowId": event["flowId"],
        "methodBinding": {"methodId": "Z.ADJUST"}, "receiverBinding": {"kind": "region", "instanceId": "D"},
        "parameters": {"kind": "balance", "key": "score", "delta": 2},
    })
    event["segments"]["resultInvocationIds"].insert(-1, "tally")
    return _encoded(doc)


class PlayerRecoveryProcessTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="player-recovery-")
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name)
        self.database = self.folder / "player.sqlite"

    def exchange(self, *messages):
        env = dict(os.environ, PYTHONPATH=str(_ROOT / "python"))
        wire = "".join(json.dumps(message, ensure_ascii=False, separators=(",", ":")) + "\n"
                       for message in messages)
        completed = subprocess.run(
            [sys.executable, "-B", "-X", "utf8", str(_WORKER), str(self.database)],
            input=wire, env=env, capture_output=True, text=True, encoding="utf-8", timeout=30,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        lines = [json.loads(line) for line in completed.stdout.splitlines()]
        self.assertTrue(lines)
        self.assertEqual(lines[0], {"ready": True})
        self.assertEqual(len(lines) - 1, len(messages))
        for expected, reply in zip(messages, lines[1:], strict=True):
            self.assertIsInstance(reply, dict)
            self.assertEqual(
                {key: reply.get(key) for key in ("version", "operation", "requestId")},
                {key: expected[key] for key in ("version", "operation", "requestId")},
            )
        return lines[1:]

    def send(self, request, error=None):
        reply, = self.exchange(request)
        self.assert_reply(reply, error)
        return reply

    def assert_reply(self, reply, error=None):
        if error is None:
            self.assertTrue(reply["ok"], reply.get("error"))
        else:
            self.assertFalse(reply["ok"])
            self.assertEqual(reply["error"]["code"], error)
            self.assertEqual(set(reply), {"version", "operation", "requestId", "ok", "error"})

    def create(self, raw):
        start = self.send(_request("create", "create", packageBase64=base64.b64encode(raw).decode("ascii")))
        self.raw = raw
        self.game = start["game"]
        self.assertEqual(self.game["packageDigest"], "sha256:" + hashlib.sha256(raw).hexdigest())
        self.assertEqual(start["phase"], "handoff")
        return start

    def command(self, operation, request_id, **fields):
        return _request(operation, request_id, **self.game, **fields)

    def take(self, screen, name):
        return self.send(self.command("take", name, takeToken=screen["takeToken"]))

    def click(self, view, seat_token, name, **arguments):
        action, = view["actions"]
        return self.command("submit", name, seatToken=seat_token, actionId=action["actionId"],
                            windowId=action["windowId"], arguments=arguments,
                            **{key: view["view"][key] for key in ("snapshotId", "revision", "viewGeneration")})

    def ledger(self):
        with closing(sqlite3.connect(self.database.as_uri() + "?mode=ro", uri=True)) as db:
            snaps = db.execute("SELECT match_id, revision, snapshot FROM snapshots ORDER BY revision").fetchall()
            extras = db.execute("SELECT match_id, revision, payload FROM commit_extras ORDER BY revision").fetchall()
            requests = db.execute(
                "SELECT match_id, request_id, request_digest, cursor_json, receipt_json, revision "
                "FROM durable_requests ORDER BY revision, request_id"
            ).fetchall()
        key = self.game["matchId"]
        self.assertTrue(snaps)
        self.assertEqual({row[0] for row in (*snaps, *extras, *requests)}, {key})
        self.assertEqual([row[:2] for row in snaps], [row[:2] for row in extras])
        self.assertLessEqual({row[5] for row in requests}, {row[1] for row in snaps})
        for _, revision, payload in extras:
            meta = json.loads(payload)
            self.assertEqual((meta["matchId"], meta["revision"], meta["packageDigest"]),
                             (key, revision, self.game["packageDigest"]))
            self.assertEqual(base64.b64decode(meta["packageBase64"], validate=True), self.raw)
            self.assertEqual(meta["host"]["lifecycle"]["matchId"], key)
        board = json.loads(snaps[-1][2])
        self.assertEqual(board["match_id"], key)
        self.assertEqual({region["match_id"] for region in board["regions"].values()}, {key})
        current = json.loads(extras[-1][2])
        runtime = _decode(current["runtime"])
        self.assertTrue(all(row.matchId == key and row.authorDigest == current["authorDigest"]
                            for row in runtime["region_records"]))
        return snaps, extras, requests

    @staticmethod
    def head(ledger):
        snaps, extras, _ = ledger
        payload = json.loads(extras[-1][2])
        return json.loads(snaps[-1][2]), payload, _decode(payload["runtime"])

    def read_receipt(self, ledger, request):
        _, _, requests = ledger
        matching = [row for row in requests if row[1] == request["requestId"]]
        self.assertEqual(len(matching), 1)
        _, _, digest, cursor, response, rev = matching[0]
        wire = json.dumps(request, sort_keys=True, allow_nan=False, separators=(",", ":")).encode()
        self.assertEqual(digest, hashlib.sha256(wire).hexdigest())
        stored_cursor = json.loads(cursor)
        self.assertEqual(stored_cursor["stage"], "sealed")
        self.assertEqual(stored_cursor["window"], json.loads(ledger[1][-1][2])["cursor"]["window_id"])
        self.assertEqual(rev, ledger[0][-1][1])
        return json.loads(response)

    def test_response_wait_and_partial_answer_survive_restart_without_replaying_parent(self):
        start = self.create(_response_package())
        author = self.take(start, "take-initial")
        click = self.click(author, author["seatToken"], "open-response")
        opened = self.send(click)
        self.assertEqual((opened["phase"], opened["screen"]["progress"]), ("handoff", "0/2"))
        open_ledger = self.ledger()
        board, _, runtime = self.head(open_ledger)
        self.assertEqual(board["regions"]["wallet"]["balances"]["coin"], 5)
        self.assertEqual(runtime["region_records"], ())
        (queued,) = runtime["responses"]["formalPending"]
        self.assertEqual(queued.instance_id, "submit-open-response")
        recovery = self.command("handoff", "recover-neutral", recoveryToken=start["recoveryToken"])
        replay, restored_screen = self.exchange(click, recovery)
        self.assertEqual(replay, opened)
        self.assert_reply(restored_screen)
        self.assertEqual(restored_screen["screen"], opened["screen"])
        self.assertNotIn("takeToken", restored_screen)
        self.assertEqual(self.ledger(), open_ledger)

        first = self.take(opened, "take-response-first")
        self.assertEqual(first["view"]["observerRef"]["instanceId"], "乙")
        answer = self.click(first, first["seatToken"], "answer-first", eventId="stop")
        partial = self.send(answer)
        self.assertEqual((partial["phase"], partial["screen"]["progress"]), ("handoff", "1/2"))
        partial_ledger = self.ledger()
        board, payload, runtime = self.head(partial_ledger)
        self.assertEqual(runtime["responses"]["current"]["answers"], {"乙": "stop"})
        self.assertEqual(runtime["responses"]["formalPending"], (queued,))
        self.assertEqual(payload["cursor"]["window_id"], answer["windowId"])
        self.assertEqual(board["regions"]["wallet"]["balances"]["coin"], 5)
        self.assertEqual(runtime["region_records"], ())
        self.assertEqual(self.send(answer), partial)
        self.send(self.command("view", "old-private", seatToken=first["seatToken"]), "NOT_AVAILABLE")
        self.assertEqual(self.ledger(), partial_ledger)

        second = self.take(partial, "take-response-last")
        self.assertEqual(second["view"]["observerRef"]["instanceId"], "甲")
        self.send(self.command("view", "original-private", seatToken=author["seatToken"]), "NOT_AVAILABLE")
        for denied in self.exchange(answer, {**answer, "arguments": {"eventId": ""}}, click):
            self.assert_reply(denied, "NOT_AVAILABLE")
        close = self.click(second, second["seatToken"], "answer-last", eventId="")
        finished = self.send(close)
        finished_ledger = self.ledger()
        board, _, runtime = self.head(finished_ledger)
        self.assertEqual(board["regions"]["wallet"]["balances"]["coin"], 3)
        self.assertEqual(board["regions"]["bank"]["balances"]["blocks"], 1)
        self.assertEqual(board["placements"]["C9"]["region_id"], "D")
        self.assertNotIn("formalPending", runtime["responses"])
        history, = runtime["responses"]["history"]
        self.assertEqual((history["winner"], history["itemId"]), ("乙", queued.instance_id))
        segments = [(row.eventId, row.segment) for row in runtime["region_records"]]
        self.assertEqual(segments.count(("stop", "result")), 1)
        self.assertEqual(segments.count(("play", "payment")), 1)
        self.assertEqual(segments.count(("play", "result")), 1)
        self.assertEqual(self.send(close), finished)
        self.assertEqual(self.read_receipt(finished_ledger, close)["receiptId"], finished["receiptId"])
        self.assertEqual(self.ledger(), finished_ledger)

    def test_paid_result_failure_and_its_exact_receipt_survive_restart(self):
        start = self.create(_failed_payment_result_package())
        takes = self.take(start, "take-paid")
        baseline = self.ledger()
        _, before, _ = self.head(baseline)
        paid = self.click(takes, takes["seatToken"], "paid-failure")
        failed = self.send(paid, "EXECUTION_FAILED")
        committed = self.ledger()
        board, payload, runtime = self.head(committed)
        self.assertEqual(board["regions"]["wallet"]["balances"]["coin"], 3)
        self.assertEqual(board["regions"]["bank"]["balances"]["coin"], 2)
        self.assertEqual(board["placements"]["C9"]["region_id"], "H")
        self.assertEqual(payload["cursor"]["phase"], "idle")
        self.assertEqual(payload["rng"], before["rng"])
        event, = runtime["region_records"]
        self.assertEqual((event.eventId, event.segment, event.itemId), ("play", "payment", "submit-paid-failure"))
        self.assertEqual(runtime["responses"]["formalFailure"]["requestId"], paid["requestId"])
        self.assertEqual(self.read_receipt(committed, paid), {"error": failed["error"]})
        replay, view, conflict, late = self.exchange(
            paid, self.command("view", "failure-view", seatToken=takes["seatToken"]),
            {**paid, "arguments": {"tampered": 1}}, {**paid, "requestId": "new-charge"},
        )
        self.assertEqual(replay, failed)
        self.assert_reply(view)
        self.assertEqual(view["actions"], [])
        self.assert_reply(conflict, "REQUEST_CONFLICT")
        self.assert_reply(late, "STALE_VIEW")
        self.assertEqual(self.ledger(), committed)

    def test_sealed_terminal_replays_without_another_score_in_both_versions(self):
        for sample, facing in (("ordinary", "face_up"), ("action", "face_down")):
            with self.subTest(sample=sample):
                self.database = self.folder / f"{sample}.sqlite"
                start = self.create(_terminal_package(sample))
                takes = self.take(start, f"take-{sample}")
                final = self.click(takes, takes["seatToken"], f"last-{sample}")
                completed = self.send(final)
                self.assertEqual(completed["phase"], "result")
                self.assertEqual(completed["actions"], [])
                self.assertEqual(completed["view"]["availableInvocations"], [])
                committed = self.ledger()
                board, payload, runtime = self.head(committed)
                self.assertEqual(board["lifecycle"], "ended")
                self.assertEqual(payload["cursor"]["phase"], "ended")
                self.assertEqual(payload["host"]["lifecycle"]["lifecycle"], "ended")
                self.assertEqual(payload["host"]["marks"][self.game["matchId"]], ["sealed"])
                self.assertEqual(payload["host"]["termination"]["completed"], ["invocation:advance"])
                self.assertEqual(board["regions"]["D"]["balances"]["score"], 2)
                self.assertEqual((board["placements"]["C9"]["region_id"], board["placements"]["C9"]["facing"]),
                                 ("D", facing))
                self.assertEqual([(row.eventId, row.segment) for row in runtime["region_records"]],
                                 [("play", "result")])

                replay, reopened = self.exchange(
                    final, self.command("view", "terminal-view", seatToken=takes["seatToken"]),
                )
                self.assertEqual(replay, completed)
                self.assert_reply(reopened)
                self.assertEqual((reopened["phase"], reopened["actions"]), ("result", []))
                old_with_latest_view = {**final, "requestId": f"another-{sample}",
                                        **{key: reopened["view"][key] for key in
                                           ("snapshotId", "revision", "viewGeneration")}}
                self.send(old_with_latest_view, "STALE_ACTION")
                self.assertEqual(self.read_receipt(committed, final)["receiptId"], completed["receiptId"])
                self.assertEqual(self.ledger(), committed)


if __name__ == "__main__":
    unittest.main()
