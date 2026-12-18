import assert from "node:assert/strict";
import test from "node:test";

import {
  planEventConditionStateRename,
} from "../src/rules-v1/eventConditionReferences.ts";
import { renameFlowStateDocument } from "../src/rules-v1/flowStateRename.ts";

// ---------------- 真实 ExpressionGraph 形状 ----------------

function boolNode(id = "pos") {
  return { id, kind: "tool", type: { type: "bool" }, tool: "ge",
           args: [{ from: "rd" },
                  { literal: { type: "integer", value: 1 } }] };
}

function readNode() {
  return { id: "rd", kind: "read", type: { type: "integer" },
           readFrom: "table", readField: "balances" };
}

function singleExitGraph(over: Record<string, unknown> = {}) {
  return {
    basis: "committed_state",
    nodes: [readNode(), boolNode()],
    exits: [{ id: "yes", condition: "pos",
              flow: "main", state: "s1", target: "s2" }],
    ...over,
  };
}

function eventWith(graph: unknown, over: Record<string, unknown> = {}) {
  return {
    id: "ev1", priority: 1, flowId: "main",
    binding: { state: "s1" }, control: { transition: "s2" },
    condition: { graph },
    ...over,
  };
}

function docWith(events: unknown[], over: Record<string, unknown> = {}) {
  return {
    schemaVersion: "0.2.2", semanticVersion: "0.2.2",
    packageId: "r77", revision: 1,
    definitions: [{ kind: "region", id: "table",
                    fields: ["members", "balances", "stocks"] },
                  { kind: "material", id: "a" }],
    flows: [{ id: "main", states: ["s1", "s2"] },
            { id: "side", states: ["s1", "s2"] }],
    queries: [],
    events,
    invocations: [],
    ...over,
  };
}

// ---------------- ① 纯 helper ----------------

test("77① 改名源状态：只改 exit.state，nodes 与 target 不变", () => {
  const event = eventWith(singleExitGraph());
  const plan = planEventConditionStateRename(event, "main", "s1", "start");
  assert.equal(plan.ok, true, JSON.stringify(plan.diagnostics));
  assert.equal(plan.changed, true);
  const graph = plan.graph as Record<string, any>;
  assert.equal(graph.exits[0].state, "start");
  assert.equal(graph.exits[0].target, "s2");
  // **节点原样**
  assert.deepEqual(graph.nodes, [readNode(), boolNode()]);
  // **入参未被改**
  assert.equal((event.condition.graph as any).exits[0].state, "s1");
});

test("77① 改名目标状态：只改 exit.target", () => {
  const plan = planEventConditionStateRename(
    eventWith(singleExitGraph()), "main", "s2", "finish");
  assert.equal(plan.ok, true, JSON.stringify(plan.diagnostics));
  assert.equal(plan.changed, true);
  const graph = plan.graph as Record<string, any>;
  assert.equal(graph.exits[0].state, "s1");
  assert.equal(graph.exits[0].target, "finish");
});

test("77① 源与目标同名（自跳转）：两个字段都更新", () => {
  const graph = singleExitGraph({
    exits: [{ id: "yes", condition: "pos",
              flow: "main", state: "s1", target: "s1" }],
  });
  const event = eventWith(graph, {
    binding: { state: "s1" }, control: { transition: "s1" },
  });
  const plan = planEventConditionStateRename(event, "main", "s1", "start");
  assert.equal(plan.ok, true, JSON.stringify(plan.diagnostics));
  const next = plan.graph as Record<string, any>;
  assert.equal(next.exits[0].state, "start");
  assert.equal(next.exits[0].target, "start");
});

test("77① 不受影响：返原图且 changed=false", () => {
  const graph = singleExitGraph();
  const plan = planEventConditionStateRename(eventWith(graph), "main", "zz", "yy");
  assert.equal(plan.ok, true);
  assert.equal(plan.changed, false);
  assert.equal(plan.graph, graph, "不受影响时应原样返回同一个对象");
});

test("77① 没有 condition 键：无需维护，不算失败", () => {
  const plan = planEventConditionStateRename(
    { id: "ev1", flowId: "main", binding: { state: "s1" },
      control: { transition: "s2" } },
    "main", "s1", "start");
  assert.equal(plan.ok, true);
  assert.equal(plan.changed, false);
});

test("77① 字符串常量不会被递归替换", () => {
  const graph = singleExitGraph({
    nodes: [
      readNode(), boolNode(),
      { id: "lit", kind: "constant", type: { type: "text" },
        literal: { type: "text", value: "s1" } },
    ],
  });
  const plan = planEventConditionStateRename(
    eventWith(graph), "main", "s1", "start");
  assert.equal(plan.ok, true, JSON.stringify(plan.diagnostics));
  const next = plan.graph as Record<string, any>;
  assert.equal(next.nodes[2].literal.value, "s1", "节点里的字符串常量必须原样");
  assert.equal(next.exits[0].state, "start");
});

// ---------------- ① 具名拒绝 ----------------

test("77① 多出口拒绝", () => {
  const graph = singleExitGraph({
    exits: [
      { id: "a", condition: "pos", flow: "main", state: "s1", target: "s2" },
      { id: "b", condition: "pos", flow: "main", state: "s1", target: "s1" },
    ],
  });
  const plan = planEventConditionStateRename(eventWith(graph), "main", "s1", "start");
  assert.equal(plan.ok, false);
  assert.match(plan.diagnostics[0]!.message, /只维护单普通出口图/);
});

test("77① else 出口拒绝", () => {
  const graph = singleExitGraph({
    exits: [{ id: "yes", condition: "pos", isElse: true,
              flow: "main", state: "s1", target: "s2" }],
  });
  const plan = planEventConditionStateRename(eventWith(graph), "main", "s1", "start");
  assert.equal(plan.ok, false);
  assert.match(plan.diagnostics[0]!.message, /else 出口/);
});

test("77① 其他 basis 拒绝", () => {
  const graph = singleExitGraph({ basis: "preview_state" });
  const plan = planEventConditionStateRename(eventWith(graph), "main", "s1", "start");
  assert.equal(plan.ok, false);
  assert.match(plan.diagnostics[0]!.message, /只维护 committed_state/);
});

test("77① 非 bool 节点拒绝", () => {
  const graph = singleExitGraph({
    exits: [{ id: "yes", condition: "rd",
              flow: "main", state: "s1", target: "s2" }],
  });
  const plan = planEventConditionStateRename(eventWith(graph), "main", "s1", "start");
  assert.equal(plan.ok, false);
  assert.match(plan.diagnostics[0]!.message, /必须是布尔节点/);
});

test("77① 出口归属与事件不一致时拒绝", () => {
  // 出口 state=s2，事件 binding=s2 —— 但改名请求说 s1，应当"不受影响"？
  // 不：出口与事件不一致才是问题。这里造失配。
  const graph = singleExitGraph();
  const event = eventWith(graph, { binding: { state: "s9" } });
  const plan = planEventConditionStateRename(event, "main", "s1", "start");
  assert.equal(plan.ok, false);
  assert.match(plan.diagnostics[0]!.message, /与事件源状态/);
});

test("77① 出口 flow 与请求流程不一致时拒绝", () => {
  const plan = planEventConditionStateRename(
    eventWith(singleExitGraph()), "side", "s1", "start");
  assert.equal(plan.ok, false);
  assert.match(plan.diagnostics[0]!.message, /不一致/);
});

// ---------------- ② 接 399 原子工作集 ----------------

test("77② 改名同时更新 binding、control 与条件图", () => {
  const before = docWith([eventWith(singleExitGraph())]);
  const after = renameFlowStateDocument(before as any, "main", "s1", "start");
  const event = (after as any).events[0];
  assert.equal(event.binding.state, "start");
  assert.equal(event.condition.graph.exits[0].state, "start");
  // **target 不在本次改名范围**
  assert.equal(event.control.transition, "s2");
  assert.equal(event.condition.graph.exits[0].target, "s2");
  // **flow.states 也改了**
  assert.deepEqual((after as any).flows[0].states, ["start", "s2"]);
});

test("77② 别的流程同名状态不动", () => {
  const before = docWith([eventWith(singleExitGraph())]);
  const after = renameFlowStateDocument(before as any, "main", "s1", "start");
  assert.deepEqual((after as any).flows[1].states, ["s1", "s2"]);
});

test("77② 一个事件图失败则整包不变（含其他引用）", () => {
  const good = eventWith(singleExitGraph());
  const bad = {
    id: "ev2", priority: 2, flowId: "main",
    binding: { state: "s1" }, control: { transition: "s2" },
    condition: { graph: { basis: "committed_state", nodes: [],
                          exits: [] } },
  };
  const before = docWith([good, bad]);
  const snapshot = JSON.stringify(before);
  assert.throws(
    () => renameFlowStateDocument(before as any, "main", "s1", "start"),
    /条件图无法随改名维护/);
  assert.equal(JSON.stringify(before), snapshot, "失败时原文档必须一字未变");
});

test("77② 跨流程共享事件仍被拒绝（不因图可维护而放宽）", () => {
  const before = docWith([eventWith(singleExitGraph())], {
    invocations: [
      { id: "inv1", flowId: "main", eventId: "ev1" },
      { id: "inv2", flowId: "side", eventId: "ev1" },
    ],
  });
  const snapshot = JSON.stringify(before);
  assert.throws(
    () => renameFlowStateDocument(before as any, "main", "s1", "start"),
    /还被其他流程的调用使用/);
  assert.equal(JSON.stringify(before), snapshot);
});

test("77② 同名无操作：返回原文且不清掉条件", () => {
  const before = docWith([eventWith(singleExitGraph())]);
  const after = renameFlowStateDocument(before as any, "main", "s1", "s1");
  const event = (after as any).events[0];
  assert.equal(event.condition.graph.exits[0].state, "s1");
  assert.equal(event.binding.state, "s1");
});

test("77② 无条件的事件照常改名（75 原行为保持）", () => {
  const before = docWith([{
    id: "ev1", priority: 1, flowId: "main",
    binding: { state: "s1" }, control: { transition: "s2" },
  }]);
  const after = renameFlowStateDocument(before as any, "main", "s1", "start");
  assert.equal((after as any).events[0].binding.state, "start");
});
