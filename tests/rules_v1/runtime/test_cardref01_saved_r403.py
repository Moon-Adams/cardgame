"""QA-EC89-CARDREF01 · PLAN 第 4 条交付物：**保存后的实际工程**。

PLAN 原文：

> 「**交付。** DS 交**一份保存后的实际工程**、两入口的 `chip` 朝向与比点出口、
> 一次坏条目的路径和原文比对，以及上述归属和引用对应的证据。」

交付的工程在 `reports/deepseek/rework-round644/cardref01-saved.json`，
它**由产品函数 `applyCardPlacement` 写出**（与页面 `cardPlaceAddInner` 同一个调用），
不是手改 JSON：

- `left` 从 `table` 挪到 `pile`，并改成 `face_down`
- `chip`、`right` 原样保留（含顺序）

本文件核的是**"保存过的工程能被两个入口正确重开"** —— 这才是"保存到开局"的完成点。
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
SAVED = ROOT / "reports/deepseek/rework-round644/cardref01-saved.json"
DRIVER = ROOT / "tools" / "compile_run_driver.py"
EVENT_ID = "cmp"


def _read(path: pathlib.Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


class TestSavedProjectReopens(unittest.TestCase):
    """保存后的工程：`left` 在 `pile` 且 `face_down`；`chip`/`right` 保留。"""

    def setUp(self):
        if not SAVED.exists():
            raise unittest.SkipTest("缺交付的保存后工程")

    def test_the_saved_file_itself_has_the_new_placement(self):
        """先看文件本身 —— 交付物必须真的带着新摆放。"""
        placements = (_read(SAVED).get("initialSetup") or {}).get(
            "placements") or []
        by_member = {one.get("member"): one for one in placements}
        self.assertEqual(by_member["left"].get("region"), "pile",
                         f"left 应在 pile：{placements}")
        self.assertEqual(by_member["left"].get("facing"), "face_down",
                         f"left 应被改成 face_down：{placements}")
        self.assertEqual(by_member["chip"].get("region"), "pile",
                         f"chip 必须保留：{placements}")
        self.assertEqual(by_member["chip"].get("facing"), "face_down",
                         f"chip 的朝向必须保留：{placements}")
        self.assertEqual(by_member["right"].get("region"), "table",
                         f"right 必须保留：{placements}")
        self.assertEqual([one.get("member") for one in placements],
                         ["chip", "right", "left"],
                         f"相对顺序必须保留：{placements}")

    def _driver_placements(self) -> tuple[dict, dict]:
        request = {"package": _read(SAVED), "flowId": "main",
                   "methodCatalog": {}, "capabilityProfile": {}}
        with tempfile.TemporaryDirectory() as folder:
            request_path = pathlib.Path(folder) / "request.json"
            output_path = pathlib.Path(folder) / "output.json"
            request_path.write_text(json.dumps(request, ensure_ascii=False),
                                    encoding="utf-8")
            command = (f'"{sys.executable}" -B "{DRIVER}" '
                       f'< "{request_path}" > "{output_path}"')
            subprocess.run(command, shell=True, cwd=str(ROOT))
            raw = (output_path.read_text(encoding="utf-8", errors="replace")
                   if output_path.exists() else "")
        self.assertTrue(raw.strip() != "", "普通试玩没有输出")
        run = json.loads(raw)["run"]
        return run["regions"]["placements"], run

    def test_normal_playtest_reopens_the_saved_placement(self):
        placements, run = self._driver_placements()
        self.assertEqual(placements["left"],
                         {"region": "pile", "facing": "face_down"},
                         f"普通试玩没读到保存的摆放：{placements}")
        self.assertEqual(placements["chip"],
                         {"region": "pile", "facing": "face_down"})
        self.assertEqual(placements["right"]["region"], "table")
        # **摆放变了，比点照旧按牌值** —— 这是"改摆放不影响判定"的意思
        self.assertEqual(run["after"], "rightWins",
                         f"17 点工程仍应进 rightWins，实际 {run['after']}")

    def test_author_session_reopens_the_saved_placement(self):
        manager = RegionEventSessionManager()
        opened = manager.open({
            "package": _read(SAVED), "planSource": "author",
            "entries": [{"id": "e1", "eventId": EVENT_ID}],
            "selections": []})
        self.assertTrue(opened.get("ok"),
                        f"作者会话打不开：{opened.get('error')}")
        placements = manager.sessions[opened["sessionId"]].runtime.state.placements
        for member, (region, facing) in {
                "left": ("pile", "face_down"),
                "chip": ("pile", "face_down"),
                "right": ("table", "face_up")}.items():
            with self.subTest(成员=member):
                self.assertEqual(str(placements[member].region_id), region,
                                 f"{member} 区域不对")
                self.assertEqual(str(placements[member].facing), facing,
                                 f"{member} 朝向不对")


if __name__ == "__main__":
    unittest.main()
