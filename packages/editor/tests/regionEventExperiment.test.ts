/** R173-72③：实验草稿与请求构造（纯逻辑，不碰 DOM/网络）。 */
import { test } from "node:test";
import assert from "node:assert/strict";

import {
  SUPPORTED_METHODS,
  addCall,
  buildOpenRequest,
  buildSetup,
  draftKey,
  emptyEntry,
  listEventIds,
  listMemberIds,
  listRegionIds,
  moveCallDown,
  moveCallUp,
  removeCall,
  resolveEventCandidate,
  breakpointsFromSelection,
  changeDetails,
} from "../src/rules-v1/regionEventExperiment.ts";

function doc(over = {}) {
  return JSON.stringify({
    schemaVersion: "0.2.0", semanticVersion: "0.2.0",
    packageId: "exp", revision: 1,
    definitions: [
      { kind: "region", id: "table", fields: ["members", "balances", "stocks"] },
      { kind: "region", id: "pile", fields: ["members", "balances", "stocks"] },
      { kind: "material", id: "a" },
      { kind: "material", id: "b" },
    ],
    flows: [{ id: "main", states: ["s1", "s2"] }],
    events: [{ id: "ev1", priority: 1, flowId: "main",
               binding: { state: "s1" }, control: { transition: "s2" } }],
    invocations: [
      { id: "pay1", flowId: "main", eventId: "ev1",
        receiverBinding: { instanceId: "table", kind: "region" },
        methodBinding: { methodId: "Z.ADJUST" },
        parameters: [{ kind: "balance" }, { key: "gold" }, { delta: 3 }] },
      { id: "move1", flowId: "main", eventId: "ev1",
        receiverBinding: { instanceId: "table", kind: "region" },
        methodBinding: { methodId: "Z.TRANSFER" },
        parameters: [{ members: ["a"] }, { target: { region: "pile" } }] },
      { id: "face1", flowId: "main", eventId: "ev1",
        receiverBinding: { instanceId: "pile", kind: "region" },
        methodBinding: { methodId: "Z.FACE" },
        parameters: [{ member: "a" }, { facing: "face_down" }] },
      // 不属于本事件 / 方法不支持 —— 都不应出现在候选里
      { id: "other1", flowId: "main", eventId: "ev2",
        receiverBinding: { instanceId: "table", kind: "region" },
        methodBinding: { methodId: "Z.ADJUST" }, parameters: [] },
      { id: "batch1", flowId: "main", eventId: "ev1",
        receiverBinding: { instanceId: "table", kind: "region" },
        methodBinding: { methodId: "Z.FLIP_BATCH" }, parameters: [] },
    ],
    ...over,
  });
}

test("候选：只列同 event/flow 且方法受支持的调用", () => {
  const result = resolveEventCandidate(doc(), "ev1");
  assert.equal(result.ok, true);
  const candidate = result.candidate;
  assert.ok(candidate);
  assert.equal(candidate.flowId, "main");
  assert.equal(candidate.sourceState, "s1");
  assert.equal(candidate.targetState, "s2");
  const ids = candidate.calls.map((call) => call.invocationId);
  // R187-80③：`Z.FLIP_BATCH` 进支持集合后，夹具里的 `batch1` 应被接纳
  assert.deepEqual(ids, ["pay1", "move1", "face1", "batch1"]);
  for (const call of candidate.calls) {
    assert.ok(SUPPORTED_METHODS.includes(call.methodId));
  }
  // 接收者来自编译绑定的原值
  const thirdCall = candidate.calls[2];
  assert.ok(thirdCall);
  assert.equal(thirdCall.receiverId, "pile");
});

test("未知事件：具名拒绝并保留原文，不选首项", () => {
  const result = resolveEventCandidate(doc(), "nope");
  assert.equal(result.ok, false);
  assert.ok(result.error);
  assert.match(result.error, /没有事件「nope」/);
  // 原文保留在消息里
  assert.match(result.error, /ev1/);
});

test("歧义事件：同 id 出现两次 → 具名拒绝", () => {
  const twice = JSON.parse(doc());
  twice.events.push({ ...twice.events[0] });
  const result = resolveEventCandidate(JSON.stringify(twice), "ev1");
  assert.equal(result.ok, false);
  assert.ok(result.error);
  assert.match(result.error, /出现 2 次/);
});

test("id 不做 trim：带空格的事件名按原样判为不存在", () => {
  const result = resolveEventCandidate(doc(), " ev1 ");
  assert.equal(result.ok, false);
  assert.ok(result.error);
  assert.match(result.error, /没有事件「 ev1 」/);
});

test("缺末尾跳转 → 具名拒绝", () => {
  const noTransition = JSON.parse(doc());
  noTransition.events[0].control = {};
  const result = resolveEventCandidate(JSON.stringify(noTransition), "ev1");
  assert.equal(result.ok, false);
  assert.ok(result.error);
  assert.match(result.error, /末尾跳转/);
});

test("目标状态不在流程里 → 具名拒绝", () => {
  const bad = JSON.parse(doc());
  bad.events[0].control = { transition: "nowhere" };
  const result = resolveEventCandidate(JSON.stringify(bad), "ev1");
  assert.equal(result.ok, false);
  assert.ok(result.error);
  assert.match(result.error, /不在流程「main」的状态里/);
});

test("没有事件 / 非法 JSON 都明确拒绝", () => {
  assert.equal(resolveEventCandidate(doc({ events: [] }), "ev1").ok, false);
  assert.equal(resolveEventCandidate("{not json", "ev1").ok, false);
});

test("列表助手只读文档定义", () => {
  assert.deepEqual(listEventIds(doc()), ["ev1"]);
  assert.deepEqual(listRegionIds(doc()), ["table", "pile"]);
  assert.deepEqual(listMemberIds(doc()), ["a", "b"]);
  assert.deepEqual(listEventIds("{bad"), []);
});

test("有序列表：添加允许重复，删除/上移/下移按位置", () => {
  const first = { invocationId: "move1", methodId: "Z.TRANSFER", receiverId: "table" };
  const second = { invocationId: "face1", methodId: "Z.FACE", receiverId: "pile" };
  let segment: Array<{ invocationId: string; methodId: string; receiverId: string }> = [];
  segment = addCall(segment, first);
  segment = addCall(segment, second);
  // **允许同一调用出现两次**
  segment = addCall(segment, first);
  assert.deepEqual(segment.map((c) => c.invocationId), ["move1", "face1", "move1"]);

  assert.deepEqual(removeCall(segment, 1).map((c) => c.invocationId),
                   ["move1", "move1"]);
  assert.deepEqual(moveCallUp(segment, 2).map((c) => c.invocationId),
                   ["move1", "move1", "face1"]);
  assert.deepEqual(moveCallDown(segment, 0).map((c) => c.invocationId),
                   ["face1", "move1", "move1"]);
  // 越界不动
  assert.deepEqual(moveCallUp(segment, 0).map((c) => c.invocationId),
                   ["move1", "face1", "move1"]);
  assert.deepEqual(moveCallDown(segment, 2).map((c) => c.invocationId),
                   ["move1", "face1", "move1"]);
});

test("空段合法；setup 按选择生成现有形状", () => {
  const entry = emptyEntry("ev1");
  assert.deepEqual(entry.payment, []);
  assert.deepEqual(entry.result, []);
  const setup = buildSetup([
    { regionId: "table", memberIds: ["a", "b"] },
    { regionId: "pile", memberIds: [] },
    { regionId: "", memberIds: ["ignored"] },   // 空区域被跳过
  ]);
  assert.deepEqual(setup, {
    regions: [{ id: "table", members: ["a", "b"] },
              { id: "pile", members: [] }],
  });
});

test("open 请求：段内次序原样、重复保留", () => {
  const call = { invocationId: "move1", methodId: "Z.TRANSFER", receiverId: "table" };
  const face = { invocationId: "face1", methodId: "Z.FACE", receiverId: "pile" };
  const request = buildOpenRequest({
    packagePayload: JSON.parse(doc()),
    selections: [{ regionId: "table", memberIds: ["a"] }],
    entries: [{ eventId: "ev1", payment: [], result: [call, face, call] }],
    breakpoints: ["ev1"],
  });
  const onlyEntry = request.entries[0];
  assert.ok(onlyEntry);
  assert.deepEqual(onlyEntry.resultInvocationIds,
                   ["move1", "face1", "move1"]);
  assert.deepEqual(onlyEntry.paymentInvocationIds, []);
  assert.deepEqual(request.breakpoints, ["ev1"]);
  assert.deepEqual(request.setup, { regions: [{ id: "table", members: ["a"] }] });
});

test("draftKey 对次序敏感、对重复敏感", () => {
  const call = { invocationId: "move1", methodId: "Z.TRANSFER", receiverId: "table" };
  const face = { invocationId: "face1", methodId: "Z.FACE", receiverId: "pile" };
  const base = {
    selections: [{ regionId: "table", memberIds: ["a"] }],
    breakpoints: [],
  };
  const one = draftKey({ ...base, entries: [{ eventId: "ev1", payment: [], result: [call, face] }] });
  const swapped = draftKey({ ...base, entries: [{ eventId: "ev1", payment: [], result: [face, call] }] });
  const doubled = draftKey({ ...base, entries: [{ eventId: "ev1", payment: [], result: [call, face, call] }] });
  assert.notEqual(one, swapped);      // 次序有意义
  assert.notEqual(one, doubled);      // 重复有意义
  assert.equal(one, draftKey({ ...base, entries: [{ eventId: "ev1", payment: [], result: [call, face] }] }));
});


test("R175-BREAKPOINT01：执行输入 key 不含断点", () => {
  const call = { invocationId: "move1", methodId: "Z.TRANSFER", receiverId: "table" };
  const base = {
    selections: [{ regionId: "table", memberIds: ["a"] }],
    entries: [{ eventId: "ev1", payment: [], result: [call] }],
  };
  const without = draftKey({ ...base });
  const withOne = draftKey({ ...base, breakpoints: ["ev1"] });
  const withTwo = draftKey({ ...base, breakpoints: ["ev1", "ev2"] });
  // **断点变化不改变执行输入 key**：否则应用断点会被判成"输入已改动"而不发请求
  assert.equal(without, withOne);
  assert.equal(without, withTwo);
  // 但事项次序仍然影响 key
  assert.notEqual(without, draftKey({
    ...base,
    entries: [{ eventId: "ev1", payment: [], result: [call, call] }],
  }));
});

test("R175-BREAKPOINT01：断点选择保留精确身份，空选表示清除", () => {
  // **不 trim、不去重**：`ev 1` 与 `ev,1` 是不同身份
  assert.deepEqual(breakpointsFromSelection(["ev 1", "ev,1"]), ["ev 1", "ev,1"]);
  assert.deepEqual(breakpointsFromSelection(["a", "a"]), ["a", "a"]);
  // **显式空选 = 清除**
  assert.deepEqual(breakpointsFromSelection([]), []);
  // 非字符串被挡掉
  assert.deepEqual(breakpointsFromSelection(["ok", undefined as never, ""]), ["ok"]);
});

test("R175-DETAIL01：变化详情搬运真实 before/after，区分不存在与空值", () => {
  const comparison = {
    available: true,
    entries: [
      { group: "placements", key: "a", beforePresent: true, afterPresent: true,
        before: { region: "table", facing: "face_up" },
        after: { region: "pile", facing: "face_down" } },
      { group: "regions", key: "table", beforePresent: true, afterPresent: true,
        before: { members: ["a"] }, after: { members: [] } },
      { group: "regions", key: "pile", beforePresent: false, afterPresent: true,
        before: null, after: { members: ["a"] } },
    ],
  };
  const details = changeDetails(comparison);
  assert.equal(details.length, 3);
  const [moved, emptied, appeared] = details;
  assert.ok(moved && emptied && appeared);
  // **真实移动与朝向**
  assert.deepEqual(moved.before, { region: "table", facing: "face_up" });
  assert.deepEqual(moved.after, { region: "pile", facing: "face_down" });
  // **空值**（成员清空）仍然是"存在"
  assert.equal(emptied.beforePresent, true);
  assert.deepEqual(emptied.after, { members: [] });
  // **不存在**与空值分开
  assert.equal(appeared.beforePresent, false);
  assert.equal(appeared.before, null);
  assert.deepEqual(appeared.after, { members: ["a"] });
});

test("R175-DETAIL01：不可用或空输入时返回空详情，不造变化", () => {
  assert.deepEqual(changeDetails({ available: false }), []);
  assert.deepEqual(changeDetails({}), []);
  assert.deepEqual(changeDetails({ available: true, entries: [] }), []);
});
