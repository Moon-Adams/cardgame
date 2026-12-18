/**
 * EC-NEXT-R149-51 第 1 步测试：**最近成功配置的输入轮试玩请求**。
 *
 * 覆盖：只看精确旧流程的**首条**声明、不跨流程借用、无声明/状态不属于旧流程/
 * 参与者无法唯一定位均明确拒绝、**零字段参与者不造 answer**（其他参与者仍可输入）、
 * 原文解析沿现有 `trim`→空白省略→`Number` 有限则数值否则文本、**`0` 保留**、
 * 单字段自动 / 多字段按选择 / 显式无效选择定位拒绝、
 * 请求键集恰好三个、**零提交显式 `[]`**、不带 values/setup/invoke、
 * 快照原字节、source 四字段、`previousInputKey` 的 JSON 身份元组。
 */
import { test } from "node:test";
import assert from "node:assert/strict";

import {
  buildPreviousInputRun,
  previousInputKey,
  resolvePreviousInputDeclaration,
} from "../src/rules-v1/previousInputRun.ts";
import { resolvePreviousSource } from "../src/rules-v1/previousConditionRun.ts";

type Loose = Record<string, unknown>;

function snapshotDoc(overrides: Loose = {}): string {
  return JSON.stringify({
    schemaVersion: "0.2.0",
    semanticVersion: "0.2.0",
    packageId: "demo-input-old",
    revision: 1,
    definitions: [
      { id: "s1", kind: "real_state" },
      { id: "s2", kind: "real_state" },
      { id: "p1", kind: "participant", fields: ["score"] },
      { id: "p2", kind: "participant", fields: ["label", "amount"] },
    ],
    flows: [{
      id: "main", states: ["s1", "s2"],
      inputRounds: [{
        id: "ask", stateId: "s1", mode: "all", participantRefs: ["p1", "p2"],
      }],
    }],
    invocations: [],
    ...overrides,
  });
}

function record(overrides: Loose = {}): Loose {
  return {
    revision: 5,
    packageId: "demo-input-old",
    digest: "sha256-input",
    document: snapshotDoc(),
    ...overrides,
  };
}

function decl(flowId: unknown = "main", rec: Loose = {}) {
  return resolvePreviousInputDeclaration(record(rec), flowId, resolvePreviousSource);
}

function build(rawMap: Record<string, string>, choice: Record<string, string> | Map<string, string> = {},
               flowId: unknown = "main", rec: Loose = {}) {
  const listed = resolvePreviousInputDeclaration(record(rec), flowId, resolvePreviousSource);
  const map = choice instanceof Map ? choice : new Map(Object.entries(choice));
  return buildPreviousInputRun(record(rec), flowId, rawMap, map, resolvePreviousSource);
}

function keyOf(player: string, field: string): string {
  const out = decl();
  if ("error" in out) throw new Error("声明应成立");
  return previousInputKey(out.declaration, player, field);
}

// ---- 声明 ----

test("resolvePreviousInputDeclaration takes the first declaration of the exact old flow", () => {
  const out = decl();
  assert.equal("error" in out, false);
  if ("error" in out) return;
  assert.equal(out.declaration.flowId, "main");
  assert.equal(out.declaration.stateId, "s1");
  assert.equal(out.declaration.roundId, "ask");
  assert.deepEqual(out.declaration.participants.map((one) => one.player), ["p1", "p2"]);
  assert.deepEqual(out.declaration.participants.map((one) => one.fields),
    [["score"], ["label", "amount"]]);
});

test("resolvePreviousInputDeclaration uses only the FIRST round", () => {
  const doc = snapshotDoc({
    flows: [{
      id: "main", states: ["s1", "s2"],
      inputRounds: [
        { id: "first", stateId: "s1", participantRefs: ["p1"] },
        { id: "second", stateId: "s2", participantRefs: ["p2"] },
      ],
    }],
  });
  const out = decl("main", { document: doc });
  assert.equal("error" in out, false);
  if ("error" in out) return;
  assert.equal(out.declaration.roundId, "first");
  assert.deepEqual(out.declaration.participants.map((one) => one.player), ["p1"]);
});

test("resolvePreviousInputDeclaration does not borrow another flow's declaration", () => {
  const doc = snapshotDoc({
    flows: [
      { id: "main", states: ["s1", "s2"] },
      { id: "other", states: ["s1", "s2"],
        inputRounds: [{ id: "ask", stateId: "s1", participantRefs: ["p1"] }] },
    ],
  });
  const out = decl("main", { document: doc });
  assert.equal("error" in out, true, "main 没有声明，不许拿 other 的");
  if (!("error" in out)) return;
  assert.equal(out.error.where, "flowId");
});

test("R151 PREVIOUS04: an empty states list rejects the input state", () => {
  // 流程声明了 states: []，输入声明却要 s1 —— 无从归属，必须拒绝
  // （原实现 `states.length > 0 && ...` 会在这里放过）。
  const doc = snapshotDoc({
    flows: [{
      id: "main", states: [],
      inputRounds: [{ id: "ask", stateId: "s1", participantRefs: ["p1"] }],
    }],
  });
  const out = decl("main", { document: doc });
  assert.equal("error" in out, true, "空 states 不能放行");
  if (!("error" in out)) return;
  assert.equal(out.error.where, "stateId");
  assert.match(out.error.message, /没有声明任何状态/);
});

test("R151 PREVIOUS04: a missing states key rejects the input state", () => {
  // 完全没有 states 键 —— 同样不能放行
  const doc = snapshotDoc({
    flows: [{
      id: "main",
      inputRounds: [{ id: "ask", stateId: "s1", participantRefs: ["p1"] }],
    }],
  });
  const out = decl("main", { document: doc });
  assert.equal("error" in out, true, "缺 states 不能放行");
  if (!("error" in out)) return;
  assert.equal(out.error.where, "stateId");
});

test("resolvePreviousInputDeclaration rejects a state outside the old flow", () => {
  const doc = snapshotDoc({
    flows: [{
      id: "main", states: ["s2"],
      inputRounds: [{ id: "ask", stateId: "s1", participantRefs: ["p1"] }],
    }],
  });
  const out = decl("main", { document: doc });
  assert.equal("error" in out, true);
  if (!("error" in out)) return;
  assert.equal(out.error.where, "stateId");
});

test("resolvePreviousInputDeclaration rejects a missing participant definition", () => {
  const doc = snapshotDoc({
    definitions: [{ id: "s1", kind: "real_state" },
      { id: "p1", kind: "participant", fields: ["score"] }],
  });
  const out = decl("main", { document: doc });
  assert.equal("error" in out, true, "p2 没有定义");
  if (!("error" in out)) return;
  assert.equal(out.error.where, "participantRefs");
});

test("resolvePreviousInputDeclaration rejects an ambiguous participant definition", () => {
  const doc = snapshotDoc({
    definitions: [
      { id: "s1", kind: "real_state" },
      { id: "p1", kind: "participant", fields: ["score"] },
      { id: "p1", kind: "participant", fields: ["other"] },
      { id: "p2", kind: "participant", fields: ["label"] },
    ],
  });
  const out = decl("main", { document: doc });
  assert.equal("error" in out, true, "重复定义不能挑第一个");
  if (!("error" in out)) return;
  assert.match(out.error.message, /无法唯一定位/);
});

test("resolvePreviousInputDeclaration keeps a zero-field participant without inventing answer", () => {
  const doc = snapshotDoc({
    definitions: [
      { id: "s1", kind: "real_state" },
      { id: "p1", kind: "participant" },
      { id: "p2", kind: "participant", fields: ["label"] },
    ],
  });
  const out = decl("main", { document: doc });
  assert.equal("error" in out, false);
  if ("error" in out) return;
  const zero = out.declaration.participants.find((one) => one.player === "p1");
  assert.deepEqual(zero?.fields, [], "零字段就是空数组，不造 answer");
});

test("resolvePreviousInputDeclaration carries the four-field source verbatim", () => {
  const doc = JSON.stringify(JSON.parse(snapshotDoc()), null, 2);
  const out = decl("main", { document: doc, packageId: " padded ",
    digest: " padded-digest " });
  assert.equal("error" in out, false);
  if ("error" in out) return;
  assert.deepEqual(Object.keys(out.source).sort(),
    ["digest", "document", "packageId", "revision"]);
  assert.equal(out.source.packageId, " padded ");
  assert.equal(out.source.document, doc);
});

// ---- previousInputKey ----

test("previousInputKey is a JSON identity tuple", () => {
  const out = decl();
  if ("error" in out) throw new Error("声明应成立");
  const key = previousInputKey(out.declaration, "p1", "score");
  assert.deepEqual(JSON.parse(key), ["main", "s1", "p1", "score"]);
});

test("previousInputKey does not collide on separator-like names", () => {
  const out = decl();
  if ("error" in out) throw new Error("声明应成立");
  const a = previousInputKey(out.declaration, "a|b", "c");
  const b = previousInputKey(out.declaration, "a", "b|c");
  assert.notEqual(a, b, "名字里带分隔符也不能撞键");
});

// ---- 请求 ----

test("buildPreviousInputRun emits one submit step per provided participant", () => {
  const out = build({
    [keyOf("p1", "score")]: "7",
    [keyOf("p2", "label")]: "hello",
  });
  assert.equal("request" in out, true);
  if (!("request" in out)) return;
  assert.equal(out.request.flowId, "main");
  assert.deepEqual(out.request.inputSequence, [
    { flowId: "main", stateId: "s1", op: "submit", player: "p1", payload: { score: 7 } },
    { flowId: "main", stateId: "s1", op: "submit", player: "p2", payload: { label: "hello" } },
  ]);
});

test("buildPreviousInputRun keeps 0 as a numeric value", () => {
  const out = build({ [keyOf("p1", "score")]: "0" });
  assert.equal("request" in out, true);
  if (!("request" in out)) return;
  assert.deepEqual(out.request.inputSequence[0]?.payload, { score: 0 });
});

test("buildPreviousInputRun omits a blank raw as not submitted", () => {
  const out = build({ [keyOf("p1", "score")]: "   " });
  assert.equal("request" in out, true);
  if (!("request" in out)) return;
  assert.deepEqual(out.request.inputSequence, []);
});

test("buildPreviousInputRun sends an explicit empty sequence when nothing is provided", () => {
  // 零提交 = 等待，**显式 []**，不退回条件/方法
  const out = build({});
  assert.equal("request" in out, true);
  if (!("request" in out)) return;
  assert.deepEqual(out.request.inputSequence, []);
});

test("buildPreviousInputRun parses numeric-looking text as a number, else keeps text", () => {
  const out = build({
    [keyOf("p1", "score")]: " 12 ",
    [keyOf("p2", "label")]: "  hi  ",
  });
  assert.equal("request" in out, true);
  if (!("request" in out)) return;
  assert.deepEqual(out.request.inputSequence[0]?.payload, { score: 12 });
  // 文本字段沿 raw.trim 后作为文本
  assert.deepEqual(out.request.inputSequence[1]?.payload, { label: "hi" });
});

test("buildPreviousInputRun uses the first field when a multi-field choice is unset", () => {
  const out = build({ [keyOf("p2", "label")]: "x" });
  assert.equal("request" in out, true);
  if (!("request" in out)) return;
  const p2 = out.request.inputSequence.find((one) => one.player === "p2");
  assert.deepEqual(p2?.payload, { label: "x" }, "初始沿当前入口选第一项");
});

test("buildPreviousInputRun honours an explicit multi-field choice", () => {
  const out = build({ [keyOf("p2", "amount")]: "3" }, { p2: "amount" });
  assert.equal("request" in out, true);
  if (!("request" in out)) return;
  const p2 = out.request.inputSequence.find((one) => one.player === "p2");
  assert.deepEqual(p2?.payload, { amount: 3 });
});

test("buildPreviousInputRun rejects an explicit choice outside the participant fields", () => {
  const out = build({}, { p2: "ghost" });
  assert.equal("error" in out, true);
  if (!("error" in out)) return;
  assert.equal(out.error.where, "fieldChoice");
});

test("buildPreviousInputRun rejects a wrong choice for a single-field participant", () => {
  const out = build({}, { p1: "other" });
  assert.equal("error" in out, true);
  if (!("error" in out)) return;
  assert.equal(out.error.where, "fieldChoice");
});

test("buildPreviousInputRun skips a zero-field participant but keeps the others", () => {
  const doc = snapshotDoc({
    definitions: [
      { id: "s1", kind: "real_state" },
      { id: "p1", kind: "participant" },
      { id: "p2", kind: "participant", fields: ["label"] },
    ],
  });
  const out = build({ [keyOf("p2", "label")]: "ok" }, {}, "main", { document: doc });
  assert.equal("request" in out, true);
  if (!("request" in out)) return;
  assert.equal(out.request.inputSequence.length, 1, "零字段参与者跳过，不造 answer");
  assert.equal(out.request.inputSequence[0]?.player, "p2");
});

test("buildPreviousInputRun request keys are exactly package/flowId/inputSequence", () => {
  const out = build({});
  assert.equal("request" in out, true);
  if (!("request" in out)) return;
  assert.deepEqual(Object.keys(out.request).sort(),
    ["flowId", "inputSequence", "package"]);
  const req = out.request as unknown as Loose;
  for (const key of ["values", "setup", "invoke", "state", "turnValues", "pc"]) {
    assert.equal(req[key], undefined, `request 不该带 ${key}`);
  }
});

test("buildPreviousInputRun keeps the snapshot bytes", () => {
  const doc = snapshotDoc({ packageId: "keep-bytes" });
  const out = build({}, {}, "main", { document: doc });
  assert.equal("request" in out, true);
  if (!("request" in out)) return;
  assert.equal(JSON.stringify(out.request.package), doc);
});

test("buildPreviousInputRun carries the four-field source", () => {
  const out = build({});
  assert.equal("request" in out, true);
  if (!("request" in out)) return;
  assert.deepEqual(Object.keys(out.source).sort(),
    ["digest", "document", "packageId", "revision"]);
});

test("buildPreviousInputRun rejects a flow without a declaration", () => {
  const doc = snapshotDoc({ flows: [{ id: "main", states: ["s1", "s2"] }] });
  const out = build({}, {}, "main", { document: doc });
  assert.equal("error" in out, true);
  if (!("error" in out)) return;
  assert.equal(out.error.where, "flowId");
});

test("buildPreviousInputRun keeps the padded flow id as is", () => {
  const doc = snapshotDoc({
    flows: [{
      id: " main ", states: ["s1", "s2"],
      inputRounds: [{ id: "ask", stateId: "s1", participantRefs: ["p1"] }],
    }],
  });
  const out = build({}, {}, " main ", { document: doc });
  assert.equal("request" in out, true);
  if (!("request" in out)) return;
  assert.equal(out.request.flowId, " main ", "流程原字符串，不 trim");
});
