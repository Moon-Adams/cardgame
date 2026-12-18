"""QA-EC89-CARDREF01 · PLAN 第 3 条：「引用仍在则**指出使用位置**」。

PLAN 原文：

> 「…`collectCardReferences` 核材料模板归属、跨来源 ID 重名、
> **被摆放或读牌节点使用的实例／字段**。**引用仍在则指出使用位置**并保留工程；
> 无引用可删。」

## 这条的空缺

`applyCardAttributes` 拦删除时用的是 `.find()`：

```ts
const read = refs.readPairs.find(([from, field]) => field === name && …);
if (read !== undefined) {
  return reject(…, `属性 ${name} 仍被判定图读取（readFrom=${read[0]}，…）`);
}
```

`readPairs` / `placementPairs` 里存的是**全部**引用对，但消息只用 `[0]`。
于是**一个字段被两处引用时，作者改掉第一处、重试才被告知第二处** —— 一处一处挤。
已改成 `filter` + 全部列出 + 报"共 N 处"（实例级同样处理）。

## 探针的真实签名（我第一版写错了）

`applyCardAttributes(documentText, definitionId, fields)` ——
`fields` 是**新的完整字段列表**（`CardAttributeDraft[]`），**不是** `{remove: [...]}`。
"删字段"= 传进去的列表里少一个，`removed` 因此非空、触发引用检查。

原例 `playingCard` 的字段是 `rank` 与 `suit`；删 `rank` 就传只剩 `suit` 的列表。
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


class TestEveryUsageLocationIsNamed(unittest.TestCase):
    """拦下删除时，**所有**使用位置都要报出来。"""

    PROBE = r'''
import { applyCardAttributes } from "./src/rules-v1/cardForm.ts";
import { readFileSync } from "node:fs";

const raw = JSON.parse(readFileSync(
  "../../reports/codex/TASK-00-15/20261128-round236/exported.json", "utf-8"));

// 原例 `playingCard` 的字段是 rank / suit。删 rank = 只传 suit 的列表。
const onlySuit = [{ name: "suit", defaultValue: "4" }];

// **关键**：原例的 `left`/`right` 在 `initialSetup.cards[].values` 里都带 `rank`，
// 删字段时会**先**被「被实例覆盖值引用」那条拦下 —— 那不是本用例要验的。
// 这里把实例上的 `rank` 去掉，只留**判定图**的读取引用（`simple` 读 left.rank
// 与 right.rank，共两处）。
const base = JSON.parse(JSON.stringify(raw));
for (const card of (base.initialSetup?.cards || [])) {
  if (card.values && "rank" in card.values) delete card.values.rank;
}

// ① 单处引用（原例本身：`simple` 查询读 left.rank）
const single = applyCardAttributes(
  JSON.stringify(base, null, 2), "playingCard", onlySuit);

// ② 两处引用：复制一份查询（新 id），也读 left.rank
const two = JSON.parse(JSON.stringify(base));
const original = (two.queries || [])[0];
two.queries = [original,
               { ...JSON.parse(JSON.stringify(original)), id: "simpleCopy" }];
const twoText = JSON.stringify(two, null, 2);
const doubled = applyCardAttributes(twoText, "playingCard", onlySuit);

const message = (outcome) => (outcome.diagnostics || [])
  .map((one) => one.message).join(" | ");

console.log(JSON.stringify({
  single: { ok: single.ok, message: message(single) },
  two: { ok: doubled.ok, message: message(doubled),
         sameText: (doubled.documentText ?? "") === twoText },
}));
'''

    def setUp(self):
        if not SAVED.exists():
            raise unittest.SkipTest("缺原例工程")
        editor = ROOT / "packages" / "editor"
        script = editor / "tmp-multi-ref.mjs"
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

    def test_every_usage_is_named_not_just_the_first(self):
        """**所有**位置都要出现（原缺陷：只报 `readPairs[0]`）。

        `readPairs` 的元素是 `(readFrom, readField)` 对、**不含查询 id** ——
        所以"位置"就体现为 `readFrom=X，readField=Y` 这一串。
        原例的 `simple` 查询读 `left.rank` 与 `right.rank` 共两处；
        复制一份查询后变四处。两处都列出，才叫"指出使用位置"。
        """
        message = str(self.data["two"]["message"])
        self.assertFalse(self.data["two"]["ok"], "仍被引用时不该成功删除")
        self.assertIn("readFrom=left", message, f"漏了 left：{message}")
        self.assertIn("readFrom=right", message, f"漏了 right：{message}")
        # 原缺陷只报第一处：那时消息里只有一个 readFrom=
        self.assertGreaterEqual(
            message.count("readFrom="), 2,
            f"只报了一处（原缺陷就是这样）：{message}")

    def test_the_count_is_reported(self):
        """消息里要报**共几处** —— 作者据此知道还要改几处。

        实测：原例两处读、复制查询后四处。所以对照的处数**按实际算**，
        不写死一个数字（写死就等于把当前数据当成契约）。
        """
        single = str(self.data["single"]["message"])
        doubled = str(self.data["two"]["message"])
        self.assertIn("共 2 处", single, f"原例应报共 2 处：{single}")
        self.assertIn("共 4 处", doubled, f"复制查询后应报共 4 处：{doubled}")

    def test_rejection_leaves_the_document_untouched(self):
        """拒绝时原文**逐字不变** —— 改"列全"时这条不能丢。"""
        self.assertTrue(self.data["two"]["sameText"], "拒绝时工程原文被改动了")

    def test_single_query_case_still_reports_normally(self):
        """**反向保险**：原例（一个查询、两处读）仍然正常给出位置与处数。"""
        message = str(self.data["single"]["message"])
        self.assertFalse(self.data["single"]["ok"], "仍被引用也不该成功")
        self.assertIn("rank", message, f"消息里没有字段名：{message}")
        self.assertIn("readField=rank", message, f"消息里没有字段名位置：{message}")


if __name__ == "__main__":
    unittest.main()
