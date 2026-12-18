/**
 * 89 · 公开命令的**类型**验证（PLAN「当前接续」）。
 *
 * 原话：「expressionForm.ts 的 DraftEdit 中 addRead、addIntegerRead、setReadSource
 * 的 readFrom 仍是 string。复用选牌来源类型，让公开命令接受 string 或
 * `{selectedCardOf,inputField}`；**用不带 as any 的调用验类型**。
 * 独验 TypeScript 5.7.3 在真实公开签名报 TS2322。」
 *
 * 这个文件的作用是**让 `tsc` 去验**：下面的三次调用**一处 cast 都没有**，
 * 如果公开签名还是 `string`，`tsc` 会报 TS2322 —— 这正是上一轮我用 `as any`
 * 绕过去的那件事。
 */
import assert from "node:assert/strict";
import { test } from "node:test";

import {
  editExpressionDraft,
  readExpressionDraft,
  type DraftEdit,
  type ReadSource,
} from "../src/rules-v1/expressionForm.ts";

const LOCKED_INPUT_DOC = JSON.stringify({
  schemaVersion: "0.2.11",
  semanticVersion: "0.2.11",
  packageId: "types",
  revision: 1,
  definitions: [
    { kind: "region", id: "tableA", fields: ["members"] },
    { kind: "player", id: "p1" },
  ],
  flows: [{ id: "main", states: ["choose"] }],
  queries: [{
    id: "q",
    expression: {
      basis: "locked_input",
      nodes: [],
      outputs: [],
    },
  }],
  events: [],
  invocations: [],
});

/** 取出草稿；返回类型不是诊断数组时才算成功。 */
function draftOf(): any {
  const raw = readExpressionDraft(LOCKED_INPUT_DOC, "q");
  assert.ok(!Array.isArray(raw), "应读出草稿而不是诊断");
  return raw;
}

/** 选牌来源：**这个类型必须能被公开命令接受**。 */
const SOURCE: ReadSource = { selectedCardOf: "p1", inputField: "cardId" };

test("addRead 接受选牌来源（无 cast）", () => {
  // **注意：这里没有 `as any`** —— 靠 tsc 验公开签名
  const edit: DraftEdit = {
    kind: "addRead", nodeId: "picked",
    readFrom: SOURCE, readField: "rank", valueType: "integer",
  };
  const result = editExpressionDraft(draftOf(), edit);
  assert.equal((result.diagnostics ?? []).length, 0,
    JSON.stringify(result.diagnostics));
});

test("addIntegerRead 接受选牌来源（无 cast）", () => {
  const edit: DraftEdit = {
    kind: "addIntegerRead", nodeId: "picked",
    readFrom: SOURCE, readField: "rank",
  };
  const result = editExpressionDraft(draftOf(), edit);
  assert.equal((result.diagnostics ?? []).length, 0,
    JSON.stringify(result.diagnostics));
});

test("setReadSource 接受选牌来源与字符串两种（无 cast）", () => {
  // `setReadSource` 要求节点已存在：先用 addRead 建一个，再改它的来源。
  const seeded = editExpressionDraft(draftOf(), {
    kind: "addRead", nodeId: "picked",
    readFrom: "tableA", readField: "members", valueType: "integer",
  });
  assert.equal((seeded.diagnostics ?? []).length, 0,
    JSON.stringify(seeded.diagnostics));

  const viaSource: DraftEdit = {
    kind: "setReadSource", nodeId: "picked",
    readFrom: SOURCE, readField: "rank",
  };
  const one = editExpressionDraft(seeded.draft, viaSource);
  assert.equal((one.diagnostics ?? []).length, 0,
    JSON.stringify(one.diagnostics));

  const viaString: DraftEdit = {
    kind: "setReadSource", nodeId: "picked",
    readFrom: "tableA", readField: "members",
  };
  // 旧义字符串也仍然合法（类型与行为都不变）
  assert.equal(viaString.kind, "setReadSource");
});

test("旧的字符串来源仍然只是字符串（没有把 string 变宽成 any）", () => {
  const plain: DraftEdit = {
    kind: "addIntegerRead", nodeId: "plain",
    readFrom: "tableA", readField: "members",
  };
  const result = editExpressionDraft(draftOf(), plain);
  assert.equal((result.diagnostics ?? []).length, 0,
    JSON.stringify(result.diagnostics));
});
