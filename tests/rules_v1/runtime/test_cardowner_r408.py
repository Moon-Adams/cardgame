"""QA-EC89-CARDREF01 · PLAN 314：卡牌作者写入的**模板归属**与**跨来源重名**。

原例：`reports/codex/TASK-00-15/20261201-round314/download.json`（0.2.5，
从编辑器导出）。定义有 `playingCard`(material, rank/suit)、`table`(region)、
`chip`(material 无字段)、`pile`(region)、`red`/`blue`(player)。

## 两处缺口（本轮修在 `cardForm.ts`）

1. **归属**：`applyCardAttributes` 拿到定义就直接写字段，**不问它是不是
   `material`**（函数体里 `kind`/`material` 各出现 0 次）。于是作者能在区域
   `table` 上写 `rank` —— 编辑界面"写成功了"，可编译器会拒这份工程。
2. **重名**：`applyCardInstances` 只有 `seenIds`（防列表内部重复），
   **没和 `definitions` 的 ID 比**。于是作者能新建 `id: "playingCard"` 的实例，
   与模板同名（C225 第 1 条要求「实例与定义不能同名」）。

## 判据依据（先读契约，不凭前提）

`identity.schema.json` 的 `definitionKind` 枚举是
`player/region/material/capability/flow/real_state/event/invocation/
query/pattern/asset/result_view` —— **`card` 不在里面**（它只在 `objectKind`）。
扫过仓库所有工程 JSON 的 `definitions[].kind`，实际只有
`material`/`region`/`player`/`real_state`，**一个 `card` 都没有**。

所以卡牌用例夹具里原来的 `kind: "card"` 是**不合契约的值**，已改成 `material`
（PLAN 写权含"已有卡牌用例"）。这不是放宽判据，是把夹具改对。
"""
from __future__ import annotations

import json
import pathlib
import subprocess
import sys
import unittest

sys.path.insert(0, "python")
ROOT = pathlib.Path(__file__).resolve().parents[3]
SAMPLE = ROOT / "reports/codex/TASK-00-15/20261201-round314/download.json"


class TestAuthorWriteOwnerAndNaming(unittest.TestCase):
    """两组正反例：归属（物料/非物料）与命名（实例/定义）。"""

    PROBE = r'''
import { applyCardAttributes, applyCardInstances }
  from "./src/rules-v1/cardForm.ts";
import { readFileSync } from "node:fs";

const raw = readFileSync(
  "../../reports/codex/TASK-00-15/20261201-round314/download.json", "utf-8");
const text = JSON.stringify(JSON.parse(raw), null, 2);
const message = (outcome) => (outcome.diagnostics || [])
  .map((one) => `${one.code}:${one.path}`).join(" | ");

// ── 归属：反例（区域 table 写 rank）与正例（material 更新 rank）
const onRegion = applyCardAttributes(text, "table",
  [{ name: "rank", defaultValue: "1" }]);
const onMaterial = applyCardAttributes(text, "playingCard",
  [{ name: "rank", defaultValue: "9" }, { name: "suit", defaultValue: "2" }]);

// ── 命名：反例（实例占用 playingCard）与正例（改名 third）
//
// 原例（0.2.5 导出）的实例用 `values`，而 `CardInstanceDraft` 按 `overrides`
// 读覆盖 —— `applyCardInstances` 是**整体替换**，所以这里把 `values` 映射过去。
const document = JSON.parse(text);
const baseInstances = (document.initialSetup.cards || []).map((one) => ({
  id: one.id,
  definitionId: one.definitionId,
  // `CardOverrideValue` 承载的是**表单值**（字符串）；工程里存的是数字，
  // 直接传数字会得到 `card_value_invalid`，这里转成字符串。
  overrides: Object.fromEntries(
    Object.entries(one.values || {}).map(([key, value]) => [key, String(value)])),
}));
const occupied = applyCardInstances(text, [
  ...baseInstances,
  { id: "playingCard", definitionId: "playingCard", overrides: {} },
]);
const renamed = applyCardInstances(text, [
  ...baseInstances,
  { id: "third", definitionId: "playingCard", overrides: {} },
]);

// ── 反例：给非物料模板建实例（chip 是 material 但无字段）
const ontoChip = applyCardInstances(text, [
  ...baseInstances,
  { id: "extra", definitionId: "chip", overrides: {} },
]);

const overridesOf = (outcome) => {
  if (!outcome.ok) return null;
  const doc = JSON.parse(outcome.documentText);
  return (doc.initialSetup?.cards || []).map((one) => one.id);
};

console.log(JSON.stringify({
  region: { ok: onRegion.ok, diagnostics: message(onRegion),
            sameText: (onRegion.documentText ?? "") === text },
  material: { ok: onMaterial.ok, diagnostics: message(onMaterial),
              // 原实例覆盖必须保留
              cards: overridesOf(onMaterial) },
  occupied: { ok: occupied.ok, diagnostics: message(occupied),
              sameText: (occupied.documentText ?? "") === text },
  renamed: { ok: renamed.ok, diagnostics: message(renamed),
             cards: overridesOf(renamed) },
  chipInstance: { ok: ontoChip.ok, diagnostics: message(ontoChip) },
}));
'''

    def setUp(self):
        if not SAMPLE.exists():
            raise unittest.SkipTest("缺 C314 原例工程")
        editor = ROOT / "packages" / "editor"
        script = editor / "tmp-owner-probe.mjs"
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

    # ---------- 归属 ----------

    def test_region_cannot_receive_card_fields(self):
        """**反例**：区域 `table` 上写 `rank` 必须被拒，且原文逐字不变。"""
        case = self.data["region"]
        self.assertFalse(case["ok"], "区域上不该能写卡牌字段")
        self.assertIn("card_owner_not_material", case["diagnostics"],
                      f"没有给出归属诊断：{case['diagnostics']}")
        self.assertIn("definitions.table", case["diagnostics"],
                      f"诊断要定位到那条定义：{case['diagnostics']}")
        self.assertTrue(case["sameText"], "拒绝时工程原文必须逐字不变")

    def test_material_can_update_fields_and_keeps_overrides(self):
        """**正例**：`playingCard` 更新 `rank` 应成功，**原实例覆盖保留**。"""
        case = self.data["material"]
        self.assertTrue(case["ok"], f"素材更新不该被拒：{case['diagnostics']}")
        self.assertEqual(case["cards"], ["left", "right"],
                         "更新字段不该增删实例")

    # ---------- 命名 ----------

    def test_instance_cannot_occupy_a_definition_id(self):
        """**反例**：实例用 `playingCard` 当 id 必须被拒，且原文逐字不变。"""
        case = self.data["occupied"]
        self.assertFalse(case["ok"], "实例不该能占用定义 id")
        self.assertIn("card_id_occupies_definition", case["diagnostics"],
                      f"没有给出重名诊断：{case['diagnostics']}")
        self.assertIn("cards[2].id", case["diagnostics"],
                      f"诊断要定位到那个实例 id：{case['diagnostics']}")
        self.assertTrue(case["sameText"], "拒绝时工程原文必须逐字不变")

    def test_renamed_instance_is_accepted(self):
        """**正例**：改名 `third` 应成功，且原有两个实例仍在。"""
        case = self.data["renamed"]
        self.assertTrue(case["ok"], f"改名后应成功：{case['diagnostics']}")
        self.assertEqual(case["cards"], ["left", "right", "third"],
                         f"实例列表不对：{case['cards']}")

    # ---------- 反向保险 ----------

    def test_material_without_declared_fields_still_rejects_instances(self):
        """`chip` 是 `material` 但**没声明牌字段** —— 给它建实例应被拒。

        这条防"只要 kind 是 material 就放行"那种粗写法：
        归属对了还不够，目标还得**声明了牌字段**（PLAN 第 2 条「确认目标是
        声明了牌字段的唯一 material」）。
        """
        case = self.data["chipInstance"]
        self.assertFalse(case["ok"],
                         "没有牌字段的 material 也不该能建卡牌实例")
        self.assertTrue(case["diagnostics"], "失败必须给诊断")


if __name__ == "__main__":
    unittest.main()
