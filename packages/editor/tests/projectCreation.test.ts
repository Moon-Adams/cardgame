/**
 * EC-NEXT-17 17-1：空工程构造测试。
 *
 * 设计要求「一个合法例、空 id 拒绝及无默认业务对象足够」。
 */
import { test } from "node:test";
import assert from "node:assert/strict";
import "./support/installDeps.ts";

import {
  NEW_PROJECT_SCHEMA_VERSION,
  buildEmptyProject,
} from "../src/rules-v1/projectCreation.ts";

function doc(packageId = "emptyA"): Record<string, unknown> {
  const out = buildEmptyProject({ packageId });
  return out.document as unknown as Record<string, unknown>;
}

test("17-1 合法例：返回 0.2.1 空工程", () => {
  const out = buildEmptyProject({ packageId: "emptyA" });
  assert.deepEqual(out.diagnostics, []);
  const built = out.document as unknown as Record<string, unknown>;
  assert.ok(built, "应返回文档");
  assert.equal(built.packageId, "emptyA");
  assert.equal(built.schemaVersion, "0.2.1");
  assert.equal(built.semanticVersion, "0.2.1");
  assert.equal(built.schemaVersion, NEW_PROJECT_SCHEMA_VERSION);
  assert.equal(built.revision, 1);
});

test("17-1 四个集合都为空数组", () => {
  const built = doc();
  for (const key of ["definitions", "flows", "queries", "events", "invocations"]) {
    assert.ok(Array.isArray(built[key]), `${key} 应是数组`);
    assert.equal((built[key] as unknown[]).length, 0, `${key} 应为空`);
  }
});

test("17-1 无默认业务对象（不暗造 game/player/region/main）", () => {
  const built = doc();
  assert.deepEqual(built.definitions, [], "不应有 game/player/region");
  assert.deepEqual(built.flows, [], "不应有默认 main");
  assert.deepEqual(built.queries, [], "不应有默认查询");
});

test("17-1 空 id → 定位拒绝", () => {
  for (const bad of ["", "   ", "\t"]) {
    const out = buildEmptyProject({ packageId: bad });
    assert.equal(out.document, null, "空 id 不应返回文档");
    assert.ok(out.diagnostics.some((d) => d.where === "packageId"));
  }
});

test("17-1 id 会 trim", () => {
  const built = doc("  emptyA  ");
  assert.equal(built.packageId, "emptyA");
});

test("17-1 每次返回新对象（不共享引用）", () => {
  const a = doc("x1");
  const b = doc("x2");
  assert.notEqual(a, b, "应是不同对象");
  assert.notEqual(a.definitions, b.definitions, "数组也不共享");
  (a.definitions as unknown[]).push({ kind: "real_state", id: "g" });
  assert.equal((b.definitions as unknown[]).length, 0);
});
