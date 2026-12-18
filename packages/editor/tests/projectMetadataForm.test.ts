/**
 * EC-NEXT-33 测试：工程说明与标签编辑。
 *
 * 覆盖（33-4 要求「一份文档验证缺省与保留属性、单次 undo」）：
 * - `readProjectMetadata`：**缺省元数据展示空串/`[]`**、读取**不写回**；
 * - `parseProjectMetadataForm`：名称/说明**原样保存**（空串、多行、不 trim）；
 *   标签**只认 JSON 字符串数组**（不按逗号猜、不强转）、空数组合法、保顺序重复；
 * - session `setProjectMetadataFields`：**只合并三个属性**、其他 metadata 属性保持、
 *   metadata 缺省则创建、**已有非对象拒绝**、**不自动递增 revision**、
 *   **身份与其他作者数据完全保持**、单次 undo/redo。
 */
import { test } from "node:test";
import assert from "node:assert/strict";
import "./support/installDeps.ts";

import {
  isMetadataDiagnostics,
  parseProjectMetadataForm,
  readProjectMetadata,
} from "../src/rules-v1/projectMetadataForm.ts";
import { AuthorSession } from "@cardgame/project-model/rules-v1";

function doc(): Record<string, unknown> {
  return {
    schemaVersion: "0.2.0",
    semanticVersion: "0.2.0",
    packageId: "pkg-33",
    revision: 7,
    definitions: [{ kind: "real_state", id: "data", fields: ["items"] }],
    flows: [{ id: "main", states: ["s1", "s2"] }],
    queries: [{ id: "iq", expression: { basis: "committed_state", nodes: [], exits: [] } }],
    patterns: [], events: [], invocations: [],
    metadata: {
      name: "旧名",
      description: "旧说明",
      author: "作者甲",
      rulesVersion: "R4",
      tags: ["a", "b"],
      extra: { keep: 1 },
    },
  };
}

// ===================== 读取 =====================

test("33-1 读取已有元数据", () => {
  const form = readProjectMetadata(JSON.stringify(doc()));
  assert.deepEqual(form, { name: "旧名", description: "旧说明", tags: ["a", "b"] });
});

test("33-1 缺省元数据展示空串与 []", () => {
  const d = doc();
  delete d.metadata;
  const form = readProjectMetadata(JSON.stringify(d));
  assert.deepEqual(form, { name: "", description: "", tags: [] });
});

test("33-1 读取不写回", () => {
  const original = JSON.stringify(doc());
  readProjectMetadata(original);
  assert.equal(original, JSON.stringify(doc()), "读取不得改动文档文本");
});

test("33-1 文档非法时返回空表单而不抛", () => {
  const form = readProjectMetadata("not json");
  assert.deepEqual(form, { name: "", description: "", tags: [] });
});

// ===================== 解析 =====================

test("33-1 名称与说明原样保存（空串、多行、不 trim）", () => {
  const got = parseProjectMetadataForm({
    name: "  带空格的名称  ",
    description: "第一行\n第二行",
    tags: "[]",
  });
  assert.ok(!isMetadataDiagnostics(got));
  assert.equal((got as { name: string }).name, "  带空格的名称  ", "不得 trim");
  assert.equal((got as { description: string }).description, "第一行\n第二行");
});

test("33-1 空名称与空说明合法", () => {
  const got = parseProjectMetadataForm({ name: "", description: "", tags: "[]" });
  assert.ok(!isMetadataDiagnostics(got));
});

test("33-1 标签只认 JSON 字符串数组（不按逗号猜）", () => {
  for (const bad of ["a,b", "[\"a\",1]", "[1]", "{\"a\":1}", ""]) {
    const got = parseProjectMetadataForm({ name: "n", description: "d", tags: bad });
    assert.ok(isMetadataDiagnostics(got), `${bad} 应拒绝`);
  }
});

test("33-1 空标签数组合法、顺序与重复保留", () => {
  const empty = parseProjectMetadataForm({ name: "n", description: "d", tags: "[]" });
  assert.ok(!isMetadataDiagnostics(empty));
  assert.deepEqual((empty as { tags: string[] }).tags, []);

  const dup = parseProjectMetadataForm({
    name: "n", description: "d", tags: '["b","a","a"]',
  });
  assert.deepEqual((dup as { tags: string[] }).tags, ["b", "a", "a"]);
});

test("33-1 已经是数组的标签也接受（原生字符串）", () => {
  const got = parseProjectMetadataForm({ name: "n", description: "d", tags: ["x"] });
  assert.ok(!isMetadataDiagnostics(got));
  assert.deepEqual((got as { tags: string[] }).tags, ["x"]);
  const bad = parseProjectMetadataForm({ name: "n", description: "d", tags: [1] });
  assert.ok(isMetadataDiagnostics(bad));
});

test("33-1 名称/说明非字符串拒绝", () => {
  assert.ok(isMetadataDiagnostics(
    parseProjectMetadataForm({ name: 1, description: "d", tags: "[]" })));
  assert.ok(isMetadataDiagnostics(
    parseProjectMetadataForm({ name: "n", description: null, tags: "[]" })));
});

// ===================== session =====================

test("33-1 只合并三个属性，其他 metadata 属性保持", () => {
  const session = new AuthorSession(doc() as never);
  session.apply({
    type: "setProjectMetadataFields",
    name: "新名", description: "新说明", tags: ["z"],
  } as never);
  const out = JSON.parse(session.exportDocument());
  assert.deepEqual(out.metadata, {
    name: "新名", description: "新说明",
    author: "作者甲", rulesVersion: "R4",
    tags: ["z"], extra: { keep: 1 },
  }, "author/rulesVersion/extra 必须保持");
});

test("33-1 身份与 revision 完全保持", () => {
  const before = doc();
  const session = new AuthorSession(before as never);
  session.apply({
    type: "setProjectMetadataFields", name: "n", description: "d", tags: [],
  } as never);
  const out = JSON.parse(session.exportDocument());
  assert.equal(out.packageId, "pkg-33", "包身份不得变");
  assert.equal(out.revision, 7, "**不自动递增 revision**");
  assert.equal(out.schemaVersion, before.schemaVersion);
  assert.equal(out.semanticVersion, before.semanticVersion);
  // 其他作者数据不动
  assert.deepEqual(out.definitions, before.definitions);
  assert.deepEqual(out.queries, before.queries);
  assert.deepEqual(out.flows, before.flows);
});

test("33-1 metadata 缺省则创建", () => {
  const d = doc();
  delete d.metadata;
  const session = new AuthorSession(d as never);
  session.apply({
    type: "setProjectMetadataFields", name: "n", description: "d", tags: ["t"],
  } as never);
  const out = JSON.parse(session.exportDocument());
  assert.deepEqual(out.metadata, { name: "n", description: "d", tags: ["t"] });
});

test("33-1 已有非对象 metadata 拒绝且不覆盖", () => {
  const d = doc();
  d.metadata = "broken";
  const session = new AuthorSession(d as never);
  assert.throws(() => session.apply({
    type: "setProjectMetadataFields", name: "n", description: "d", tags: [],
  } as never), /不是对象|拒绝覆盖/);
});

test("33-1 单次 undo/redo 只影响 metadata", () => {
  const session = new AuthorSession(doc() as never);
  const before = session.exportDocument();
  session.apply({
    type: "setProjectMetadataFields", name: "N", description: "D", tags: ["T"],
  } as never);
  const after = session.exportDocument();
  assert.notEqual(after, before);

  session.undo();
  assert.equal(session.exportDocument(), before, "undo 必须整体恢复");
  session.redo();
  assert.equal(session.exportDocument(), after, "redo 必须整体重做");

  // 只动 metadata
  const b = JSON.parse(before);
  const a = JSON.parse(after);
  assert.deepEqual(a.definitions, b.definitions);
  assert.deepEqual(a.queries, b.queries);
  assert.deepEqual(a.patterns, b.patterns);
});
