/**
 * R84-1 端到端：0.2.1 重导入路径，走**真实 HTTP** `/api/validate-project`。
 *
 * 用 Node 的 fetch（此前 Python urllib 在本机走代理会 502）。
 */
const BASE = process.argv[2] ?? "http://127.0.0.1:8123";
const problems = [];
const note = (s) => console.log(s);

async function postPath(path, payload) {
  const response = await fetch(`${BASE}${path}`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(payload),
  });
  const text = await response.text();
  try {
    return { status: response.status, ...JSON.parse(text) };
  } catch {
    return { status: response.status, parseError: true, text: text.slice(0, 300) };
  }
}

const PKG = {
  schemaVersion: "0.2.1", semanticVersion: "0.2.1",
  packageId: "demo-consecutive-numeric", revision: 1,
  definitions: [{ kind: "real_state", id: "game", fields: ["pc"] }],
  flows: [{ id: "main", states: ["s1", "s2"] }],
  queries: [{
    id: "q1",
    expression: {
      basis: "committed_state",
      nodes: [
        { id: "values", kind: "constant",
          type: { type: "bounded_set", itemType: "integer" },
          literal: { type: "bounded_set", value: [3, 4, 5] } },
        { id: "step", kind: "constant", type: { type: "integer" },
          literal: { type: "integer", value: 1 } },
        { id: "seq", kind: "tool", type: { type: "bool" },
          tool: "consecutive_numeric",
          args: [{ param: "values", from: "values" },
                 { param: "step", from: "step" }] },
      ],
      exits: [{ id: "go", flow: "main", state: "s1",
                condition: "seq", target: "s2" }],
    },
  }],
  events: [], invocations: [],
};

note("=== R84-1 端到端（真实 HTTP /api/validate-project）===");

const r021 = await postPath("/api/validate-project", { document: PKG });
note(`  0.2.1 → status=${r021.status} valid=${r021.valid} `
  + `${JSON.stringify(r021.diagnostics ?? r021.text ?? "")}`.slice(0, 150));
if (r021.valid !== true) problems.push(`0.2.1 应可导入，实际 ${JSON.stringify(r021)}`);

// 旧 0.2.0（count 样例）仍可导入
const pkg020 = JSON.parse(JSON.stringify(PKG));
pkg020.schemaVersion = "0.2.0";
pkg020.semanticVersion = "0.2.0";
pkg020.queries[0].expression.nodes = [
  { id: "values", kind: "constant",
    type: { type: "bounded_set", itemType: "integer" },
    literal: { type: "bounded_set", value: [3, 3, 4] } },
  { id: "n", kind: "tool", type: { type: "integer" }, tool: "count",
    args: [{ param: "values", from: "values" }] },
  { id: "three", kind: "constant", type: { type: "integer" },
    literal: { type: "integer", value: 3 } },
  { id: "cmp", kind: "tool", type: { type: "bool" }, tool: "ge",
    args: [{ param: "a", from: "n" }, { param: "b", from: "three" }] },
];
pkg020.queries[0].expression.exits[0].condition = "cmp";
const r020 = await postPath("/api/validate-project", { document: pkg020 });
note(`  0.2.0 → status=${r020.status} valid=${r020.valid} `
  + `${JSON.stringify(r020.diagnostics ?? r020.text ?? "")}`.slice(0, 120));
if (r020.valid !== true) problems.push(`0.2.0 应仍可导入，实际 ${JSON.stringify(r020)}`);

// 未知版本仍拒绝
const bad = JSON.parse(JSON.stringify(PKG));
bad.schemaVersion = "9.9.9";
const rbad = await postPath("/api/validate-project", { document: bad });
note(`  9.9.9 → valid=${rbad.valid}（应 false）`);
if (rbad.valid !== false) problems.push("未知版本必须被拒绝");

// 非法包仍拒绝
const invalid = JSON.parse(JSON.stringify(PKG));
delete invalid.packageId;
const rinv = await postPath("/api/validate-project", { document: invalid });
note(`  缺 packageId → valid=${rinv.valid}（应 false）`);
if (rinv.valid !== false) problems.push("非法包必须被拒绝");

note("");
if (problems.length > 0) {
  for (const p of problems) console.log("[FAIL]", p);
  process.exitCode = 1;
} else {
  console.log("PASS: R84-1 —— 0.2.1 可重导入（valid:true）；旧 0.2.0 仍可导入；"
    + "未知版本与非法包仍拒绝");
}
