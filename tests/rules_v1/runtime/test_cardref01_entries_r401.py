"""QA-EC89-CARDREF01 · 原例第 2 条：**两个入口**都要把朝向带进真实建局。

PLAN 原文：

> 「**保存到开局。** 作者实际导出再重开同一文件。沿**普通试玩** `tools/compile_run_driver.py`
> 与**作者会话** `RegionEventSessionManager.open(author)` 到
> `python/rules_v1/runtime/init.py` 的 `initialize_match(...)`；
> 由原 `placement.facing` 传给 `match_domain.insert_unplaced`。源码已有这条传递。
> **两入口观察实际初始状态**，`chip` 位于 `pile`、`face_down`，`right`/`left` 按工程文件定位。
> 用**现有 17 点工程和 0 值对照**核 `rightWins`／`leftWins`；若都符合，交真实结果即可。
> **不要为通过项改架构或另造测试框架。**」

所以这里**不造新框架**：普通试玩走 CLI（`stdin` 一份请求、读 `stdout` 的 JSON），
作者会话走 `open(planSource="author")` —— 都是产品现有入口。

## 两处已知的环境事实（不是产品问题）

1. **本沙箱里 `subprocess(capture_output=True)` 抓不到子进程 stdout**，
   所以 CLI 那条用**临时文件重定向**（`< in > out`），不是管道抓取。
2. **两份工程都没有输入轮**，`open` 要求 `entries` 非空 ——
   该工程声明了一个 `cmp` 事件，用它作为事项即合法；这符合"作者实际重开"的形状
   （作者试玩时也是给事项）。
"""
from __future__ import annotations

import json
import pathlib
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, "python")
sys.path.insert(0, "tools")
sys.stdout.reconfigure(encoding="utf-8")

from region_event_session import RegionEventSessionManager  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parents[3]
SAMPLES = ROOT / "reports/codex/TASK-00-15/20261128-round236"
SAVED = SAMPLES / "exported.json"          # 17 点 → rightWins
ZERO = SAMPLES / "zero.json"               # 0 值 → leftWins
DRIVER = ROOT / "tools" / "compile_run_driver.py"

#: 这两份工程声明的唯一事件；`open` 需要它作为事项。
EVENT_ID = "cmp"


def _read(path: pathlib.Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _expect(document: pathlib.Path) -> tuple[str, str]:
    """`(成员, 期望出口)` —— 由工程文件自己的牌值决定，不写死。"""
    payload = _read(document)
    cards = {one["id"]: one for one in
             (payload.get("initialSetup") or {}).get("cards") or []}
    left = int(((cards.get("left") or {}).get("values") or {}).get("rank", 0))
    right = int(((cards.get("right") or {}).get("values") or {}).get("rank", 0))
    # 工程定义：`simple_true → leftWins`、`simple_else → rightWins`；
    # 判定读的是 `left < right`。所以 right 更大 → rightWins。
    return ("rightWins" if right > left else "leftWins",
            f"left={left} right={right}")


class TestBothEntriesKeepTheFacing(unittest.TestCase):
    """两入口 × 两工程：`chip` 恒在 `pile`、`face_down`；出口按牌值。"""

    def setUp(self):
        for path in (SAVED, ZERO):
            if not path.exists():
                raise unittest.SkipTest(f"缺原例工程 {path.name}")

    # ---------- 入口 1：普通试玩（CLI） ----------

    def _run_driver(self, document: pathlib.Path) -> dict:
        request = {"package": _read(document), "flowId": "main",
                   "methodCatalog": {}, "capabilityProfile": {}}
        with tempfile.TemporaryDirectory() as folder:
            request_path = pathlib.Path(folder) / "request.json"
            output_path = pathlib.Path(folder) / "output.json"
            error_path = pathlib.Path(folder) / "error.txt"
            request_path.write_text(json.dumps(request, ensure_ascii=False),
                                    encoding="utf-8")
            # **不用 capture_output**：本沙箱里子进程 stdout 抓不到（实测为空），
            # 用重定向到文件才是可靠的读法。
            command = (f'"{sys.executable}" -B "{DRIVER}" '
                       f'< "{request_path}" > "{output_path}" 2> "{error_path}"')
            completed = subprocess.run(command, shell=True, cwd=str(ROOT))
            raw = (output_path.read_text(encoding="utf-8", errors="replace")
                   if output_path.exists() else "")
            if raw.strip() == "":
                detail = (error_path.read_text(encoding="utf-8",
                                              errors="replace")[:400]
                          if error_path.exists() else "")
                self.fail(f"普通试玩没有输出：rc={completed.returncode} {detail}")
        return json.loads(raw)

    def test_normal_playtest_keeps_chip_face_down_and_17_wins(self):
        outcome = self._run_driver(SAVED)
        run = outcome["run"]
        placements = run["regions"]["placements"]
        self.assertEqual(placements["chip"],
                         {"region": "pile", "facing": "face_down"},
                         f"普通试玩里 chip 不对：{placements}")
        self.assertEqual(placements["right"]["region"], "table")
        self.assertEqual(placements["left"]["region"], "table")
        exit_name, why = _expect(SAVED)
        self.assertEqual(run["after"], exit_name,
                         f"17 点工程应进 {exit_name}（{why}），实际 {run['after']}")

    def test_normal_playtest_zero_value_wins_left(self):
        outcome = self._run_driver(ZERO)
        run = outcome["run"]
        placements = run["regions"]["placements"]
        self.assertEqual(placements["chip"],
                         {"region": "pile", "facing": "face_down"})
        exit_name, why = _expect(ZERO)
        self.assertEqual(run["after"], exit_name,
                         f"0 值工程应进 {exit_name}（{why}），实际 {run['after']}")

    # ---------- 入口 2：作者会话 ----------

    def _open_author(self, document: pathlib.Path):
        manager = RegionEventSessionManager()
        opened = manager.open({
            "package": _read(document), "planSource": "author",
            "entries": [{"id": "e1", "eventId": EVENT_ID}],
            "selections": []})
        self.assertTrue(opened.get("ok"),
                        f"作者会话打不开：{opened.get('error')}"
                        f" / {opened.get('diagnostics')}")
        return manager.sessions[opened["sessionId"]]

    def test_author_session_keeps_chip_face_down(self):
        for document in (SAVED, ZERO):
            with self.subTest(工程=document.name):
                session = self._open_author(document)
                placements = session.runtime.state.placements
                chip = placements["chip"]
                self.assertEqual(str(chip.region_id), "pile")
                self.assertEqual(str(chip.facing), "face_down",
                                 f"{document.name} 的 chip 朝向不对：{chip}")
                for member in ("left", "right"):
                    self.assertEqual(str(placements[member].region_id), "table",
                                     f"{document.name} 的 {member} 不在 table")

    def test_both_entries_agree_on_facing(self):
        """**两入口必须给同一份初始状态** —— 这是 PLAN 要求"两入口观察"的用意。"""
        for document in (SAVED, ZERO):
            with self.subTest(工程=document.name):
                session = self._open_author(document)
                from_session = {
                    member: (str(record.region_id), str(record.facing))
                    for member, record in session.runtime.state.placements.items()}
                run = self._run_driver(document)["run"]["regions"]["placements"]
                from_driver = {
                    member: (str(record["region"]), str(record["facing"]))
                    for member, record in run.items()}
                self.assertEqual(from_session, from_driver,
                                 f"两个入口对 {document.name} 给的初始状态不同")


if __name__ == "__main__":
    unittest.main()
