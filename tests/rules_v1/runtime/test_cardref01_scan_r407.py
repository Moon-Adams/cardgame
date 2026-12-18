"""实测 `collectCardReferences` 的扫描面：`queries` / `patterns` / `events` 三处。

注释说它走「`queries`/`patterns` 的 `expression` 与事件的 `condition.graph`」。
如果 `patterns` 那条其实没扫，那么"牌型字典里读某字段、删掉该字段"就会**静默破坏**，
而"无引用可删"的用例照样全绿 —— 这类缺口只有**逐条构造输入**才看得见。

做法：分别把同一个读节点（`readFrom: left`、`readField: rank`）放进
`queries[].expression`、`patterns[].expression`、`events[].condition.graph`，
再看 `collectCardReferences` 是否都收到了。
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


class TestReferenceScanCoversEveryContainer(unittest.TestCase):
    """三个容器各放一个读节点，扫描结果必须都含 `left` / `rank`。"""

    PROBE = r'''
import { collectCardReferences } from "./src/rules-v1/cardForm.ts";
import { readFileSync } from "node:fs";

const base = JSON.parse(readFileSync(
  "../../reports/codex/TASK-00-15/20261128-round236/exported.json", "utf-8"));

// 一个"读 left.rank"的最小判定图
const graph = {
  basis: "committed_state",
  nodes: [
    { id: "r", kind: "read", type: { type: "integer" },
      readFrom: "left", readField: "rank" },
  ],
  exits: [],
};

const cases = {};

// ① queries[].expression
const byQuery = JSON.parse(JSON.stringify(base));
byQuery.queries = [{ id: "probeQuery", expression: JSON.parse(JSON.stringify(graph)) }];
cases.queries = collectCardReferences(JSON.stringify(byQuery, null, 2));

// ② patterns[].expression
const byPattern = JSON.parse(JSON.stringify(base));
byPattern.patterns = [{ id: "probePattern", expression: JSON.parse(JSON.stringify(graph)) }];
cases.patterns = collectCardReferences(JSON.stringify(byPattern, null, 2));

// ③ events[].condition.graph
const byEvent = JSON.parse(JSON.stringify(base));
byEvent.events = [{
  id: "probeEvent", flowId: "main",
  condition: { graph: JSON.parse(JSON.stringify(graph)) },
}];
cases.events = collectCardReferences(JSON.stringify(byEvent, null, 2));

// ④ 对照：完全不放读节点（应当收不到 rank 的读取）
const empty = JSON.parse(JSON.stringify(base));
empty.queries = [];
empty.patterns = [];
empty.events = [];
cases.none = collectCardReferences(JSON.stringify(empty, null, 2));

const summarise = (refs) => ({
  readInstances: Array.from(refs.readInstances),
  readFields: Array.from(refs.readFields),
  readPairs: refs.readPairs,
});
console.log(JSON.stringify({
  queries: summarise(cases.queries),
  patterns: summarise(cases.patterns),
  events: summarise(cases.events),
  none: summarise(cases.none),
}));
'''

    def setUp(self):
        if not SAVED.exists():
            raise unittest.SkipTest("缺原例工程")
        editor = ROOT / "packages" / "editor"
        script = editor / "tmp-scan-probe.mjs"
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

    def test_queries_expression_is_scanned(self):
        case = self.data["queries"]
        self.assertIn("left", case["readInstances"], f"{case}")
        self.assertIn("rank", case["readFields"], f"{case}")

    def test_patterns_expression_is_scanned(self):
        """**牌型字典**里的读取也必须被扫到（注释声称扫，这里实测）。"""
        case = self.data["patterns"]
        self.assertIn("left", case["readInstances"], f"{case}")
        self.assertIn("rank", case["readFields"], f"{case}")

    def test_event_condition_graph_is_scanned(self):
        case = self.data["events"]
        self.assertIn("left", case["readInstances"], f"{case}")
        self.assertIn("rank", case["readFields"], f"{case}")

    def test_absence_of_reads_yields_nothing(self):
        """**反向保险**：一处读节点都没有时，不能凭空报出 `rank` 引用。

        这条防的是"扫得太宽"——把任意元数据里的同名字段也当成引用，
        作者就会被告知改一个不存在的地方。
        """
        case = self.data["none"]
        self.assertEqual(case["readInstances"], [], f"{case}")
        self.assertEqual(case["readFields"], [], f"{case}")
        self.assertEqual(case["readPairs"], [], f"{case}")


if __name__ == "__main__":
    unittest.main()
