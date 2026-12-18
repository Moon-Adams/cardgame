/**
 * EC-NEXT-35 35-1 测试：手势纯换算。
 *
 * 覆盖：`dx=(clientX-startX)/zoom` 的正反例（200% 移动 40px → 逻辑 20；
 * 50% 移动 40px → 逻辑 80）；move 保尺寸、resize 改右下角且左上不动；
 * 不吸附不夹紧（负位移允许）；取消恢复起点与原 dirty；
 * 不可落地候选（非正尺寸）被拒。
 */
import { test } from "node:test";
import assert from "node:assert/strict";
import "./support/installDeps.ts";

import {
  beginGeometryGesture,
  cancelGeometryGesture,
  geometryToTexts,
  isLandableGeometry,
  updateGeometryGesture,
} from "../src/rules-v1/presentationGesture.ts";

const EL = {
  id: "a", kind: "button", x: 100, y: 50, width: 120, height: 60, zIndex: 3,
} as never;

function start(mode: "move" | "resize", zoom: number, dirty = false) {
  return beginGeometryGesture(EL, { clientX: 200, clientY: 300 }, mode, zoom, dirty);
}

// ===================== 缩放换算 =====================

test("35-1 100%：屏幕移动 40px → 逻辑 40", () => {
  const s = start("move", 1);
  const g = updateGeometryGesture(s, { clientX: 240, clientY: 300 });
  assert.equal(g.x, 140);
  assert.equal(g.y, 50);
});

test("35-1 200%：屏幕移动 40px → 逻辑 20", () => {
  const s = start("move", 2);
  const g = updateGeometryGesture(s, { clientX: 240, clientY: 300 });
  assert.equal(g.x, 120, "100 + 40/2");
});

test("35-1 50%：屏幕移动 40px → 逻辑 80", () => {
  const s = start("move", 0.5);
  const g = updateGeometryGesture(s, { clientX: 240, clientY: 300 });
  assert.equal(g.x, 180, "100 + 40/0.5");
});

test("35-1 双向增量（左上）", () => {
  const s = start("move", 2);
  const g = updateGeometryGesture(s, { clientX: 160, clientY: 260 });
  assert.equal(g.x, 80, "100 + (-40)/2");
  assert.equal(g.y, 30, "50 + (-40)/2");
});

// ===================== move / resize 语义 =====================

test("35-1 move 只改坐标，保尺寸与层次", () => {
  const s = start("move", 1);
  const g = updateGeometryGesture(s, { clientX: 250, clientY: 350 });
  assert.deepEqual(
    { x: g.x, y: g.y, width: g.width, height: g.height, zIndex: g.zIndex },
    { x: 150, y: 100, width: 120, height: 60, zIndex: 3 });
});

test("35-1 resize 改右下角：左上不动、宽高按增量", () => {
  const s = start("resize", 1);
  const g = updateGeometryGesture(s, { clientX: 260, clientY: 340 });
  assert.deepEqual(
    { x: g.x, y: g.y, width: g.width, height: g.height },
    { x: 100, y: 50, width: 180, height: 100 });
});

test("35-1 resize 在 200% 下增量减半", () => {
  const s = start("resize", 2);
  const g = updateGeometryGesture(s, { clientX: 240, clientY: 320 });
  assert.equal(g.width, 140, "120 + 40/2");
  assert.equal(g.height, 70, "60 + 20/2");
});

// ===================== 不吸附、不夹紧 =====================

test("35-1 不夹紧：负坐标允许", () => {
  const s = start("move", 1);
  const g = updateGeometryGesture(s, { clientX: -100, clientY: -100 });
  assert.equal(g.x, -200, "100 + (-100-200)/1");
  assert.equal(g.y, -350, "50 + (-100-300)/1");
  assert.equal(isLandableGeometry(g).ok, true, "负坐标可落地");
});

test("35-1 resize 缩到非正尺寸时不可落地", () => {
  const s = start("resize", 1);
  const g = updateGeometryGesture(s, { clientX: 0, clientY: 0 });
  assert.equal(g.width, -80, "120 + (-200)");
  const got = isLandableGeometry(g);
  assert.equal(got.ok, false);
  assert.match((got as { message: string }).message, /大于 0/);
});

// ===================== 取消 =====================

test("35-1 取消恢复起点几何与原 dirty", () => {
  const s = start("move", 2, true);
  const back = cancelGeometryGesture(s);
  assert.deepEqual(back.geometry, { x: 100, y: 50, width: 120, height: 60, zIndex: 3 });
  assert.equal(back.dirty, true, "原 dirty 必须原样恢复");
  assert.equal(back.elementId, "a");
});

test("35-1 起点快照保留 zoom 与元素值", () => {
  const s = start("move", 0.5, false);
  assert.equal(s.zoom, 0.5);
  assert.deepEqual(s.pointer, { clientX: 200, clientY: 300 });
  assert.equal(s.geometry.x, 100);
});

// ===================== 边界 =====================

test("35-1 zoom 非正或非有限时明确报错", () => {
  for (const bad of [0, -1, Number.NaN, Number.POSITIVE_INFINITY]) {
    assert.throws(() => start("move", bad), /zoom 必须是正有限数/);
  }
});

test("35-1 表单原文保有限小数（R111-1：不取整）", () => {
  const s = start("move", 2);
  const g = updateGeometryGesture(s, { clientX: 235, clientY: 305 });
  const texts = geometryToTexts(g);
  // 117.5 / 52.5 必须**原样保留**——取整会让手势回写与规则 04 冲突
  assert.deepEqual(texts, {
    x: "117.5", y: "52.5", width: "120", height: "60", zIndex: "3",
  });
});

test("35-1 isLandableGeometry 覆盖非有限与层次", () => {
  const ok = { x: 0, y: 0, width: 1, height: 1, zIndex: 0 };
  assert.equal(isLandableGeometry(ok).ok, true);
  for (const bad of [
    { ...ok, x: Number.NaN },
    { ...ok, width: Number.POSITIVE_INFINITY },
    { ...ok, zIndex: 1.5 },
  ]) {
    assert.equal(isLandableGeometry(bad).ok, false);
  }
});
