/**
 * EC-NEXT-18 18-2 测试。
 *
 * 设计要求的局部例（可参数化合并）：
 * - 删**未引用项**成功；
 * - 删**重复的一次**、保留引用（同名仍在列表）；
 * - **入口 / 越界**拒绝；
 * - **出口 / 输入 / 绑定事件**引用拒绝；
 * - 验证**其他流程、扩展字段、事件/调用/定义原样保持**。
 */
import { test } from "node:test";
import assert from "node:assert/strict";
import "./support/installDeps.ts";

import { inspectStateRemoval } from "../src/rules-v1/flowStateDeletion.ts";
import { open, removeFlowState } from "../src/rules-v1/pageState.ts";

function base(): Record<string, unknown> {
  return {
    schemaVersion: "0.2.0", semanticVersion: "0.2.0",
    packageId: "demo-state-removal", revision: 1,
    definitions: [
      { kind: "real_state", id: "b1", fields: [] },
      { kind: "real_state", id: "b2", fields: [] },
      { kind: "real_state", id: "b3", fields: [] },
    ],
    flows: [
      { id: "main", states: ["b1", "b2", "b3"], inputRounds: [] },
      { id: "other", states: ["b3", "b1"], inputRounds: [] },
    ],
    queries: [{
      id: "q1",
      expression: {
        basis: "committed_state",
        nodes: [{ id: "c1", kind: "constant", type: { type: "bool" },
                  literal: { type: "bool", value: true } }],
        exits: [{ id: "go", flow: "main", state: "b1",
                  condition: "c1", target: "b2" }],
      },
    }],
    patterns: [], events: [], invocations: [],
  };
}

function statesOf(doc: Record<string, unknown>, flowId: string): string[] {
  const flow = (doc.flows as Array<Record<string, unknown>>)
    .find((f) => f.id === flowId)!;
  return flow.states as string[];
}

test("18-2 删未引用项成功，保留顺序", () => {
  const out = inspectStateRemoval(base() as never, "main", 2);
  assert.deepEqual(out.diagnostics, []);
  assert.deepEqual(out.states, ["b1", "b2"]);
});

test("18-2 删重复的一次：同名仍在列表 → 直接允许", () => {
  const doc = base();
  (doc.flows as Array<Record<string, unknown>>)[0]!.states = ["b1", "b2", "b2", "b3"];
  const out = inspectStateRemoval(doc as never, "main", 2);
  assert.deepEqual(out.diagnostics, [], "同名仍在（下标1）应允许");
  assert.deepEqual(out.states, ["b1", "b2", "b3"]);
});

test("18-2 入口项拒绝（index 0）", () => {
  const out = inspectStateRemoval(base() as never, "main", 0);
  assert.equal(out.states, null);
  assert.ok(out.diagnostics.some((d) => d.where === "index"));
});

test("18-2 越界拒绝", () => {
  for (const bad of [9, -1, 1.5]) {
    const out = inspectStateRemoval(base() as never, "main", bad);
    assert.equal(out.states, null, `index=${bad} 应拒绝`);
  }
});

test("18-2 未知流程拒绝", () => {
  const out = inspectStateRemoval(base() as never, "nope", 1);
  assert.equal(out.states, null);
  assert.ok(out.diagnostics.some((d) => d.where === "flowId"));
});

test("18-2 出口 target 引用 → 拒绝并给来源", () => {
  // main 的 b2 被 q1 出口的 target 引用
  const doc = base();
  (doc.flows as Array<Record<string, unknown>>)[0]!.states = ["b1", "b2", "b3"];
  const out = inspectStateRemoval(doc as never, "main", 1);
  assert.equal(out.states, null, "b2 是出口 target，应拒绝");
  assert.ok(out.diagnostics[0]!.message.includes("target"), out.diagnostics[0]!.message);
  assert.ok(out.diagnostics[0]!.message.includes("q1"));
});

test("18-2 输入轮次引用 → 拒绝并给来源", () => {
  const doc = base();
  (doc.flows as Array<Record<string, unknown>>)[0]!.inputRounds = [
    { id: "r1", stateId: "b3", mode: "all", participantRefs: [] },
  ];
  const out = inspectStateRemoval(doc as never, "main", 2);
  assert.equal(out.states, null, "b3 被输入轮次引用，应拒绝");
  assert.ok(out.diagnostics[0]!.message.includes("stateId"));
});

test("18-2 绑定事件引用 → 拒绝并给来源", () => {
  const doc = base();
  doc.events = [{ id: "e1", binding: { state: "b3" }, control: {} }];
  doc.invocations = [{ id: "i1", flowId: "main", eventId: "e1" }];
  const out = inspectStateRemoval(doc as never, "main", 2);
  assert.equal(out.states, null, "b3 被事件 binding 引用，应拒绝");
  assert.ok(out.diagnostics[0]!.message.includes("binding.state"));
});

test("18-2 其他流程的同名状态不算引用", () => {
  const doc = base();
  // other 也有 b3；不该阻止 main 的 b3（在无引用前提下）
  const out = inspectStateRemoval(doc as never, "main", 2);
  assert.deepEqual(out.diagnostics, [], "other 的同名 b3 不是 main 的引用");
});

test("18-2 不改入参", () => {
  const doc = base();
  const before = JSON.stringify(doc);
  inspectStateRemoval(doc as never, "main", 2);
  assert.equal(JSON.stringify(doc), before);
});

test("18-2 removeFlowState 成功只改 document", () => {
  const state = open(base() as never);
  const out = removeFlowState(state, "main", 2);
  assert.deepEqual(out.diagnostics, []);
  const doc = JSON.parse(out.state.document) as Record<string, unknown>;
  assert.deepEqual(statesOf(doc, "main"), ["b1", "b2"]);
  // 其他流程、定义、查询原样
  assert.deepEqual(statesOf(doc, "other"), ["b3", "b1"]);
  assert.deepEqual(doc.definitions, (base().definitions as unknown[]));
  assert.deepEqual((doc.queries as Array<Record<string, unknown>>).map((q) => q.id), ["q1"]);
  // 导航不变
  assert.equal(out.state.queryId, state.queryId);
  assert.equal(out.state.exitId, state.exitId);
});

test("18-2 removeFlowState 失败返回原 state", () => {
  const state = open(base() as never);
  const out = removeFlowState(state, "main", 0);   // 入口
  assert.ok(out.diagnostics.length > 0);
  assert.equal(out.state, state);
});
