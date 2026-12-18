"""88 · C297：「服务仍接受旧会话」必须在**公开入口（worker）**上验。

Manager 层 R350 已验（旧 ID status 失败、旧 ID 提交失败）。但 C297 报的是
**服务**的行为 —— 公开入口是 worker，走的是 `_NEEDS_SESSION` 那条路。
「Manager 关了」不等于「worker 关了」。

这三条：
- close 之后用旧 ID 发 status → 失败；
- close 之后用旧 ID 发 submitCardChoice → 失败；
- 重开 → 新 ID、0/2。
"""
from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys
import unittest

sys.stdout.reconfigure(encoding="utf-8")

ROOT = pathlib.Path(__file__).resolve().parents[3]
SAMPLE = (ROOT / "reports/codex/workflow/20261201-r314-probe-and-88"
          / "author-example.json")


def _env() -> dict:
    env = dict(os.environ)
    env["PYTHONPATH"] = "python;tools"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def _document() -> dict:
    return json.loads(SAMPLE.read_text(encoding="utf-8"))


class _Worker:
    def __init__(self) -> None:
        self.proc = subprocess.Popen(
            [sys.executable, "-X", "utf8", "-B",
             str(ROOT / "tools" / "region_event_worker.py")],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True, encoding="utf-8",
            env=_env(), cwd=str(ROOT))

    def ask(self, message: dict) -> dict:
        assert self.proc.stdin is not None
        self.proc.stdin.write(json.dumps(message, ensure_ascii=False) + "\n")
        self.proc.stdin.flush()
        line = self.proc.stdout.readline()
        if not line.strip():
            detail = ""
            if self.proc.stderr is not None:
                detail = (self.proc.stderr.read() or "")[:400]
            raise AssertionError(f"worker 没有回行；stderr={detail}")
        return json.loads(line)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        try:
            if self.proc.stdin:
                self.proc.stdin.close()
        except Exception:                                   # noqa: BLE001
            pass
        try:
            self.proc.wait(timeout=30)
        except Exception:                                   # noqa: BLE001
            self.proc.kill()


class TestWorkerClose(unittest.TestCase):

    def _open(self, worker: _Worker) -> dict:
        opened = worker.ask({
            "requestId": "o1", "operation": "open",
            "payload": {"package": _document(), "planSource": "author",
                        "entries": [], "selections": []},
        })
        self.assertTrue(opened.get("ok"), opened)
        return opened

    def test_close_then_old_id_status_is_unknown(self):
        """**C297 的那一条**，在公开入口上验。"""
        with _Worker() as worker:
            opened = self._open(worker)
            old = opened["sessionId"]
            closed = worker.ask({
                "requestId": "c1", "operation": "close", "sessionId": old,
            })
            self.assertTrue(closed.get("ok"), closed)
            self.assertTrue(closed.get("closed"), "close 回执要明确说关了")

            status = worker.ask({
                "requestId": "s1", "operation": "status", "sessionId": old,
            })
            self.assertFalse(status.get("ok"), status)
            text = json.dumps(status, ensure_ascii=False).lower()
            self.assertTrue("unknown" in text or "session" in text,
                            f"要说清这个会话不认识了：{text[:200]}")

    def test_close_then_old_id_submit_is_rejected(self):
        with _Worker() as worker:
            opened = self._open(worker)
            old = opened["sessionId"]
            waiting = opened["waiting"]
            worker.ask({"requestId": "c1", "operation": "close",
                        "sessionId": old})
            reply = worker.ask({
                "requestId": "s1", "operation": "submitCardChoice",
                "sessionId": old,
                "args": {"flowId": "main", "player": "p1", "cardId": "a3",
                         "roundId": waiting["roundId"],
                         "roundGeneration": waiting["roundGeneration"]},
            })
            self.assertFalse(reply.get("ok"), reply)

    def test_reopen_gives_new_id_and_zero_of_two(self):
        with _Worker() as worker:
            first = self._open(worker)
            worker.ask({"requestId": "c1", "operation": "close",
                        "sessionId": first["sessionId"]})
            second = self._open(worker)
            self.assertNotEqual(first["sessionId"], second["sessionId"])
            waiting = second.get("waiting") or {}
            self.assertEqual(waiting.get("submitted"), [])
            self.assertEqual(waiting.get("complete"), False)

    def test_close_twice_is_rejected(self):
        with _Worker() as worker:
            opened = self._open(worker)
            session = opened["sessionId"]
            self.assertTrue(worker.ask({"requestId": "c1", "operation": "close",
                                        "sessionId": session}).get("ok"))
            again = worker.ask({"requestId": "c2", "operation": "close",
                                "sessionId": session})
            self.assertFalse(again.get("ok"), again)


if __name__ == "__main__":
    unittest.main()
