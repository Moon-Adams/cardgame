/**
 * EC-NEXT-01 N01 测试：表达式草稿与局部操作。
 *
 * 覆盖 PLAN N01 的四条完成门：
 * 1. 纯操作能构造主例图（`all(pc>=2, pc<5)` 接 e1）
 * 2. 非法删除失败**保留原草稿**
 * 3. 两种有序输入交换能保持**真实顺序**（不按节点 id 排序）
 * 4. 未选中节点与 `basis` 保持
 */
import { test } from "node:test";
import assert from "node:assert/strict";

import type { ExpressionGraph } from "@cardgame/project-model/rules-v1";

import {
  availableTools,
  editExpressionDraft,
  readExpressionDraft,
  referencesTo,
  suggestNodeId,
} from "../src/rules-v1/expressionForm.ts";
import type { ExpressionDraft } from "../src/rules-v1/expressionForm.ts";

/** 默认包同形的文档：q1 有 read(pc) 与 exit e1/e2。 */
const DOCUMENT = JSON.stringify({
  schemaVersion: "0.2.0",
  semanticVersion: "0.2.0",
  packageId: "p",
  revision: 1,
  definitions: [{ kind: "real_state", id: "game", fields: ["pc"] }],
  flows: [{ id: "main", states: ["s1", "s2", "s3"] }],
  queries: [{
    id: "q1",
    expression: {
      basis: "committed_state",
      nodes: [{ id: "pcv", kind: "read", type: { type: "integer" },
                readFrom: "game", readField: "pc" }],
      exits: [
        { id: "e1", flow: "main", state: "s1", condition: "pcv", target: "s2" },
        { id: "e2", flow: "main", state: "s1", condition: "pcv", target: "s3" },
      ],
    },
  }],
  events: [],
  invocations: [],
});

const CATALOG = {
  eq: { status: "implemented" }, ne: { status: "implemented" },
  lt: { status: "implemented" }, le: { status: "implemented" },
  gt: { status: "implemented" }, ge: { status: "implemented" },
  all: { status: "implemented" }, any: { status: "implemented" },
  not: { status: "implemented" },
  shuffle: { status: "declared" },
};

/** 取草稿；读失败直接让测试失败（比类型断言更直白）。 */
function draftOf(queryId = "q1"): ExpressionDraft {
  const got = readExpressionDraft(DOCUMENT, queryId);
  if (Array.isArray(got)) {
    throw new Error(`readExpressionDraft 失败：${got[0]?.message ?? "未知"}`);
  }
  return got;
}

test("readExpressionDraft 读选定查询并深拷贝，不改原文", () => {
  const draft = draftOf();
  assert.equal(draft.queryId, "q1");
  assert.equal(draft.graph.basis, "committed_state");
  draft.graph.nodes.push({
    id: "x", kind: "constant", type: { type: "bool" },
    literal: { type: "bool", value: true },
  });
  const original = (JSON.parse(DOCUMENT) as {
    queries: Array<{ expression: ExpressionGraph }> }).queries[0]?.expression;
  assert.equal(original?.nodes.length, 1, "草稿改动不得影响文档原文");
});

test("readExpressionDraft 未知查询返回诊断而不是落到 q1", () => {
  const got = readExpressionDraft(DOCUMENT, "nope");
  assert.ok(Array.isArray(got), "应返回诊断数组");
  assert.equal(got[0]?.where, "queryId");
  const empty = readExpressionDraft(DOCUMENT, "");
  assert.ok(Array.isArray(empty), "空 queryId 必须显式拒绝");
});

test("主例：纯操作构造 all(pc>=2, pc<5) 并接 e1（完成门 1）", () => {
  let draft = draftOf();
  ({ draft } = editExpressionDraft(draft, {
    kind: "addConstant", nodeId: "c2", valueType: "integer", value: 2,
  }));
  ({ draft } = editExpressionDraft(draft, {
    kind: "addConstant", nodeId: "c5", valueType: "integer", value: 5,
  }));
  ({ draft } = editExpressionDraft(draft, {
    kind: "addTool", nodeId: "ge2", tool: "ge",
    args: [{ param: "a", from: "pcv" }, { param: "b", from: "c2" }],
  }));
  ({ draft } = editExpressionDraft(draft, {
    kind: "addTool", nodeId: "lt5", tool: "lt",
    args: [{ param: "a", from: "pcv" }, { param: "b", from: "c5" }],
  }));
  ({ draft } = editExpressionDraft(draft, {
    kind: "addTool", nodeId: "gate", tool: "all",
    args: [{ from: "ge2" }, { from: "lt5" }],
  }));
  ({ draft } = editExpressionDraft(draft, {
    kind: "setExit", exitId: "e1", condition: "gate", target: "s2",
  }));

  const gate = draft.graph.nodes.find((n) => n.id === "gate");
  assert.ok(gate, "gate 应存在");
  assert.equal(gate.tool, "all");
  assert.equal(gate.args?.length, 2);
  assert.equal(gate.args?.[0]?.from, "ge2", "第一个子条件应为 ge2");
  assert.equal(gate.args?.[1]?.from, "lt5", "第二个子条件应为 lt5");
  const e1 = draft.graph.exits?.find((e) => e.id === "e1");
  assert.equal(e1?.condition, "gate");
  assert.equal(e1?.target, "s2");
});

test("非法删除被引用节点：失败并保留原草稿（完成门 2）", () => {
  const draft = draftOf();
  const step1 = editExpressionDraft(draft, {
    kind: "addTool", nodeId: "ge2", tool: "ge",
    args: [{ param: "a", from: "pcv" },
           { param: "b", literal: { type: "integer", value: 2 } }],
  });
  const before = JSON.stringify(step1.draft.graph);
  const step2 = editExpressionDraft(step1.draft, { kind: "removeNode", nodeId: "pcv" });
  assert.ok(step2.diagnostics.length > 0, "应有诊断");
  assert.match(step2.diagnostics[0]?.message ?? "", /仍被引用/);
  assert.equal(JSON.stringify(step2.draft.graph), before, "草稿必须原样保留");
  assert.ok(step2.draft.graph.nodes.some((n) => n.id === "pcv"), "pcv 不能被删掉");
});

test("删除未被引用节点成功", () => {
  let draft = draftOf();
  ({ draft } = editExpressionDraft(draft, {
    kind: "addConstant", nodeId: "tmp", valueType: "bool", value: true,
  }));
  const out = editExpressionDraft(draft, { kind: "removeNode", nodeId: "tmp" });
  assert.equal(out.diagnostics.length, 0);
  assert.ok(!out.draft.graph.nodes.some((n) => n.id === "tmp"));
});

test("all 输入交换保持真实顺序，不按节点 id 排序（完成门 3）", () => {
  let draft = draftOf();
  ({ draft } = editExpressionDraft(draft, {
    kind: "addConstant", nodeId: "zzz", valueType: "bool", value: true,
  }));
  ({ draft } = editExpressionDraft(draft, {
    kind: "addConstant", nodeId: "aaa", valueType: "bool", value: true,
  }));
  ({ draft } = editExpressionDraft(draft, {
    kind: "addTool", nodeId: "gate", tool: "all",
    args: [{ from: "zzz" }, { from: "aaa" }],
  }));

  const gate = draft.graph.nodes.find((n) => n.id === "gate");
  assert.deepEqual(gate?.args?.map((a) => a.from), ["zzz", "aaa"],
    "初始顺序按声明，不因 aaa<zzz 被排序");

  ({ draft } = editExpressionDraft(draft, {
    kind: "moveArg", nodeId: "gate", from: 0, to: 1,
  }));
  const after = draft.graph.nodes.find((n) => n.id === "gate");
  assert.deepEqual(after?.args?.map((a) => a.from), ["aaa", "zzz"],
    "交换后顺序必须真的换了");
});

test("三个逻辑输入可按任意行调序（R72-01 完成门：第 3 项可调）", () => {
  let draft = draftOf();
  for (const [id, value] of [["b1", true], ["b2", false], ["b3", true]] as const) {
    ({ draft } = editExpressionDraft(draft, {
      kind: "addConstant", nodeId: id, valueType: "bool", value,
    }));
  }
  ({ draft } = editExpressionDraft(draft, {
    kind: "addTool", nodeId: "gate", tool: "all",
    args: [{ from: "b1" }, { from: "b2" }, { from: "b3" }],
  }));
  const order = () => draft.graph.nodes
    .find((n) => n.id === "gate")?.args?.map((a) => a.from);

  assert.deepEqual(order(), ["b1", "b2", "b3"], "初始顺序按声明");

  // 第 3 项（index 2）上移到 index 1
  ({ draft } = editExpressionDraft(draft, {
    kind: "moveArg", nodeId: "gate", from: 2, to: 1,
  }));
  assert.deepEqual(order(), ["b1", "b3", "b2"], "第 3 项上移后应相邻交换");

  // 再下移回 index 2
  ({ draft } = editExpressionDraft(draft, {
    kind: "moveArg", nodeId: "gate", from: 1, to: 2,
  }));
  assert.deepEqual(order(), ["b1", "b2", "b3"], "下移应回到原序");

  // 第 1 项下移到 index 2（跨两位）
  ({ draft } = editExpressionDraft(draft, {
    kind: "moveArg", nodeId: "gate", from: 0, to: 2,
  }));
  assert.deepEqual(order(), ["b2", "b3", "b1"], "第 1 项移到末尾");
});

test("非变长工具不允许调整顺序", () => {
  let draft = draftOf();
  ({ draft } = editExpressionDraft(draft, {
    kind: "addTool", nodeId: "ge2", tool: "ge",
    args: [{ param: "a", from: "pcv" },
           { param: "b", literal: { type: "integer", value: 2 } }],
  }));
  const moved = editExpressionDraft(draft, {
    kind: "moveArg", nodeId: "ge2", from: 0, to: 1,
  });
  assert.ok(moved.diagnostics.length > 0);
  assert.match(moved.diagnostics[0]?.message ?? "", /只有 all\/any/);
});

test("未选中节点与 basis 保持（完成门 4）", () => {
  let draft = draftOf();
  const originalPcv = JSON.stringify(draft.graph.nodes.find((n) => n.id === "pcv"));
  const originalE2 = JSON.stringify(draft.graph.exits?.find((e) => e.id === "e2"));

  ({ draft } = editExpressionDraft(draft, {
    kind: "addConstant", nodeId: "c2", valueType: "integer", value: 2,
  }));

  assert.equal(draft.graph.basis, "committed_state", "basis 必须保持");
  assert.equal(JSON.stringify(draft.graph.nodes.find((n) => n.id === "pcv")),
    originalPcv, "未选中节点 pcv 必须原样");
  assert.equal(JSON.stringify(draft.graph.exits?.find((e) => e.id === "e2")),
    originalE2, "未涉及出口 e2 必须原样");
});

test("删除被出口引用的节点同样拒绝", () => {
  const draft = draftOf();
  const refs = referencesTo(draft.graph, "pcv");
  assert.ok(refs.exits.length >= 2, "pcv 应被两个出口引用");
  const out = editExpressionDraft(draft, { kind: "removeNode", nodeId: "pcv" });
  assert.ok(out.diagnostics.length > 0);
});

test("availableTools 只列 implemented", () => {
  assert.deepEqual(availableTools(CATALOG, ["eq", "shuffle"]), ["eq"]);
  assert.deepEqual(availableTools(CATALOG, ["all", "any", "not"]),
    ["all", "any", "not"]);
  assert.deepEqual(availableTools(CATALOG, ["missing"]), []);
});

test("suggestNodeId 给出本图唯一的 id", () => {
  const draft = draftOf();
  const id = suggestNodeId(draft);
  assert.ok(!draft.graph.nodes.some((n) => n.id === id), "建议 id 不应重复");
});

test("constant 值类型必须匹配", () => {
  const draft = draftOf();
  const bad1 = editExpressionDraft(draft, {
    kind: "addConstant", nodeId: "b1", valueType: "bool", value: 1,
  });
  assert.ok(bad1.diagnostics.length > 0, "bool 不收数字");
  const bad2 = editExpressionDraft(draft, {
    kind: "addConstant", nodeId: "i1", valueType: "integer", value: 1.5,
  });
  assert.ok(bad2.diagnostics.length > 0, "integer 不收非整数");
});
