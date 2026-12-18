/**
 * EC-NEXT-39-3 测试：PageState 应用物料牌面配置。
 *
 * 重点：**先保留旧 body 再替换 appearance**；保 assetContents、其他定义、fields 与规则；
 * 失败返原 state。
 */
import { test } from "node:test";
import assert from "node:assert/strict";
import "./support/installDeps.ts";

import type { AuthorPackage } from "@cardgame/project-model/rules-v1";
import { applyMaterialAppearance, open } from "../src/rules-v1/pageState.ts";
import {
  addMaterialFace,
  addMaterialForm,
  createMaterialAppearanceDraft,
  rebuildMaterialAppearanceDraft,
  editMaterialFace,
} from "../src/rules-v1/materialAppearanceForm.ts";

const assets = [{ assetId: "hero", mediaType: "image/png", contentDigest: "sha256:a",
  packagePath: "assets/hero.png" }];

function baseDoc(extraDefinition: Record<string, unknown> = {}) {
  return {
    schemaVersion: "1.0.0", semanticVersion: "0.2.0", packageId: "p", revision: 1,
    metadata: { author: "甲", rulesVersion: "R4" },
    assets,
    // **真实 schema 的 definitions 是数组**
    definitions: [
      {
        id: "matA", kind: "material",
        body: { note: "保留我", capacities: { members: 2 } },
      },
      { id: "other", kind: "material", body: { note: "另一个" } },
      { id: "cardC", kind: "card", body: {} },
      ...Object.values(extraDefinition),
    ],
    flows: { main: { steps: [{ kind: "end" }] } },
    queries: { iq: { id: "iq", reads: [] } },
  } as unknown as AuthorPackage;
}

test("39-3 成功应用：写入 appearance，保旧 body 其他成员", () => {
  const state = open(baseDoc(), {});
  const draft0 = createMaterialAppearanceDraft(state.document, "matA");
  const withForm = addMaterialForm(draft0, "正面");
  const withFace = addMaterialFace(withForm.draft, "正面", "上");
  const edited = editMaterialFace(
    withFace.draft, "正面", "上", { text: "甲面", color: "#ff0000" }, assets);

  const out = applyMaterialAppearance(state, "matA", edited.draft);
  assert.deepEqual(out.diagnostics, []);

  const doc = JSON.parse(out.state.document);
  const body = doc.definitions.find((one: Record<string, unknown>) => one.id === "matA").body;
  assert.equal(body.appearance.version, "1.0.0");
  assert.equal(body.appearance.forms[0].formId, "正面");
  assert.equal(body.appearance.forms[0].faces[0].faceId, "上");
  assert.equal(body.appearance.forms[0].faces[0].style.text, "甲面");
  // **旧 body 其他成员必须保留**
  assert.equal(body.note, "保留我");
  assert.equal(body.capacities.members, 2);
});

test("39-3 保其他定义、fields、流程、查询与 metadata", () => {
  const state = open(baseDoc(), {});
  const draft0 = createMaterialAppearanceDraft(state.document, "matA");
  const added = addMaterialForm(draft0, "正面");
  const out = applyMaterialAppearance(state, "matA", added.draft);
  assert.deepEqual(out.diagnostics, []);

  const before = JSON.parse(state.document);
  const after = JSON.parse(out.state.document);
  const pick = (bag: Record<string, unknown>, id: string) =>
    (bag.definitions as Record<string, unknown>[])
      .find((one) => one.id === id);
  assert.deepEqual(pick(after, "other"), pick(before, "other"));
  assert.deepEqual(pick(after, "cardC"), pick(before, "cardC"));
  assert.deepEqual(after.flows, before.flows);
  assert.deepEqual(after.queries, before.queries);
  assert.deepEqual(after.metadata, before.metadata);
  assert.deepEqual(after.assets, before.assets);
});

test("39-3 保 assetContents", () => {
  const contents = { "assets/hero.png": { packagePath: "assets/hero.png",
    mediaType: "image/png" as const, contentDigest: "sha256:a", dataBase64: "AA==" } };
  const state = open(baseDoc(), contents);
  const draft0 = createMaterialAppearanceDraft(state.document, "matA");
  const added = addMaterialForm(draft0, "正面");
  const out = applyMaterialAppearance(state, "matA", added.draft);
  assert.deepEqual(out.diagnostics, []);
  assert.deepEqual(out.state.assetContents, contents, "assetContents 必须原样");
});

test("39-3 定义 id 为空 / 不一致 被拒绝并保 state", () => {
  const state = open(baseDoc(), {});
  const draft0 = createMaterialAppearanceDraft(state.document, "matA");

  const empty = applyMaterialAppearance(state, "", draft0);
  assert.ok(empty.diagnostics.some((one) => /请先选择一个物料定义/.test(one.message)));
  assert.equal(empty.state, state);

  const mismatch = applyMaterialAppearance(state, "other", draft0);
  assert.ok(mismatch.diagnostics.some((one) => /与要应用的定义/.test(one.message)));
  assert.equal(mismatch.state, state);
});

test("39-3 非 material 定义被拒绝", () => {
  const state = open(baseDoc(), {});
  const draft0 = createMaterialAppearanceDraft(state.document, "cardC");
  const out = applyMaterialAppearance(state, "cardC", draft0);
  assert.ok(out.diagnostics.length > 0, JSON.stringify(out.diagnostics));
  assert.equal(out.state, state);
});

test("39-3 找不到定义被拒绝", () => {
  const state = open(baseDoc(), {});
  const draft0 = createMaterialAppearanceDraft(state.document, "matA");
  const out = applyMaterialAppearance(state, "nope", draft0);
  assert.ok(out.diagnostics.length > 0);
  assert.equal(out.state, state);
});

test("39-3 草稿有未解决诊断时不应用、保 state", () => {
  const state = open(baseDoc(), {});
  const draft0 = createMaterialAppearanceDraft(state.document, "matA");
  const withForm = addMaterialForm(draft0, "正面");
  const withFace = addMaterialFace(withForm.draft, "正面", "上");
  const bad = editMaterialFace(withFace.draft, "正面", "上", { color: "zzz" }, assets);

  const out = applyMaterialAppearance(state, "matA", bad.draft);
  assert.ok(out.diagnostics.length > 0);
  assert.equal(out.state, state, "失败必须返原 state");
});

test("39-3 再次应用只改目标面，另一面保持", () => {
  const state = open(baseDoc(), {});
  // 先建两个面
  const d0 = createMaterialAppearanceDraft(state.document, "matA");
  const f1 = addMaterialForm(d0, "正面");
  const a1 = addMaterialFace(f1.draft, "正面", "上");
  const a2 = addMaterialFace(a1.draft, "正面", "下");
  const e1 = editMaterialFace(a2.draft, "正面", "上", { text: "甲" }, assets);
  const e2 = editMaterialFace(e1.draft, "正面", "下", { text: "乙" }, assets);
  const applied = applyMaterialAppearance(state, "matA", e2.draft);
  assert.deepEqual(applied.diagnostics, []);

  // 重读后只改「上」
  const reread = createMaterialAppearanceDraft(applied.state.document, "matA");
  const change = editMaterialFace(reread, "正面", "上", { text: "甲改" }, assets);
  const again = applyMaterialAppearance(applied.state, "matA", change.draft);
  assert.deepEqual(again.diagnostics, []);

  const doc = JSON.parse(again.state.document);
  const faces = doc.definitions.find((one: Record<string, unknown>) => one.id === "matA")
    .body.appearance.forms[0].faces;
  assert.equal(faces[0].style.text, "甲改");
  assert.equal(faces[1].style.text, "乙", "另一面不得被改");
});

test("APPEARANCE03 两个同 id 定义时应用被拒且不改任何定义", () => {
  const doc = {
    schemaVersion: "1.0.0", semanticVersion: "0.2.0", packageId: "p", revision: 1,
    metadata: { author: "甲", rulesVersion: "R4" },
    definitions: [
      { id: "matA", kind: "material", body: { note: "keep" } },
      { id: "matA", kind: "material", body: { note: "second body" } },
    ],
    flows: { main: { steps: [{ kind: "end" }] } },
    queries: { iq: { id: "iq", reads: [] } },
  } as unknown as AuthorPackage;
  const state = open(doc, {});
  const draft0 = createMaterialAppearanceDraft(state.document, "matA");
  const added = addMaterialForm(draft0, "正面");

  const out = applyMaterialAppearance(state, "matA", added.draft);
  assert.ok(out.diagnostics.length > 0, "重复目标必须被拒");
  assert.match(String(out.diagnostics[0]?.message), /定义 id 重复/);
  assert.equal(out.state, state, "失败必须返原 state，不能改任何定义");

  // 两个定义的 body 都保持原样
  const after = JSON.parse(state.document);
  assert.equal(after.definitions[0].body.note, "keep");
  assert.equal(after.definitions[1].body.note, "second body");
  assert.equal(after.definitions[0].body.appearance, undefined);
  assert.equal(after.definitions[1].body.appearance, undefined);
});

test("R123-3 缺省未编辑的定义应用后不建立空 appearance", () => {
  const document = {
    schemaVersion: "1.0.0", semanticVersion: "0.2.0", packageId: "p", revision: 1,
    metadata: { author: "甲", rulesVersion: "R4" },
    definitions: [{ id: "matB", kind: "material", body: { note: "原 body" } }],
    flows: { main: { steps: [{ kind: "end" }] } },
    queries: { iq: { id: "iq", reads: [] } },
  } as unknown as AuthorPackage;
  const state = open(document, {});
  const draft = createMaterialAppearanceDraft(state.document, "matB");
  assert.equal(draft.present, false);
  assert.equal(draft.dirty, false);

  const out = applyMaterialAppearance(state, "matB", draft);
  assert.deepEqual(out.diagnostics, [], "无操作不该报错");
  // **document 必须一字未改**：不能凭空建立空 appearance
  const before = JSON.parse(state.document);
  const after = JSON.parse(out.state.document);
  assert.equal(after.definitions[0].body.appearance, undefined,
    "**缺省未编辑时应用不得建立空 appearance**");
  assert.equal(after.definitions[0].body.note, "原 body");
  assert.deepEqual(after.definitions, before.definitions, "定义应完全不变");
});

// ===================== R127：应用时覆盖"重建移除被引用目标" =====================

function docWithLayoutRef() {
  return {
    schemaVersion: "1.0.0", semanticVersion: "0.2.0", packageId: "p", revision: 1,
    definitions: [{ id: "m", kind: "material", body: {
      note: "保留我",
      appearance: { version: "1.0.0", forms: [
        { formId: "正面", faces: [{ faceId: "上", style: { text: "甲面" } }] },
      ] },
    } }],
    presentation: {
      canvas: { width: 320, height: 200 },
      elements: [{ id: "e1", kind: "text", x: 0, y: 0, width: 10, height: 10, zIndex: 0,
        style: { text: "直接1" },
        binding: { appearance: { definitionRef: { kind: "material", id: "m" },
          formId: "正面", faceId: "上" } } }],
    },
  };
}

test("R127 重建清空被引用的形态后应用 → 具名拒绝且不写 document", () => {
  const doc = docWithLayoutRef();
  const state = open(doc as never, {});
  const draft = createMaterialAppearanceDraft(state.document, "m");
  // **结构重建**：把 forms 清空（不经过 removeMaterialForm，所以草稿层拒绝不了）
  const rebuilt = rebuildMaterialAppearanceDraft(draft);
  const out = applyMaterialAppearance(state, "m", rebuilt);
  assert.ok(out.diagnostics.length > 0, "必须拒绝：" + JSON.stringify(out.diagnostics));
  assert.match(String(out.diagnostics[0]?.message), /破坏布局的牌面引用/);
  assert.match(String(out.diagnostics[0]?.message), /解除/);
  assert.equal(out.state, state, "**失败返原 state，不写 document**");
});

test("R127 重建清空**未被引用**的形态后应用仍可进行", () => {
  const doc = docWithLayoutRef();
  // 让布局不引用任何牌面
  delete (doc.presentation.elements[0] as Record<string, unknown>).binding;
  const state = open(doc as never, {});
  const draft = createMaterialAppearanceDraft(state.document, "m");
  const rebuilt = rebuildMaterialAppearanceDraft(draft);
  const out = applyMaterialAppearance(state, "m", rebuilt);
  assert.deepEqual(out.diagnostics, [], JSON.stringify(out.diagnostics));
  assert.notEqual(out.state.document, state.document, "应写入新文档");
  const after = JSON.parse(out.state.document);
  assert.deepEqual(after.definitions[0].body.appearance.forms, [], "forms 已清空");
  assert.equal(after.definitions[0].body.note, "保留我", "**body 其他成员保留**");
});

test("R127 正常编辑（保留被引用的形态）应用不受影响", () => {
  const doc = docWithLayoutRef();
  const state = open(doc as never, {});
  const draft = createMaterialAppearanceDraft(state.document, "m");
  const edited = editMaterialFace(draft, "正面", "上", { text: "改后甲面" }, []);
  const out = applyMaterialAppearance(state, "m", edited.draft);
  assert.deepEqual(out.diagnostics, [], JSON.stringify(out.diagnostics));
  const after = JSON.parse(out.state.document);
  const face = after.definitions[0].body.appearance.forms[0].faces[0];
  assert.equal(face.style.text, "改后甲面");
  assert.equal(after.presentation.elements[0].binding.appearance.formId, "正面",
    "引用不受影响");
});

// ===================== R129：引用校验限定到本定义 =====================

function docTwoMaterials() {
  return {
    schemaVersion: "1.0.0", semanticVersion: "0.2.0", packageId: "p", revision: 1,
    definitions: [
      { id: "matA", kind: "material", body: { appearance: {
        version: "1.0.0", forms: [{ formId: "front",
          faces: [{ faceId: "up", style: { text: "A edited" } }] }] } } },
      { id: "matB", kind: "material", body: { appearance: {
        version: "1.0.0", forms: [{ formId: "other",
          faces: [{ faceId: "there", style: { text: "B" } }] }] } } },
    ],
    presentation: {
      canvas: { width: 320, height: 200 },
      elements: [
        { id: "e1", kind: "text", x: 0, y: 0, width: 10, height: 10, zIndex: 0,
          binding: { appearance: { definitionRef: { kind: "material", id: "matA" },
            formId: "front", faceId: "up" } } },
        // e2 **故意**引用 matB 里不存在的面（坏引用）
        { id: "e2", kind: "text", x: 20, y: 0, width: 10, height: 10, zIndex: 0,
          binding: { appearance: { definitionRef: { kind: "material", id: "matB" },
            formId: "other", faceId: "missing" } } },
      ],
    },
  };
}

test("R129 只校验本定义：另一物料有坏引用时，本物料合法改字仍可应用", () => {
  const doc = docTwoMaterials();
  const state = open(doc as never, {});
  const draft = createMaterialAppearanceDraft(state.document, "matA");
  const edited = editMaterialFace(draft, "front", "up", { text: "SAFE REPAIR" }, []);
  const out = applyMaterialAppearance(state, "matA", edited.draft);
  assert.deepEqual(out.diagnostics, [],
    "**不能被 matB 的历史坏引用连坐**：" + JSON.stringify(out.diagnostics));
  const after = JSON.parse(out.state.document);
  const face = after.definitions.find((d: { id: string }) => d.id === "matA")
    .body.appearance.forms[0].faces[0];
  assert.equal(face.style.text, "SAFE REPAIR", "改字生效");
  // **matB 的原错保留**（供作者单独修）
  const bRef = after.presentation.elements.find((e: { id: string }) => e.id === "e2").binding.appearance;
  assert.equal(bRef.faceId, "missing", "matB 的坏引用原样保留，不擅自改");
});

test("R129 只校验本定义：本定义被重建清空时仍拒绝", () => {
  const doc = docTwoMaterials();
  const state = open(doc as never, {});
  const draft = createMaterialAppearanceDraft(state.document, "matA");
  const rebuilt = rebuildMaterialAppearanceDraft(draft);
  const out = applyMaterialAppearance(state, "matA", rebuilt);
  assert.ok(out.diagnostics.length > 0, "重建清空被引用的形态仍必须拒绝");
  assert.match(String(out.diagnostics[0]?.message), /破坏布局的牌面引用/);
  assert.equal(out.state, state, "失败返原 state");
});

test("R129 只校验本定义：没有任何元素引用本定义时，重建可应用", () => {
  const doc = docTwoMaterials();
  // 去掉 e1 的引用 → matA 不再被布局使用
  delete (doc.presentation.elements[0] as Record<string, unknown>).binding;
  const state = open(doc as never, {});
  const draft = createMaterialAppearanceDraft(state.document, "matA");
  const rebuilt = rebuildMaterialAppearanceDraft(draft);
  const out = applyMaterialAppearance(state, "matA", rebuilt);
  assert.deepEqual(out.diagnostics, [], JSON.stringify(out.diagnostics));
  const after = JSON.parse(out.state.document);
  assert.deepEqual(after.definitions.find((d: { id: string }) => d.id === "matA")
    ?.body.appearance.forms, [], "forms 清空");
});
