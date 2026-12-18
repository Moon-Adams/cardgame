/**
 * EC-01 最小判定表达式与正常出口配置（TypeScript 端验收）。
 *
 * 与 Python `tests/rules_v1/model/test_expression.py` 覆盖同一组语义，确保双端一致：
 * 合法配置无诊断、阈值改动可保存、未知工具/类型不符/无来源/无目标/成环被拒。
 */

import { test } from "node:test";
import assert from "node:assert/strict";

import {
  declaredOnlyTools,
  loadToolCatalog,
  validateExpressionGraph,
  type ExpressionGraph,
} from "../src/rules-v1/expression.ts";

const BOOL = { type: "bool" } as const;
const INT = { type: "integer" } as const;

/** 公开计数 ≥ 阈值 的一条合法条件链（02 §7 的最小验收形状）。 */
function legalGraph(): ExpressionGraph {
  return {
    basis: "committed_state",
    nodes: [
      { id: "threshold", kind: "constant", type: INT, literal: { type: "integer", value: 3 } },
      { id: "counter", kind: "read", type: INT, readFrom: "match", readField: "publicCount" },
      {
        id: "atLeast",
        kind: "tool",
        type: BOOL,
        tool: "ge",
        args: [{ param: "a", from: "counter" }, { param: "b", from: "threshold" }],
      },
    ],
    exits: [{ id: "e1", flow: "main", state: "s1", condition: "atLeast", target: "s2" }],
  };
}

test("legal graph has no diagnostics", () => {
  assert.deepEqual(validateExpressionGraph(legalGraph()), []);
});

test("threshold change keeps the graph publishable", () => {
  const graph = legalGraph();
  const threshold = graph.nodes[0];
  assert.ok(threshold);
  threshold.literal = { type: "integer", value: 2 };
  assert.deepEqual(validateExpressionGraph(graph), []);
});

test("unknown tool is rejected even for a draft", () => {
  const graph: ExpressionGraph = {
    basis: "committed_state",
    nodes: [{ id: "x", kind: "tool", type: BOOL, tool: "no_such_tool" }],
  };
  assert.ok(validateExpressionGraph(graph).some((m) => m.includes("unknown tool")));
  assert.ok(validateExpressionGraph(graph, { publish: false }).some((m) => m.includes("unknown tool")));
});

test("type-incompatible constant is rejected", () => {
  const graph: ExpressionGraph = {
    basis: "committed_state",
    nodes: [{ id: "c", kind: "constant", type: BOOL, literal: { type: "integer", value: 1 } }],
  };
  assert.ok(
    validateExpressionGraph(graph).some((m) => m.includes("literal type integer != declared bool")),
  );
});

test("read without source is rejected on publish but allowed in draft", () => {
  const graph: ExpressionGraph = {
    basis: "committed_state",
    nodes: [{ id: "r", kind: "read", type: INT }],
  };
  assert.ok(validateExpressionGraph(graph).some((m) => m.includes("needs a source object")));
  assert.equal(
    validateExpressionGraph(graph, { publish: false })
      .some((m) => m.includes("needs a source object")),
    false,
  );
});

test("exit without target is rejected", () => {
  const graph: ExpressionGraph = {
    basis: "committed_state",
    nodes: [{ id: "b", kind: "constant", type: BOOL, literal: { type: "bool", value: true } }],
    exits: [{ id: "e", flow: "main", state: "s1", condition: "b", target: "" }],
  };
  assert.ok(validateExpressionGraph(graph).some((m) => m.includes("needs a target state")));
});

test("exit condition must be boolean (four-value relation cannot wire directly)", () => {
  const graph: ExpressionGraph = {
    basis: "committed_state",
    nodes: [{ id: "i", kind: "constant", type: INT, literal: { type: "integer", value: 2 } }],
    exits: [{ id: "e", flow: "main", state: "s1", condition: "i", target: "s2" }],
  };
  assert.ok(validateExpressionGraph(graph).some((m) => m.includes("must be bool")));
});

test("cycle is rejected", () => {
  const graph: ExpressionGraph = {
    basis: "committed_state",
    nodes: [
      { id: "a", kind: "tool", type: BOOL, tool: "not", args: [{ param: "value", from: "b" }] },
      { id: "b", kind: "tool", type: BOOL, tool: "not", args: [{ param: "value", from: "a" }] },
    ],
  };
  assert.ok(validateExpressionGraph(graph).some((m) => m.includes("cycle")));
});

test("declared-only tools are visible so the UI can state the real scope", () => {
  const declared = declaredOnlyTools();
  assert.ok(declared.length > 0, "catalog should distinguish unimplemented tools");
  assert.ok(declared.includes("sum"));
  assert.equal(loadToolCatalog()["ge"]?.status, "implemented");
});

test("declared tool cannot publish", () => {
  const graph: ExpressionGraph = {
    basis: "committed_state",
    nodes: [{
      id: "s", kind: "tool", type: INT, tool: "sum",
      args: [{ param: "values", literal: { type: "integer", value: 0 } }],
    }],
  };
  assert.ok(
    validateExpressionGraph(graph).some((m) => m.includes("not wired into the runtime")),
  );
});

test("boolean cannot participate in ordering comparisons", () => {
  const graph: ExpressionGraph = {
    basis: "committed_state",
    nodes: [
      { id: "a", kind: "constant", type: BOOL, literal: { type: "bool", value: true } },
      { id: "b", kind: "constant", type: BOOL, literal: { type: "bool", value: false } },
      { id: "c", kind: "tool", type: BOOL, tool: "lt",
        args: [{ param: "a", from: "a" }, { param: "b", from: "b" }] },
    ],
  };
  assert.ok(validateExpressionGraph(graph).some((m) => m.includes("needs an ordered operand")));
});

test("integer and boolean operands are distinct types", () => {
  const graph: ExpressionGraph = {
    basis: "committed_state",
    nodes: [
      { id: "a", kind: "constant", type: INT, literal: { type: "integer", value: 1 } },
      { id: "b", kind: "constant", type: BOOL, literal: { type: "bool", value: true } },
      { id: "c", kind: "tool", type: BOOL, tool: "eq",
        args: [{ param: "a", from: "a" }, { param: "b", from: "b" }] },
    ],
  };
  assert.ok(validateExpressionGraph(graph).some((m) => m.includes("differ in type")));
});

test("literal payload must match its declared type", () => {
  const graph: ExpressionGraph = {
    basis: "committed_state",
    nodes: [{ id: "a", kind: "constant", type: BOOL, literal: { type: "bool", value: 1 } }],
  };
  assert.ok(validateExpressionGraph(graph).some((m) => m.includes("payload is not a boolean")));
});

test("false, zero and empty set are valid explicit values", () => {
  const graph: ExpressionGraph = {
    basis: "committed_state",
    nodes: [
      { id: "f", kind: "constant", type: BOOL, literal: { type: "bool", value: false } },
      { id: "z", kind: "constant", type: INT, literal: { type: "integer", value: 0 } },
      { id: "e", kind: "constant", type: { type: "bounded_set" }, literal: { type: "bounded_set", value: [] } },
    ],
  };
  assert.deepEqual(validateExpressionGraph(graph), []);
});

test("integer comparison is accepted", () => {
  const graph: ExpressionGraph = {
    basis: "committed_state",
    nodes: [
      { id: "a", kind: "constant", type: INT, literal: { type: "integer", value: 1 } },
      { id: "b", kind: "constant", type: INT, literal: { type: "integer", value: 2 } },
      { id: "c", kind: "tool", type: BOOL, tool: "lt",
        args: [{ param: "a", from: "a" }, { param: "b", from: "b" }] },
    ],
  };
  assert.deepEqual(validateExpressionGraph(graph), []);
});
