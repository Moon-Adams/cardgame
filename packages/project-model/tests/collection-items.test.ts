/** R27-01：TS 与 Python 的布尔集合元素类型检查必须一致。 */
import { test } from "node:test";
import assert from "node:assert/strict";

import { validateExpressionGraph } from "../src/rules-v1/index.ts";
import type { ExpressionGraph } from "../src/rules-v1/index.ts";

function collectionGraph(itemType: "integer" | "bool", value: unknown[]): ExpressionGraph {
  return {
    basis: "committed_state",
    nodes: [
      { id: "s", kind: "constant", type: { type: "bounded_set", itemType },
        literal: { type: "bounded_set", value } },
      { id: "c", kind: "tool", type: { type: "bool" }, tool: "all",
        args: [{ param: "values", from: "s" }] } as never,
    ],
  } as unknown as ExpressionGraph;
}

test("integer collection reaching all is rejected (non-empty)", () => {
  const problems = validateExpressionGraph(collectionGraph("integer", [1]));
  assert.ok(
    problems.some((item) => item.includes("collection items must be bool")),
    JSON.stringify(problems),
  );
});

test("integer collection reaching all is rejected even when empty", () => {
  // 空集合也保留已声明的元素类型，不能因为没元素就放行
  const problems = validateExpressionGraph(collectionGraph("integer", []));
  assert.ok(
    problems.some((item) => item.includes("collection items must be bool")),
    JSON.stringify(problems),
  );
});

test("boolean collection is accepted", () => {
  assert.deepEqual(validateExpressionGraph(collectionGraph("bool", [true, false])), []);
});

test("single boolean still uses the sub-condition form", () => {
  const graph = {
    basis: "committed_state",
    nodes: [
      { id: "t", kind: "constant", type: { type: "bool" },
        literal: { type: "bool", value: true } },
      { id: "c", kind: "tool", type: { type: "bool" }, tool: "all",
        args: [{ param: "conditions", from: "t" }] },
    ],
  } as unknown as ExpressionGraph;
  assert.deepEqual(validateExpressionGraph(graph), []);
});

test("ordered sub-conditions still require booleans", () => {
  const graph = {
    basis: "committed_state",
    nodes: [
      { id: "t", kind: "constant", type: { type: "bool" },
        literal: { type: "bool", value: true } },
      { id: "n", kind: "constant", type: { type: "integer" },
        literal: { type: "integer", value: 1 } },
      { id: "c", kind: "tool", type: { type: "bool" }, tool: "all",
        args: [{ param: "conditions", from: "t" }, { param: "conditions", from: "n" }] },
    ],
  } as unknown as ExpressionGraph;
  const problems = validateExpressionGraph(graph);
  assert.ok(
    problems.some((item) => item.includes("must be a boolean sub-condition")),
    JSON.stringify(problems),
  );
});

test("inline non-boolean collection item is rejected", () => {
  const graph = {
    basis: "committed_state",
    nodes: [
      { id: "c", kind: "tool", type: { type: "bool" }, tool: "any",
        args: [{ param: "values", literal: { type: "bounded_set", value: [true, 1] } }] },
    ],
  } as unknown as ExpressionGraph;
  const problems = validateExpressionGraph(graph);
  assert.ok(
    problems.some((item) => item.includes("is not a boolean")),
    JSON.stringify(problems),
  );
});
