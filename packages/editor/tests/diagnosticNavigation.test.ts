/**
 * EC-NEXT-R139-44/45 测试：诊断来源与运行出口到作者对象的纯解析。
 *
 * 覆盖：四类作者对象的唯一命中 / 文档读不了不抛 / source 缺失不跳首项 /
 * 同集合重复与跨集合同名拒绝 / 非 material 定义说明尚无专用入口 /
 * fieldPath、nodePath 原样保留 / id 含点不被猜拆 / 出口按完整路径唯一匹配 /
 * patterns 与 events 只作存在性证据（不与四类互相制造歧义）/
 * 出口后缀只用显式白名单 / 运行出口的 0 处、多处与空值。
 */
import { test } from "node:test";
import assert from "node:assert/strict";

import {
  resolveDiagnosticTarget,
  resolveRunExitTarget,
} from "../src/rules-v1/diagnosticNavigation.ts";

type Loose = Record<string, unknown>;

function graph(exits: Loose[]): Loose {
  return { basis: "committed_state", nodes: [], exits };
}

function docWith(overrides: Loose = {}): string {
  return JSON.stringify({
    schemaVersion: "0.2.0",
    semanticVersion: "0.2.0",
    packageId: "p44",
    revision: 1,
    definitions: [],
    flows: [],
    queries: [],
    patterns: [],
    events: [],
    invocations: [],
    ...overrides,
  });
}

function mainGraph(): Loose {
  return graph([
    { id: "go", flow: "main", state: "s1", condition: "allow", target: "s2" },
    { id: "stop", flow: "main", state: "s2", condition: "allow", target: "s1" },
  ]);
}

// ---- 44-2：四类作者对象的唯一命中 ----

test("unique query resolves to a query target with queryId", () => {
  const text = docWith({ queries: [{ id: "iq", expression: mainGraph() }] });
  const out = resolveDiagnosticTarget(text, { definitionId: "iq" });
  assert.deepEqual(out, {
    target: { kind: "query", id: "iq", queryId: "iq", fieldPath: null, nodePath: null },
    reason: "",
  });
});

test("unique flow resolves to a flow target without queryId", () => {
  const text = docWith({ flows: [{ id: "main", states: ["s1", "s2"] }] });
  const out = resolveDiagnosticTarget(text, { definitionId: "main" });
  assert.deepEqual(out, {
    target: { kind: "flow", id: "main", fieldPath: null, nodePath: null },
    reason: "",
  });
});

test("unique invocation resolves to an invocation target", () => {
  const text = docWith({
    invocations: [{
      id: "inv1",
      receiverBinding: { instanceId: "p1" },
      methodBinding: { methodId: "draw" },
    }],
  });
  const out = resolveDiagnosticTarget(text, { definitionId: "inv1" });
  assert.equal(out.reason, "");
  assert.equal(out.target?.kind, "invocation");
  assert.equal(out.target?.id, "inv1");
});

test("unique material definition resolves to a material target", () => {
  const text = docWith({
    definitions: [
      { kind: "material", id: "cardA", fields: [] },
      { kind: "region", id: "board" },
    ],
  });
  const out = resolveDiagnosticTarget(text, { definitionId: "cardA" });
  assert.equal(out.reason, "");
  assert.deepEqual(out.target, {
    kind: "material", id: "cardA", fieldPath: null, nodePath: null,
  });
});

// ---- 文档读不了：给原因，不抛 ----

test("unparsable document is not locatable and does not throw", () => {
  for (const bad of ["{", "", "not json", "[]", "null", "42"]) {
    const out = resolveDiagnosticTarget(bad, { definitionId: "iq" });
    assert.equal(out.target, null, `文档 ${JSON.stringify(bad)} 不应定位`);
    assert.equal(typeof out.reason, "string");
    assert.ok(out.reason.length > 0);
    assert.ok(out.reason.includes("读不到作者配置"), out.reason);
  }
});

test("non-string unreadable document is not locatable", () => {
  const out = resolveDiagnosticTarget(null, { definitionId: "iq" });
  assert.equal(out.target, null);
  assert.ok(out.reason.includes("读不到作者配置"));
});

// ---- source 缺失：不跳首项 ----

test("missing source is not locatable and never falls back to the first item", () => {
  const text = docWith({
    queries: [{ id: "iq", expression: mainGraph() }],
    flows: [{ id: "main", states: ["s1", "s2"] }],
  });
  const cases: unknown[] = [null, undefined, "iq", 7, [], {}, { definitionId: "" },
    { definitionId: 5 }, { fieldPath: "expression" }];
  for (const source of cases) {
    const out = resolveDiagnosticTarget(text, source);
    assert.equal(out.target, null, `source ${JSON.stringify(source)} 不应定位`);
    assert.ok(out.reason.includes("诊断没有来源信息"), out.reason);
  }
});

test("unknown definitionId reports a reason instead of picking the first object", () => {
  const text = docWith({
    queries: [{ id: "iq", expression: mainGraph() }],
    flows: [{ id: "main", states: ["s1", "s2"] }],
  });
  const out = resolveDiagnosticTarget(text, { definitionId: "nope" });
  assert.equal(out.target, null);
  assert.ok(out.reason.includes("nope"));
});

// ---- 唯一性：同集合重复、跨集合同名 ----

test("same id twice in the same collection is not locatable", () => {
  const text = docWith({
    queries: [
      { id: "dup", expression: graph([]) },
      { id: "dup", expression: graph([]) },
    ],
  });
  const out = resolveDiagnosticTarget(text, { definitionId: "dup" });
  assert.equal(out.target, null);
  assert.ok(out.reason.includes("2 处"), out.reason);
  assert.ok(out.reason.includes("无法唯一解释"), out.reason);
});

test("same id across collections is not locatable", () => {
  const text = docWith({
    flows: [{ id: "shared", states: ["s1"] }],
    queries: [{ id: "shared", expression: graph([]) }],
  });
  const out = resolveDiagnosticTarget(text, { definitionId: "shared" });
  assert.equal(out.target, null);
  assert.ok(out.reason.includes("无法唯一解释"), out.reason);
  assert.ok(out.reason.includes("queries"), out.reason);
  assert.ok(out.reason.includes("flows"), out.reason);
});

test("a cross-collection tie with a definition is also rejected", () => {
  const text = docWith({
    definitions: [{ kind: "material", id: "x" }],
    invocations: [{ id: "x", receiverBinding: {}, methodBinding: {} }],
  });
  const out = resolveDiagnosticTarget(text, { definitionId: "x" });
  assert.equal(out.target, null);
  assert.ok(out.reason.includes("无法唯一解释"));
});

// ---- 非 material 定义：尚无专用入口 ----

test("non-material definition has no dedicated entry and keeps the source info", () => {
  const text = docWith({
    definitions: [
      { kind: "region", id: "board" },
      { kind: "event", id: "onPlay" },
      { id: "noKind" },
    ],
  });
  const region = resolveDiagnosticTarget(text, {
    definitionId: "board",
    fieldPath: "body.hostRef",
  });
  assert.equal(region.target, null);
  assert.ok(region.reason.includes("尚无专用编辑入口"), region.reason);
  assert.ok(region.reason.includes("region"), region.reason);
  assert.ok(region.reason.includes("body.hostRef"), region.reason);

  const event = resolveDiagnosticTarget(text, { definitionId: "onPlay" });
  assert.equal(event.target, null);
  assert.ok(event.reason.includes("尚无专用编辑入口"), event.reason);

  const noKind = resolveDiagnosticTarget(text, { definitionId: "noKind" });
  assert.equal(noKind.target, null);
  assert.ok(noKind.reason.includes("缺少 kind"), noKind.reason);
});

// ---- patterns / events：存在但无专用入口，且不与四类互相制造歧义 ----

test("a pattern that only exists in patterns[] has no entry and keeps the source", () => {
  const text = docWith({
    patterns: [{ id: "p1", expression: graph([]) }],
  });
  const out = resolveDiagnosticTarget(text, {
    definitionId: "p1",
    fieldPath: "expression.exit.go",
  });
  assert.equal(out.target, null);
  assert.ok(out.reason.includes("尚无专用编辑入口"), out.reason);
  assert.ok(out.reason.includes("pattern"), out.reason);
  assert.ok(out.reason.includes("p1"), out.reason);
  assert.ok(out.reason.includes("expression.exit.go"), out.reason);
});

test("an event that only exists in events[] has no entry", () => {
  const text = docWith({ events: [{ id: "onPlay" }] });
  const out = resolveDiagnosticTarget(text, { definitionId: "onPlay" });
  assert.equal(out.target, null);
  assert.ok(out.reason.includes("尚无专用编辑入口"), out.reason);
  assert.ok(out.reason.includes("event"), out.reason);
});

test("a pattern id that collides with a query is ambiguous, not a query guess", () => {
  // R140 SOURCE01：`SourceRef` **没有集合命名空间**，跨集合同名时**只能拒绝猜测**。
  // 原实现先查四类可编辑集合、0 命中才看 patterns，于是这里会选中 query；
  // 而真实错误可能来自 pattern——那正是 r140 判定的 bug。
  const text = docWith({
    queries: [{ id: "x", expression: graph([]) }],
    patterns: [{ id: "x", expression: graph([]) }],
  });
  const out = resolveDiagnosticTarget(text, { definitionId: "x" });
  assert.equal(out.target, null);
  assert.match(String(out.reason), /命中 2 处|无法唯一/);
});

test("an event id that collides with a query is also ambiguous", () => {
  // 同上：events 与四类同名同样必须拒绝，不能挑一个"能编的"。
  const text = docWith({
    queries: [{ id: "x", expression: graph([]) }],
    events: [{ id: "x" }],
  });
  const out = resolveDiagnosticTarget(text, { definitionId: "x" });
  assert.equal(out.target, null);
  assert.match(String(out.reason), /命中 2 处|无法唯一/);
});

test("the same id twice inside patterns[] is ambiguous", () => {
  const text = docWith({
    patterns: [
      { id: "dup", expression: graph([]) },
      { id: "dup", expression: graph([]) },
    ],
  });
  const out = resolveDiagnosticTarget(text, { definitionId: "dup" });
  assert.equal(out.target, null);
  assert.ok(out.reason.includes("2 处"), out.reason);
  assert.ok(out.reason.includes("无法唯一解释"), out.reason);
});

test("an id missing from every searched collection is not found", () => {
  const text = docWith({
    queries: [{ id: "iq", expression: graph([]) }],
    patterns: [{ id: "p1", expression: graph([]) }],
    events: [{ id: "onPlay" }],
  });
  const out = resolveDiagnosticTarget(text, { definitionId: "nope" });
  assert.equal(out.target, null);
  assert.ok(out.reason.includes("找不到"), out.reason);
  assert.ok(!out.reason.includes("尚无专用编辑入口"));
});

// ---- fieldPath / nodePath 原样保留 ----

test("null paths stay null and real paths are kept verbatim", () => {
  const text = docWith({
    queries: [{ id: "iq", expression: mainGraph() }],
    flows: [{ id: "main", states: ["s1", "s2"] }],
  });

  const nulls = resolveDiagnosticTarget(text, {
    definitionId: "main", fieldPath: null, nodePath: null,
  });
  assert.equal(nulls.target?.fieldPath, null);
  assert.equal(nulls.target?.nodePath, null);

  const kept = resolveDiagnosticTarget(text, {
    definitionId: "main",
    fieldPath: "inputRounds.0.id",
    nodePath: "queries.iq.expression",
  });
  assert.equal(kept.target?.fieldPath, "inputRounds.0.id");
  assert.equal(kept.target?.nodePath, "queries.iq.expression");
});

// ---- id 含点：不按点猜拆 ----

test("a query id containing dots is located exactly", () => {
  const text = docWith({
    queries: [
      { id: "a", expression: graph([]) },
      { id: "a.b", expression: graph([]) },
    ],
  });
  const out = resolveDiagnosticTarget(text, { definitionId: "a.b" });
  assert.equal(out.reason, "");
  assert.equal(out.target?.queryId, "a.b");
});

test("an exit id containing dots is matched by full path, not by splitting", () => {
  const text = docWith({
    queries: [{
      id: "q.a",
      expression: graph([
        { id: "go", flow: "main", state: "s1", condition: "c", target: "s2" },
        { id: "go.b", flow: "main", state: "s1", condition: "c", target: "s3" },
      ]),
    }],
  });

  const dotted = resolveDiagnosticTarget(text, {
    definitionId: "q.a", fieldPath: "expression.exit.go.b",
  });
  assert.equal(dotted.target?.queryId, "q.a");
  assert.equal(dotted.target?.exitId, "go.b");

  const plain = resolveDiagnosticTarget(text, {
    definitionId: "q.a", fieldPath: "expression.exit.go",
  });
  assert.equal(plain.target?.exitId, "go");
});

// ---- 出口定位：按真实 id 拼出的路径完整比较 ----

test("fieldPath with a known exit field suffix still selects the exit", () => {
  const text = docWith({ queries: [{ id: "iq", expression: mainGraph() }] });
  const out = resolveDiagnosticTarget(text, {
    definitionId: "iq",
    fieldPath: "expression.exit.go.target",
  });
  assert.equal(out.target?.exitId, "go");
});

test("nodePath selects the exit when fieldPath does not name one", () => {
  const text = docWith({ queries: [{ id: "iq", expression: mainGraph() }] });
  const out = resolveDiagnosticTarget(text, {
    definitionId: "iq",
    fieldPath: "expression",
    nodePath: "queries.iq.expression.exits.stop",
  });
  assert.equal(out.target?.exitId, "stop");
});

test("only the declared exit field suffixes select an exit", () => {
  const text = docWith({ queries: [{ id: "iq", expression: mainGraph() }] });

  // 白名单内的 FlowExit 字段：仍定位到出口
  for (const field of ["state", "target", "condition", "isElse"]) {
    const out = resolveDiagnosticTarget(text, {
      definitionId: "iq", fieldPath: `expression.exit.go.${field}`,
    });
    assert.equal(out.target?.exitId, "go", `后缀 ${field} 应定位到出口`);
  }

  // 白名单外（含 FlowExit 的其他字段与任意后缀）：不编造出口
  for (const field of ["source", "id", "flow", "whatever", ""]) {
    const out = resolveDiagnosticTarget(text, {
      definitionId: "iq", fieldPath: `expression.exit.go.${field}`,
    });
    assert.equal(out.target?.exitId, undefined, `后缀 ${field} 不应定位到出口`);
    assert.equal(out.target?.queryId, "iq", "对象本身仍应定位");
  }
});

test("an unknown exit path never invents an exitId", () => {
  const text = docWith({ queries: [{ id: "iq", expression: mainGraph() }] });
  for (const fieldPath of ["expression.exit.nope", "expression", "go", ""]) {
    const out = resolveDiagnosticTarget(text, { definitionId: "iq", fieldPath });
    assert.equal(out.reason, "");
    assert.equal(out.target?.kind, "query");
    assert.deepEqual(out.target, {
      kind: "query", id: "iq", queryId: "iq", fieldPath, nodePath: null,
    });
  }
});

test("a query without exits resolves the object but not an exit", () => {
  const text = docWith({ queries: [{ id: "iq", expression: graph([]) }] });
  const out = resolveDiagnosticTarget(text, {
    definitionId: "iq", fieldPath: "expression.exit.go",
  });
  assert.equal(out.target?.exitId, undefined);
  assert.equal(out.target?.queryId, "iq");
});

// ---- 45-2：运行出口定位 ----

test("a run exit with one exact match resolves queryId and exitId", () => {
  const text = docWith({ queries: [{ id: "iq", expression: mainGraph() }] });
  const out = resolveRunExitTarget(text, "main", "go");
  assert.deepEqual(out, {
    target: { kind: "query", id: "iq", queryId: "iq", exitId: "go" },
    reason: "",
  });
});

test("a run exit with no match is not locatable", () => {
  const text = docWith({ queries: [{ id: "iq", expression: mainGraph() }] });

  const wrongFlow = resolveRunExitTarget(text, "other", "go");
  assert.equal(wrongFlow.target, null);
  assert.ok(wrongFlow.reason.includes("没有对应的查询出口"), wrongFlow.reason);

  const wrongExit = resolveRunExitTarget(text, "main", "nope");
  assert.equal(wrongExit.target, null);

  const noQueries = resolveRunExitTarget(docWith(), "main", "go");
  assert.equal(noQueries.target, null);
});

test("patterns are not searched for run exits", () => {
  const text = docWith({
    queries: [],
    patterns: [{ id: "p1", expression: mainGraph() }],
  });
  const out = resolveRunExitTarget(text, "main", "go");
  assert.equal(out.target, null);
});

test("the same run exit in two queries is ambiguous", () => {
  const text = docWith({
    queries: [
      { id: "qa", expression: mainGraph() },
      { id: "qb", expression: mainGraph() },
    ],
  });
  const out = resolveRunExitTarget(text, "main", "go");
  assert.equal(out.target, null);
  assert.ok(out.reason.includes("同名歧义"), out.reason);
  assert.ok(out.reason.includes("2 处"), out.reason);
});

test("empty flowId or exitId is not locatable and never fabricates an exit", () => {
  const text = docWith({ queries: [{ id: "iq", expression: mainGraph() }] });
  const cases: Array<[unknown, unknown]> = [
    ["", "go"], [null, "go"], [undefined, "go"],
    ["main", ""], ["main", null], ["main", undefined],
    [7, "go"], ["main", 7],
  ];
  for (const [flow, exit] of cases) {
    const out = resolveRunExitTarget(text, flow, exit);
    assert.equal(out.target, null, `flow=${String(flow)} exit=${String(exit)}`);
    assert.ok(out.reason.includes("为空"), out.reason);
  }
});

test("an unreadable document is not locatable for run exits", () => {
  const out = resolveRunExitTarget("{", "main", "go");
  assert.equal(out.target, null);
  assert.ok(out.reason.includes("读不到作者配置"), out.reason);
});

test("a run exit inside a query without an id is not locatable", () => {
  const text = docWith({ queries: [{ expression: mainGraph() }] });
  const out = resolveRunExitTarget(text, "main", "go");
  assert.equal(out.target, null);
  assert.ok(out.reason.includes("缺少 id"), out.reason);
});
