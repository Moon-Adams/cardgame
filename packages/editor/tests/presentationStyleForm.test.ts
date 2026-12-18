/**
 * EC-NEXT-36 36-1 测试：元素样式纯解析与合并。
 *
 * 覆盖：缺省展示值**不写回**、颜色 `#RRGGBB` 大小写原样保留、
 * `fontSize` 正有限**不取整**、`shape` 只认两种、
 * **非对象 style** 与**无法解析的已存字段**给诊断并**保原值**、
 * **未知 style 成员原样保留**、合并**只动五个键**且不动元素其他成员。
 */
import { test } from "node:test";
import assert from "node:assert/strict";
import "./support/installDeps.ts";

import {
  DEFAULT_STYLE,
  isHexColor,
  mergeElementStyle,
  parseElementStyleForm,
  readElementStyle,
} from "../src/rules-v1/presentationStyleForm.ts";

function el(style: unknown): unknown {
  return { id: "a", kind: "button", x: 1, y: 2, width: 10, height: 10, zIndex: 0, style };
}

// ===================== 缺省 =====================

test("36-1 无 style 时给缺省展示值", () => {
  const got = readElementStyle(el(undefined));
  assert.deepEqual(got.diagnostics, []);
  assert.equal(got.texts.text, "");
  assert.equal(got.texts.color, "#111827");
  assert.equal(got.texts.backgroundColor, "#e5e7eb");
  assert.equal(got.texts.fontSize, "16");
  assert.equal(got.texts.shape, "rectangle");
});

test("36-1 读取不把缺省值写进元素", () => {
  const element = el(undefined) as Record<string, unknown>;
  const before = JSON.stringify(element);
  readElementStyle(element);
  assert.equal(JSON.stringify(element), before, "读取不得写回");
});

// ===================== 颜色 =====================

test("36-1 颜色只认六位十六进制，大小写原样保存", () => {
  const got = readElementStyle(el({ color: "#AbCdEf", backgroundColor: "#00ff00" }));
  assert.deepEqual(got.diagnostics, []);
  assert.equal(got.texts.color, "#AbCdEf", "大小写必须原样");
  assert.equal(got.texts.backgroundColor, "#00ff00");
});

test("36-1 非 #RRGGBB 颜色给诊断并保原值", () => {
  for (const bad of ["red", "#fff", "#12345", "#1234567", "123456", "#GGGGGG"]) {
    const got = readElementStyle(el({ color: bad }));
    assert.ok(got.diagnostics.some((d) => d.where === "style.color"), `${bad} 应诊断`);
    assert.equal(got.texts.color, bad, "原值必须保留");
  }
});

test("36-1 isHexColor 边界", () => {
  assert.equal(isHexColor("#000000"), true);
  assert.equal(isHexColor("#ffffff"), true);
  assert.equal(isHexColor("#FFFFFF"), true);
  assert.equal(isHexColor("#12345"), false);
  assert.equal(isHexColor("123456"), false);
  assert.equal(isHexColor(null), false);
});

// ===================== 字号 =====================

test("36-1 fontSize 正有限且不取整", () => {
  const got = readElementStyle(el({ fontSize: 16.5 }));
  assert.deepEqual(got.diagnostics, []);
  assert.equal(got.texts.fontSize, "16.5", "不得取整");
});

test("36-1 fontSize 非法给诊断并保原值", () => {
  for (const bad of [0, -1, Number.NaN, Number.POSITIVE_INFINITY]) {
    const got = readElementStyle(el({ fontSize: bad }));
    assert.ok(got.diagnostics.some((d) => d.where === "style.fontSize"));
  }
});

test("36-1 解析表单：字号必须是正有限数", () => {
  const base = {
    text: "", color: "#111827", backgroundColor: "#e5e7eb",
    fontSize: "16", shape: "rectangle",
  };
  const ok = parseElementStyleForm({ ...base, fontSize: "16.5" });
  assert.ok("values" in ok);
  assert.equal((ok as { values: { fontSize: number } }).values.fontSize, 16.5);

  for (const bad of ["0", "-2", "", "abc", "  "]) {
    const got = parseElementStyleForm({ ...base, fontSize: bad });
    assert.ok("diagnostics" in got, `${bad} 应拒绝`);
  }
});

// ===================== 形状 =====================

test("36-1 shape 只认 rectangle / ellipse", () => {
  for (const good of ["rectangle", "ellipse"]) {
    const got = readElementStyle(el({ shape: good }));
    assert.deepEqual(got.diagnostics, []);
    assert.equal(got.texts.shape, good);
  }
  const bad = readElementStyle(el({ shape: "circle" }));
  assert.ok(bad.diagnostics.some((d) => d.where === "style.shape"));
  assert.equal(bad.texts.shape, "circle", "原值保留");
});

// ===================== 文字 =====================

test("36-1 文字原样保留（空、多行、不 trim）", () => {
  const multi = "第一行\n第二行  ";
  const got = readElementStyle(el({ text: multi }));
  assert.deepEqual(got.diagnostics, []);
  assert.equal(got.texts.text, multi, "不得 trim、不得丢换行");
  assert.equal(readElementStyle(el({ text: "" })).texts.text, "");
});

test("36-1 非字符串文字给诊断", () => {
  const got = readElementStyle(el({ text: 42 }));
  assert.ok(got.diagnostics.some((d) => d.where === "style.text"));
});

// ===================== 非对象 style =====================

test("36-1 非对象 style 给诊断且不覆盖", () => {
  const got = readElementStyle(el("broken"));
  assert.ok(got.diagnostics.some((d) => d.where === "style"));
  assert.equal(got.texts.color, DEFAULT_STYLE.color);
});

test("36-1 未知 style 成员在合并后原样保留", () => {
  const element = el({
    text: "旧", color: "#000000", backgroundColor: "#ffffff", fontSize: 12,
    shape: "rectangle",
    opacity: 0.5,       // 未知成员
    transform: "rotate(3deg)",
  }) as never;
  const merged = mergeElementStyle(element, {
    text: "新", color: "#ff0000", backgroundColor: "#00ff00",
    fontSize: 20, shape: "ellipse",
  }) as unknown as Record<string, unknown>;
  const style = merged.style as Record<string, unknown>;
  assert.equal(style.text, "新");
  assert.equal(style.color, "#ff0000");
  assert.equal(style.fontSize, 20);
  assert.equal(style.shape, "ellipse");
  assert.equal(style.opacity, 0.5, "未知成员必须保留");
  assert.equal(style.transform, "rotate(3deg)");
});

test("36-1 合并只动五个键，不动元素其他成员与位置", () => {
  const element = el({ text: "a" }) as unknown as Record<string, unknown>;
  const merged = mergeElementStyle(element as never, {
    text: "b", color: "#123456", backgroundColor: "#654321",
    fontSize: 18, shape: "ellipse",
  }) as unknown as Record<string, unknown>;
  assert.equal(merged.id, "a");
  assert.equal(merged.kind, "button");
  assert.equal(merged.x, 1);
  assert.equal(merged.width, 10);
  assert.equal(merged.zIndex, 0);
});

test("36-1 合并不修改传入对象", () => {
  const element = el({ text: "原" }) as unknown as Record<string, unknown>;
  const snapshot = JSON.stringify(element);
  mergeElementStyle(element as never, {
    text: "改", color: "#111111", backgroundColor: "#222222",
    fontSize: 10, shape: "rectangle",
  });
  assert.equal(JSON.stringify(element), snapshot, "不得就地修改");
});

// ===================== 表单解析汇总 =====================

test("36-1 合法表单返回五属性", () => {
  const got = parseElementStyleForm({
    text: "中文\n换行", color: "#AbCdEf", backgroundColor: "#000000",
    fontSize: "16.5", shape: "ellipse",
  });
  assert.ok("values" in got);
  assert.deepEqual((got as { values: unknown }).values, {
    text: "中文\n换行", color: "#AbCdEf", backgroundColor: "#000000",
    fontSize: 16.5, shape: "ellipse",
  });
});

test("36-1 非法表单一次性给出多个诊断", () => {
  const got = parseElementStyleForm({
    text: "", color: "red", backgroundColor: "#fff",
    fontSize: "0", shape: "circle",
  });
  assert.ok("diagnostics" in got);
  const wheres = (got as { diagnostics: { where: string }[] }).diagnostics
    .map((d) => d.where);
  for (const expected of ["style.color", "style.backgroundColor",
    "style.fontSize", "style.shape"]) {
    assert.ok(wheres.includes(expected), `应含 ${expected}`);
  }
});
