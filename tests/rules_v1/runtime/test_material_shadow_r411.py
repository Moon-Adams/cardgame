"""QA-EC89-CARDREF01 · 314 补漏：**物料实例**也不能占用任意定义 id。

## 怎么发现的

本轮 C314 的 PLAN 只点了两个写入口（`applyCardAttributes` / `applyCardInstances`）。
我在页面控件表里还看到**第二套实例入口** `materialInstance*`，
走的是 `materialForm.applyMaterialInstances` —— **另一条写入路径**。

查它的判据是 `materialById`（**只看物料定义**），而 `applyCardInstances` 用的是
`definitionIds`（**全部定义**）—— **同一个仓库里两条路径两个答案**。

## 为什么第一版没验到（要记）

我一开始拿 0.2.5 的原例去测物料实例，结果两条输入都被
`material_version_unsupported` 挡住 —— 因为
`MATERIAL_INSTANCE_VERSIONS = ["0.2.9", "0.2.11"]`，**0.2.5 根本不承载物料实例**。
那次"未见差异"什么都没证明：输入压根没进检查。

改用 0.2.11 + `marker` 物料定义，实测出来：

| 输入 | 修前 | 修后 |
| --- | --- | --- |
| 物料实例 id = 物料定义 id（`token`） | 拒绝 | 拒绝 |
| 物料实例 id = **region** 定义 id（`board`） | **ok: true** ✗ | **拒绝** ✓ |
| 物料实例 id = **player** 定义 id（`dealer`） | （未测） | **拒绝** ✓ |
| 合法独立 id（`tokenOne`） | ok | ok |

C225 第 1 条要的是「**实例与定义**不能同名」，不分定义类别 ——
一个 `region` 定义与一条物料实例同名，同样让"读 `board`"分不清是区域还是实例。
"""
from __future__ import annotations

import json
import pathlib
import subprocess
import sys
import unittest

sys.path.insert(0, "python")
ROOT = pathlib.Path(__file__).resolve().parents[3]


class TestMaterialInstanceCannotShadowAnyDefinition(unittest.TestCase):
    """物料实例 id 不得与**任何**定义同名。"""

    PROBE = r'''
import { applyMaterialInstances } from "./src/rules-v1/materialForm.ts";

// 0.2.11 才承载开局物料实例（MATERIAL_INSTANCE_VERSIONS = 0.2.9 / 0.2.11）。
const document = {
  schemaVersion: "0.2.11", semanticVersion: "0.2.11",
  packageId: "probe-material-shadow", revision: 1,
  definitions: [
    { id: "token", kind: "material", body: { materialKind: "marker" } },
    { id: "board", kind: "region" },
    { id: "dealer", kind: "player" },
  ],
  flows: [{ id: "main", states: ["open"] }],
  initialSetup: { materials: [], cards: [] },
};
const text = JSON.stringify(document, null, 2);

const codes = (outcome) => (outcome.diagnostics || [])
  .map((one) => `${one.code}@${one.path}`).join(",");
const run = (draft) => {
  const outcome = applyMaterialInstances(text, [draft]);
  return { ok: outcome.ok, codes: codes(outcome),
           sameText: (outcome.documentText ?? "") === text };
};

console.log(JSON.stringify({
  onMaterial: run({ id: "token", definitionId: "token" }),
  onRegion: run({ id: "board", definitionId: "token" }),
  onPlayer: run({ id: "dealer", definitionId: "token" }),
  legal: run({ id: "tokenOne", definitionId: "token" }),
}));
'''

    def setUp(self):
        editor = ROOT / "packages" / "editor"
        script = editor / "tmp-material-shadow.mjs"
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

    def test_material_definition_cannot_be_shadowed(self):
        """物料定义 id 不能被占用（这条修前就有）。"""
        case = self.data["onMaterial"]
        self.assertFalse(case["ok"], "物料实例不该占用物料定义 id")
        self.assertIn("material_instance_shadows_definition", case["codes"])
        self.assertTrue(case["sameText"], "拒绝时原文必须逐字不变")

    def test_region_definition_cannot_be_shadowed(self):
        """**本轮修的那一格**：`region` 定义 id 也不能被占用。

        修前这里返回 `ok: true`（判据只看物料定义），于是"读 `board`"
        到底指区域还是那条物料实例就分不清。
        """
        case = self.data["onRegion"]
        self.assertFalse(case["ok"],
                         "物料实例不该占用 region 定义 id（修前这里通过了）")
        self.assertIn("material_instance_shadows_definition", case["codes"])
        self.assertTrue(case["sameText"], "拒绝时原文必须逐字不变")

    def test_player_definition_cannot_be_shadowed(self):
        """`player` 定义 id 同样不能被占用（判据是"全部定义"）。"""
        case = self.data["onPlayer"]
        self.assertFalse(case["ok"], "物料实例不该占用 player 定义 id")
        self.assertIn("material_instance_shadows_definition", case["codes"])

    def test_independent_id_still_works(self):
        """**反向保险**：独立 id 仍然可以建实例 —— 别把正常情形卡住。"""
        case = self.data["legal"]
        self.assertTrue(case["ok"], f"合法 id 不该被拒：{case['codes']}")


if __name__ == "__main__":
    unittest.main()
