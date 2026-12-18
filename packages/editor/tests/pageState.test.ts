/**
 * 页面状态层：条件选择 → 比较符/阈值编辑 → 诊断 → 保存重载。
 *
 * 这组测试验证的是**页面消费的那一层逻辑**，与真实浏览器点击分开取证：
 * 状态层通过不等于页面点击通过，后者需要浏览器实际操作。
 */
import { test } from "node:test";
import "./support/installDeps.ts";
import { readThresholdForm } from "../src/rules-v1/conditionForm.ts";
import * as presentationForm from "../src/rules-v1/presentationForm.ts";
import assert from "node:assert/strict";

import {
  COMPARATORS, currentThreshold, demoPackage, edit, editFlowOrder,
  editRegionMemberCapacity, methodDemoPackage, open, reload, selectExit,
  applyPresentation,
  renameMaterialDefinition,
} from "../src/rules-v1/pageState.ts";

test("a multi-exit package opens with nothing selected", () => {
  const state = open();
  assert.equal(state.exitId, null);
  assert.equal(state.form, null);
  assert.match(state.notice ?? "", /select an exit/);
});

test("selecting an exit resolves its threshold form", () => {
  const state = selectExit(open(), "e1");
  assert.ok(state.form);
  assert.equal(state.form.exitId, "e1");
  assert.equal(state.form.thresholdNodeId, "low_threshold");
  assert.equal(state.form.value, 5);
});

test("the page exposes the comparator choices", () => {
  assert.ok(COMPARATORS.length > 0);
  assert.ok(COMPARATORS.includes("ge"));
});

test("editing the threshold writes it into the document", () => {
  const state = edit(selectExit(open(), "e1"), { value: 2 });
  assert.equal(state.diagnostics.length, 0, JSON.stringify(state.diagnostics));
  assert.equal(currentThreshold(state), 2);
});

test("saving and reloading keeps the edited value", () => {
  const edited = edit(selectExit(open(), "e1"), { value: 2 });
  const back = reload(edited);
  assert.equal(currentThreshold(back), 2);
  assert.equal(back.form?.value, 2);
});

test("editing without a selection does nothing and says so", () => {
  const state = edit(open(), { value: 5 });
  assert.equal(state.diagnostics.length, 0);
  assert.match(state.notice ?? "", /nothing selected/);
});

test("an invalid threshold is reported with its location", () => {
  const state = edit(selectExit(open(), "e1"), { value: Number.NaN });
  assert.ok(state.diagnostics.length > 0);
  assert.ok(state.diagnostics.every((item) => typeof item.where === "string"));
});

test("the target state can be edited", () => {
  const state = edit(selectExit(open(), "e1"), { target: "s3" });
  assert.equal(state.diagnostics.length, 0, JSON.stringify(state.diagnostics));
  const document = JSON.parse(state.document);
  const exit = document.queries[0].expression.exits.find((e: { id: string }) => e.id === "e1");
  assert.equal(exit.target, "s3");
});

test("the two exits have their own conditions and thresholds", () => {
  // 原示例让 e1/e2 共用同一个比较条件，任何满足条件的输入都会同时点亮两出口，
  // 运行时只能报冲突。改成互斥条件后，两者各有阈值，互不影响。
  const e1 = readThresholdForm(JSON.parse(open().document).queries[0].expression, "e1");
  const e2 = readThresholdForm(JSON.parse(open().document).queries[0].expression, "e2");
  assert.ok(e1 && e2);
  assert.notEqual(e1.thresholdNodeId, e2.thresholdNodeId);
  assert.notEqual(e1.compareNodeId, e2.compareNodeId);
});

test("editing e2 leaves e1 untouched", () => {
  const before = readThresholdForm(
    JSON.parse(open().document).queries[0].expression, "e1");
  const state = edit(selectExit(open(), "e2"), { value: 7 });
  assert.equal(state.diagnostics.length, 0, JSON.stringify(state.diagnostics));
  const after = readThresholdForm(
    JSON.parse(state.document).queries[0].expression, "e1");
  assert.ok(before && after);
  assert.equal(after.value, before.value);
});

test("the demo package declares version 0.2.0", () => {
  const state = open();
  assert.equal(JSON.parse(state.document).schemaVersion, "0.2.0");
  assert.equal(demoPackage().schemaVersion, "0.2.0");
});

test("diagnostics carry a where field for every problem", () => {
  const broken = edit(selectExit(open(), "e1"), { tool: "not-a-comparator" });
  assert.ok(broken.diagnostics.length > 0);
  for (const item of broken.diagnostics) {
    assert.equal(typeof item.where, "string");
    assert.ok(item.where.length > 0);
  }
});


/** 造一个含多流程、且流程带额外字段的样例：重排后这些必须还在。 */
function flowDocument(): string {
  return JSON.stringify({
    schemaVersion: "0.2.0", semanticVersion: "0.2.0",
    packageId: "flow-demo", revision: 1,
    definitions: [{ kind: "real_state", id: "game", fields: ["pc"] }],
    flows: [
      { id: "main", states: ["s1", "s2", "s3"], note: "保留我" },
      { id: "other", states: ["t1", "t2"] },
    ],
    queries: [{ id: "q1", expression: {
      nodes: [{ id: "always", kind: "constant", type: { type: "bool" },
                literal: { type: "bool", value: true } }],
      exits: [{ id: "go", flow: "main", state: "s1", condition: "always",
                target: "s2" }] } }],
    events: [{ id: "ev1", priority: 1, flowId: "main" }],
    invocations: [],
    patterns: [],
  });
}

test("重排流程状态会改变入口并保留其他字段", () => {
  const before = open(JSON.parse(flowDocument()));
  // 条件草稿与诊断必须原样保留
  const withDraft = {
    ...before,
    exitId: "go",
    form: null,
    diagnostics: [{ where: "thr", message: "保留的条件诊断" }],
  };
  const result = editFlowOrder(withDraft, "main", ["s3", "s1", "s2"]);
  assert.deepEqual(result.diagnostics, [], "合法重排不该有诊断");

  const after = JSON.parse(result.state.document);
  const main = after.flows.find((flow: { id: string }) => flow.id === "main");
  assert.deepEqual(main.states, ["s3", "s1", "s2"], "顺序应更新");
  assert.equal(main.note, "保留我", "该流程其他字段必须保留");

  // 其他各段不受影响
  assert.equal(after.flows.length, 2, "其他流程要保留");
  assert.deepEqual(after.flows[1].states, ["t1", "t2"]);
  assert.equal(after.events.length, 1);
  assert.equal(after.queries.length, 1);
  assert.equal(after.definitions.length, 1);

  // 状态归属：PageState 其余字段不动
  assert.equal(result.state.exitId, "go", "exitId 必须保留");
  assert.deepEqual(result.state.diagnostics,
    [{ where: "thr", message: "保留的条件诊断" }],
    "条件诊断不能被流程适配清掉");
});

test("未知流程被拒绝且文档不变", () => {
  const before = open(JSON.parse(flowDocument()));
  const result = editFlowOrder(before, "nope", ["s1"]);
  assert.ok(result.diagnostics.length > 0);
  assert.equal(result.diagnostics[0]!.where, "flowId");
  assert.equal(result.state, before, "失败必须原样返回原 state");
});

test("增删或改名被拒绝且文档不变", () => {
  const before = open(JSON.parse(flowDocument()));
  // 少一项
  const shorter = editFlowOrder(before, "main", ["s1", "s2"]);
  assert.ok(shorter.diagnostics.length > 0, "少一项必须拒绝");
  assert.equal(shorter.state, before);

  // 改名
  const renamed = editFlowOrder(before, "main", ["s1", "s2", "s9"]);
  assert.ok(renamed.diagnostics.length > 0, "改名必须拒绝");
  assert.equal(renamed.state, before);

  // 改出现次数（s1 两次、去掉 s3）
  const doubled = editFlowOrder(before, "main", ["s1", "s1", "s2"]);
  assert.ok(doubled.diagnostics.length > 0, "改出现次数必须拒绝");
  assert.equal(doubled.state, before);
});

test("重复状态合法重排保留出现次数", () => {
  const document = JSON.stringify({
    schemaVersion: "0.2.0", semanticVersion: "0.2.0",
    packageId: "dup", revision: 1,
    definitions: [{ kind: "real_state", id: "game", fields: ["pc"] }],
    flows: [{ id: "main", states: ["s1", "s2", "s1"] }],
    // 归因订正（R48-01b）：**页面**的 `open→graphOf` 需要 query 才能解析出口；`AuthorSession`/`editFlowOrder` 本身可编辑不含 query 的流程文档。这里带 query 是为了贴近真实页面样例，不是说 session 强制要求。
    queries: [{ id: "q1", expression: {
      nodes: [{ id: "always", kind: "constant", type: { type: "bool" },
                literal: { type: "bool", value: true } }],
      exits: [{ id: "go", flow: "main", state: "s1", condition: "always",
                target: "s2" }] } }],
    events: [], invocations: [], patterns: [],
  });
  const result = editFlowOrder(open(JSON.parse(document)), "main",
    ["s1", "s1", "s2"]);
  assert.deepEqual(result.diagnostics, [], "重复状态的合法重排应通过");
  const after = JSON.parse(result.state.document);
  assert.deepEqual(after.flows[0].states, ["s1", "s1", "s2"]);
  // 次数保持
  const count = after.flows[0].states
    .filter((value: string) => value === "s1").length;
  assert.equal(count, 2, "s1 仍出现两次");
});

test("空项被拒绝且不把下一项提升为入口", () => {
  const before = open(JSON.parse(flowDocument()));
  const result = editFlowOrder(before, "main", ["", "s1", "s2"]);
  assert.ok(result.diagnostics.length > 0, "空项必须拒绝");
  assert.equal(result.state, before);
  const where = result.diagnostics.map((item) => item.where);
  assert.ok(where.some((one) => one.includes("states")),
    `诊断应定位到 states，实际 ${JSON.stringify(where)}`);
});


/** 取方法示例包（内含 region table，members 容量 8）作为容量编辑基底。 */
function methodState() {
  return open(methodDemoPackage());
}

/** 读出某个 region 定义的 members 容量。 */
function capacityOf(documentText: string, id: string): unknown {
  const parsed = JSON.parse(documentText);
  const definition = parsed.definitions.find((one: { id: string }) => one.id === id);
  return definition?.body?.capacities?.members;
}

test("区域成员容量 8→3 与 3→0 成功，往返字段正确", () => {
  const before = methodState();
  assert.equal(capacityOf(before.document, "table"), 8, "基底应是 8");

  const toThree = editRegionMemberCapacity(before, "table", "3");
  assert.deepEqual(toThree.diagnostics, [], "8→3 应成功");
  assert.equal(capacityOf(toThree.state.document, "table"), 3);

  // 3→0：0 必须保留，不能被当成"缺失"或"不限"
  const toZero = editRegionMemberCapacity(toThree.state, "table", "0");
  assert.deepEqual(toZero.diagnostics, [], "3→0 应成功");
  assert.equal(capacityOf(toZero.state.document, "table"), 0,
    "0 是有效容量，必须原样保存");

  // 同一 JSON 往返后字段仍正确
  const reparsed = JSON.parse(toZero.state.document);
  const table = reparsed.definitions.find(
    (one: { id: string }) => one.id === "table");
  assert.equal(table.body.capacities.members, 0);
});

test("容量输入非法时被拒且文档不变", () => {
  const before = methodState();
  // 只保留**真非法**：数值本身不合法。
  // `3.0`/`1e3` 属于数值等价写法，按 R49-02b 应接受（QA-EC07-01），不在此列。
  const cases: Array<[string, string]> = [
    ["", "空串"],
    ["   ", "只有空白"],
    ["-1", "负数"],
    ["3.5", "小数"],
    ["abc", "非数字"],
    ["9999999999999999999999", "超安全整数"],
  ];
  for (const [text, label] of cases) {
    const result = editRegionMemberCapacity(before, "table", text);
    assert.ok(result.diagnostics.length > 0, `${label}（${text}）必须被拒`);
    assert.equal(result.state, before,
      `${label}（${text}）被拒时必须原样返回原 state`);
  }
});

test("容量编辑保留 body 其他键、其他定义与条件诊断", () => {
  // 造一个带其他 body/capacity 键的文档
  const base = JSON.parse(methodState().document);
  const table = base.definitions.find((one: { id: string }) => one.id === "table");
  table.body.note = "保留我";
  table.body.capacities.balances = 5;
  table.fields = ["members", "extra"];
  const state = open(base);

  const withDiagnostics = {
    ...state,
    exitId: "go",
    diagnostics: [{ where: "thr", message: "保留的条件诊断" }],
  };
  const result = editRegionMemberCapacity(withDiagnostics, "table", "3");
  assert.deepEqual(result.diagnostics, []);

  const after = JSON.parse(result.state.document);
  const afterTable = after.definitions.find(
    (one: { id: string }) => one.id === "table");
  assert.equal(afterTable.body.capacities.members, 3, "只改 members");
  assert.equal(afterTable.body.capacities.balances, 5, "其他容量键保留");
  assert.equal(afterTable.body.note, "保留我", "body 其他属性保留");
  assert.deepEqual(afterTable.fields, ["members", "extra"], "fields 保留");
  assert.equal(afterTable.kind, "region", "kind 保留");

  // 其他定义不受影响
  assert.equal(after.definitions.length, base.definitions.length);
  // PageState 其余字段保留
  assert.equal(result.state.exitId, "go");
  assert.deepEqual(result.state.diagnostics,
    [{ where: "thr", message: "保留的条件诊断" }],
    "条件诊断不能被容量适配清掉");
});

test("不存在的定义与非 region 定义被拒", () => {
  const before = methodState();

  const missing = editRegionMemberCapacity(before, "nope", "3");
  assert.ok(missing.diagnostics.length > 0);
  assert.equal(missing.diagnostics[0]!.where, "definitionId");
  assert.equal(missing.state, before);

  // game 是 real_state，不是 region
  const wrongKind = editRegionMemberCapacity(before, "game", "3");
  assert.ok(wrongKind.diagnostics.length > 0);
  assert.equal(wrongKind.diagnostics[0]!.where, "definitionId");
  assert.equal(wrongKind.state, before);
});

test("缺 members 容量字段时被拒，不自动补", () => {
  const base = JSON.parse(methodState().document);
  const table = base.definitions.find((one: { id: string }) => one.id === "table");
  delete table.body.capacities.members;
  const state = open(base);

  const result = editRegionMemberCapacity(state, "table", "3");
  assert.ok(result.diagnostics.length > 0, "缺字段必须被拒");
  assert.equal(result.diagnostics[0]!.where, "body.capacities.members");
  assert.equal(result.state, state, "不能自动补定义");

  // 确认文档里确实没有凭空出现 members
  const after = JSON.parse(result.state.document);
  const afterTable = after.definitions.find(
    (one: { id: string }) => one.id === "table");
  assert.equal(afterTable.body.capacities.members, undefined,
    "不得把缺省改写成 0 或其它值");
});


test("数值等价写法按 Number 契约保存成规范数字", () => {
  // QA-EC07-01：R49-02b 的契约是「去空白 → Number → 非负安全整数」，
  // 不要求原始拼写逐字保留。等价写法都应接受，并保存成规范数字。
  // （我曾额外加了字符串往返相等限制把它们误拒，还写了测试把错误当预期。）
  const before = methodState();
  const equivalents: Array<[string, number]> = [
    ["03", 3],
    ["+3", 3],
    ["3.0", 3],
    ["1e3", 1000],
    [" 3 ", 3],
    ["0", 0],
  ];
  for (const [text, expected] of equivalents) {
    const result = editRegionMemberCapacity(before, "table", text);
    assert.deepEqual(result.diagnostics, [],
      `${JSON.stringify(text)} 应被接受，实际 ${JSON.stringify(result.diagnostics)}`);
    assert.equal(capacityOf(result.state.document, "table"), expected,
      `${JSON.stringify(text)} 应保存为 ${expected}`);
  }
});

// ===================== 40-2 应用时验证全部引用 =====================

function docWithBindingTargets(binding?: unknown) {
  const element: Record<string, unknown> = {
    id: "e1", kind: "text", x: 0, y: 0, width: 120, height: 60, zIndex: 0,
    style: { text: "直接甲" },
  };
  if (binding !== undefined) element.binding = binding;
  return {
    schemaVersion: "1.0.0", semanticVersion: "0.2.0", packageId: "p", revision: 1,
    definitions: [{ id: "matA", kind: "material", body: { appearance: {
      version: "1.0.0",
      forms: [{ formId: "正面", faces: [{ faceId: "上", style: { text: "甲面" } }] }],
    } } }],
    presentation: { canvas: { width: 320, height: 200 }, elements: [element] },
  };
}

const GOOD_REF = { definitionRef: { kind: "material", id: "matA" },
  formId: "正面", faceId: "上" };

test("40-2 合法引用可以应用", () => {
  const doc = docWithBindingTargets({ appearance: GOOD_REF });
  const state = open(doc as never, {});
  const draft = presentationForm.readPresentationDraft(state.document);
  const out = applyPresentation(state, draft);
  assert.deepEqual(out.diagnostics, []);
  const after = JSON.parse(out.state.document);
  assert.deepEqual(after.presentation.elements[0].binding.appearance, GOOD_REF);
});

test("40-2 失效引用（目标不存在）被拒绝且不写 document", () => {
  const doc = docWithBindingTargets({
    appearance: { definitionRef: { kind: "material", id: "ghost" },
      formId: "正面", faceId: "上" },
  });
  const state = open(doc as never, {});
  const draft = presentationForm.readPresentationDraft(state.document);
  const out = applyPresentation(state, draft);
  assert.ok(out.diagnostics.length > 0, "失效引用必须被拒");
  assert.match(String(out.diagnostics[0]?.message), /找不到定义/);
  assert.equal(out.state, state, "失败必须返原 state");
  // document 里**原引用保留**（不自动回落、不被清掉）
  const after = JSON.parse(out.state.document);
  assert.equal(after.presentation.elements[0].binding.appearance.definitionRef.id, "ghost");
});

test("40-2 引用里 form/face 不存在也拒绝", () => {
  for (const ref of [
    { definitionRef: { kind: "material", id: "matA" }, formId: "没有", faceId: "上" },
    { definitionRef: { kind: "material", id: "matA" }, formId: "正面", faceId: "没有" },
  ]) {
    const doc = docWithBindingTargets({ appearance: ref });
    const state = open(doc as never, {});
    const draft = presentationForm.readPresentationDraft(state.document);
    const out = applyPresentation(state, draft);
    assert.ok(out.diagnostics.length > 0, JSON.stringify(ref));
    assert.equal(out.state, state);
  }
});

test("40-2 没有引用时一切照旧（不影响旧功能）", () => {
  const doc = docWithBindingTargets();
  const state = open(doc as never, {});
  const draft = presentationForm.readPresentationDraft(state.document);
  const out = applyPresentation(state, draft);
  assert.deepEqual(out.diagnostics, []);
});

test("R126 显式 null 的 binding.appearance 非法（不当未配置）", () => {
  const doc = docWithBindingTargets({ appearance: null });
  const state = open(doc as never, {});
  const draft = presentationForm.readPresentationDraft(state.document);
  const out = applyPresentation(state, draft);
  assert.ok(out.diagnostics.length > 0, "显式 null 必须被拒");
  assert.match(String(out.diagnostics[0]?.message), /不能是 null/);
  assert.equal(out.state, state, "失败返原 state");
});

test("R126 没有 appearance 成员视为未配置（合法）", () => {
  const doc = docWithBindingTargets({ other: 1 });
  const state = open(doc as never, {});
  const draft = presentationForm.readPresentationDraft(state.document);
  const out = applyPresentation(state, draft);
  assert.deepEqual(out.diagnostics, [], "只有其他 binding 成员是合法的");
});

// ===================== R128 VISIBILITY01（最终应用检查所有条件）=====================

function docVisX(actorVisibility: unknown) {
  return {
    schemaVersion: "1.0.0", semanticVersion: "0.2.0", packageId: "p", revision: 1,
    presentation: {
      canvas: { width: 320, height: 200 },
      elements: [
        { id: "e1", kind: "text", x: 0, y: 0, width: 10, height: 10, zIndex: 0 },
        { id: "e2", kind: "text", x: 20, y: 0, width: 10, height: 10, zIndex: 0 },
      ],
      actorVisibility,
    },
  };
}

test("R128 VISIBILITY01 有坏的未选条件时 applyPresentation 拒绝", () => {
  // e2 的条件坏（actors 含数字），作者只操作 e1
  const doc = docVisX([
    { elementId: "e1", actors: ["A"] },
    { elementId: "e2", actors: ["B", 7] },
  ]);
  const state = open(doc as never, {});
  const draft = presentationForm.readPresentationDraft(state.document);
  const out = applyPresentation(state, draft);
  assert.ok(out.diagnostics.length > 0,
    "**坏的未选条件也不许写进 document**：" + JSON.stringify(out.diagnostics));
  assert.match(String(out.diagnostics[0]?.where), /actorVisibility/);
  assert.equal(out.state, state, "失败返原 state");
});

test("R128 VISIBILITY01 重复条目时 applyPresentation 拒绝", () => {
  const doc = docVisX([
    { elementId: "e1", actors: ["A"] },
    { elementId: "e1", actors: ["B"] },
  ]);
  const state = open(doc as never, {});
  const draft = presentationForm.readPresentationDraft(state.document);
  const out = applyPresentation(state, draft);
  assert.ok(out.diagnostics.length > 0, "重复条目必须拒绝");
  assert.match(String(out.diagnostics[0]?.message), /重复/);
});

test("R128 VISIBILITY01 全部条件合法时仍可应用", () => {
  const doc = docVisX([
    { elementId: "e1", actors: ["A"] },
    { elementId: "e2", actors: [] },
  ]);
  const state = open(doc as never, {});
  const draft = presentationForm.readPresentationDraft(state.document);
  const out = applyPresentation(state, draft);
  assert.deepEqual(out.diagnostics, [], JSON.stringify(out.diagnostics));
});

// ===================== 43-1：物料定义改名薄封装 =====================

function docForRenameMaterial() {
  return {
    schemaVersion: "1.0.0", semanticVersion: "0.2.0", packageId: "p", revision: 1,
    definitions: [
      { id: "matA", kind: "material", body: { appearance: { version: "1.0.0", forms: [
        { formId: "front", faces: [{ faceId: "up", style: { text: "F" } }] }] } } },
      { id: "regionX", kind: "region" },
    ],
    presentation: {
      canvas: { width: 320, height: 200 },
      elements: [{ id: "e1", kind: "text", x: 5, y: 6, width: 10, height: 10, zIndex: 0,
        style: { text: "直接" },
        binding: { appearance: { definitionRef: { kind: "material", id: "matA" },
          formId: "front", faceId: "up" } } }],
    },
  };
}

test("43-1 改名成功：**只替换 document**，其他 PageState 字段与 assetContents 保留", () => {
  const state = open(docForRenameMaterial() as never, {});
  const marks = {
    queryId: state.queryId, exitId: state.exitId, form: state.form,
    notice: state.notice, diagnostics: state.diagnostics,
    assetContents: state.assetContents,
  };
  const out = renameMaterialDefinition(state, "matA", "matZ");
  assert.deepEqual(out.diagnostics, [], JSON.stringify(out.diagnostics));
  const doc = JSON.parse(out.state.document);
  assert.ok(doc.definitions.some((d: { id: string }) => d.id === "matZ"), "新 id 存在");
  assert.ok(!doc.definitions.some((d: { id: string }) => d.id === "matA"), "旧 id 消失");
  const el = doc.presentation.elements[0];
  assert.equal(el.binding.appearance.definitionRef.id, "matZ", "**引用跟着改**");
  assert.equal(el.x, 5, "几何不动");
  // 其他 PageState 字段原样
  assert.equal(out.state.queryId, marks.queryId);
  assert.equal(out.state.exitId, marks.exitId);
  assert.equal(out.state.form, marks.form);
  assert.equal(out.state.notice, marks.notice);
  assert.equal(out.state.assetContents, marks.assetContents, "**assetContents 保留**");
});

test("43-1 同 id → 返回**原 state**（不是错误）", () => {
  const state = open(docForRenameMaterial() as never, {});
  const out = renameMaterialDefinition(state, "matA", "matA");
  assert.deepEqual(out.diagnostics, []);
  assert.equal(out.state, state, "原 state 原样返回");
});

test("43-1 旧 id 不存在 → 具名拒绝且返原 state", () => {
  const state = open(docForRenameMaterial() as never, {});
  const out = renameMaterialDefinition(state, "nope", "matZ");
  assert.ok(out.diagnostics.length > 0);
  assert.match(String(out.diagnostics[0]?.message), /没有定义 nope/);
  assert.equal(out.state, state);
});

test("43-1 kind 不是 material → 具名拒绝", () => {
  const state = open(docForRenameMaterial() as never, {});
  const out = renameMaterialDefinition(state, "regionX", "regionY");
  assert.ok(out.diagnostics.length > 0);
  assert.match(String(out.diagnostics[0]?.message), /只改物料定义/);
  assert.equal(out.state, state);
});

test("43-1 旧 id 重复 → 具名拒绝（要求唯一）", () => {
  const doc = docForRenameMaterial();
  doc.definitions.push({ id: "matA", kind: "material" });
  const state = open(doc as never, {});
  const out = renameMaterialDefinition(state, "matA", "matZ");
  assert.ok(out.diagnostics.length > 0);
  assert.match(String(out.diagnostics[0]?.message), /重复 2 处/);
  assert.equal(out.state, state);
});

test("43-1 新 id 冲突 → 复用创建入口的检查并拒绝", () => {
  const state = open(docForRenameMaterial() as never, {});
  const out = renameMaterialDefinition(state, "matA", "regionX");
  assert.ok(out.diagnostics.length > 0);
  assert.match(String(out.diagnostics[0]?.message), /已存在同 id/);
  assert.equal(out.state, state);
});

test("43-1 新 id 写法非法 → 复用创建入口的 parseId 拒绝", () => {
  const state = open(docForRenameMaterial() as never, {});
  const out = renameMaterialDefinition(state, "matA", "");
  assert.ok(out.diagnostics.length > 0, "空 id 必须拒绝");
  assert.equal(out.state, state);
});

// ===================== R134：pageState 的精确身份 =====================

test("R134 精确身份：renameMaterialDefinition 的 definitionId 带空白 → 拒绝", () => {
  const state = open(docForRenameMaterial() as never, {});
  const out = renameMaterialDefinition(state, " matA ", "matZ");
  assert.ok(out.diagnostics.length > 0, "「 matA 」不是已存在的身份");
  assert.equal(out.state, state, "失败返原 state");
  assert.match(String(out.diagnostics[0]?.message), /没有定义/);
});
