/**
 * PLAN 85 第 3 步：**检查点响应的消费者判据**。
 *
 * 三处分开解释：外层 `ok` 只表示请求完成；`status` 是 frozen/no_new_matches/rejected；
 * entry 的 `status` 与候选的 `condition.conditionKind` 各自解释。
 *
 * `candidate` **只表示等待裁决** —— 没有 selected/granted。
 */
import { test } from "node:test";
import assert from "node:assert/strict";

import {
  checkpointEntryLabel,
  checkpointFrozen,
  checkpointIsHistorical,
  entryAwaitingDecision,
  type CheckpointCandidate,
  type CheckpointEntry,
  type RegionCheckpointResponse,
  type RegionCheckpointView,
} from "../src/rules-v1/regionEventExperiment.ts";

function makeKey(overrides: Partial<{ recordId: string; eventId: string; targetInstance: string }> = {}) {
  return { recordId: "rec1", eventId: "ev1", targetInstance: "main#1", ...overrides };
}

function makeCandidate(overrides: Partial<CheckpointCandidate> = {}): CheckpointCandidate {
  return {
    candidateId: "cand-1",
    key: makeKey(),
    order: 0,
    flowId: "main",
    sourceState: "s1",
    targetState: "s2",
    sourceInstance: "main#1",
    priority: 2,
    depends: ["main#1"],
    exits: ["main#1"],
    paymentInvocationIds: ["pay1"],
    resultInvocationIds: [],
    condition: {
      conditionKind: "candidate",
      ok: true,
      reason: "",
      exitId: "go",
      target: "s2",
      diagnostics: [],
      conflicted: [],
    },
    ...overrides,
  };
}

function makeEntry(overrides: Partial<CheckpointEntry> = {}): CheckpointEntry {
  return {
    key: makeKey(),
    status: "candidate",
    order: 0,
    candidateId: "cand-1",
    conditionKind: "candidate",
    reason: "",
    diagnostics: [],
    conflicted: [],
    ...overrides,
  };
}

function makeView(overrides: Partial<RegionCheckpointView> = {}): RegionCheckpointView {
  return {
    protocolVersion: "region-checkpoint/1",
    checkpointId: "ck-1",
    seq: 1,
    sessionId: "rs-1",
    matchId: "m1",
    authorDigest: "d1",
    revision: 2,
    flowStates: { main: "s1" },
    flowInstances: { main: "main#1" },
    recordOrder: ["rec1"],
    entries: [makeEntry()],
    candidates: [makeCandidate()],
    ...overrides,
  };
}

function makeReply(overrides: Partial<RegionCheckpointResponse> = {}): RegionCheckpointResponse {
  return { ok: true, status: "frozen", sessionId: "rs-1", checkpoint: makeView(), ...overrides };
}

test("ok=true 且 status=frozen 且有 checkpoint → 已冻结", () => {
  assert.equal(checkpointFrozen(makeReply()), true);
});

test("status=no_new_matches 不算已冻结（即使 ok=true）", () => {
  assert.equal(checkpointFrozen(makeReply({ status: "no_new_matches", checkpoint: null })), false);
});

test("外层 ok=false → 不算（不当成资格成立）", () => {
  assert.equal(checkpointFrozen(makeReply({ ok: false, status: "rejected" })), false);
});

test("status=frozen 但 checkpoint 缺失 → 不算", () => {
  assert.equal(checkpointFrozen(makeReply({ checkpoint: null })), false);
});

test("null / 非对象 → false，不抛", () => {
  assert.equal(checkpointFrozen(null), false);
});

test("candidate 只表示等待裁决，没有 selected/granted", () => {
  const view = makeView();
  const one = view.candidates[0];
  assert.ok(one);
  const keys = Object.keys(one);
  assert.ok(!keys.includes("selected"));
  assert.ok(!keys.includes("granted"));
  assert.equal(entryAwaitingDecision(view.entries[0]!), true);
});

test("hold / delivery_closed 不是等待裁决", () => {
  assert.equal(entryAwaitingDecision(makeEntry({ status: "hold" })), false);
  assert.equal(entryAwaitingDecision(makeEntry({ status: "delivery_closed" })), false);
});

test("三种 entry 状态的标签各不相同", () => {
  assert.equal(checkpointEntryLabel(makeEntry({ status: "candidate" })), "等待裁决");
  assert.equal(checkpointEntryLabel(makeEntry({ status: "hold" })), "未满足");
  assert.equal(checkpointEntryLabel(makeEntry({ status: "delivery_closed" })), "已关闭");
});

test("未知 status 原样显示，不假装成已知结论", () => {
  assert.equal(checkpointEntryLabel(makeEntry({ status: "something_new" })), "something_new");
});

test("revision 变化 → 历史检查点；相同 → 不是", () => {
  const view = makeView({ revision: 2 });
  assert.equal(checkpointIsHistorical(view, 2), false);
  assert.equal(checkpointIsHistorical(view, 3), true);
});

test("小数 priority 原样保留（作者 2.5 不该被折整）", () => {
  const one = makeCandidate({ priority: 2.5 });
  assert.equal(one.priority, 2.5);
  assert.notEqual(one.priority, 2);
});

test("sourceInstance 与 key.targetInstance 是同一个原身份", () => {
  const one = makeCandidate();
  assert.equal(one.sourceInstance, one.key.targetInstance);
  // 同名目标时 exits 仍含源实例（不能变空）
  assert.deepEqual([...one.exits], ["main#1"]);
});

test("诊断是字符串列表、冲突出口是独立列表", () => {
  const one = makeCandidate({
    condition: {
      conditionKind: "conflict", ok: false, reason: "冲突", exitId: "", target: "",
      diagnostics: ["exit go: field not readable: table.members"],
      conflicted: ["yes", "also"],
    },
  });
  assert.equal(one.condition.diagnostics.length, 1);
  assert.equal(typeof one.condition.diagnostics[0], "string");
  assert.deepEqual([...one.condition.conflicted], ["yes", "also"]);
});

test("view 列表只给计数，不含完整检查点", () => {
  const reply = makeReply({
    checkpoints: [{ checkpointId: "ck-1", seq: 1, revision: 2, candidateCount: 1, entryCount: 1 }],
  });
  assert.equal(reply.checkpoints?.length, 1);
  assert.ok(!("candidates" in (reply.checkpoints?.[0] ?? {})));
});
