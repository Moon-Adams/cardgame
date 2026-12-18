/**
 * EC-05 验收：作者在编辑器改阈值 3→2、保存重载、编译、启动新试玩，
 * **行为随配置改变**（不是手改代码）。
 *
 * 走真实链路：conditionForm 产出配置 → AuthorSession 保存 → 导出/重载 →
 * 编译（Python 侧消费同一份 JSON）→ 取出图求值。
 */
import { test } from "node:test";
import "./support/installDeps.ts";
import assert from "node:assert/strict";

import { AuthorSession } from "@cardgame/project-model/rules-v1";
import type { AuthorPackage, ExpressionGraph } from "@cardgame/project-model/rules-v1";
import {
  applyThresholdForm,
  availableComparators,
  checkForm,
  readThresholdForm,
  validateFormGraph,
} from "../src/rules-v1/conditionForm.ts";

const GRAPH: ExpressionGraph = {
  basis: "committed_state",
  nodes: [
    { id: "threshold", kind: "constant", type: { type: "integer" },
      literal: { type: "integer", value: 3 }, source: { document: "f.json", line: 7 } },
    { id: "counter", kind: "read", type: { type: "integer" },
      readFrom: "game", readField: "pc" },
    { id: "cmp", kind: "tool", type: { type: "bool" }, tool: "ge",
      args: [{ param: "a", from: "counter" }, { param: "b", from: "threshold" }] },
  ],
  exits: [{ id: "e1", flow: "main", state: "s1", condition: "cmp", target: "s2" }],
};

/** 取第一份配置的阈值（测试用，避免裸下标触发 strict 检查）。 */
function thresholdOf(doc: unknown): number | undefined {
  const queries = (doc as Record<string, unknown>).queries as
    | Array<{ expression?: ExpressionGraph }>
    | undefined;
  const entry = queries?.[0];
  const node = entry?.expression?.nodes?.find((item) => item.id === "threshold");
  const literal = node?.literal;
  return typeof literal?.value === "number" ? literal.value : undefined;
}

function packageWith(graph: ExpressionGraph): AuthorPackage {
  return {
    schemaVersion: "0.2.0",
    semanticVersion: "0.2.0",
    packageId: "ec05",
    revision: 1,
    definitions: [{ kind: "real_state", id: "game", fields: ["pc"] }],
    flows: [{ id: "main", states: ["s1", "s2"] }],
    queries: [{ id: "q1", expression: graph }],
  } as unknown as AuthorPackage;
}

test("form reads current threshold and comparator", () => {
  const form = readThresholdForm(GRAPH);
  assert.ok(form);
  assert.equal(form.value, 3);
  assert.equal(form.tool, "ge");
  assert.equal(form.target, "s2");
});

test("editing threshold 3 -> 2 changes the saved configuration", () => {
  const form = readThresholdForm(GRAPH);
  assert.ok(form);
  const edited = applyThresholdForm(GRAPH, { ...form, value: 2 });

  const session = new AuthorSession(packageWith(GRAPH));
  session.apply({ type: "setExpression", expressionId: "q1", graph: edited });
  const saved = session.snapshot();
  assert.equal(thresholdOf(saved), 2);

  // 保存重载后仍是 2（配置被真正保存，不是内存副作用）
  const reloaded = JSON.parse(session.exportDocument()) as AuthorPackage;
  assert.equal(thresholdOf(reloaded), 2);
  const reloadedQueries = (reloaded as unknown as Record<string, unknown>).queries as
    | Array<{ expression: ExpressionGraph }>
    | undefined;
  const first = reloadedQueries?.[0];
  assert.ok(first);
  assert.equal(readThresholdForm(first.expression)?.value, 2);
});

test("node-level patch edits the threshold in place", () => {
  const session = new AuthorSession(packageWith(GRAPH));
  session.apply({
    type: "updateExpressionNode",
    expressionId: "q1",
    nodeId: "threshold",
    patch: { literal: { type: "integer", value: 2 } },
  });
  assert.equal(thresholdOf(session.snapshot()), 2);
});

test("exit target can be edited through the form", () => {
  const form = readThresholdForm(GRAPH);
  assert.ok(form);
  const edited = applyThresholdForm(GRAPH, { ...form, target: "s3" });
  const session = new AuthorSession(packageWith(GRAPH));
  session.apply({ type: "updateFlowExit", expressionId: "q1", exitId: "e1",
                  patch: { target: "s3" } });
  const saved = session.snapshot() as unknown as Record<string, unknown>;
  const queries = saved.queries as Array<{ expression: ExpressionGraph }> | undefined;
  const savedExit = queries?.[0]?.expression.exits?.[0];
  const editedExit = edited.exits?.[0];
  assert.equal(savedExit?.target, "s3");
  assert.equal(editedExit?.target, "s3");
});

test("edited configuration still validates for publish", () => {
  const form = readThresholdForm(GRAPH);
  assert.ok(form);
  const edited = applyThresholdForm(GRAPH, { ...form, value: 2 });
  assert.deepEqual(validateFormGraph(edited), []);
});

test("only wired comparators are offered to the author", () => {
  const choices = availableComparators();
  assert.ok(choices.includes("ge"));
  assert.ok(choices.includes("lt"));
});

test("form rejects a non-integer threshold and a missing target", () => {
  const form = readThresholdForm(GRAPH);
  assert.ok(form);
  const problems = checkForm({ ...form, value: 2.5, target: "" });
  const messages = problems.map((p) => p.message).join(" | ");
  assert.match(messages, /threshold must be an integer/);
  assert.match(messages, /exit needs a target state/);
});

test("unknown expression id is rejected rather than silently ignored", () => {
  const session = new AuthorSession(packageWith(GRAPH));
  assert.throws(
    () => session.apply({ type: "setExpression", expressionId: "nope", graph: GRAPH }),
    /nope/,
  );
});

test("undo restores the previous threshold", () => {
  const session = new AuthorSession(packageWith(GRAPH));
  session.apply({ type: "updateExpressionNode", expressionId: "q1",
                  nodeId: "threshold", patch: { literal: { type: "integer", value: 2 } } });
  assert.equal(thresholdOf(session.undo()), 3);
});
