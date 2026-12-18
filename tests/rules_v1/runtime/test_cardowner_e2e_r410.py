"""314 完成点：**配字段 + 新增牌 → 导出 → 建局**整条链。

PLAN 完成点：

> 「作者可以给物料模板配牌字段、给它新增一张有**独立 ID** 的牌。
> 写入其他类别或占用定义 ID 时，表单指出冲突对象，保留工程原文。」

前几轮分别验了四段（页面上加字段、页面上加实例、导出、两个入口建局），
**没串成一条**。接缝上的真实风险：

- 新字段 `extra` 默认 5，新实例 `third` **没有覆盖** ——
  `initialize_match` 会不会给 `third` 的 `extra` 补上 5？
- 新加的字段会不会**干扰原判定**（出口必须仍是 `rightWins`）？

交付文件 `reports/deepseek/rework-round644/cardowner-e2e.json` 是**页面真实导出**的：
在页面上给 `playingCard` 加 `extra`（默认 5）、给实例加 `third`，
点「导出工程 JSON」，拦 `URL.createObjectURL` 截下文本写盘。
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

ROOT = pathlib.Path(__file__).resolve().parents[3]
DELIVERED = ROOT / "reports/deepseek/rework-round644/cardowner-e2e.json"
DRIVER = ROOT / "tools" / "compile_run_driver.py"


class TestFieldAndInstanceReachPlaytest(unittest.TestCase):
    """页面配的新字段 + 新实例，必须一起进到真实建局。"""

    def setUp(self):
        if not DELIVERED.exists():
            raise unittest.SkipTest("缺页面导出的交付文件")

    def test_exported_file_has_the_new_field_and_instance(self):
        """先看交付文件本身：字段与实例都在。"""
        document = json.loads(DELIVERED.read_text(encoding="utf-8"))
        fields = list(((next(
            (one for one in document.get("definitions") or []
             if one.get("id") == "playingCard"), {}).get("body") or {})
            .get("cardAttributes") or {}))
        self.assertIn("extra", fields, f"导出里没有 extra：{fields}")
        self.assertIn("rank", fields, f"原字段不该丢：{fields}")
        self.assertIn("suit", fields, f"原字段不该丢：{fields}")

        cards = (document.get("initialSetup") or {}).get("cards") or []
        ids = [one.get("id") for one in cards]
        self.assertIn("third", ids, f"导出里没有 third：{ids}")
        self.assertEqual(ids, ["left", "right", "third"],
                         f"实例顺序/构成不对：{ids}")
        third = next(one for one in cards if one.get("id") == "third")
        self.assertEqual(third.get("definitionId"), "playingCard",
                         f"third 应指向 playingCard：{third}")

    def _run(self) -> dict:
        request = {"package": json.loads(DELIVERED.read_text(encoding="utf-8")),
                   "flowId": "main", "methodCatalog": {},
                   "capabilityProfile": {}}
        with tempfile.TemporaryDirectory() as folder:
            request_path = pathlib.Path(folder) / "request.json"
            output_path = pathlib.Path(folder) / "output.json"
            request_path.write_text(json.dumps(request, ensure_ascii=False),
                                    encoding="utf-8")
            # 本沙箱里 `capture_output` 抓不到子进程 stdout，用重定向到文件
            command = (f'"{sys.executable}" -B "{DRIVER}" '
                       f'< "{request_path}" > "{output_path}"')
            subprocess.run(command, shell=True, cwd=str(ROOT))
            raw = (output_path.read_text(encoding="utf-8", errors="replace")
                   if output_path.exists() else "")
        self.assertTrue(raw.strip() != "", "普通试玩没有输出")
        return json.loads(raw)

    def test_playtest_gives_the_new_instance_the_field_default(self):
        """**核心**：`third` 在局里存在，且 `extra` 取到默认 5。"""
        outcome = self._run()
        self.assertTrue(outcome.get("ok"), outcome.get("error"))
        run = outcome["run"]
        values = run.get("cardValues") or {}
        self.assertIn("third", values,
                      f"局里没有 third：{sorted(values)}")
        self.assertEqual(values["third"].get("extra"), 5,
                         f"third 的 extra 没取到默认 5：{values['third']}")
        # 原有两张牌也补上了新字段的默认值
        for card in ("left", "right"):
            self.assertEqual(values[card].get("extra"), 5,
                             f"{card} 的 extra 没取到默认 5：{values[card]}")
        # 原值不能被新字段带坏
        self.assertEqual(values["left"].get("rank"), 8,
                         f"left 的 rank 被改动了：{values['left']}")
        self.assertEqual(values["right"].get("rank"), 17,
                         f"right 的 rank 被改动了：{values['right']}")

    def test_new_field_does_not_change_the_verdict(self):
        """加了 `extra` 之后，出口**仍然**是 `rightWins`（17 > 8）。"""
        outcome = self._run()
        run = outcome["run"]
        self.assertEqual(run.get("after"), "rightWins",
                         f"新字段不该改变判定：{run.get('after')}")

    def test_new_instance_does_not_steal_the_placement(self):
        """新实例 `third` **没有摆放** —— 桌上的成员仍是原样。"""
        outcome = self._run()
        placements = outcome["run"]["regions"]["placements"]
        self.assertEqual(sorted(placements), ["chip", "left", "right"],
                         f"没摆放的 third 不该出现在 placements："
                         f"{sorted(placements)}")
        self.assertEqual(placements["chip"]["facing"], "face_down",
                         "筹码朝向不该被影响")


if __name__ == "__main__":
    unittest.main()
