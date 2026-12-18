/** R175-73②：事件两段的纯作者表单。 */
import { test } from "node:test";
import assert from "node:assert/strict";

import {
  SEGMENTS_SCHEMA_VERSION,
  addSegmentCall,
  applyEventSegments,
  listSegmentReferences,
  moveSegmentCallDown,
  moveSegmentCallUp,
  readEventSegments,
  removeSegmentCall,
  supportsSavedSegments,
} from "../src/rules-v1/eventSegmentsForm.ts";

function doc(over: Record<string, unknown> = {}, schemaVersion = "0.2.2"): string {
  return JSON.stringify({
    schemaVersion, semanticVersion: schemaVersion,
    packageId: "seg", revision: 1,
    definitions: [
      { kind: "region", id: "table", fields: ["members", "balances", "stocks"] },
      { kind: "region", id: "pile", fields: ["members", "balances", "stocks"] },
      { kind: "material", id: "a" },
    ],
    flows: [{ id: "main", states: ["s1", "s2"] }],
    events: [{ id: "ev1", priority: 1, flowId: "main",
               binding: { state: "s1" }, control: { transition: "s2" } }],
    invocations: [
      { id: "move1", flowId: "main", eventId: "ev1",
        receiverBinding: { instanceId: "table", kind: "region" },
        methodBinding: { methodId: "Z.TRANSFER" }, parameters: [] },
      { id: "face1", flowId: "main", eventId: "ev1",
        receiverBinding: { instanceId: "pile", kind: "region" },
        methodBinding: { methodId: "Z.FACE" }, parameters: [] },
      { id: "other", flowId: "main", eventId: "ev2",
        receiverBinding: { instanceId: "table", kind: "region" },
        methodBinding: { methodId: "Z.ADJUST" }, parameters: [] },
    ],
    ...over,
  });
}

test("未配置：segments 缺失时保持未配置，不猜 invocations 排列", () => {
  const read = readEventSegments(doc(), "ev1");
  assert.equal(read.ok, true);
  assert.equal(read.configured, false);
  assert.deepEqual(read.draft, { paymentInvocationIds: [], resultInvocationIds: [] });
  assert.equal(read.flowId, "main");
  // 候选只列**同 event/flow**
  assert.deepEqual(read.candidates.map((c) => c.invocationId), ["move1", "face1"]);
});

test("未配置时不按方法过滤候选（完整作者目标不限三方法）", () => {
  const withOther = doc({
    invocations: [
      { id: "batch1", flowId: "main", eventId: "ev1",
        receiverBinding: { instanceId: "table", kind: "region" },
        methodBinding: { methodId: "Z.FLIP_BATCH" }, parameters: [] },
    ],
  });
  const read = readEventSegments(withOther, "ev1");
  assert.deepEqual(read.candidates.map((c) => c.invocationId), ["batch1"]);
});

test("已配置：保序、保重复、原字符串", () => {
  const configured = doc({
    events: [{ id: "ev1", priority: 1, flowId: "main",
               binding: { state: "s1" }, control: { transition: "s2" },
               segments: { paymentInvocationIds: ["move1", "move1"],
                           resultInvocationIds: ["face1"] } }],
  });
  const read = readEventSegments(configured, "ev1");
  assert.equal(read.ok, true);
  assert.equal(read.configured, true);
  assert.deepEqual(read.draft.paymentInvocationIds, ["move1", "move1"]);
  assert.deepEqual(read.draft.resultInvocationIds, ["face1"]);
});

test("显式 null / false / 非对象 segments 具名拒绝", () => {
  for (const bad of [null, false, "x", 3, []]) {
    const broken = doc({
      events: [{ id: "ev1", priority: 1, flowId: "main",
                 binding: { state: "s1" }, control: { transition: "s2" },
                 segments: bad }],
    });
    const read = readEventSegments(broken, "ev1");
    assert.equal(read.ok, false, `segments=${JSON.stringify(bad)}`);
    assert.ok(read.diagnostics.length > 0);
    const first = read.diagnostics[0];
    assert.ok(first);
    assert.match(first.message, /segments 不是对象|必须是字符串数组/);
  }
});

test("两段里有非字符串元素具名拒绝", () => {
  const broken = doc({
    events: [{ id: "ev1", priority: 1, flowId: "main",
               binding: { state: "s1" }, control: { transition: "s2" },
               segments: { paymentInvocationIds: ["move1", 5],
                           resultInvocationIds: [] } }],
  });
  const read = readEventSegments(broken, "ev1");
  assert.equal(read.ok, false);
  const bad = read.diagnostics[0];
  assert.ok(bad);
  assert.match(bad.message, /非字符串或空字符串/);
});

test("未知/歧义事件具名拒绝，不选首项", () => {
  const missing = readEventSegments(doc(), "nope").diagnostics[0];
  assert.ok(missing);
  assert.match(missing.message, /没有事件「nope」/);
  const twice = JSON.parse(doc());
  twice.events.push({ ...twice.events[0] });
  const read = readEventSegments(JSON.stringify(twice), "ev1");
  assert.equal(read.ok, false);
  const ambiguous = read.diagnostics[0];
  assert.ok(ambiguous);
  assert.match(ambiguous.message, /出现 2 次/);
});

test("apply：只在 0.2.2 下写，只替换那一个事件的 segments", () => {
  const state = { document: doc() };
  const result = applyEventSegments(state as never, "ev1", {
    paymentInvocationIds: ["move1"],
    resultInvocationIds: ["face1", "face1"],
  });
  assert.deepEqual(result.diagnostics, []);
  const written = JSON.parse(String((result.state as never as { document: string }).document));
  assert.equal(written.schemaVersion, "0.2.2");
  assert.deepEqual(written.events[0].segments, {
    paymentInvocationIds: ["move1"],
    resultInvocationIds: ["face1", "face1"],   // **重复保留**
  });
  // 其他内容原样
  assert.equal(written.packageId, "seg");
  assert.equal(written.invocations.length, 3);
  // **原 state 不被改动**
  assert.equal(JSON.parse(String(state.document)).events[0].segments, undefined);
});

test("apply：版本不是 0.2.2 时具名拒绝且不改 state", () => {
  const state = { document: doc({}, "0.2.1") };
  const result = applyEventSegments(state as never, "ev1", {
    paymentInvocationIds: [], resultInvocationIds: [] });
  assert.equal(result.state, state as never);
  const versionProblem = result.diagnostics[0];
  assert.ok(versionProblem);
  assert.match(versionProblem.message, /先显式升级到 0\.2\.2/);
});

test("apply：空两段可保存；非法草稿保原 state", () => {
  const state = { document: doc() };
  const empty = applyEventSegments(state as never, "ev1", {
    paymentInvocationIds: [], resultInvocationIds: [] });
  assert.deepEqual(empty.diagnostics, []);
  const written = JSON.parse(String((empty.state as never as { document: string }).document));
  assert.deepEqual(written.events[0].segments,
                   { paymentInvocationIds: [], resultInvocationIds: [] });

  const bad = applyEventSegments(state as never, "ev1", {
    paymentInvocationIds: ["ok", ""] as string[], resultInvocationIds: [] });
  assert.equal(bad.state, state as never);
  const where = bad.diagnostics[0];
  assert.ok(where);
  assert.match(where.where, /paymentInvocationIds\[1\]/);
});

test("apply：深复制（改草稿不影响已写入的文档）", () => {
  const state = { document: doc() };
  const draft = { paymentInvocationIds: ["move1"], resultInvocationIds: [] };
  const result = applyEventSegments(state as never, "ev1", draft as never);
  draft.paymentInvocationIds.push("face1");
  const written = JSON.parse(String((result.state as never as { document: string }).document));
  assert.deepEqual(written.events[0].segments.paymentInvocationIds, ["move1"]);
});

test("supportsSavedSegments 只认 0.2.2", () => {
  assert.equal(supportsSavedSegments(doc()), true);
  assert.equal(supportsSavedSegments(doc({}, "0.2.1")), false);
  assert.equal(supportsSavedSegments("{bad"), false);
  assert.equal(SEGMENTS_SCHEMA_VERSION, "0.2.2");
});

test("有序列表四操作允许重复", () => {
  let ids: string[] = [];
  ids = addSegmentCall(ids, "move1");
  ids = addSegmentCall(ids, "face1");
  ids = addSegmentCall(ids, "move1");
  assert.deepEqual(ids, ["move1", "face1", "move1"]);
  assert.deepEqual(removeSegmentCall(ids, 1), ["move1", "move1"]);
  assert.deepEqual(moveSegmentCallUp(ids, 2), ["move1", "move1", "face1"]);
  assert.deepEqual(moveSegmentCallDown(ids, 0), ["face1", "move1", "move1"]);
  assert.deepEqual(moveSegmentCallUp(ids, 0), ["move1", "face1", "move1"]);
});

test("listSegmentReferences 找出引用位置（含重复）", () => {
  const documentText = doc({
    events: [{ id: "ev1", priority: 1, flowId: "main",
               binding: { state: "s1" }, control: { transition: "s2" },
               segments: { paymentInvocationIds: ["move1"],
                           resultInvocationIds: ["move1", "face1"] } }],
  });
  const refs = listSegmentReferences(documentText, "move1");
  assert.equal(refs.length, 2);
  assert.deepEqual(refs.map((r) => `${r.eventId}/${r.segment}/${r.index}`),
                   ["ev1/payment/0", "ev1/result/0"]);
  assert.deepEqual(listSegmentReferences(documentText, "nothing"), []);
});
