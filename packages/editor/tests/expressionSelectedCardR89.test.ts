/**
 * 89 · 表达式表单要**保留**并**能写** `readFrom: {selectedCardOf, inputField}`。
 *
 * 绑定文档第 1 条：作者在表达式表单选择玩家、输入字段和牌字段；编辑、导出、
 * 重开**保持该对象**；只有 `kind=read` 且 `graph.basis=locked_input` 才允许此来源。
 *
 * 这条最容易出的错是**静默数据丢失**：`String(spec.readFrom)` 作用在对象上得到
 * `"[object Object]"`，作者一编辑就把选牌来源写坏，而界面不报错。
 */
import assert from "node:assert/strict";
import { test } from "node:test";

import {
  editExpressionDraft,
  readExpressionDraft,
} from "../src/rules-v1/expressionForm.ts";

const SOURCE = { selectedCardOf: "p1", inputField: "cardId" };

function doc(extra = {}) {
  return JSON.stringify({
    schemaVersion: "0.2.11",
    semanticVersion: "0.2.11",
    packageId: "sel",
    revision: 1,
    definitions: [
      { kind: "region", id: "tableA", fields: ["members"] },
      { kind: "player", id: "p1" },
      { kind: "player", id: "p2" },
    ],
    flows: [{
      id: "main",
      states: ["choose", "win"],
      inputRounds: [{
        id: "pick", stateId: "choose", mode: "all",
        participantRefs: ["p1", "p2"],
        cardChoice: { inputField: "cardId",
                      regionByPlayer: { p1: "tableA", p2: "tableB" } },
      }],
    }],
    queries: [{
      id: "q",
      expression: {
        basis: "locked_input",
        nodes: [{
          id: "first",
          kind: "read",
          type: { type: "integer" },
          readFrom: SOURCE,
          readField: "rank",
        }],
        outputs: [{ name: "first", from: "first" }],
      },
    }],
    events: [],
    invocations: [],
    ...extra,
  });
}

function nodeOf(documentText: string, id: string) {
  const draft = readExpressionDraft(documentText, "q") as any;
  assert.ok(!Array.isArray(draft), "应读出草稿而不是诊断");
  return (draft.graph?.nodes ?? []).find((one: any) => one.id === id);
}

/** 直接从**草稿对象**取节点（editExpressionDraft 返回的 draft 不是完整文档）。 */
function nodeInDraft(draft: any, id: string) {
  return (draft?.graph?.nodes ?? []).find((one: any) => one.id === id);
}

test("读草稿时**保留**对象来源（不变成字符串）", () => {
  const node = nodeOf(doc(), "first");
  assert.ok(node, "草稿里应有 first 节点");
  assert.deepEqual(node.readFrom, SOURCE,
    "对象来源必须原样保留，不能变成 \"[object Object]\" 或字符串");
});

test("改**别的**节点时不碰已有的对象来源", () => {
  const raw = readExpressionDraft(doc(), "q") as any;
  const result = editExpressionDraft(raw, {
    kind: "setBasis", basis: "locked_input",
  });
  assert.equal((result.diagnostics ?? []).length, 0,
    JSON.stringify(result.diagnostics));
  const node = nodeInDraft(result.draft, "first");
  assert.deepEqual(node.readFrom, SOURCE, "编辑别的字段不该改它");
});

test("对象来源**不能**被普通字符串覆盖（要具名诊断）", () => {
  const raw = readExpressionDraft(doc(), "q") as any;
  const result = editExpressionDraft(raw, {
    kind: "setReadSource", nodeId: "first",
    readFrom: "tableA", readField: "members",
  });
  const problems = result.diagnostics ?? [];
  assert.ok(problems.length > 0,
    "覆盖选牌来源必须给诊断，不能静默写坏");
  assert.ok(problems.some((one: any) => /选的牌/.test(String(one.message))),
    `诊断要说到"读的是玩家选的牌"：${JSON.stringify(problems)}`);
  // 文档里的对象来源必须**原样还在**
  const node = nodeInDraft(result.draft, "first");
  assert.deepEqual(node.readFrom, SOURCE, "被拒时不该改文档");
});

test("locked_input 下**能**把来源写成选牌对象", () => {
  const raw = readExpressionDraft(doc(), "q") as any;
  const result = editExpressionDraft(raw, {
    kind: "setReadSource", nodeId: "first",
    readFrom: { selectedCardOf: "p2", inputField: "cardId" },
    readField: "rank",
  });
  assert.equal((result.diagnostics ?? []).length, 0,
    JSON.stringify(result.diagnostics));
  const node = nodeInDraft(result.draft, "first");
  assert.deepEqual(node.readFrom,
    { selectedCardOf: "p2", inputField: "cardId" });
});

test("committed_state 下**不许**写选牌来源（依据不符要诊断）", () => {
  const raw = readExpressionDraft(doc(), "q") as any;
  // 先把依据改成 committed_state，再试写选牌来源
  const switched = editExpressionDraft(raw, {
    kind: "setBasis", basis: "committed_state",
  });
  const result = editExpressionDraft(switched.draft, {
    kind: "setReadSource", nodeId: "first",
    readFrom: { selectedCardOf: "p1", inputField: "cardId" },
    readField: "rank",
  });
  assert.ok((result.diagnostics ?? []).length > 0,
    "依据不是 locked_input 时不该放过选牌来源");
});
