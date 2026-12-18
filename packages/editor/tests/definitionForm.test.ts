/**
 * EC-NEXT-09 09-1：定义创建适配（局部语义）。
 *
 * 覆盖 QUEUE 09-1/09-2：
 * - `readDefinitionTargets` 读当前文档的卡牌/区域与容量；
 * - `addDefinitionFromForm` 只构造、不写文档；`region` 沿
 *   `fields:["members"]` + `body.capacities.members`；`card` 不伪造业务属性；
 * - 容量非负安全整数；非法输入**保留原文档**；
 * - id 冲突**沿用既有检查**拒绝。
 *
 * **已知契约限制（见 SUBMISSION 的阻塞登记）：**
 * 0.2.0 的 `definitionKind` 枚举**不含 `card`**，所以含 `card` 的包会被
 * `readProjectFile`（08）拒绝。本文件只测**适配层**行为，不掩盖该冲突。
 */
import { test } from "node:test";
import assert from "node:assert/strict";
import "./support/installDeps.ts";

import {
  addDefinitionFromForm,
  renameDefinitionFromForm,
  createDefinition,
  readDefinitionTargets,
  regionCapacity,
} from "../src/rules-v1/definitionForm.ts";
import { multiRegionCapacityDemoPackage } from "../src/rules-v1/multiDemo.ts";
import type { AuthorPackage } from "@cardgame/project-model/rules-v1";

function base(): AuthorPackage {
  return multiRegionCapacityDemoPackage();
}

test("readDefinitionTargets 读出既有区域与容量、卡牌与已用 id", () => {
  const targets = readDefinitionTargets(base());
  assert.deepEqual(targets.cards, ["a", "b", "c"]);  // material 承载
  assert.deepEqual(targets.regions, [
    { id: "tableA", capacity: 3 },
    { id: "tableB", capacity: 1 },
  ]);
  assert.ok(targets.usedIds.includes("game"));
  assert.ok(targets.usedIds.includes("tableA"));
});

test("regionCapacity 读不到时返回 null", () => {
  assert.equal(regionCapacity({ kind: "card", id: "x" } as never), null);
  assert.equal(regionCapacity({
    kind: "region", id: "r", fields: ["members"],
    body: { capacities: { members: 0 } },
  } as never), 0);
});

test("region 构造沿既有形状：fields=[members] + body.capacities.members", () => {
  const built = addDefinitionFromForm(base(), {
    id: "tableC", kind: "region", capacity: "1",
  });
  assert.deepEqual(built.diagnostics, []);
  assert.equal(built.definition?.kind, "region");
  assert.equal(built.definition?.id, "tableC");
  assert.deepEqual(built.definition?.fields, ["members"]);
  assert.deepEqual(built.definition?.body, { capacities: { members: 1 } });
});

test("容量 0 合法（显式 0 ≠ 未填）", () => {
  const built = addDefinitionFromForm(base(), {
    id: "tableZero", kind: "region", capacity: "0",
  });
  assert.deepEqual(built.diagnostics, []);
  assert.deepEqual(built.definition?.body, { capacities: { members: 0 } });
});

test("material 不伪造业务属性：只有 kind 与 id", () => {
  // 规则书：卡牌属物料（DefinitionKind=material；card 是 ObjectKind）
  const built = addDefinitionFromForm(base(), { id: "d", kind: "material" });
  assert.deepEqual(built.diagnostics, []);
  assert.deepEqual(built.definition, { kind: "material", id: "d" });
});

for (const bad of ["", "-1", "abc", "1 2", "Infinity"]) {
  test(`非法容量「${bad}」被拒绝`, () => {
    const built = addDefinitionFromForm(base(), {
      id: "tableBad", kind: "region", capacity: bad,
    });
    assert.equal(built.definition, null, `「${bad}」不应产出定义`);
    assert.ok(built.diagnostics.length > 0);
  });
}

test("非法容量时 createDefinition 保留原文档", () => {
  const doc = base();
  const before = JSON.stringify(doc);
  const result = createDefinition(doc, { id: "t", kind: "region", capacity: "-2" });
  assert.ok(result.diagnostics.length > 0);
  assert.equal(JSON.stringify(result.document), before, "文档不得改变");
});

test("空 id / 含空白 id 被拒绝", () => {
  for (const id of ["", "   ", "a b"]) {
    const built = addDefinitionFromForm(base(), { id, kind: "material" });
    assert.equal(built.definition, null, `id「${id}」应被拒绝`);
  }
});

test("id 冲突沿用既有检查拒绝，且文档不变", () => {
  const doc = base();
  const before = JSON.stringify(doc);
  const built = addDefinitionFromForm(doc, { id: "tableA", kind: "region", capacity: "2" });
  assert.equal(built.definition, null);
  assert.match(built.diagnostics[0]?.message ?? "", /已存在/);
  const result = createDefinition(doc, { id: "tableA", kind: "region", capacity: "2" });
  assert.equal(JSON.stringify(result.document), before);
});

test("不支持的 kind 被拒绝（EC-NEXT-22 起为 material/region/real_state/player）", () => {
  // 22-1 按计划扩展了可创建种类：`real_state` 与 `player` 现在是**支持**的。
  // 这里只断言真正不支持的仍被拒绝；两种新增种类的完整行为见
  // definitionField.test.ts（创建形状、字段追加、拒绝口径）。
  for (const kind of ["asset", "card", ""]) {
    const built = addDefinitionFromForm(base(), { id: "x", kind });
    assert.equal(built.definition, null, `kind「${kind}」应被拒绝`);
  }
});

test("createDefinition 保留查询、流程、事件与其他定义", () => {
  const doc = base();
  const result = createDefinition(doc, { id: "tableC", kind: "region", capacity: "2" });
  assert.deepEqual(result.diagnostics, []);
  const after = result.document;
  const ids = (after.definitions ?? []).map((d) => String(d.id));
  assert.ok(ids.includes("tableC"), "新区域应在 definitions 中");
  assert.ok(ids.includes("tableA") && ids.includes("game"), "既有定义保留");
  assert.deepEqual(
    (after.queries ?? []).map((q) => (q as { id: string }).id),
    (doc.queries ?? []).map((q) => (q as { id: string }).id),
    "查询保留",
  );
  assert.deepEqual(
    (after.flows ?? []).map((f) => (f as { id: string }).id),
    (doc.flows ?? []).map((f) => (f as { id: string }).id),
    "流程保留",
  );
});

test("region 创建后能被 readDefinitionTargets 读回容量", () => {
  const result = createDefinition(base(), { id: "tableC", kind: "region", capacity: "2" });
  const targets = readDefinitionTargets(result.document);
  assert.deepEqual(
    targets.regions.find((r) => r.id === "tableC"),
    { id: "tableC", capacity: 2 },
  );
});

// ===================== 43-1：定义改名纯封装 =====================

function docForRename() {
  return {
    schemaVersion: "1.0.0", semanticVersion: "0.2.0", packageId: "p", revision: 1,
    definitions: [
      { id: "matA", kind: "material", body: { appearance: { version: "1.0.0", forms: [
        { formId: "front", faces: [{ faceId: "up", style: { text: "F" } }] }] } } },
      { id: "other", kind: "material" },
    ],
    presentation: {
      canvas: { width: 320, height: 200 },
      elements: [{ id: "e1", kind: "text", x: 5, y: 6, width: 10, height: 10, zIndex: 0,
        style: { text: "直接" },
        binding: { appearance: { definitionRef: { kind: "material", id: "matA" },
          formId: "front", faceId: "up" } } }],
    },
  } as never;
}

test("43 改名成功：定义 id 变了，**引用原子跟着改**，几何与直接样式不动", () => {
  const out = renameDefinitionFromForm(docForRename(), { fromId: "matA", toId: "matZ" });
  assert.deepEqual(out.diagnostics, [], JSON.stringify(out.diagnostics));
  assert.equal(out.changed, true);
  const doc = out.document as unknown as Record<string, never>;
  const defs = (doc as unknown as { definitions: { id: string }[] }).definitions;
  assert.ok(defs.some((d) => d.id === "matZ"), "新 id 存在");
  assert.ok(!defs.some((d) => d.id === "matA"), "旧 id 不存在");
  const el = (doc as unknown as {
    presentation: { elements: { binding: { appearance: { definitionRef: { id: string } } };
      x: number; style: { text: string } }[] };
  }).presentation.elements[0];
  assert.ok(el, "元素应存在");
  assert.equal(el.binding.appearance.definitionRef.id, "matZ", "**引用跟着改到新 id**");
  assert.equal(el.x, 5, "几何不动");
  assert.equal(el.style.text, "直接", "直接样式不动");
});

test("43 改名：formId/faceId 与其他元素保持", () => {
  const out = renameDefinitionFromForm(docForRename(), { fromId: "matA", toId: "matZ" });
  const el = (out.document as unknown as {
    presentation: { elements: { binding: { appearance: { formId: string; faceId: string } } }[] };
  }).presentation.elements[0];
  assert.ok(el, "元素应存在");
  assert.equal(el.binding.appearance.formId, "front", "formId 不动");
  assert.equal(el.binding.appearance.faceId, "up", "faceId 不动");
});

test("43 新旧相同：changed=false 且**不是错误**", () => {
  const doc = docForRename();
  const out = renameDefinitionFromForm(doc, { fromId: "matA", toId: "matA" });
  assert.deepEqual(out.diagnostics, [], "相同不算错误");
  assert.equal(out.changed, false);
  assert.equal(out.document, doc, "原文档原样返回");
});

test("43 目标不存在：具名拒绝且**返回原文档**", () => {
  const doc = docForRename();
  const out = renameDefinitionFromForm(doc, { fromId: "nope", toId: "matZ" });
  assert.ok(out.diagnostics.length > 0);
  assert.match(String(out.diagnostics[0]?.message), /没有定义 nope/);
  assert.equal(out.changed, false);
  assert.equal(out.document, doc, "失败返回原文档");
});

test("43 新 id 冲突：具名拒绝", () => {
  const doc = docForRename();
  const out = renameDefinitionFromForm(doc, { fromId: "matA", toId: "other" });
  assert.ok(out.diagnostics.length > 0);
  assert.match(String(out.diagnostics[0]?.message), /已存在同 id/);
  assert.equal(out.document, doc);
});

test("43 新 id 写法非法：交给 parseId 拒绝", () => {
  const doc = docForRename();
  const out = renameDefinitionFromForm(doc, { fromId: "matA", toId: "" });
  assert.ok(out.diagnostics.length > 0, "空 id 必须拒绝");
  assert.equal(out.changed, false);
  assert.equal(out.document, doc);
});

test("43 fromId 为空：具名拒绝", () => {
  const doc = docForRename();
  // R134：**旧身份按原字符串精确匹配**，所以"空"指真正的空串；
  // 全空白（"  "）不再被判为"空"，而是"不存在的身份"——见下一条测试。
  const out = renameDefinitionFromForm(doc, { fromId: "", toId: "matZ" });
  assert.ok(out.diagnostics.length > 0);
  assert.match(String(out.diagnostics[0]?.message), /不能为空/);
});

test("43 fromId 全空白：按**不存在的身份**拒绝（不是当空串）", () => {
  const doc = docForRename();
  const out = renameDefinitionFromForm(doc, { fromId: "  ", toId: "matZ" });
  assert.ok(out.diagnostics.length > 0);
  assert.match(String(out.diagnostics[0]?.message), /没有定义/);
  assert.equal(out.document, doc, "失败不得修改任何目标");
});

// ===================== R134：唯一目标与精确身份 =====================

function docDupMat() {
  return {
    schemaVersion: "1.0.0", semanticVersion: "0.2.0", packageId: "p", revision: 1,
    definitions: [
      { id: "matA", kind: "material" },
      { id: "matA", kind: "material" },
    ],
  } as never;
}

test("R134 旧 id 唯一：定义里两条 matA → **拒绝**且不改文档", () => {
  const doc = docDupMat();
  const out = renameDefinitionFromForm(doc, { fromId: "matA", toId: "matZ" });
  assert.ok(out.diagnostics.length > 0, "**重复旧 id 必须拒绝**（原来会把两条都改成 matZ）");
  assert.match(String(out.diagnostics[0]?.message), /重复 2 处/);
  assert.equal(out.changed, false);
  assert.equal(out.document, doc, "失败不得修改任何目标");
});

test("R134 旧 id 唯一：same-id 无操作**也先过唯一检查**", () => {
  const doc = docDupMat();
  const out = renameDefinitionFromForm(doc, { fromId: "matA", toId: "matA" });
  assert.ok(out.diagnostics.length > 0,
    "**same-id 无操作也必须先拒绝重复身份**：" + JSON.stringify(out.diagnostics));
  assert.equal(out.changed, false);
});

test("R134 精确身份：fromId 带空白「 matA 」→ **不改名**（trim 不得换对象）", () => {
  const doc = {
    schemaVersion: "1.0.0", semanticVersion: "0.2.0", packageId: "p", revision: 1,
    definitions: [{ id: "matA", kind: "material" }],
  } as never;
  const out = renameDefinitionFromForm(doc, { fromId: " matA ", toId: "matZ" });
  assert.ok(out.diagnostics.length > 0,
    "**「 matA 」不是已存在的身份，必须拒绝**（原来会误改名）");
  assert.equal(out.changed, false);
  assert.equal(out.document, doc, "失败不得修改任何目标");
  assert.match(String(out.diagnostics[0]?.message), /没有定义/);
});
