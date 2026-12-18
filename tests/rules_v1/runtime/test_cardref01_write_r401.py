"""QA-EC89-CARDREF01 · 原例第 1 条：作者局部写入的**三个语义**。

PLAN 原文：

> 「**作者局部写入。** DS 核 `packages/editor/src/rules-v1/cardForm.ts` 的
> `applyCardPlacement(documentText, patch) → CardWriteResult`，
> 以及 `public/index.html` 内**添加／移除摆放对该函数的两个调用**。
> `patch.instanceId` 指向所选卡牌实例；`regionId` 指向已声明区域，**空值清除这一张**；
> `facing` 省略时按既有朝向规则。成功只更新该牌位置，**保留同阵列 chip、其余牌、
> 未改字段和相对顺序**。在原文件的 `placements` 追加 `null` 后尝试改 `left`，
> 预期原文逐字不变，诊断含实际下标。现有实现已逐项检查并局部写入，先用原例确认。」

`index.html` 的两个调用点（已核）：

| 位置 | 调用 | 语义 |
| --- | --- | --- |
| `cardPlaceAddInner` | `applyCardPlacement(text, {instanceId, regionId})` | 放到区域 |
| `cardPlaceClearInner` | `applyCardPlacement(text, {instanceId, regionId: ""})` | **空值清除这一张** |

两者都用返回的 `result.documentText` 写回，失败时读 `diagnostics[0].message` 提示作者，
且**只刷摆放区**（`renderCardPlacements`）——不动牌值表单（R237 的回归修正）。

本文件核这几条语义本身（坏条目那条在 `test_cardref01_reproduce_r400`）。
"""
from __future__ import annotations

import json
import pathlib
import subprocess
import sys
import unittest

sys.path.insert(0, "python")
ROOT = pathlib.Path(__file__).resolve().parents[3]
SAVED = ROOT / "reports/codex/TASK-00-15/20261128-round236/exported.json"


class TestLocalPlacementWrite(unittest.TestCase):
    """`applyCardPlacement` 的三个语义：改一张、清一张、保留其它。"""

    PROBE = r'''
import { applyCardPlacement } from "./src/rules-v1/cardForm.ts";
import { readFileSync } from "node:fs";

const document = JSON.parse(readFileSync(
  "../../reports/codex/TASK-00-15/20261128-round236/exported.json", "utf-8"));
const text = JSON.stringify(document, null, 2);

const byMember = (after) => Object.fromEntries(
  (after?.initialSetup?.placements ?? []).map((one) => [one?.member, one]));

// ① 改一张：left 从 table 移到 pile
const moved = applyCardPlacement(text, { instanceId: "left", regionId: "pile" });
const movedDoc = moved.ok ? JSON.parse(moved.documentText) : null;

// ② 清一张：`regionId: ""` 清除 left（`index.html` 的 cardPlaceClearInner 就是这样调）
const cleared = applyCardPlacement(text, { instanceId: "left", regionId: "" });
const clearedDoc = cleared.ok ? JSON.parse(cleared.documentText) : null;

// ③ 未改字段保留：把 left 的朝向写成 face_down，再改区域，朝向不能丢
const down = JSON.parse(text);
down.initialSetup.placements = down.initialSetup.placements.map((one) =>
  one?.member === "left" ? { ...one, facing: "face_down" } : one);
const downText = JSON.stringify(down, null, 2);
const kept = applyCardPlacement(downText, { instanceId: "left", regionId: "pile" });
const keptDoc = kept.ok ? JSON.parse(kept.documentText) : null;

console.log(JSON.stringify({
  movedOk: moved.ok,
  movedLeft: byMember(movedDoc).left,
  movedChip: byMember(movedDoc).chip,
  movedRight: byMember(movedDoc).right,
  movedCount: (movedDoc?.initialSetup?.placements ?? []).length,
  movedOrder: (movedDoc?.initialSetup?.placements ?? []).map((one) => one?.member),

  clearedOk: cleared.ok,
  clearedMembers: (clearedDoc?.initialSetup?.placements ?? []).map((one) => one?.member),
  clearedChip: byMember(clearedDoc).chip,
  clearedRight: byMember(clearedDoc).right,

  keptOk: kept.ok,
  keptFacing: byMember(keptDoc).left?.facing,
  originalTextUnchanged: moved.documentText === text,
}));
'''

    def setUp(self):
        if not SAVED.exists():
            raise unittest.SkipTest("缺原例工程")
        editor = ROOT / "packages" / "editor"
        script = editor / "tmp-place-semantics.mjs"
        script.write_text(self.PROBE, encoding="utf-8")
        try:
            result = subprocess.run(
                ["node", "--experimental-strip-types", str(script)],
                cwd=str(editor), capture_output=True, text=True,
                encoding="utf-8", errors="replace")
        finally:
            script.unlink(missing_ok=True)
        output = (result.stdout or "").strip()
        self.assertTrue(output.startswith("{"),
                        f"探针没有输出 JSON：stdout={output[:200]!r}"
                        f" stderr={(result.stderr or '')[:400]!r}")
        self.data = json.loads(output)

    def test_move_one_card_keeps_the_others_and_the_order(self):
        """改一张：只动它；**chip、另一张牌、条数与相对顺序都不变**。"""
        self.assertTrue(self.data["movedOk"], "改一张应当成功")
        self.assertEqual(self.data["movedLeft"]["region"], "pile",
                         "left 应被移到 pile")
        self.assertEqual(self.data["movedChip"],
                         {"member": "chip", "region": "pile",
                          "facing": "face_down"},
                         "改 left 不该动 chip（含它的朝向）")
        self.assertEqual(self.data["movedRight"],
                         {"member": "right", "region": "table"},
                         "改 left 不该动 right")
        self.assertEqual(self.data["movedCount"], 3, "不该增删条目")
        self.assertEqual(self.data["movedOrder"], ["chip", "right", "left"],
                         "相对顺序必须保留")

    def test_empty_region_clears_only_that_card(self):
        """`regionId: ""` **只清除这一张** —— 不是整表清空。"""
        self.assertTrue(self.data["clearedOk"], "清除应当成功")
        self.assertNotIn("left", self.data["clearedMembers"],
                         "left 应被移除")
        self.assertIn("chip", self.data["clearedMembers"],
                      "chip 必须保留（原缺陷：整表清空会连筹码一起删）")
        self.assertIn("right", self.data["clearedMembers"],
                      "另一张牌必须保留（原缺陷：整表清空会连它一起删）")
        self.assertEqual(self.data["clearedChip"]["facing"], "face_down",
                         "清除 left 不该把 chip 的朝向也抹掉")
        self.assertEqual(self.data["clearedRight"]["region"], "table",
                         "清除 left 不该动 right")

    def test_unchanged_fields_survive(self):
        """改区域时**未改字段保留**：原本 `face_down` 的 left 改完还是 `face_down`。"""
        self.assertTrue(self.data["keptOk"], "应当成功")
        self.assertEqual(self.data["keptFacing"], "face_down",
                         "改区域不该把朝向改回默认（未改字段必须保留）")


if __name__ == "__main__":
    unittest.main()
