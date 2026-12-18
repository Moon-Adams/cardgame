/**
 * **PLAN 320 第 2 条**：`listCopyableExits` / `applyEventConditionFromQuery`
 * 能不能按**指定集合**（`queries` / `patterns`）取图。
 *
 * 这一片原来写死 `doc.queries`，于是牌型的出口**根本复制不出来** ——
 * 而牌型恰好是本轮要接进事件条件的来源（样例 `simple` 的 `simple_true`）。
 *
 * 断言纪律（"能通过的断言不等于有效的断言"）：**两侧都核** ——
 * - 指定 `patterns` 时找得到、复制成功；
 * - 同一份文档指定 `queries`（或省略）时必须**具名拒绝且原文不变**，
 *   否则"成功"只是因为它在两个集合里都能看到，等于没验集合。
 * 另外核只改**目标事件**的 `condition.graph`，源图与事件其他字段都不动。
 */
import assert from "node:assert/strict";
import { test } from "node:test";

import {
  applyEventConditionFromQuery,
  listCopyableExits,
} from "../src/rules-v1/eventConditionForm.ts";

/**
 * 与 round315 的 `pattern-author.json` 同形：
 * 牌型 `simple`（compare 上比 `left.rank` / `right.rank`，出口 `simple_true` → leftWins，
 * 另有 else 出口 `simple_else` → rightWins），事件 `cmp`（flow main / compare → leftWins）。
 */
const documentText = () => JSON.stringify({
  schemaVersion: "0.2.5",
  semanticVersion: "0.2.5",
  packageId: "r320-fixture",
  revision: 1,
  definitions: [
    { kind: "region", id: "table", fields: ["members"] },
    { kind: "material", id: "card", fields: ["rank"] },
  ],
  flows: [{ id: "main", states: ["compare", "leftWins", "rightWins", "tie"] }],
  queries: [],
  patterns: [{
    id: "simple",
    expression: {
      basis: "committed_state",
      nodes: [
        { id: "simple_l", kind: "read", type: { type: "integer" },
          readFrom: "left", readField: "rank" },
        { id: "simple_r", kind: "read", type: { type: "integer" },
          readFrom: "right", readField: "rank" },
        { id: "simple_gt", kind: "tool", type: { type: "bool" }, tool: "gt",
          args: [
            { param: "a", from: "simple_l" },
            { param: "b", from: "simple_r" },
          ] },
      ],
      exits: [
        { id: "simple_true", flow: "main", state: "compare",
          condition: "simple_gt", target: "leftWins" },
        { id: "simple_else", flow: "main", state: "compare", isElse: true,
          condition: "simple_gt", target: "rightWins" },
      ],
    },
  }],
  events: [{
    id: "cmp",
    flowId: "main",
    binding: { state: "compare" },
    priority: 1,
    control: { transition: "leftWins" },
    segments: { paymentInvocationIds: [], resultInvocationIds: [] },
  }],
  invocations: [],
}, null, 2);

const parse = (text: string) => JSON.parse(text) as Record<string, any>;

// ---- 1. 列出口：按集合 --------------------------------------------------

test("listCopyableExits：patterns 里找得到 simple 的两个出口", () => {
  const listed = listCopyableExits(documentText(), "simple", "patterns");
  assert.equal(listed.ok, true);
  assert.deepEqual(listed.exits.map((one) => one.id), ["simple_true", "simple_else"]);
  const trueExit = listed.exits.find((one) => one.id === "simple_true")!;
  assert.equal(trueExit.isElse, false);
  assert.equal(trueExit.target, "leftWins");
  assert.equal(trueExit.condition, "simple_gt");
  assert.equal(listed.exits.find((one) => one.id === "simple_else")!.isElse, true);
});

test("listCopyableExits：同一份文档按 queries 查，「simple」不存在（不是回退成功）", () => {
  const listed = listCopyableExits(documentText(), "simple", "queries");
  assert.equal(listed.ok, false);
  assert.deepEqual(listed.exits, []);
  assert.match(listed.diagnostics[0]!.message, /没有查询「simple」/);
});

test("listCopyableExits：省略集合等于 queries（既有调用方行为不变）", () => {
  const listed = listCopyableExits(documentText(), "simple");
  assert.equal(listed.ok, false);
  assert.match(listed.diagnostics[0]!.message, /没有查询「simple」/);
});

// ---- 2. 复制：按集合 ----------------------------------------------------

test("applyEventConditionFromQuery：从 patterns 复制 simple_true 到 cmp 条件", () => {
  const before = documentText();
  const result = applyEventConditionFromQuery(
    before, "cmp", "simple", "simple_true", "patterns");
  assert.equal(result.ok, true, result.diagnostics[0]?.message);
  assert.equal(result.diagnostics.length, 0);

  const next = parse(result.document);
  const event = next.events[0];
  const graph = event.condition.graph;
  // 只保留所选出口
  assert.deepEqual(graph.exits.map((one: any) => one.id), ["simple_true"]);
  assert.equal(graph.basis, "committed_state");
  // 图元数据跟着复制（节点齐全，不是只剩出口）
  assert.deepEqual(graph.nodes.map((one: any) => one.id),
    ["simple_l", "simple_r", "simple_gt"]);

  // **只动这一个事件的条件**：其他字段原样
  assert.equal(event.id, "cmp");
  assert.equal(event.flowId, "main");
  assert.deepEqual(event.binding, { state: "compare" });
  assert.deepEqual(event.control, { transition: "leftWins" });
  assert.equal(event.priority, 1);
  assert.deepEqual(event.segments,
    { paymentInvocationIds: [], resultInvocationIds: [] });

  // **源图不变**：patterns[0] 仍是两个出口、原文逐字相同
  const sourceAfter = JSON.stringify(next.patterns[0]);
  assert.equal(sourceAfter, JSON.stringify(parse(before).patterns[0]));
  // 其他集合（这里为空）也没有被塞东西
  assert.deepEqual(next.queries, []);
});

test("applyEventConditionFromQuery：省略集合时不能复制牌型的出口，且原文逐字不变", () => {
  const before = documentText();
  const result = applyEventConditionFromQuery(before, "cmp", "simple", "simple_true");
  assert.equal(result.ok, false);
  assert.match(result.diagnostics[0]!.message, /没有查询「simple」/);
  // 失败**原样回**（不是"结构相同"，是同一个字符串）
  assert.equal(result.document, before);
});

test("applyEventConditionFromQuery：else 出口仍拒绝，原文不变", () => {
  const before = documentText();
  const result = applyEventConditionFromQuery(
    before, "cmp", "simple", "simple_else", "patterns");
  assert.equal(result.ok, false);
  assert.match(result.diagnostics[0]!.message, /else 出口/);
  assert.equal(result.document, before);
});

test("applyEventConditionFromQuery：集合里没有这个 id 就具名拒绝", () => {
  const result = applyEventConditionFromQuery(
    documentText(), "cmp", "simple_missing", "simple_true", "patterns");
  assert.equal(result.ok, false);
  assert.match(result.diagnostics[0]!.message, /没有牌型「simple_missing」/);
});

test("applyEventConditionFromQuery：同 id 出现两次时拒绝，不任选", () => {
  const doc = parse(documentText());
  doc.patterns.push(JSON.parse(JSON.stringify(doc.patterns[0])));
  const result = applyEventConditionFromQuery(
    JSON.stringify(doc, null, 2), "cmp", "simple", "simple_true", "patterns");
  assert.equal(result.ok, false);
  assert.match(result.diagnostics[0]!.message, /出现 2 次/);
});

// ---- 3. 内联快照：复制之后改源图不影响事件 ------------------------------

test("复制是内联快照：改/删源牌型后，事件条件仍是复制时那一份", () => {
  const result = applyEventConditionFromQuery(
    documentText(), "cmp", "simple", "simple_true", "patterns");
  assert.equal(result.ok, true);
  const next = parse(result.document);
  // 删掉源牌型：事件里的条件图**必须**还在（独立数据，不是引用）
  next.patterns = [];
  assert.deepEqual(next.events[0].condition.graph.exits.map((one: any) => one.id),
    ["simple_true"]);
  // 反向：改事件里的图也不影响源图（各自独立）
  const doc = parse(result.document);
  doc.events[0].condition.graph.exits[0].target = "tie";
  assert.equal(doc.patterns[0].expression.exits[0].target, "leftWins");
});
