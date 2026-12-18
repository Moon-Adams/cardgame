/**
 * R173 后置 72 第 2/6 步：`/api/region-event-debug` 的**真实 HTTP** 验证。
 *
 * PLAN 72②⑥ 要求：
 * - **核真实 HTTP 而不只桥函数**（防历史字段转发遗漏）；
 * - **实际 HTTP 跨请求 open→step→status 同一局**；
 * - **重复最后命令只执行一次**；
 * - 错误方法 405、坏 JSON 400、业务诊断 200 带 `ok=false`；
 * - 跨源 `Origin` 被拒；**没有 CORS 头**。
 *
 * 用法：node tools/check_region_event_bridge.mjs [http://127.0.0.1:8123]
 */
import { readFileSync } from "node:fs";

const BASE = process.argv[2] ?? "http://127.0.0.1:8123";
const ENDPOINT = `${BASE}/api/region-event-debug`;

const problems = [];

function check(condition, message) {
  if (!condition) problems.push(message);
}

function packagePayload() {
  return {
    schemaVersion: "0.2.0", semanticVersion: "0.2.0",
    packageId: "http-demo", revision: 1,
    definitions: [
      { kind: "region", id: "table", fields: ["members", "balances", "stocks"] },
      { kind: "region", id: "pile", fields: ["members", "balances", "stocks"] },
      { kind: "material", id: "a" },
    ],
    flows: [{ id: "main", states: ["s1", "s2"] }],
    events: [{ id: "ev1", priority: 1, flowId: "main",
               binding: { state: "s1" }, control: { transition: "s2" } }],
    invocations: [
      { id: "pay1", flowId: "main", eventId: "ev1",
        receiverBinding: { instanceId: "table", kind: "region" },
        methodBinding: { methodId: "Z.ADJUST" },
        parameters: [{ kind: "balance" }, { key: "gold" }, { delta: 4 }] },
      { id: "move1", flowId: "main", eventId: "ev1",
        receiverBinding: { instanceId: "table", kind: "region" },
        methodBinding: { methodId: "Z.TRANSFER" },
        parameters: [{ members: ["a"] }, { target: { region: "pile" } }] },
    ],
  };
}

/** 明确超时：**不用超时把错关联藏掉**，而是让挂住变成可读的失败。 */
async function withTimeout(promise, ms, message) {
  let timer = null;
  try {
    return await Promise.race([
      promise,
      new Promise((resolve) => {
        timer = setTimeout(() => {
          problems.push(message);
          resolve(null);
        }, ms);
      }),
    ]);
  } finally {
    if (timer !== null) clearTimeout(timer);
  }
}

async function post(message) {
  const response = await fetch(ENDPOINT, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(message),
  });
  let body = null;
  try {
    body = await response.json();
  } catch {
    body = null;
  }
  return { status: response.status, body, headers: response.headers };
}

console.log("=== 1. open → step → status over real HTTP: same game ===");
const opened = await post({ operation: "open", payload: {
  package: packagePayload(),
  setup: { regions: [{ id: "table", members: ["a"] }, { id: "pile", members: [] }] },
  entries: [{ eventId: "ev1", paymentInvocationIds: ["pay1"],
              resultInvocationIds: ["move1"] }],
  breakpoints: [],
}});
console.log(`  open status=${opened.status} ok=${opened.body?.ok} `
  + `session=${Boolean(opened.body?.sessionId)} revision=${opened.body?.revision}`);
check(opened.status === 200, `open should be 200, got ${opened.status}`);
check(opened.body?.ok === true, `open should be ok, got ${JSON.stringify(opened.body?.error)}`);
const session = opened.body?.sessionId;
const baseRevision = opened.body?.revision;
check(typeof session === "string" && session.length > 0, "open must return a sessionId");
check(baseRevision === 0, `open should not execute, revision=${baseRevision}`);
check(opened.body?.trace === undefined, "open must not carry trace (it executes nothing)");

const stepped = await post({ operation: "step", sessionId: session, commandId: "c1" });
console.log(`  step status=${stepped.status} ok=${stepped.body?.ok} `
  + `phase=${stepped.body?.trace?.[0]?.phase} `
  + `seg=${stepped.body?.trace?.[0]?.segmentStatus} `
  + `gold=${stepped.body?.regions?.regions?.table?.balances?.gold} `
  + `where=${stepped.body?.regions?.placements?.a?.region} `
  + `flow=${stepped.body?.flowStates?.main} revision=${stepped.body?.revision}`);
check(stepped.body?.ok === true, `step should be ok, got ${JSON.stringify(stepped.body?.error)}`);
check(stepped.body?.trace?.[0]?.phase === "completed", "step phase should be completed");
check(stepped.body?.trace?.[0]?.segmentStatus === "segments_completed",
      "step segmentStatus should be segments_completed");
check(stepped.body?.regions?.regions?.table?.balances?.gold === 4,
      "payment should really land (gold=4)");
check(stepped.body?.regions?.placements?.a?.region === "pile",
      "material a should move to pile");
check(stepped.body?.flowStates?.main === "s2", "flow should advance to s2");
const afterStep = stepped.body?.revision;
check(typeof afterStep === "number" && afterStep > baseRevision,
      "revision should grow after step");

console.log("");
console.log("=== 2. repeating the last command executes once ===");
const again = await post({ operation: "step", sessionId: session, commandId: "c1" });
console.log(`  repeat ok=${again.body?.ok} revision=${again.body?.revision} `
  + `gold=${again.body?.regions?.regions?.table?.balances?.gold}`);
check(again.body?.revision === afterStep, "repeat must not grow revision");
check(again.body?.regions?.regions?.table?.balances?.gold
      === stepped.body?.regions?.regions?.table?.balances?.gold,
      "repeat must not pay twice");

const status = await post({ operation: "status", sessionId: session, commandId: "c2" });
console.log(`  status status=${status.status} ok=${status.body?.ok} `
  + `revision=${status.body?.revision} trace=${(status.body?.trace ?? []).length} `
  + `traceAll=${(status.body?.traceAll ?? []).length}`);
check(status.body?.revision === afterStep, "status must not change revision");
check((status.body?.trace ?? []).length === 0, "status must not execute anything");
check((status.body?.traceAll ?? []).length === 1, "status must show one accumulated trace");
check(status.body?.matchId === opened.body?.matchId, "same game across requests");

console.log("");
console.log("=== 2b. an early rejection must still answer and release the queue ===");
// PLAN 反例：缺 sessionId 的 step。worker 在**解析阶段**就拒，回的是**传输 id**；
// 桥若按 commandId 等，这一步会一直不答，后面合法的 status 也会被堵住。
const earlyReject = await withTimeout(
  post({ operation: "step", commandId: "missing-session-command" }), 8000,
  "early rejection never answered");
console.log(`  early reject ok=${earlyReject.body?.ok} `
  + `stage=${earlyReject.body?.stage} error=${earlyReject.body?.error}`);
check(earlyReject !== null, "an early rejection must answer instead of hanging");
check(earlyReject.body?.ok === false, "an early rejection should be ok=false");

// **后续合法请求必须还能走**
const afterReject = await withTimeout(
  post({ operation: "status", sessionId: session, commandId: "c-2b" }), 8000,
  "a legal request after an early rejection never answered");
console.log(`  status after reject ok=${afterReject.body?.ok} `
  + `revision=${afterReject.body?.revision}`);
check(afterReject.body?.ok === true,
      "a legal request after an early rejection must still work");

const unknownOp = await withTimeout(
  post({ operation: "teleport", sessionId: session, commandId: "c-2c" }), 8000,
  "unknown operation never answered");
console.log(`  unknown op ok=${unknownOp.body?.ok} stage=${unknownOp.body?.stage}`);
check(unknownOp.body?.ok === false, "unknown operation should be refused by name");
const afterUnknown = await withTimeout(
  post({ operation: "status", sessionId: session, commandId: "c-2d" }), 8000,
  "a legal request after an unknown operation never answered");
check(afterUnknown.body?.ok === true,
      "a legal request after an unknown operation must still work");

console.log("");
console.log("=== 3. wrong method / bad JSON / business diagnostics ===");
const wrongMethod = await fetch(ENDPOINT, { method: "GET" });
console.log(`  GET status=${wrongMethod.status}`);
check(wrongMethod.status === 405, `GET should be 405, got ${wrongMethod.status}`);

const badJson = await fetch(ENDPOINT, {
  method: "POST", headers: { "content-type": "application/json" },
  body: "{not json",
});
let badBody = null;
try { badBody = await badJson.json(); } catch { badBody = null; }
console.log(`  bad JSON status=${badJson.status} stage=${badBody?.stage}`);
check(badJson.status === 400, `bad JSON should be 400, got ${badJson.status}`);
check(badBody?.stage === "parse", "bad JSON should report stage=parse");

// 业务诊断：空 entries → 200 + ok:false
const business = await post({ operation: "open", payload: {
  package: packagePayload(), setup: { regions: [{ id: "table", members: ["a"] }] },
  entries: [],
}});
console.log(`  empty entries status=${business.status} ok=${business.body?.ok} `
  + `stage=${business.body?.stage}`);
check(business.status === 200, "business diagnostics must be 200");
check(business.body?.ok === false, "business diagnostics must carry ok=false");
check(business.body?.sessionId === undefined,
      "a failed open must not return a sessionId");

console.log("");
console.log("=== 4. cross-origin Origin is rejected, no CORS headers ===");
const crossOrigin = await fetch(ENDPOINT, {
  method: "POST",
  headers: { "content-type": "application/json", origin: "http://evil.example" },
  body: JSON.stringify({ operation: "status", sessionId: session, commandId: "c3" }),
});
console.log(`  cross-origin status=${crossOrigin.status}`);
check(crossOrigin.status === 403, `cross-origin should be 403, got ${crossOrigin.status}`);
const corsHeader = crossOrigin.headers.get("access-control-allow-origin");
check(corsHeader === null, `no CORS header expected, got ${corsHeader}`);
const okOrigin = await post({ operation: "status", sessionId: session, commandId: "c4" });
check(okOrigin.headers.get("access-control-allow-origin") === null,
      "same-origin response must not add CORS headers");

console.log("");
console.log("=== 5. close then old session is gone ===");
const closed = await post({ operation: "close", sessionId: session, commandId: "c5" });
console.log(`  close ok=${closed.body?.ok} closed=${closed.body?.closed}`);
check(closed.body?.ok === true, "close should be ok");
const afterClose = await post({ operation: "status", sessionId: session, commandId: "c6" });
console.log(`  status after close ok=${afterClose.body?.ok} error=${afterClose.body?.error}`);
check(afterClose.body?.ok === false, "closed session must fail");
check(String(afterClose.body?.error ?? "").includes("unknown session"),
      "closed session should be named as unknown");

if (problems.length > 0) {
  for (const problem of problems) console.log(`[FAIL] ${problem}`);
  process.exitCode = 1;
} else {
  console.log("");
  console.log("PASS: the real HTTP route keeps one game across open/step/status, "
    + "repeats never pay twice, wrong method and bad JSON are 405/400, business "
    + "diagnostics are 200 with ok=false, cross-origin is rejected and no CORS "
    + "headers appear");
}
