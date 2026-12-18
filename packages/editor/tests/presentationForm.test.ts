/**
 * EC-NEXT-34 34-1 测试：布局纯草稿层。
 *
 * 覆盖：只读创建 / 明确创建（默认 960×640）/ 追加唯一元素（默认 0,0,120,60,z0）/
 * 数值解析（trim 拒空、Number、finite、integer、**不用 parseInt**）/
 * 整组几何一次成型（失败不落地）/ canvas 只合并两属性 /
 * id 唯一性与 kind 限制 / **保留既有 binding、style 与其他列表**。
 */
import { test } from "node:test";
import assert from "node:assert/strict";
import "./support/installDeps.ts";

import {
  CREATABLE_KINDS,
  DEFAULT_CANVAS,
  DEFAULT_ELEMENT,
  addPresentationElement,
  createPresentationDraft,
  countActorVisibilityEntries,
  editActorVisibility,
  readActorVisibility,
  restoreActorVisibility,
  validateActorVisibilityEntries,
  editMaterialAppearanceBinding,
  editPresentationCanvas,
  editPresentationCanvasInput,
  editPresentationGeometry,
  parseCanvasTexts,
  parseGeometryTexts,
  readPresentationDraft,
  removePresentationElement,
  selectPresentationElement,
  validatePresentationCandidate,
} from "../src/rules-v1/presentationForm.ts";
import type { PresentationDraft } from "../src/rules-v1/presentationForm.ts";
import { visibleElementsFor } from "../src/rules-v1/presentation.ts";

function docWith(presentation: unknown): string {
  return JSON.stringify({
    schemaVersion: "0.2.0", semanticVersion: "0.2.0",
    packageId: "p34", revision: 2,
    definitions: [], flows: [], queries: [], patterns: [], events: [], invocations: [],
    ...(presentation === undefined ? {} : { presentation }),
  });
}

function blank(): PresentationDraft {
  return readPresentationDraft(docWith(undefined));
}

const RICH = {
  canvas: { width: 800, height: 600 },
  elements: [
    { id: "a", kind: "button", x: 10, y: 20, width: 100, height: 40, zIndex: 1,
      binding: { kind: "invocation", invocationId: "inv1" },
      style: { color: "red" } },
    { id: "b", kind: "region", x: 0, y: 0, width: 50, height: 50, zIndex: 0,
      binding: null, style: {} },
  ],
  actorVisibility: [{ elementId: "a", actors: ["p1"] }],
  somethingElse: { keep: true },
};

// ===================== 只读创建 =====================

test("34-1 无布局时 presentation 为 null 且不写回", () => {
  const text = docWith(undefined);
  const draft = readPresentationDraft(text);
  assert.equal(draft.presentation, null);
  assert.equal(draft.dirty, false);
  assert.deepEqual(draft.diagnostics, []);
  assert.equal(draft.selectedElementId, "");
  assert.equal(text, docWith(undefined), "读取不得写回");
});

test("34-1 有布局时读入并选中首元素", () => {
  const draft = readPresentationDraft(docWith(RICH));
  assert.ok(draft.presentation);
  assert.equal(draft.selectedElementId, "a");
  assert.deepEqual(draft.geometryTexts, {
    x: "10", y: "20", width: "100", height: "40", zIndex: "1",
  });
});

test("34-1 文档非法时给 null 草稿而不抛", () => {
  const draft = readPresentationDraft("not json");
  assert.equal(draft.presentation, null);
});

// ===================== 明确创建 =====================

test("34-1 创建布局用默认 960×640", () => {
  const out = createPresentationDraft(blank());
  assert.deepEqual(out.diagnostics, []);
  assert.deepEqual((out.draft.presentation as unknown as { canvas: unknown }).canvas,
    DEFAULT_CANVAS);
  assert.deepEqual((out.draft.presentation as unknown as { elements: unknown[] }).elements, []);
  assert.equal(out.draft.dirty, true);
});

test("34-1 已有布局时创建被拒且不覆盖", () => {
  const draft = readPresentationDraft(docWith(RICH));
  const out = createPresentationDraft(draft);
  assert.ok(out.diagnostics.length > 0);
  assert.deepEqual(out.draft.presentation, draft.presentation);
});

test("34-1 创建可用自定义画布尺寸", () => {
  const out = createPresentationDraft(blank(), "1024", "768");
  assert.deepEqual((out.draft.presentation as unknown as { canvas: unknown }).canvas,
    { width: 1024, height: 768 });
});

test("34-1 画布尺寸非法拒绝", () => {
  // R111-1：**小数合法**（600.5 不是非法值），只有 0/负数/空/非数才拒绝
  for (const [w, h] of [["0", "600"], ["600", "-1"], ["", "600"], ["a", "600"]]) {
    const out = createPresentationDraft(blank(), w, h);
    assert.ok(out.diagnostics.length > 0, `${w}x${h} 应拒绝`);
    assert.equal(out.draft.presentation, null, "失败不得创建");
  }
});

// ===================== 追加元素 =====================

test("34-1 追加元素带默认几何", () => {
  const created = createPresentationDraft(blank()).draft;
  const out = addPresentationElement(created, { id: " el1 ", kind: "button" });
  assert.deepEqual(out.diagnostics, []);
  const els = (out.draft.presentation as unknown as {
    elements: Array<Record<string, unknown>>;
  }).elements;
  assert.equal(els.length, 1);
  assert.equal(els[0]!.id, "el1", "id 应 trim");
  assert.equal(els[0]!.kind, "button");
  for (const [k, v] of Object.entries(DEFAULT_ELEMENT)) {
    assert.equal(els[0]![k], v, `${k} 应为默认值`);
  }
  assert.equal(out.draft.selectedElementId, "el1");
});

test("34-1 重复 id 拒绝", () => {
  const created = createPresentationDraft(blank()).draft;
  const first = addPresentationElement(created, { id: "a", kind: "button" }).draft;
  const out = addPresentationElement(first, { id: "a", kind: "region" });
  assert.ok(out.diagnostics.some((d) => /已存在/.test(d.message)));
  assert.equal((out.draft.presentation as unknown as { elements: unknown[] }).elements.length, 1);
});

test("34-1 空 id 与非可建 kind 拒绝", () => {
  const created = createPresentationDraft(blank()).draft;
  assert.ok(addPresentationElement(created, { id: "   ", kind: "button" })
    .diagnostics.length > 0);
  for (const kind of ["", "unknown", "actor", "wall"]) {
    assert.ok(addPresentationElement(created, { id: "x", kind }).diagnostics.length > 0,
      `${kind} 不应可新建`);
  }
  for (const kind of CREATABLE_KINDS) {
    assert.deepEqual(addPresentationElement(created, { id: `ok-${kind}`, kind })
      .diagnostics, [], `${kind} 应可新建`);
  }
});

test("34-1 无布局时不能追加元素", () => {
  const out = addPresentationElement(blank(), { id: "x", kind: "button" });
  assert.ok(out.diagnostics.some((d) => /先创建布局/.test(d.message)));
});

// ===================== 数值解析 =====================

test("R111-1 不用 parseInt：'12abc' 拒绝；小数与 0x10/1e3 按 Number 接受", () => {
  const base = { x: "0", y: "0", width: "10", height: "10", zIndex: "0" };
  assert.ok("geometry" in parseGeometryTexts(base));
  // parseInt("12abc") 会得 12 —— 必须拒绝（这是"不截断"的核心）
  for (const bad of ["12abc", " 1 2 "]) {
    const got = parseGeometryTexts({ ...base, x: bad });
    assert.ok("diagnostics" in got, `${bad} 应拒绝`);
  }
  // R111-1：**坐标允许有限小数**（规则 04），"1.5" 必须接受
  const decimal = parseGeometryTexts({ ...base, x: "1.5" });
  assert.ok("geometry" in decimal, "x=1.5 应接受");
  assert.equal((decimal as { geometry: { x: number } }).geometry.x, 1.5);
  // 下面两个是 **Number 的既定语义**，计划明确要求用 Number，故接受：
  //   Number("0x10") === 16（十六进制字面量）
  //   Number("1e3")  === 1000（指数记法，且是整数）
  const hex = parseGeometryTexts({ ...base, x: "0x10" });
  assert.ok("geometry" in hex);
  assert.equal((hex as { geometry: { x: number } }).geometry.x, 16);
  const sci = parseGeometryTexts({ ...base, x: "1e3" });
  assert.ok("geometry" in sci);
  assert.equal((sci as { geometry: { x: number } }).geometry.x, 1000);
});

test("34-1 x/y 可负，width/height 必须为正", () => {
  const ok = parseGeometryTexts({
    x: "-30", y: "-5", width: "10", height: "10", zIndex: "-2",
  });
  assert.ok("geometry" in ok);
  const g = (ok as { geometry: { x: number; y: number; zIndex: number } }).geometry;
  assert.equal(g.x, -30);
  assert.equal(g.y, -5);
  assert.equal(g.zIndex, -2);

  // R111-1：宽高为**正有限数**（小数也合法），0 与负数才拒绝
  for (const [w, h] of [["0", "10"], ["10", "0"], ["-5", "10"], ["-0.5", "10"]]) {
    assert.ok("diagnostics" in parseGeometryTexts({
      x: "0", y: "0", width: w, height: h, zIndex: "0",
    }), `${w}x${h} 应拒绝`);
  }
});

test("34-1 空串与空白拒绝", () => {
  for (const bad of ["", "   "]) {
    assert.ok("diagnostics" in parseGeometryTexts({
      x: bad, y: "0", width: "10", height: "10", zIndex: "0",
    }));
  }
});

test("34-1 画布：小数合法，0/空/非数拒绝", () => {
  assert.ok("canvas" in parseCanvasTexts("960", "640"));
  // R111-1：画布宽高是**正有限数**，800.5×600.25 必须可保存
  const decimal = parseCanvasTexts("800.5", "600.25");
  assert.ok("canvas" in decimal);
  assert.deepEqual((decimal as { canvas: unknown }).canvas,
    { width: 800.5, height: 600.25 });
  for (const [w, h] of [["0", "640"], ["960", "0"], ["", "640"], ["abc", "640"]]) {
    assert.ok("diagnostics" in parseCanvasTexts(w, h), `${w}x${h} 应拒绝`);
  }
});

// ===================== 整组几何一次成型 =====================

test("34-1 改几何一次应用整组", () => {
  const draft = readPresentationDraft(docWith(RICH));
  const out = editPresentationGeometry(draft, "a", {
    x: "-50", y: "60", width: "200", height: "80", zIndex: "9",
  });
  assert.deepEqual(out.diagnostics, []);
  const el = (out.draft.presentation as unknown as { elements: Array<Record<string, unknown>> })
    .elements.find((e) => e.id === "a")!;
  assert.deepEqual(
    { x: el.x, y: el.y, width: el.width, height: el.height, zIndex: el.zIndex },
    { x: -50, y: 60, width: 200, height: 80, zIndex: 9 });
  assert.deepEqual(out.draft.geometryTexts, {
    x: "-50", y: "60", width: "200", height: "80", zIndex: "9",
  });
});

test("34-1 几何非法时**不落地**（不出现半改状态）", () => {
  const draft = readPresentationDraft(docWith(RICH));
  const before = JSON.stringify(draft.presentation);
  const out = editPresentationGeometry(draft, "a", {
    x: "99", y: "99", width: "0", height: "99", zIndex: "9",
  });
  assert.ok(out.diagnostics.length > 0);
  assert.equal(JSON.stringify(out.draft.presentation), before, "失败必须保原布局");
});

test("34-1 未知元素拒绝", () => {
  const draft = readPresentationDraft(docWith(RICH));
  const out = editPresentationGeometry(draft, "nope", {
    x: "0", y: "0", width: "10", height: "10", zIndex: "0",
  });
  assert.ok(out.diagnostics.some((d) => /找不到元素/.test(d.message)));
});

// ===================== 保留既有成员 =====================

test("34-1 改几何保留 binding/style/其他列表", () => {
  const draft = readPresentationDraft(docWith(RICH));
  const out = editPresentationGeometry(draft, "a", {
    x: "1", y: "2", width: "3", height: "4", zIndex: "5",
  });
  const p = out.draft.presentation as unknown as Record<string, unknown>;
  const el = (p.elements as Array<Record<string, unknown>>).find((e) => e.id === "a")!;
  assert.deepEqual(el.binding, { kind: "invocation", invocationId: "inv1" });
  assert.deepEqual(el.style, { color: "red" });
  assert.deepEqual(p.actorVisibility, [{ elementId: "a", actors: ["p1"] }]);
  assert.deepEqual(p.somethingElse, { keep: true }, "未知成员必须保留");
  assert.equal((p.elements as unknown[]).length, 2, "不得增删元素");
});

test("34-1 canvas 只合并两属性", () => {
  const draft = readPresentationDraft(docWith(RICH));
  const out = editPresentationCanvas(draft, { width: "1200", height: "900" });
  const p = out.draft.presentation as unknown as Record<string, unknown>;
  assert.deepEqual(p.canvas, { width: 1200, height: 900 });
  assert.deepEqual(p.actorVisibility, [{ elementId: "a", actors: ["p1"] }]);
  assert.deepEqual(p.somethingElse, { keep: true });
  assert.equal((p.elements as unknown[]).length, 2);
});

test("34-1 选中元素不 trim 已有 id", () => {
  const draft = readPresentationDraft(docWith(RICH));
  assert.equal(selectPresentationElement(draft, "b").selectedElementId, "b");
  assert.equal(selectPresentationElement(draft, " b ").selectedElementId, "");
  assert.equal(selectPresentationElement(draft, "nope").selectedElementId, "");
});

// ===================== R111-4 唯一身份 =====================

function dupDoc(): string {
  return docWith({
    canvas: { width: 800, height: 600 },
    elements: [
      { id: "btnA", kind: "button", x: 10, y: 20, width: 100, height: 40, zIndex: 1 },
      { id: "btnA", kind: "region", x: 260, y: 30, width: 90, height: 60, zIndex: 0 },
    ],
  });
}

test("R111-4 正常布局校验为无诊断", () => {
  assert.deepEqual(validatePresentationCandidate(RICH), []);
});

test("R111-4 重复 id 给诊断且指出下标（不去重、不改名）", () => {
  const got = validatePresentationCandidate(
    JSON.parse(dupDoc()).presentation);
  const dup = got.filter((one) => /id 重复/.test(one.message));
  assert.equal(dup.length, 1);
  assert.match(dup[0]!.message, /btnA/);
  assert.match(dup[0]!.message, /0、1/);
});

test("R111-4 读入重复 id 即带诊断（不当缺省）", () => {
  const draft = readPresentationDraft(dupDoc());
  assert.ok(draft.diagnostics.some((one) => /id 重复/.test(one.message)));
  // **仍保留原文**，不被当作缺省清空
  assert.ok(draft.presentation);
  assert.equal((draft.presentation as unknown as { elements: unknown[] }).elements.length, 2);
});

test("R111-4 重复 id 时几何动作拒绝，且不改任何一个元素", () => {
  const draft = readPresentationDraft(dupDoc());
  const before = JSON.stringify(draft.presentation);
  const out = editPresentationGeometry(draft, "btnA", {
    x: "7", y: "8", width: "50", height: "60", zIndex: "1",
  });
  assert.ok(out.diagnostics.some((one) => /id 重复/.test(one.message)));
  assert.equal(JSON.stringify(out.draft.presentation), before,
    "重复 id 时**一个元素都不能改**");
});

test("R111-4 已有非法布局不能被「创建」覆盖", () => {
  const draft = readPresentationDraft(dupDoc());
  const out = createPresentationDraft(draft);
  assert.ok(out.diagnostics.length > 0);
  assert.equal((out.draft.presentation as unknown as { elements: unknown[] })
    .elements.length, 2, "原布局必须保留");
});

test("R111-4 空 id 与非字符串 kind 诊断", () => {
  const got = validatePresentationCandidate({
    canvas: { width: 100, height: 100 },
    elements: [{ id: "", kind: 7, x: 0, y: 0, width: 10, height: 10, zIndex: 0 }],
  });
  assert.ok(got.some((one) => /id 不能为空/.test(one.message)));
  assert.ok(got.some((one) => /kind 必须是字符串/.test(one.message)));
});

test("R111-4 未知 kind 字符串占位保留（不报错、不改写）", () => {
  const got = validatePresentationCandidate({
    canvas: { width: 100, height: 100 },
    elements: [{ id: "x", kind: "future-widget", x: 0, y: 0,
      width: 10, height: 10, zIndex: 0 }],
  });
  assert.deepEqual(got, []);
});

test("R111-4 画布缺尺寸给定位提醒（其他 canvas 键保留）", () => {
  const got = validatePresentationCandidate({
    canvas: { height: 600, extra: "keep" },
    elements: [],
  });
  assert.ok(got.some((one) => /缺少 width/.test(one.message)));
  assert.ok(!got.some((one) => /缺少 height/.test(one.message)));
});

test("R111-4 几何非有限/宽高非正/zIndex 非整数分别诊断", () => {
  const base = { id: "a", kind: "button", x: 0, y: 0, width: 10, height: 10, zIndex: 0 };
  const canvas = { width: 100, height: 100 };
  const cases = [
    [{ ...base, x: Number.NaN }, /元素 x 必须是有限数/],
    [{ ...base, width: 0 }, /元素 width 必须大于 0/],
    [{ ...base, height: -1 }, /元素 height 必须大于 0/],
    [{ ...base, zIndex: 1.5 }, /zIndex 必须是整数/],
  ] as const;
  for (const [element, pattern] of cases) {
    const got = validatePresentationCandidate({ canvas, elements: [element] });
    assert.ok(got.some((one) => pattern.test(one.message)),
      `${JSON.stringify(element)} 应匹配 ${pattern}`);
  }
});

test("R111-4 坐标小数合法（规则 04）", () => {
  const got = validatePresentationCandidate({
    canvas: { width: 800.5, height: 600.25 },
    elements: [{ id: "a", kind: "button", x: -1.5, y: 2.25,
      width: 200.5, height: 90.25, zIndex: 0 }],
  });
  assert.deepEqual(got, [], "小数坐标与尺寸都合法");
});

// ===================== 40-2 布局元素复用物料牌面 =====================

function docWithFrame(): Record<string, any> {
  return {
    schemaVersion: "1.0.0", semanticVersion: "0.2.0", packageId: "p", revision: 1,
    definitions: [{ id: "matA", kind: "material", body: { appearance: {
      version: "1.0.0",
      forms: [
        { formId: "正面", faces: [{ faceId: "上", style: { text: "甲面" } }] },
        { formId: "背面", faces: [{ faceId: "only", style: { text: "乙面" } }] },
      ],
    } } }],
    presentation: {
      canvas: { width: 320, height: 200 },
      elements: [
        { id: "e1", kind: "text", x: 0, y: 0, width: 120, height: 60, zIndex: 0,
          style: { text: "直接甲" } },
        { id: "e2", kind: "text", x: 130, y: 0, width: 120, height: 60, zIndex: 0,
          style: { text: "直接乙" } },
      ],
    },
  };
}

const REF = { definitionRef: { kind: "material" as const, id: "matA" },
  formId: "正面", faceId: "上" };

test("40-2 设置引用：只合并 binding.appearance，其他 binding 成员保留", () => {
  const base = docWithFrame();
  base.presentation.elements[0]!.binding = { other: "keep" };
  const draft = readPresentationDraft(JSON.stringify(base));
  const out = editMaterialAppearanceBinding(draft, "e1", REF, base);
  assert.deepEqual(out.diagnostics, []);
  const el = out.draft.presentation?.elements?.find((one: { id: string }) => one.id === "e1");
  const binding = (el as unknown as { binding: Record<string, unknown> }).binding;
  assert.equal(binding.other, "keep", "其他 binding 成员必须保留");
  assert.deepEqual(binding.appearance, REF);
  assert.equal(out.draft.dirty, true);
});

test("40-2 解除引用：只删 binding.appearance，元素原直接 style 保留", () => {
  const base = docWithFrame();
  base.presentation.elements[0]!.binding = { other: "keep", appearance: REF };
  const draft = readPresentationDraft(JSON.stringify(base));
  const out = editMaterialAppearanceBinding(draft, "e1", null, base);
  assert.deepEqual(out.diagnostics, []);
  const el = out.draft.presentation?.elements?.find((one: { id: string }) => one.id === "e1");
  const loose = el as unknown as { binding: Record<string, unknown>; style: Record<string, unknown> };
  assert.equal(loose.binding.appearance, undefined, "appearance 必须被删");
  assert.equal(loose.binding.other, "keep", "其他 binding 成员保留");
  assert.equal(loose.style.text, "直接甲", "**元素原直接 style 必须保留**（解除后恢复生效）");
});

test("40-2 元素不存在 / id 为空 → 返原草稿且原文不动", () => {
  const base = docWithFrame();
  const draft = readPresentationDraft(JSON.stringify(base));
  const missing = editMaterialAppearanceBinding(draft, "nope", REF, base);
  assert.ok(missing.diagnostics.length > 0);
  assert.equal(missing.draft, draft, "失败必须返原草稿");
  const empty = editMaterialAppearanceBinding(draft, "", REF, base);
  assert.ok(empty.diagnostics.length > 0);
  assert.equal(empty.draft, draft);
});

test("40-2 目标不存在 → 拒绝并返原草稿", () => {
  const base = docWithFrame();
  const draft = readPresentationDraft(JSON.stringify(base));
  const cases = [
    { definitionRef: { kind: "material" as const, id: "ghost" }, formId: "正面", faceId: "上" },
    { definitionRef: { kind: "material" as const, id: "matA" }, formId: "没有", faceId: "上" },
    { definitionRef: { kind: "material" as const, id: "matA" }, formId: "正面", faceId: "没有" },
  ];
  for (const reference of cases) {
    const out = editMaterialAppearanceBinding(draft, "e1", reference, base);
    assert.ok(out.diagnostics.length > 0, JSON.stringify(reference));
    assert.equal(out.draft, draft, "失败不改草稿");
  }
});

test("40-2 两个元素可引用同一面，互不影响", () => {
  const base = docWithFrame();
  let draft = readPresentationDraft(JSON.stringify(base));
  const a = editMaterialAppearanceBinding(draft, "e1", REF, base);
  assert.deepEqual(a.diagnostics, []);
  draft = a.draft;
  const b = editMaterialAppearanceBinding(draft, "e2", REF, base);
  assert.deepEqual(b.diagnostics, []);
  const els = b.draft.presentation?.elements ?? [];
  const e1 = els.find((one: { id: string }) => one.id === "e1") as unknown as {
    binding: { appearance: unknown } };
  const e2 = els.find((one: { id: string }) => one.id === "e2") as unknown as {
    binding: { appearance: unknown } };
  assert.deepEqual(e1.binding.appearance, REF);
  assert.deepEqual(e2.binding.appearance, REF);
});

// ===================== R126 REFERENCE01 原例 =====================

function docDup(forms: unknown[], elements: unknown[]) {
  return {
    schemaVersion: "1.0.0", semanticVersion: "0.2.0", packageId: "p", revision: 1,
    definitions: [{ id: "matA", kind: "material",
      body: { appearance: { version: "1.0.0", forms } } }],
    presentation: { canvas: { width: 320, height: 200 }, elements },
  } as Record<string, any>;
}

const REF_FRONT = { definitionRef: { kind: "material" as const, id: "matA" },
  formId: "正面", faceId: "上" };

test("R126-1 重复 form id 时引用被拒（不能 find 第一项放行）", () => {
  const doc = docDup([
    { formId: "正面", faces: [{ faceId: "上", style: { text: "甲" } }] },
    { formId: "正面", faces: [{ faceId: "上", style: { text: "乙" } }] },
  ], [{ id: "e1", kind: "text", x: 0, y: 0, width: 10, height: 10, zIndex: 0 }]);
  const draft = readPresentationDraft(JSON.stringify(doc));
  const out = editMaterialAppearanceBinding(draft, "e1", REF_FRONT, doc);
  assert.ok(out.diagnostics.length > 0, "重复 form 必须拒绝：" + JSON.stringify(out.diagnostics));
  assert.match(String(out.diagnostics[0]?.message), /形态 id 重复/);
  assert.equal(out.draft, draft, "失败不改草稿");
});

test("R126-1 重复 face id 时引用被拒", () => {
  const doc = docDup([
    { formId: "正面", faces: [
      { faceId: "上", style: { text: "甲" } },
      { faceId: "上", style: { text: "乙" } }] },
  ], [{ id: "e1", kind: "text", x: 0, y: 0, width: 10, height: 10, zIndex: 0 }]);
  const draft = readPresentationDraft(JSON.stringify(doc));
  const out = editMaterialAppearanceBinding(draft, "e1", REF_FRONT, doc);
  assert.ok(out.diagnostics.length > 0);
  assert.match(String(out.diagnostics[0]?.message), /牌面 id 重复/);
});

test("R126-2 修改 e1 时非目标条目（含非对象）原样保留", () => {
  // 第 0 项是目标，第 1 项是**非对象** `7`，第 2 项是正常元素
  const doc = docDup([
    { formId: "正面", faces: [{ faceId: "上", style: { text: "甲" } }] },
  ], [
    { id: "e1", kind: "text", x: 0, y: 0, width: 10, height: 10, zIndex: 0 },
    7,
    { id: "e3", kind: "text", x: 20, y: 0, width: 10, height: 10, zIndex: 0 },
  ]);
  const draft = readPresentationDraft(JSON.stringify(doc));
  const out = editMaterialAppearanceBinding(draft, "e1", REF_FRONT, doc);
  assert.deepEqual(out.diagnostics, []);
  const els = (out.draft.presentation as unknown as { elements: unknown[] }).elements;
  assert.equal(els.length, 3, "元素数不变");
  assert.equal(els[1], 7, "**非目标非对象条目必须原样保留**（原来被改成 {}）");
  assert.deepEqual(
    (els[2] as { id: string }).id, "e3", "其他对象元素原样保留");
  assert.deepEqual(
    (els[0] as unknown as { binding: { appearance: unknown } }).binding.appearance,
    REF_FRONT);
});

test("R126-3 目标 binding 存在但非对象 → 定位拒绝", () => {
  const doc = docDup([
    { formId: "正面", faces: [{ faceId: "上", style: { text: "甲" } }] },
  ], [{ id: "e1", kind: "text", x: 0, y: 0, width: 10, height: 10, zIndex: 0,
    binding: "broken" }]);
  const draft = readPresentationDraft(JSON.stringify(doc));
  const out = editMaterialAppearanceBinding(draft, "e1", REF_FRONT, doc);
  assert.ok(out.diagnostics.length > 0, "binding 非对象必须拒绝");
  assert.match(String(out.diagnostics[0]?.message), /binding 必须是对象/);
  assert.equal(out.draft, draft, "失败不改草稿");
});

test("R126-3 解除时只删可解释的 appearance；没有则无变化", () => {
  const doc = docDup([
    { formId: "正面", faces: [{ faceId: "上", style: { text: "甲" } }] },
  ], [{ id: "e1", kind: "text", x: 0, y: 0, width: 10, height: 10, zIndex: 0,
    style: { text: "直接甲" }, binding: { other: 1, appearance: REF_FRONT } }]);
  const draft = readPresentationDraft(JSON.stringify(doc));
  const out = editMaterialAppearanceBinding(draft, "e1", null, doc);
  assert.deepEqual(out.diagnostics, []);
  const el = (out.draft.presentation as unknown as { elements: unknown[] }).elements[0] as
    unknown as { binding: Record<string, unknown>; style: Record<string, unknown> };
  assert.equal(el.binding.appearance, undefined);
  assert.equal(el.binding.other, 1, "其他 binding 成员保留");
  assert.equal(el.style.text, "直接甲", "**直接样式保留**");

  // 没有 appearance 时解除 → 无变化
  const doc2 = docDup([
    { formId: "正面", faces: [{ faceId: "上", style: { text: "甲" } }] },
  ], [{ id: "e1", kind: "text", x: 0, y: 0, width: 10, height: 10, zIndex: 0 }]);
  const draft2 = readPresentationDraft(JSON.stringify(doc2));
  const out2 = editMaterialAppearanceBinding(draft2, "e1", null, doc2);
  assert.deepEqual(out2.diagnostics, []);
  assert.equal(out2.draft, draft2, "无可解释 appearance 时无变化");
});

// ===================== R127 42：行动者显示条件 =====================

function docWithActors(actorVisibility?: unknown) {
  const doc: Record<string, any> = {
    schemaVersion: "1.0.0", semanticVersion: "0.2.0", packageId: "p", revision: 1,
    definitions: [],
    presentation: {
      canvas: { width: 320, height: 200 },
      elements: [
        { id: "e1", kind: "text", x: 0, y: 0, width: 100, height: 50, zIndex: 0,
          style: { text: "甲" } },
        { id: "e2", kind: "text", x: 0, y: 0, width: 100, height: 50, zIndex: 0,
          style: { text: "乙" } },
      ],
    },
  };
  if (actorVisibility !== undefined) doc.presentation.actorVisibility = actorVisibility;
  return doc;
}

test("R127 42 无条目 = 不按行动者过滤", () => {
  const draft = readPresentationDraft(JSON.stringify(docWithActors()));
  const read = readActorVisibility(draft, "e1");
  assert.deepEqual(read.diagnostics, []);
  assert.equal(read.present, false, "无条目时 present 必须为 false");
  assert.equal(visibleElementsFor(draft.presentation!, "A").length, 2,
    "无条目时该元素对任何行动者都可见");
});

test("R127 42 actors=[] = 不匹配任何行动者", () => {
  const draft = readPresentationDraft(JSON.stringify(
    docWithActors([{ elementId: "e1", actors: [] }])));
  const read = readActorVisibility(draft, "e1");
  assert.equal(read.present, true);
  assert.deepEqual(read.rawActors, []);
  assert.deepEqual(visibleElementsFor(draft.presentation!, "A").map((e) => e.id), ["e2"],
    "空数组时 e1 对任何行动者都不可见");
});

test("R127 42 非空数组按字符串精确匹配（未知标签不命中）", () => {
  const draft = readPresentationDraft(JSON.stringify(
    docWithActors([{ elementId: "e1", actors: ["A"] }])));
  assert.deepEqual(visibleElementsFor(draft.presentation!, "A").map((e) => e.id), ["e1", "e2"]);
  assert.deepEqual(visibleElementsFor(draft.presentation!, "B").map((e) => e.id), ["e2"],
    "B 不命中 A");
  assert.deepEqual(visibleElementsFor(draft.presentation!, "a").map((e) => e.id), ["e2"],
    "**大小写不同不命中**（精确匹配）");
});

test("R127 42 设置条件：只替换目标条目，其他条目与未知成员原样保留", () => {
  const draft = readPresentationDraft(JSON.stringify(docWithActors([
    { elementId: "e2", actors: ["B"], extra: { keep: 1 } },
    { elementId: "e1", actors: ["A"] },
  ])));
  const out = editActorVisibility(draft, "e1", ["C"]);
  assert.deepEqual(out.diagnostics, []);
  const av = (out.draft.presentation as unknown as { actorVisibility: Record<string, unknown>[] })
    .actorVisibility;
  assert.equal(av.length, 2, "条目数不变");
  assert.equal((av[0] as { elementId: string }).elementId, "e2", "**顺序保持**");
  assert.deepEqual((av[0] as { extra: unknown }).extra, { keep: 1 }, "**未知成员保留**");
  assert.deepEqual((av[1] as { actors: unknown }).actors, ["C"]);
  assert.equal(out.draft.dirty, true);
});

test("R127 42 明确解除：只删本条目，保其他条目与未知成员", () => {
  const draft = readPresentationDraft(JSON.stringify(docWithActors([
    { elementId: "e1", actors: ["A"] },
    { elementId: "e2", actors: ["B"], extra: 9 },
  ])));
  const out = editActorVisibility(draft, "e1", null);
  assert.deepEqual(out.diagnostics, []);
  const av = (out.draft.presentation as unknown as { actorVisibility: unknown[] }).actorVisibility;
  assert.equal(av.length, 1);
  assert.equal((av[0] as { elementId: string }).elementId, "e2");
  assert.equal((av[0] as { extra: number }).extra, 9, "未知成员保留");
  // 解除后该元素回到"不按行动者过滤"
  assert.equal(readActorVisibility(out.draft, "e1").present, false);
});

test("R127 42 解除末条 → 删掉整个 actorVisibility 成员", () => {
  const draft = readPresentationDraft(JSON.stringify(
    docWithActors([{ elementId: "e1", actors: ["A"] }])));
  const out = editActorVisibility(draft, "e1", null);
  const loose = out.draft.presentation as unknown as Record<string, unknown>;
  assert.equal("actorVisibility" in loose, false, "没有条目时应删掉该成员");
});

test("R127 42 编辑失败返原草稿：空串、重复、非字符串", () => {
  const draft = readPresentationDraft(JSON.stringify(docWithActors()));
  for (const bad of [["A", "A"], ["A", ""], ["  "], [1 as unknown as string]]) {
    const out = editActorVisibility(draft, "e1", bad as string[]);
    assert.ok(out.diagnostics.length > 0, JSON.stringify(bad));
    assert.equal(out.draft, draft, "失败必须返原草稿");
  }
});

test("R127 42 目标不存在/不唯一 → 拒绝且不去重", () => {
  const draft = readPresentationDraft(JSON.stringify(docWithActors()));
  const missing = editActorVisibility(draft, "nope", ["A"]);
  assert.ok(missing.diagnostics.length > 0);
  assert.equal(missing.draft, draft);

  // 元素 id 重复
  const dupDoc = docWithActors();
  dupDoc.presentation.elements.push({ ...dupDoc.presentation.elements[0] });
  const dupDraft = readPresentationDraft(JSON.stringify(dupDoc));
  const dup = editActorVisibility(dupDraft, "e1", ["A"]);
  assert.ok(dup.diagnostics.length > 0);
  assert.match(String(dup.diagnostics[0]?.message), /元素 id 重复/);
});

test("R127 42 条目重复 → 报诊断且**不自动去重**", () => {
  const doc = docWithActors([
    { elementId: "e1", actors: ["A"] },
    { elementId: "e1", actors: ["B"] },
  ]);
  const draft = readPresentationDraft(JSON.stringify(doc));
  const read = readActorVisibility(draft, "e1");
  assert.ok(read.diagnostics.length > 0, "重复条目必须报诊断");
  assert.match(String(read.diagnostics[0]?.message), /2 条/);
  // 原值**保留**：草稿里仍是两条
  const av = (draft.presentation as unknown as { actorVisibility: unknown[] }).actorVisibility;
  assert.equal(av.length, 2, "**不自动去重**");
  assert.equal(countActorVisibilityEntries(draft, "e1"), 2);
});

// ===================== R127 41：布局元素明确移除 =====================

function docForRemove(extra?: Record<string, unknown>) {
  const doc: Record<string, any> = {
    schemaVersion: "1.0.0", semanticVersion: "0.2.0", packageId: "p", revision: 1,
    definitions: [{ id: "matA", kind: "material", body: {} }],
    presentation: {
      canvas: { width: 320, height: 200 },
      elements: [
        { id: "e1", kind: "text", x: 0, y: 0, width: 10, height: 10, zIndex: 0,
          style: { text: "甲" }, binding: { appearance: { formId: "f" } } },
        { id: "e2", kind: "text", x: 20, y: 0, width: 10, height: 10, zIndex: 0,
          style: { text: "乙" } },
        { id: "e3", kind: "text", x: 40, y: 0, width: 10, height: 10, zIndex: 0,
          style: { text: "丙" } },
      ],
      actorVisibility: [
        { elementId: "e1", actors: ["A"], extra: { keep: 1 } },
        { elementId: "e2", actors: ["B"] },
      ],
    },
  };
  if (extra) Object.assign(doc.presentation, extra);
  return doc;
}

test("R127 41 删除只移除该元素，其他元素与顺序保持", () => {
  const draft = readPresentationDraft(JSON.stringify(docForRemove()));
  const withSel = { ...draft, selectedElementId: "e2" };
  const out = removePresentationElement(withSel, "e2");
  assert.deepEqual(out.diagnostics, []);
  const els = (out.draft.presentation as unknown as { elements: { id: string }[] }).elements;
  assert.deepEqual(els.map((e) => e.id), ["e1", "e3"], "**顺序保持，只少了 e2**");
  assert.equal(((out.draft.presentation as unknown as {
    elements: Record<string, unknown>[] }).elements[0]!.binding as unknown) !== undefined,
    true, "其他元素的 binding 不受影响");
});

test("R127 41 内嵌 binding 随元素移除", () => {
  const draft = readPresentationDraft(JSON.stringify(docForRemove()));
  const out = removePresentationElement({ ...draft, selectedElementId: "e1" }, "e1");
  assert.deepEqual(out.diagnostics, []);
  const els = (out.draft.presentation as unknown as { elements: { id: string }[] }).elements;
  assert.deepEqual(els.map((e) => e.id), ["e2", "e3"]);
});

test("R127 41 actorVisibility 只移除精确匹配条目，其他条目与未知成员保留", () => {
  const draft = readPresentationDraft(JSON.stringify(docForRemove()));
  const out = removePresentationElement({ ...draft, selectedElementId: "e1" }, "e1");
  const av = (out.draft.presentation as unknown as {
    actorVisibility: Record<string, unknown>[] }).actorVisibility;
  assert.equal(av.length, 1, "只剩 e2 那条");
  assert.equal((av[0] as { elementId: string }).elementId, "e2");
  assert.deepEqual((av[0] as { actors: unknown }).actors, ["B"]);
});

test("R127 41 删除后 selectedElementId=''、三个原文清掉、保 canvasTexts", () => {
  const draft = readPresentationDraft(JSON.stringify(docForRemove()));
  const withInputs = {
    ...draft,
    selectedElementId: "e2",
    geometryTexts: { x: "1", y: "2", width: "3", height: "4", zIndex: "5" },
    styleTexts: { text: "输入中" },
    imageTexts: "hero",
    canvasTexts: { width: "320", height: "200" },
  };
  const out = removePresentationElement(withInputs as never, "e2");
  assert.deepEqual(out.diagnostics, []);
  assert.equal(out.draft.selectedElementId, "", "**选择清空**");
  assert.equal(out.draft.geometryTexts, null);
  assert.equal(out.draft.styleTexts, null);
  assert.equal(out.draft.imageTexts, "");
  assert.deepEqual(out.draft.canvasTexts, { width: "320", height: "200" },
    "**画布原文必须保留**");
  assert.equal(out.draft.dirty, true);
});

test("R127 41 缺失 / 重名 / 未选中 都拒绝并返原草稿", () => {
  const draft = readPresentationDraft(JSON.stringify(docForRemove()));
  const sel = { ...draft, selectedElementId: "e2" };

  const missing = removePresentationElement(sel, "nope");
  assert.ok(missing.diagnostics.length > 0);
  assert.equal(missing.draft, sel, "缺失返原草稿");

  const notSelected = removePresentationElement(sel, "e1");
  assert.ok(notSelected.diagnostics.length > 0);
  assert.match(String(notSelected.diagnostics[0]?.message), /不是当前选中项/);
  assert.equal(notSelected.draft, sel, "未选中返原草稿");

  const dupDoc = docForRemove();
  dupDoc.presentation.elements.push({ ...dupDoc.presentation.elements[2] });
  const dupDraft = readPresentationDraft(JSON.stringify(dupDoc));
  const dup = removePresentationElement({ ...dupDraft, selectedElementId: "e3" }, "e3");
  assert.ok(dup.diagnostics.length > 0);
  assert.match(String(dup.diagnostics[0]?.message), /元素 id 重复/);
  assert.equal(dup.draft.selectedElementId, "e3", "失败不改草稿");
});

test("R127 41 objectBindings/resultBindings 非空 → 具名拒绝且不删", () => {
  for (const key of ["objectBindings", "resultBindings"]) {
    const doc = docForRemove({ [key]: [{ something: 1 }] });
    const draft = readPresentationDraft(JSON.stringify(doc));
    const out = removePresentationElement({ ...draft, selectedElementId: "e2" }, "e2");
    assert.ok(out.diagnostics.length > 0, key);
    assert.match(String(out.diagnostics[0]?.message), new RegExp(key));
    assert.match(String(out.diagnostics[0]?.message), /待引用接线/);
    const els = (out.draft.presentation as unknown as { elements: unknown[] }).elements;
    assert.equal(els.length, 3, "**没有执行删除**");
  }
});

test("R127 41 空数组的绑定不阻塞删除", () => {
  const doc = docForRemove({ objectBindings: [], resultBindings: [] });
  const draft = readPresentationDraft(JSON.stringify(doc));
  const out = removePresentationElement({ ...draft, selectedElementId: "e2" }, "e2");
  assert.deepEqual(out.diagnostics, [], "空数组是缺省路径，应可删");
  const els = (out.draft.presentation as unknown as { elements: unknown[] }).elements;
  assert.equal(els.length, 2);
});

test("R127 41 重算剩余结构诊断，不清画布错误", () => {
  // 让剩余内容里保留一个**画布**错误：宽度为 0
  const doc = docForRemove();
  doc.presentation.canvas = { width: 0, height: 200 };
  const draft = readPresentationDraft(JSON.stringify(doc));
  assert.ok(draft.diagnostics.length > 0, "前置：画布错误应在读入诊断里");
  const out = removePresentationElement({ ...draft, selectedElementId: "e2" }, "e2");
  assert.ok(out.draft.diagnostics.length > 0,
    "**删除后不能把画布错误清掉**：" + JSON.stringify(out.draft.diagnostics));
  assert.match(JSON.stringify(out.draft.diagnostics), /canvas|宽度/);
});

// ===================== R128 REMOVE01：删元素不清画布原文错误 =====================

test("R128 REMOVE01 画布原文有错时删元素，诊断保留画布错误", () => {
  const doc = {
    schemaVersion: "1.0.0", semanticVersion: "0.2.0", packageId: "p", revision: 1,
    presentation: {
      canvas: { width: 960, height: 640 },
      elements: [
        { id: "e1", kind: "text", x: 0, y: 0, width: 10, height: 10, zIndex: 0 },
        { id: "e2", kind: "text", x: 20, y: 0, width: 10, height: 10, zIndex: 0 },
      ],
    },
  };
  const base = readPresentationDraft(JSON.stringify(doc));
  // 作者把宽度填成 bad：canvas 数值仍是 960，但原文 bad + 诊断
  const withBad = editPresentationCanvasInput({ ...base, selectedElementId: "e2" },
    { width: "bad", height: "640" });
  assert.ok(withBad.diagnostics.length > 0, "前置：画布诊断应存在");
  assert.match(JSON.stringify(withBad.diagnostics), /不是有效数字|宽度/);
  assert.equal(withBad.draft.canvasTexts?.width, "bad", "前置：原文保留 bad");

  const removed = removePresentationElement(
    { ...withBad.draft, selectedElementId: "e2" }, "e2");
  assert.deepEqual(removed.diagnostics, [], "删除本身成功");
  // **关键**：删除后草稿诊断里**仍要有画布错误**
  assert.ok(removed.draft.diagnostics.length > 0,
    "**删元素不得清掉画布原文的错误**，实际 " + JSON.stringify(removed.draft.diagnostics));
  assert.match(JSON.stringify(removed.draft.diagnostics), /不是有效数字|宽度/);
  // 画布原文仍然保留
  assert.equal(removed.draft.canvasTexts?.width, "bad", "画布原文保留");
});

test("R128 REMOVE01 画布原文合法时删除后无多余诊断", () => {
  const doc = {
    schemaVersion: "1.0.0", semanticVersion: "0.2.0", packageId: "p", revision: 1,
    presentation: {
      canvas: { width: 960, height: 640 },
      elements: [
        { id: "e1", kind: "text", x: 0, y: 0, width: 10, height: 10, zIndex: 0 },
        { id: "e2", kind: "text", x: 20, y: 0, width: 10, height: 10, zIndex: 0 },
      ],
    },
  };
  const base = readPresentationDraft(JSON.stringify(doc));
  const out = removePresentationElement({ ...base, selectedElementId: "e2" }, "e2");
  assert.deepEqual(out.draft.diagnostics, [],
    "画布原文合法时不应凭空产生诊断：" + JSON.stringify(out.draft.diagnostics));
});

// ===================== R128 VISIBILITY01 =====================

function docVis(actorVisibility: unknown) {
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

test("R128 VISIBILITY01 读入 actors=['A',7] **保原数组并定位**", () => {
  const draft = readPresentationDraft(JSON.stringify(
    docVis([{ elementId: "e1", actors: ["A", 7] }])));
  const read = readActorVisibility(draft, "e1");
  assert.deepEqual(read.rawActors, ["A", 7], "**原数组必须保留**，不静默过滤");
  assert.ok(read.diagnostics.length > 0, "非法项必须有诊断");
  assert.match(String(read.diagnostics[0]?.where), /actors\[1\]/, "**定位到第 1 项**");
  assert.match(String(read.diagnostics[0]?.message), /非空字符串/);
});

test("R128 VISIBILITY01 读入重复 ['A','A'] 报诊断且不去重", () => {
  const draft = readPresentationDraft(JSON.stringify(
    docVis([{ elementId: "e1", actors: ["A", "A"] }])));
  const read = readActorVisibility(draft, "e1");
  assert.deepEqual(read.rawActors, ["A", "A"], "**不自动去重**");
  assert.ok(read.diagnostics.length > 0);
  assert.match(String(read.diagnostics[0]?.message), /重复/);
});

// ===================== R130 VISIBILITY01 =====================

// 显式宽类型：这两处测试会**故意**把 actorVisibility 改成非数组
function docBadActor(rawActors: unknown): {
  schemaVersion: string; semanticVersion: string; packageId: string; revision: number;
  presentation: {
    canvas: { width: number; height: number };
    elements: { id: string; kind: string; x: number; y: number;
      width: number; height: number; zIndex: number }[];
    actorVisibility: unknown;
  };
} {
  return {
    schemaVersion: "1.0.0", semanticVersion: "0.2.0", packageId: "p", revision: 1,
    presentation: {
      canvas: { width: 320, height: 200 },
      elements: [{ id: "e1", kind: "text", x: 0, y: 0, width: 10, height: 10, zIndex: 0 }],
      actorVisibility: [{ elementId: "e1", actors: rawActors, note: "保留我" }],
    },
  };
}

test("R130 VISIBILITY01 唯一坏条目可以被**明确替换**成合法值", () => {
  // 旧值是 ["A",7]（含数字）；作者想改成 ["C"]
  const draft = readPresentationDraft(JSON.stringify(docBadActor(["A", 7])));
  const before = readActorVisibility(draft, "e1");
  assert.ok(before.diagnostics.length > 0, "前置：旧值本身有诊断");

  const out = editActorVisibility(draft, "e1", ["C"]);
  assert.deepEqual(out.diagnostics, [],
    "**不该用旧值的错误拒绝新输入**：" + JSON.stringify(out.diagnostics));
  const after = JSON.parse(JSON.stringify(out.draft.presentation));
  const entry = after.actorVisibility[0];
  assert.deepEqual(entry.actors, ["C"], "新值写入");
  assert.equal(entry.note, "保留我", "**未知字段保留**");
});

test("R130 VISIBILITY01 唯一坏条目可以被**明确解除**", () => {
  const draft = readPresentationDraft(JSON.stringify(docBadActor(["A", 7])));
  const out = editActorVisibility(draft, "e1", null);
  assert.deepEqual(out.diagnostics, [], JSON.stringify(out.diagnostics));
  const after = JSON.parse(JSON.stringify(out.draft.presentation));
  assert.equal(after.actorVisibility, undefined, "解除后成员删掉");
});

test("R130 VISIBILITY01 **重复身份**仍拒绝", () => {
  const doc = docBadActor(["A"]);
  (doc.presentation.actorVisibility as { elementId: string; actors: string[] }[])
    .push({ elementId: "e1", actors: ["B"] });
  const draft = readPresentationDraft(JSON.stringify(doc));
  const out = editActorVisibility(draft, "e1", ["C"]);
  assert.ok(out.diagnostics.length > 0, "重复身份必须拒绝");
  assert.match(String(out.diagnostics[0]?.message), /2 条|重复|无法确定/);
});

test("R130 VISIBILITY01 非数组 actorVisibility 被**单独定位**", () => {
  const doc = docBadActor(["A"]);
  doc.presentation.actorVisibility = { elementId: "e1", actors: ["A"] } as unknown;
  const presentation = JSON.parse(JSON.stringify(doc)).presentation;
  const problems = validateActorVisibilityEntries(presentation);
  assert.ok(problems.length > 0, "非数组必须报");
  assert.match(String(problems[0]?.where), /^actorVisibility$/);
  assert.match(String(problems[0]?.message), /必须是数组/);
});

test("R130 VISIBILITY01 编辑非数组 actorVisibility 时具名拒绝", () => {
  const doc = docBadActor(["A"]);
  doc.presentation.actorVisibility = { elementId: "e1", actors: ["A"] } as unknown;
  const draft = readPresentationDraft(JSON.stringify(doc));
  const out = editActorVisibility(draft, "e1", ["C"]);
  assert.ok(out.diagnostics.length > 0);
  assert.match(String(out.diagnostics[0]?.message), /必须是数组/);
});

// ===================== R133 VISIBILITY01 =====================

function docRawActors(rawActors: unknown, extraMembers?: Record<string, unknown>) {
  return {
    schemaVersion: "1.0.0", semanticVersion: "0.2.0", packageId: "p", revision: 1,
    presentation: {
      canvas: { width: 320, height: 200 },
      elements: [{ id: "e1", kind: "text", x: 0, y: 0, width: 10, height: 10, zIndex: 0 },
        { id: "e2", kind: "text", x: 20, y: 0, width: 10, height: 10, zIndex: 0 }],
      actorVisibility: [{ elementId: "e1", actors: rawActors, ...(extraMembers ?? {}) },
        { elementId: "e2", actors: ["B"] }],
    },
  };
}

test("R133 rawActors 对**非数组** returns **原值**（不是空数组）", () => {
  const draft = readPresentationDraft(JSON.stringify(docRawActors({ legacy: "A" })));
  const read = readActorVisibility(draft, "e1");
  assert.deepEqual(read.rawActors, { legacy: "A" },
    "**原值必须返回**，实际 " + JSON.stringify(read.rawActors));
  assert.ok(read.diagnostics.length > 0, "同时要有诊断");
});

test("R133 rawActors 对数组原样返回（含非法项）", () => {
  const draft = readPresentationDraft(JSON.stringify(docRawActors(["A", 7])));
  const read = readActorVisibility(draft, "e1");
  assert.deepEqual(read.rawActors, ["A", 7], "原样，不过滤");
});

test("R133 restoreActorVisibility 恢复**含错误值与扩展成员**的基线条目", () => {
  const baseDoc = docRawActors(["A", 7], { keep: "元数据" });
  const draft = readPresentationDraft(JSON.stringify(baseDoc));
  // 作者先改成合法 C
  const edited = editActorVisibility(draft, "e1", ["C"]);
  assert.deepEqual(edited.diagnostics, []);
  // 再恢复基线（旧值含 7——**不许因为值非法而拒绝**）
  const out = restoreActorVisibility(edited.draft, "e1", { actors: ["A", 7], keep: "元数据" });
  assert.deepEqual(out.diagnostics, [],
    "**恢复基线不该做值校验**：" + JSON.stringify(out.diagnostics));
  const av = JSON.parse(JSON.stringify(out.draft.presentation)).actorVisibility;
  const e1 = av.find((one: { elementId: string }) => one.elementId === "e1");
  assert.deepEqual(e1.actors, ["A", 7], "基线值原样写回");
  assert.equal(e1.keep, "元数据", "**扩展成员保留**");
  const e2 = av.find((one: { elementId: string }) => one.elementId === "e2");
  assert.deepEqual(e2.actors, ["B"], "其他条目不动");
});

test("R133 restoreActorVisibility baseline=null 是**明确解除**", () => {
  const draft = readPresentationDraft(JSON.stringify(docRawActors(["A"])));
  const out = restoreActorVisibility(draft, "e1", null);
  assert.deepEqual(out.diagnostics, []);
  const av = JSON.parse(JSON.stringify(out.draft.presentation)).actorVisibility;
  assert.ok(!av.some((one: { elementId: string }) => one.elementId === "e1"), "e1 条目删掉");
  assert.ok(av.some((one: { elementId: string }) => one.elementId === "e2"), "e2 保留");
});

test("R133 restoreActorVisibility 身份重复时**具名拒绝且不改草稿**", () => {
  const doc = docRawActors(["A"]);
  doc.presentation.actorVisibility.push({ elementId: "e1", actors: ["Z"] });
  const draft = readPresentationDraft(JSON.stringify(doc));
  const out = restoreActorVisibility(draft, "e1", { actors: ["A"] });
  assert.ok(out.diagnostics.length > 0, "重复身份必须拒绝");
  assert.equal(out.draft, draft, "失败不改草稿");
});

test("R133 restoreActorVisibility 目标元素不存在时拒绝", () => {
  const draft = readPresentationDraft(JSON.stringify(docRawActors(["A"])));
  const out = restoreActorVisibility(draft, "nope", { actors: ["A"] });
  assert.ok(out.diagnostics.length > 0);
  assert.equal(out.draft, draft);
});

// ===================== R136 VISIBILITY01：保完整恢复 =====================

/** 造一份布局文档：`actorVisibility` 不传 = **缺键**（与显式 `[]` 相区别）。 */
function visDoc(options: {
  elementIds?: string[];
  actorVisibility?: unknown;
}): string {
  const elementIds = options.elementIds ?? ["e1", "e2", "e3"];
  const presentation: Record<string, unknown> = {
    canvas: { width: 320, height: 200 },
    elements: elementIds.map((id, index) => ({
      id, kind: "text", x: index * 20, y: 0, width: 10, height: 10, zIndex: 0,
    })),
  };
  if ("actorVisibility" in options) presentation.actorVisibility = options.actorVisibility;
  return JSON.stringify({
    schemaVersion: "1.0.0", semanticVersion: "0.2.0", packageId: "p", revision: 1,
    presentation,
  });
}

/** 草稿里当前的 `actorVisibility`（非数组时返回空数组，仅用于断言）。 */
function avOf(draft: PresentationDraft): unknown[] {
  const raw = (draft.presentation as unknown as { actorVisibility?: unknown })
    .actorVisibility;
  return Array.isArray(raw) ? raw : [];
}

function idsOf(av: unknown[]): string[] {
  return av.map((one) => String((one as { elementId?: unknown } | null)?.elementId ?? ""));
}

test("R136 restoreActorVisibility 元素须**恰好命中一个**：0 个/不 trim/多个都拒绝", () => {
  const draft = readPresentationDraft(
    visDoc({ actorVisibility: [{ elementId: "e1", actors: ["A"] }] }),
  );
  // 0 个
  const none = restoreActorVisibility(draft, "nope", null);
  assert.ok(none.diagnostics.length > 0, "0 个必须拒绝");
  assert.equal(none.draft, draft, "失败返原草稿（同一引用）");
  assert.match(String(none.diagnostics[0]?.where), /elements\[nope\]/);
  // 按字符串原值命中，**不 trim**
  const spaced = restoreActorVisibility(draft, " e1", { actors: ["A"] });
  assert.ok(spaced.diagnostics.length > 0, "带空格不算命中");
  assert.equal(spaced.draft, draft);
  // 多个
  const dup = readPresentationDraft(
    visDoc({ elementIds: ["e1", "e1"], actorVisibility: [] }),
  );
  const many = restoreActorVisibility(dup, "e1", null);
  assert.ok(many.diagnostics.length > 0, "多个必须拒绝");
  assert.equal(many.draft, dup, "失败返原草稿（同一引用）");
  assert.match(String(many.diagnostics[0]?.message), /重复|无法确定/);
});

test("R136 restoreActorVisibility 非数组 actorVisibility → 具名拒绝，不转成 []", () => {
  const raw = { elementId: "e1", actors: ["A"] };
  const draft = readPresentationDraft(visDoc({ actorVisibility: raw }));
  const out = restoreActorVisibility(draft, "e1", null);
  assert.ok(out.diagnostics.length > 0, "非数组必须拒绝");
  assert.equal(out.draft, draft, "失败返原草稿（同一引用）");
  assert.match(String(out.diagnostics[0]?.message), /必须是数组/);
  assert.deepEqual(
    JSON.parse(JSON.stringify(out.draft.presentation)).actorVisibility, raw,
    "原值保留，不能被悄悄改成 []",
  );
});

test("R136 restoreActorVisibility 本目标已有两条 → 具名拒绝且不改草稿", () => {
  const draft = readPresentationDraft(visDoc({
    actorVisibility: [
      { elementId: "e1", actors: ["A"] },
      { elementId: "e1", actors: ["B"] },
    ],
  }));
  const out = restoreActorVisibility(draft, "e1", { actors: ["A"] });
  assert.ok(out.diagnostics.length > 0, "两条必须拒绝");
  assert.equal(out.draft, draft, "失败返原草稿（同一引用）");
  assert.match(String(out.diagnostics[0]?.message), /2 条|无法确定/);
});

test("R136 restoreActorVisibility 保 actors 错误值、扩展成员与兄弟顺序", () => {
  const draft = readPresentationDraft(visDoc({
    actorVisibility: [
      { elementId: "e1", actors: ["C"], note: "当前" },
      { elementId: "e2", actors: ["B"], note: "兄弟" },
    ],
  }));
  const out = restoreActorVisibility(draft, "e1", { actors: ["A", 7], keep: "元数据" });
  assert.deepEqual(out.diagnostics, [], "恢复基线不做值校验");
  assert.deepEqual(avOf(out.draft), [
    { elementId: "e1", actors: ["A", 7], keep: "元数据" },
    { elementId: "e2", actors: ["B"], note: "兄弟" },
  ], "错误值与扩展成员原样写回，兄弟条目顺序与内容不动");
});

test("R136 基线显式 actorVisibility=[] → 解除最后一条后恢复成 []（键在）", () => {
  const draft = readPresentationDraft(visDoc({ actorVisibility: [] }));
  const added = editActorVisibility(draft, "e1", ["A"]);
  assert.deepEqual(added.diagnostics, []);
  const out = restoreActorVisibility(added.draft, "e1", null);
  assert.deepEqual(out.diagnostics, [], "可解释的集合表示不该拒绝");
  const presentation = out.draft.presentation as unknown as Record<string, unknown>;
  assert.ok(Object.prototype.hasOwnProperty.call(presentation, "actorVisibility"),
    "原来有这个键 → 恢复后键必须在");
  assert.deepEqual(presentation.actorVisibility, [], "恢复成显式空数组");
});

test("R136 基线缺省（无该键）→ 解除最后一条后键消失", () => {
  const draft = readPresentationDraft(visDoc({}));
  const added = editActorVisibility(draft, "e1", ["A"]);
  assert.deepEqual(added.diagnostics, []);
  const out = restoreActorVisibility(added.draft, "e1", null);
  assert.deepEqual(out.diagnostics, []);
  const presentation = out.draft.presentation as unknown as Record<string, unknown>;
  assert.equal(Object.prototype.hasOwnProperty.call(presentation, "actorVisibility"),
    false, "原来缺省 → 删掉这个键");
});

test("R136 集合结构无法解释 → 具名拒绝，不猜成缺省", () => {
  const draft = readPresentationDraft(
    visDoc({ actorVisibility: [{ elementId: "e1", actors: ["A"] }] }),
  );
  // a) 已应用 actorVisibility 不是数组
  const brokenBase = { ...draft, baseDocument: visDoc({ actorVisibility: { elementId: "e1" } }) };
  const outA = restoreActorVisibility(brokenBase, "e1", null);
  assert.ok(outA.diagnostics.length > 0, "非数组集合表示必须拒绝");
  assert.equal(outA.draft, brokenBase, "失败返原草稿（同一引用）");
  assert.match(String(outA.diagnostics[0]?.message), /不是数组|无法/);
  // b) baseDocument 解析不了
  const notJson = { ...draft, baseDocument: "not json" };
  const outB = restoreActorVisibility(notJson, "e1", null);
  assert.ok(outB.diagnostics.length > 0, "解析失败必须拒绝");
  assert.equal(outB.draft, notJson);
  assert.match(String(outB.diagnostics[0]?.message), /无法|不猜/);
  // c) 已应用文档没有 presentation
  const noPresentation = { ...draft, baseDocument: JSON.stringify({ definitions: [] }) };
  const outC = restoreActorVisibility(noPresentation, "e1", null);
  assert.ok(outC.diagnostics.length > 0, "没有 presentation 必须拒绝");
  assert.equal(outC.draft, noPresentation);
});

test("R136 解除 e2 后恢复 → 按兄弟位置插回 [e1,e2,e3]（不是 [e1,e3,e2]）", () => {
  const draft = readPresentationDraft(visDoc({
    actorVisibility: [
      { elementId: "e1", actors: ["A"] },
      { elementId: "e2", actors: ["B"] },
      { elementId: "e3", actors: ["C"] },
    ],
  }));
  const dismissed = restoreActorVisibility(draft, "e2", null);
  assert.deepEqual(dismissed.diagnostics, []);
  assert.deepEqual(idsOf(avOf(dismissed.draft)), ["e1", "e3"], "先解除");
  const back = restoreActorVisibility(dismissed.draft, "e2", { actors: ["B"] });
  assert.deepEqual(back.diagnostics, []);
  assert.deepEqual(idsOf(avOf(back.draft)), ["e1", "e2", "e3"],
    "插回原位置，不是追加末尾");
  assert.deepEqual(avOf(back.draft), [
    { elementId: "e1", actors: ["A"] },
    { elementId: "e2", actors: ["B"] },
    { elementId: "e3", actors: ["C"] },
  ]);
});

test("R136 首条解除后恢复按后兄弟定位插回开头", () => {
  const draft = readPresentationDraft(visDoc({
    actorVisibility: [
      { elementId: "e1", actors: ["A"] },
      { elementId: "e2", actors: ["B"] },
    ],
  }));
  const dismissed = restoreActorVisibility(draft, "e1", null);
  assert.deepEqual(idsOf(avOf(dismissed.draft)), ["e2"]);
  const back = restoreActorVisibility(dismissed.draft, "e1", { actors: ["A"] });
  assert.deepEqual(back.diagnostics, []);
  assert.deepEqual(idsOf(avOf(back.draft)), ["e1", "e2"], "插回开头");
});

test("R136 插回时保持其它当前条目的相对顺序与已改内容", () => {
  const draft = readPresentationDraft(visDoc({
    actorVisibility: [
      { elementId: "e1", actors: ["A"] },
      { elementId: "e2", actors: ["B"] },
      { elementId: "e3", actors: ["C"] },
    ],
  }));
  const dismissed = restoreActorVisibility(draft, "e2", null);
  const edited = editActorVisibility(dismissed.draft, "e3", ["C2"]);
  assert.deepEqual(edited.diagnostics, []);
  const back = restoreActorVisibility(edited.draft, "e2", { actors: ["B"] });
  assert.deepEqual(back.diagnostics, []);
  assert.deepEqual(idsOf(avOf(back.draft)), ["e1", "e2", "e3"], "插回原位");
  assert.deepEqual(
    avOf(back.draft).map((one) => (one as { actors?: unknown }).actors),
    [["A"], ["B"], ["C2"]],
    "e3 的当前内容不被基线整表覆盖",
  );
});

test("R136 恢复只换 actorVisibility，其它草稿内容不被整表覆盖", () => {
  const doc = JSON.parse(visDoc({
    actorVisibility: [
      { elementId: "e1", actors: ["A"] },
      { elementId: "e2", actors: ["B"], note: "兄弟" },
    ],
  })) as { presentation: Record<string, unknown> };
  doc.presentation.somethingElse = { keep: true };
  const text = JSON.stringify(doc);
  const draft = readPresentationDraft(text);
  const edited = editActorVisibility(draft, "e1", ["C"]);
  assert.deepEqual(edited.diagnostics, []);
  const out = restoreActorVisibility(edited.draft, "e1", { actors: ["A"] });
  assert.deepEqual(out.diagnostics, []);
  assert.deepEqual(out.draft.presentation, {
    canvas: { width: 320, height: 200 },
    elements: [
      { id: "e1", kind: "text", x: 0, y: 0, width: 10, height: 10, zIndex: 0 },
      { id: "e2", kind: "text", x: 20, y: 0, width: 10, height: 10, zIndex: 0 },
      { id: "e3", kind: "text", x: 40, y: 0, width: 10, height: 10, zIndex: 0 },
    ],
    actorVisibility: [
      { elementId: "e1", actors: ["A"] },
      { elementId: "e2", actors: ["B"], note: "兄弟" },
    ],
    somethingElse: { keep: true },
  }, "只替换目标条目，其它成员与兄弟条目原样");
  assert.equal(out.draft.baseDocument, draft.baseDocument, "baseDocument 不动");
  assert.equal(out.draft.selectedElementId, draft.selectedElementId, "选择不动");
  assert.equal(out.draft.dirty, true, "内容确有变化 → dirty");
});
