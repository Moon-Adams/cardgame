"""88 · **worker 这一层**的选牌取证（不只是 Manager）。

C294 报过「实际 worker 仍拒绝三条选牌命令」—— 那时我只在 Manager 的
`OPERATIONS` 里加了，worker 有自己的 `_NEEDS_SESSION` 门。
所以"Manager 能跑"**不等于**"公开入口能跑"。

走**真实子进程**（JSON Lines 交互），覆盖：
- 选牌轮空事项启动、open 就带 `waiting`；
- 越区的牌被拒，且**保留提交机会**；
- 旧代次被拒；
- 收齐后走实际出口。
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
    """交互式 worker：可拿前一条的返回值喂后一条（open 的 sessionId）。"""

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

    def close(self) -> None:
        try:
            if self.proc.stdin:
                self.proc.stdin.close()
        except Exception:                                   # noqa: BLE001
            pass
        try:
            self.proc.wait(timeout=30)
        except Exception:                                   # noqa: BLE001
            self.proc.kill()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


class TestWorkerCardChoice(unittest.TestCase):

    def _open(self, worker: _Worker) -> dict:
        opened = worker.ask({
            "requestId": "o1", "operation": "open",
            "payload": {"package": _document(), "planSource": "author",
                        "entries": [], "selections": []},
        })
        self.assertTrue(opened.get("ok"), opened)
        return opened

    def test_open_on_card_round_carries_waiting(self):
        """**QA-EC88-WAIT01**：合法 open 就带 `waiting`，不是等命令才给。"""
        with _Worker() as worker:
            opened = self._open(worker)
            waiting = opened.get("waiting") or {}
            self.assertEqual(waiting.get("players"), ["p1", "p2"])
            self.assertEqual(waiting.get("submitted"), [])
            self.assertIsInstance(waiting.get("roundGeneration"), int)
            self.assertTrue(str(waiting.get("roundId") or "").strip())
            self.assertEqual((opened.get("cardChoices") or {}).get("p1"),
                             ["a3", "a9"])

    def test_worker_accepts_the_three_card_commands(self):
        """三条命令**必须被 worker 认识**（C294 报的就是这条）。"""
        with _Worker() as worker:
            opened = self._open(worker)
            session = opened["sessionId"]
            for operation in ("cardChoices", "submitCardChoice",
                              "chooseAndCompare"):
                reply = worker.ask({
                    "requestId": f"t-{operation}", "operation": operation,
                    "sessionId": session,
                    "args": {"flowId": "main", "player": "p1",
                             "cardId": "a3"},
                })
                text = json.dumps(reply, ensure_ascii=False)
                self.assertNotIn("unsupported operation", text,
                                 f"worker 不认识 {operation}：{text[:200]}")

    def test_cross_region_rejected_and_chance_kept(self):
        """越区的牌被拒，**且同一玩家还能再交一次**（保留提交机会）。"""
        with _Worker() as worker:
            opened = self._open(worker)
            session = opened["sessionId"]
            waiting = opened["waiting"]

            def submit(request_id, player, card, generation=None):
                return worker.ask({
                    "requestId": request_id, "operation": "submitCardChoice",
                    "sessionId": session,
                    "args": {"flowId": "main", "player": player,
                             "cardId": card,
                             "roundId": waiting["roundId"],
                             "roundGeneration": (waiting["roundGeneration"]
                                                 if generation is None
                                                 else generation)},
                })

            bad = submit("s-bad", "p1", "b6")          # b6 在乙的区里
            receipt = bad.get("inputReceipt") or {}
            self.assertEqual(receipt.get("status"), "rejected", receipt)
            self.assertIn("tableA", str(receipt.get("reason")),
                          f"要说清不在你的取牌区：{receipt.get('reason')}")

            good = submit("s-good", "p1", "a3")        # 机会没被消耗
            self.assertEqual((good.get("inputReceipt") or {}).get("status"),
                             "accepted", good.get("inputReceipt"))

    def test_stale_generation_rejected(self):
        """**C294 第四条**：旧代次不许记 accepted。"""
        with _Worker() as worker:
            opened = self._open(worker)
            session = opened["sessionId"]
            waiting = opened["waiting"]
            reply = worker.ask({
                "requestId": "s-stale", "operation": "submitCardChoice",
                "sessionId": session,
                "args": {"flowId": "main", "player": "p1", "cardId": "a3",
                         "roundId": waiting["roundId"],
                         "roundGeneration":
                             int(waiting["roundGeneration"]) + 98},
            })
            receipt = reply.get("inputReceipt") or {}
            self.assertEqual(receipt.get("status"), "rejected", receipt)
            self.assertIn("stale", str(receipt.get("reason")),
                          receipt.get("reason"))

    def test_full_round_walks_the_loss_exit_through_worker(self):
        """两人齐备后**在 worker 这一层**真的走到出口。"""
        with _Worker() as worker:
            opened = self._open(worker)
            session = opened["sessionId"]
            waiting = opened["waiting"]

            def step(request_id, player, card):
                return worker.ask({
                    "requestId": request_id,
                    "operation": "submitCardChoice", "sessionId": session,
                    "args": {"flowId": "main", "player": player,
                             "cardId": card,
                             "roundId": waiting["roundId"],
                             "roundGeneration": waiting["roundGeneration"]},
                })

            step("s1", "p1", "a3")
            step("s2", "p2", "b6")
            done = worker.ask({
                "requestId": "cmp", "operation": "chooseAndCompare",
                "sessionId": session,
                "args": {"flowId": "main",
                         "roundId": waiting["roundId"],
                         "roundGeneration": waiting["roundGeneration"]},
            })
            self.assertTrue(done.get("ok"), done)
            self.assertEqual(done.get("exit"), "loss", done)
            self.assertIn("compare",
                          (done.get("eventBatch") or {}).get("executed") or ())


if __name__ == "__main__":
    unittest.main()
