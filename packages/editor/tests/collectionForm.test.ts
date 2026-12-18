/**
 * EC-NEXT-05 05-1 测试：整数集合解析与草稿局部动作。
 *
 * 完成门（QUEUE 05-1）：
 * - **重复/空集合原样往返**；
 * - **坏输入不改文档**；
 * - 旧 `bool` / `integer` / 空 `bool` 常量**保持**。
 */
import { test } from "node:test";
import assert from "node:assert/strict";
import "./support/installDeps.ts";

import {
  formatIntegerCollection,
  isCollectionDiagnostics,
  parseIntegerCollection,
} from "../src/rules-v1/collectionForm.ts";
import {
  editExpressionDraft,
  readExpressionDraft,
} from "../src/rules-v1/expressionForm.ts";
import type { ExpressionDraft } from "../src/rules-v1/expressionForm.ts";
import { multiQueryDemoPackage } from "../src/rules-v1/multiDemo.ts";

function docOf() {
  return JSON.stringify(multiQueryDemoPackage());
}

function draftOf(queryId = "qA"): ExpressionDraft {
  const got = readExpressionDraft(docOf(), queryId);
  if (Array.isArray(got)) {
    throw new Error(`读取草稿失败：${JSON.stringify(got)}`);
  }
  return got;
}

// ---------- 解析 ----------

test("解析保留顺序与重复项", () => {
  const got = parseIntegerCollection("[3,3,4]");
  assert.ok(!isCollectionDiagnostics(got));
  assert.deepEqual(got, [3, 3, 4], "不去重、不排序");
});

test("显式空数组有效", () => {
  const got = parseIntegerCollection("[]");
  assert.ok(!isCollectionDiagnostics(got));
  assert.deepEqual(got, []);
});

test("空文本给本字段诊断", () => {
  const got = parseIntegerCollection("   ");
  assert.ok(isCollectionDiagnostics(got));
  assert.match(got[0]?.message ?? "", /请输入整数列表/);
});

test("非数组给诊断", () => {
  for (const bad of ['{"a":1}', "3", '"abc"', "true"]) {
    const got = parseIntegerCollection(bad);
    assert.ok(isCollectionDiagnostics(got), `应拒绝 ${bad}`);
  }
});

test("混入布尔给诊断（true 不能被当成 1）", () => {
  const got = parseIntegerCollection("[true,3]");
  assert.ok(isCollectionDiagnostics(got));
  assert.match(got[0]?.message ?? "", /布尔/);
});

test("非整数给诊断", () => {
  for (const bad of ["[1.5]", '[1,"2"]', "[null]"]) {
    const got = parseIntegerCollection(bad);
    assert.ok(isCollectionDiagnostics(got), `应拒绝 ${bad}`);
  }
});

test("超安全范围给诊断", () => {
  const got = parseIntegerCollection("[9007199254740992]");
  assert.ok(isCollectionDiagnostics(got));
});

test("语法错误给诊断，不转空数组", () => {
  const got = parseIntegerCollection("[1,2");
  assert.ok(isCollectionDiagnostics(got), "失败不能变成 []");
});

test("显示与解析互逆", () => {
  assert.equal(formatIntegerCollection([3, 3, 4]), "[3,3,4]");
  assert.deepEqual(parseIntegerCollection(formatIntegerCollection([])), []);
});

// ---------- 草稿动作 ----------

test("addIntegerCollection 写出 bounded_set(integer)", () => {
  const draft = draftOf();
  const got = editExpressionDraft(draft, {
    kind: "addIntegerCollection", nodeId: "nums", values: [3, 3, 4],
  });
  assert.equal(got.diagnostics.length, 0);
  const node = got.draft.graph.nodes.find((one) => one.id === "nums");
  assert.ok(node, "应新增节点");
  assert.equal(node.kind, "constant");
  const decl = node.type as { type?: string; itemType?: string };
  assert.equal(decl.type, "bounded_set");
  assert.equal(decl.itemType, "integer");
  const lit = node.literal as { type?: string; value?: number[] };
  assert.equal(lit.type, "bounded_set");
  assert.deepEqual(lit.value, [3, 3, 4], "保留重复项");
});

test("显式空整数集合可创建", () => {
  const draft = draftOf();
  const got = editExpressionDraft(draft, {
    kind: "addIntegerCollection", nodeId: "empty", values: [],
  });
  assert.equal(got.diagnostics.length, 0);
  const node = got.draft.graph.nodes.find((one) => one.id === "empty");
  const lit = node?.literal as { value?: number[] };
  assert.deepEqual(lit.value, [], "空集合是有效值，不是「未填」");
});

test("setIntegerCollectionValue 只改值、保留其他字段", () => {
  let draft = draftOf();
  let got = editExpressionDraft(draft, {
    kind: "addIntegerCollection", nodeId: "nums", values: [3, 3],
  });
  assert.equal(got.diagnostics.length, 0);
  const before = got.draft.graph.nodes.find((one) => one.id === "nums");
  got = editExpressionDraft(got.draft, {
    kind: "setIntegerCollectionValue", nodeId: "nums", values: [3, 4],
  });
  assert.equal(got.diagnostics.length, 0);
  const after = got.draft.graph.nodes.find((one) => one.id === "nums");
  assert.deepEqual(
    (after?.literal as { value?: number[] }).value, [3, 4]);
  // 其他字段保持
  assert.equal(after?.id, before?.id);
  assert.equal(after?.kind, before?.kind);
  assert.deepEqual(after?.type, before?.type);
});

test("重复项往返不丢（[3,3] → 保存 → 再读）", () => {
  const draft = draftOf();
  const got = editExpressionDraft(draft, {
    kind: "addIntegerCollection", nodeId: "nums", values: [3, 3],
  });
  const node = got.draft.graph.nodes.find((one) => one.id === "nums");
  const values = (node?.literal as { value?: number[] }).value ?? [];
  assert.deepEqual(values, [3, 3], "重复项原样保留");
  assert.equal(formatIntegerCollection(values), "[3,3]");
});

test("坏值不改草稿（非安全整数被拒）", () => {
  const draft = draftOf();
  const before = JSON.stringify(draft.graph);
  const got = editExpressionDraft(draft, {
    kind: "addIntegerCollection", nodeId: "bad", values: [1.5],
  });
  assert.ok(got.diagnostics.length > 0, "应给诊断");
  assert.equal(JSON.stringify(got.draft.graph), before, "草稿不得被改");
});

test("setIntegerCollectionValue 拒绝非整数集合节点", () => {
  const draft = draftOf();
  // qA 的 threshold 是 integer 常量，不是集合
  const got = editExpressionDraft(draft, {
    kind: "setIntegerCollectionValue", nodeId: "threshold", values: [1],
  });
  assert.ok(got.diagnostics.length > 0, "应明确不支持");
  assert.match(got.diagnostics[0]?.message ?? "", /整数集合常量/);
});

test("旧 bool / integer / 空 bool 常量仍可创建（不回归）", () => {
  const draft = draftOf();
  const asBool = editExpressionDraft(draft, {
    kind: "addConstant", nodeId: "b1", valueType: "bool", value: true,
  });
  assert.equal(asBool.diagnostics.length, 0);
  const asInt = editExpressionDraft(asBool.draft, {
    kind: "addConstant", nodeId: "i1", valueType: "integer", value: 7,
  });
  assert.equal(asInt.diagnostics.length, 0);
  const asEmpty = editExpressionDraft(asInt.draft, {
    kind: "addEmptyBooleanSet", nodeId: "eb",
  });
  assert.equal(asEmpty.diagnostics.length, 0);
  const eb = asEmpty.draft.graph.nodes.find((one) => one.id === "eb");
  const decl = eb?.type as { type?: string; itemType?: string };
  assert.equal(decl.type, "bounded_set");
  assert.equal(decl.itemType, "bool", "空布尔集合仍是 bool，不被整数集合影响");
  assert.deepEqual((eb?.literal as { value?: unknown[] }).value, []);
});

test("节点 id 已存在时拒绝新增", () => {
  const draft = draftOf();
  const got = editExpressionDraft(draft, {
    kind: "addIntegerCollection", nodeId: "threshold", values: [1],
  });
  assert.ok(got.diagnostics.length > 0);
  assert.match(got.diagnostics[0]?.message ?? "", /已存在/);
});
