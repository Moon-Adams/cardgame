/**
 * 验证服务端 /api/validate-project（R80-1 结构校验接线）。
 *
 * 用 Node 内置 fetch（Python urllib 在本机受代理影响会超时）。
 */
const URL = process.argv[2] ?? "http://127.0.0.1:8123/api/validate-project";

async function post(document) {
  const response = await fetch(URL, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ document }),
  });
  return response.json();
}

const base = {
  schemaVersion: "0.2.0", semanticVersion: "0.2.0",
  packageId: "t", revision: 1,
  definitions: [
    { kind: "material", id: "d" },
    { kind: "region", id: "tableC", fields: ["members"],
      body: { capacities: { members: 1 } } },
  ],
  flows: [{ id: "main", states: ["s1", "s2"] }],
  queries: [], events: [], invocations: [],
};

const problems = [];

async function main() {
  const r1 = await post(base);
  console.log(`① 合法 material+region: valid=${r1.valid} 诊断=${JSON.stringify(r1.diagnostics).slice(0, 80)}`);
  if (!r1.valid) problems.push("① 合法包应通过");

  const card = JSON.parse(JSON.stringify(base));
  card.definitions = [{ kind: "card", id: "d" }];
  const r2 = await post(card);
  console.log(`② 非法 kind=card: valid=${r2.valid}`);
  console.log(`   诊断=${JSON.stringify(r2.diagnostics.slice(0, 1))}`);
  if (r2.valid) problems.push("② card 应被契约拒绝");

  const r3 = await post({ ...base, schemaVersion: "9.9.9" });
  console.log(`③ 未知版本: valid=${r3.valid} 诊断=${JSON.stringify(r3.diagnostics).slice(0, 90)}`);
  if (r3.valid) problems.push("③ 未知版本应拒绝");

  const noVersion = { ...base };
  delete noVersion.schemaVersion;
  const r4 = await post(noVersion);
  console.log(`④ 缺 schemaVersion: valid=${r4.valid}`);
  if (r4.valid) problems.push("④ 缺版本应拒绝");

  const extra = JSON.parse(JSON.stringify(base));
  extra.bogusField = 1;
  const r5 = await post(extra);
  console.log(`⑤ 顶层未知字段: valid=${r5.valid}（契约 additionalProperties=false）`);
  if (r5.valid) problems.push("⑤ 顶层未知字段应被拒绝");

  const r6 = await post([1, 2, 3]);
  console.log(`⑥ 非对象: valid=${r6.valid}`);
  if (r6.valid) problems.push("⑥ 非对象应拒绝");

  console.log();
  if (problems.length > 0) {
    for (const p of problems) console.log("[FAIL]", p);
    process.exitCode = 1;
    return;
  }
  console.log("PASS: 服务端 schema 校验按契约工作"
    + "（合法通过；card / 未知版本 / 缺版本 / 未知字段 / 非对象均拒绝）");
}

await main();
