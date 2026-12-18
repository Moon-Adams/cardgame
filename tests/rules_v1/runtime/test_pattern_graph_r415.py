"""QA-EC89（后续）· 316 PATTERN-GRAPH：牌型图的**读取与写回**要按集合。

PLAN 原文：

> 「`readExpressionDraft(documentText, id, collection = "queries")`…
> `applyExpressionDraft(state, id, graph, collection = "queries")`；
> `collection` 取 `queries` 或 `patterns`，定位**显式集合**与图 ID，
> 沿既有诊断和**失败不落地**结果。**调用者省略集合仍编辑普通查询**。」

以及页面调用定位：

> 「`pageState.ts` 的 `listQueryIds`、`selectQuery` 与 `public/index.html` 的
> `submittedQuery` / `exprDraft` 身份判断均须**随所选集合取值**。」

## 交付什么

1. 三个函数都接受 `collection`，省略即 `queries`（既有调用方不变）；
2. `patterns` 的草稿能读出来、能写回**只改那一个集合**（`queries` 原样）；
3. 找不到图 ID / 文档不是 JSON → 诊断 + **原文不落地**；
4. **反向保险**：对 `patterns` 的操作**不碰** `queries`，反之亦然。

## 原例

`reports/codex/TASK-00-15/20261201-round315/pattern-author.json`
（`pages/patterns` 里 `simple_gt` 读 `left.rank > right.rank`，普通试玩得 `rightWins`；
互换两个输入应得 `leftWins`）。这里验函数侧的读/写/换。
"""
from __future__ import annotations

import json
import pathlib
import subprocess
import sys
import unittest

sys.path.insert(0, "python")
ROOT = pathlib.Path(__file__).resolve().parents[3]
PATTERN = ROOT / "reports/codex/TASK-00-15/20261201-round315/pattern-author.json"


class TestPatternCollection(unittest.TestCase):
    """`queries` / `patterns` 两套集合各自独立。"""

    PROBE = r'''
import { readExpressionDraft } from "./src/rules-v1/expressionForm.ts";
import { applyExpressionDraft, listQueryIds, open, selectQuery }
  from "./src/rules-v1/pageState.ts";
import { readFileSync } from "node:fs";

const text = readFileSync(
  "../../reports/codex/TASK-00-15/20261201-round315/pattern-author.json", "utf-8");
const document = JSON.parse(text);
const patternIds = (document.patterns || []).map((one) => one.id);
const queryIds = (document.queries || []).map((one) => one.id);
const patternId = patternIds[0];

const problems = (value) => (Array.isArray(value)
  ? value.map((one) => `${one.where}:${one.message}`).join(" | ") : null);

// ① 读 patterns 的草稿
const readPattern = readExpressionDraft(text, patternId, "patterns");
// ② 读 queries（原例 queries 为空 → 应报找不到，而不是误读 patterns）
const readQuery = readExpressionDraft(text, patternId, "queries");
// ③ 省略集合 = queries
const readDefault = readExpressionDraft(text, patternId);

// ④ 列表：两个集合分别列
const listPatterns = listQueryIds(text, "patterns");
const listQueries = listQueryIds(text);
const listQueriesExplicit = listQueryIds(text, "queries");

// ⑤ 写回 patterns：把图的第一个 read 节点的 readFrom 换成另一个实例
let applied = null;
if (readPattern && !Array.isArray(readPattern)) {
  const graph = JSON.parse(JSON.stringify(readPattern.graph));
  const readNodes = (graph.nodes || []).filter((one) => one.kind === "read");
  if (readNodes.length >= 2) {
    const [a, b] = readNodes;
    const swap = a.readFrom;
    a.readFrom = b.readFrom;
    b.readFrom = swap;
  }
  const state = open(JSON.parse(text));
  applied = applyExpressionDraft(state, patternId, graph, "patterns");
  const after = JSON.parse(applied.state.document);
  const pat = (after.patterns || []).find((one) => one.id === patternId);
  const patReads = (pat?.expression?.nodes || [])
    .filter((one) => one.kind === "read")
    .map((one) => `${one.readFrom}.${one.readField}`);
  const original = (document.patterns || []).find((one) => one.id === patternId);
  const originalReads = (original?.expression?.nodes || [])
    .filter((one) => one.kind === "read")
    .map((one) => `${one.readFrom}.${one.readField}`);
  applied = {
    ok: (applied.diagnostics || []).length === 0,
    reads: patReads,
    originalReads: originalReads,
    queryCount: (after.queries || []).length,
    patternCount: (after.patterns || []).length,
    collection: applied.state.collection,
  };
}

// ⑥ 失败不落地：找不到的图 id
const missing = applyExpressionDraft(open(JSON.parse(text)),
  "no-such-graph", { nodes: [], exits: [] }, "patterns");
const missingState = JSON.parse(missing.state.document);

// ⑦ selectQuery 按集合：选牌型图
const selected = selectQuery(open(JSON.parse(text)), patternId, "patterns");
const selectedBad = selectQuery(open(JSON.parse(text)), patternId, "queries");

console.log(JSON.stringify({
  ids: { patternIds, queryIds, patternId },
  readPattern: readPattern && !Array.isArray(readPattern)
    ? { graphNodes: (readPattern.graph.nodes || []).length,
        baseMatches: readPattern.baseDocument === text }
    : { error: problems(readPattern) },
  readQuery: Array.isArray(readQuery)
    ? { error: problems(readQuery) } : { unexpectedOk: true },
  readDefault: Array.isArray(readDefault)
    ? { error: problems(readDefault) } : { unexpectedOk: true },
  list: { listPatterns, listQueries, listQueriesExplicit },
  applied,
  missing: { diagnostics: problems(missing.diagnostics),
             sameDocument: missingState.patterns?.length
               === (document.patterns || []).length },
  selected: { queryId: selected.queryId, collection: selected.collection ?? null,
              diagnostics: (selected.diagnostics || []).length },
  selectedBad: { queryId: selectedBad.queryId,
                 diagnostics: (selectedBad.diagnostics || []).length },
}));
'''

    def setUp(self):
        if not PATTERN.exists():
            raise unittest.SkipTest("缺 pattern-author 原例工程")
        editor = ROOT / "packages" / "editor"
        script = editor / "tmp-pattern-probe.mjs"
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
                        f" stderr={(result.stderr or '')[:500]!r}")
        self.data = json.loads(output)

    # ---------- 读 ----------

    def test_pattern_draft_is_readable(self):
        """`patterns` 里的图能读出来，且 `baseDocument` 就是原文档。"""
        case = self.data["readPattern"]
        self.assertNotIn("error", case, f"读牌型草稿失败：{case.get('error')}")
        self.assertGreater(case["graphNodes"], 0, "图里应当有节点")
        self.assertTrue(case["baseMatches"], "草稿的 baseDocument 应是原文档")

    def test_default_collection_is_queries(self):
        """**省略集合仍是普通查询** —— 原例 `queries` 为空，所以要报找不到。"""
        self.assertIn("error", self.data["readDefault"],
                      "省略集合时不该读到 patterns 里")
        self.assertIn("error", self.data["readQuery"],
                      "显式 queries 也不该读到 patterns 里")

    def test_lists_are_per_collection(self):
        """`listQueryIds` 按集合列；默认只列 `queries`。"""
        listing = self.data["list"]
        self.assertEqual(listing["listQueries"], [],
                         f"原例 queries 应为空：{listing['listQueries']}")
        self.assertEqual(listing["listQueriesExplicit"], [])
        self.assertEqual(listing["listPatterns"], [self.data["ids"]["patternId"]],
                         f"patterns 应当列出来：{listing['listPatterns']}")

    # ---------- 写 ----------

    def test_applying_to_patterns_swaps_inputs_and_keeps_queries(self):
        """写回 `patterns`：两个读实例**互换**，且 `queries` 原样。"""
        case = self.data["applied"]
        self.assertIsNotNone(case, "没有拿到应用结果")
        self.assertTrue(case["ok"], "应用应当成功")
        self.assertNotEqual(case["reads"], case["originalReads"],
                            f"读节点的 readFrom 应当被互换：{case['reads']}")
        self.assertEqual(sorted(case["reads"]), sorted(case["originalReads"]),
                         "互换不该增删读节点")
        self.assertEqual(case["queryCount"], 0,
                         f"不该往 queries 里写东西：{case['queryCount']}")
        self.assertEqual(case["patternCount"], 1, "patterns 条数不该变")
        self.assertEqual(case["collection"], "patterns",
                         "应用后状态里的 collection 应是 patterns")

    def test_missing_graph_id_does_not_touch_document(self):
        """**失败不落地**：找不到图 id 时给诊断，文档不动。"""
        case = self.data["missing"]
        self.assertTrue(case["diagnostics"], "应当给出诊断")
        self.assertIn("queryId", case["diagnostics"],
                      f"诊断要定位到图 id：{case['diagnostics']}")
        self.assertTrue(case["sameDocument"], "失败时文档不该被改动")

    # ---------- 选 ----------

    def test_select_query_respects_collection(self):
        """选牌型图：按 `patterns` 能选中；按 `queries` 应报没有。"""
        good = self.data["selected"]
        bad = self.data["selectedBad"]
        self.assertEqual(good["queryId"], self.data["ids"]["patternId"],
                         "按 patterns 应当选中那张图")
        self.assertEqual(good["collection"], "patterns")
        self.assertEqual(good["diagnostics"], 0,
                         "选中牌型图不该有诊断")
        self.assertGreater(bad["diagnostics"], 0,
                           "按 queries 找同一 id 应当报没有")


if __name__ == "__main__":
    unittest.main()
