/**
 * EC-NEXT-08 08-1：工程文件**浏览器侧**解析（局部语义）。
 *
 * QA-EC08-FILE01 订正后本模块只做纯解析：
 * - 非空 → JSON → 顶层对象 → `schemaVersion` 非空字符串；
 * - **不做**结构/契约校验（那在服务端 `POST /api/validate-project`）；
 * - 返回值用 `candidate` + `needsSchemaCheck: true` 明确标注这一点。
 *
 * 结构校验由服务端负责，其正确性由真实 HTTP 探针取证，**不在此冒充**。
 */
import { test } from "node:test";
import assert from "node:assert/strict";
import "./support/installDeps.ts";

import {
  exportDocumentText,
  isWritableProjectText,
  readProjectFile,
  suggestedFileName,
  writeProjectFile,
} from "../src/rules-v1/projectFile.ts";
import { collectionPredicateDemoPackage, collectionAggregateDemoPackage }
  from "../src/rules-v1/multiDemo.ts";
import { AuthorSession } from "@cardgame/project-model/rules-v1";

function goodText(): string {
  return new AuthorSession(collectionPredicateDemoPackage()).exportDocument();
}

test("解析合法工程：返回候选并标注待服务校验", () => {
  const result = readProjectFile(goodText());
  assert.deepEqual(result.diagnostics, []);
  assert.ok(result.candidate);
  assert.equal(result.candidate.needsSchemaCheck, true,
    "浏览器侧只解析，必须标注还需服务端校验");
  assert.equal(result.candidate.document.schemaVersion, "0.2.0");
});

test("坏 JSON：文件诊断且候选为 null", () => {
  const result = readProjectFile("{ 不是 json");
  assert.equal(result.candidate, null);
  assert.equal(result.diagnostics.length, 1);
  assert.equal(result.diagnostics[0]?.where, "file");
  assert.match(result.diagnostics[0]?.message ?? "", /JSON/);
});

test("空文本：明确诊断，不补默认样例", () => {
  for (const text of ["", "   ", "\n"]) {
    const result = readProjectFile(text);
    assert.equal(result.candidate, null);
    assert.equal(result.diagnostics.length, 1);
  }
});

test("顶层不是对象：拒绝", () => {
  for (const text of ["[]", "42", "null", "\"x\""]) {
    const result = readProjectFile(text);
    assert.equal(result.candidate, null, `${text} 应被拒绝`);
  }
});

test("缺 schemaVersion：拒绝且指明字段", () => {
  const doc = JSON.parse(goodText()) as Record<string, unknown>;
  delete doc.schemaVersion;
  const result = readProjectFile(JSON.stringify(doc));
  assert.equal(result.candidate, null);
  assert.equal(result.diagnostics[0]?.where, "schemaVersion");
});

test("浏览器侧不判断版本是否受支持（留给服务端）", () => {
  const doc = JSON.parse(goodText()) as Record<string, unknown>;
  doc.schemaVersion = "9.9.9";
  const result = readProjectFile(JSON.stringify(doc));
  // 解析层只要求"有版本"，不判断支持与否——那是服务端职责
  assert.ok(result.candidate, "解析层应放过未知版本，由服务端明确拒绝");
  assert.equal(result.candidate?.document.schemaVersion, "9.9.9");
});

test("未知字段原样保留在候选里（拒绝与否由契约/服务端决定）", () => {
  const doc = JSON.parse(goodText()) as Record<string, unknown>;
  doc.experimentalField = { keep: [1, 2, 3] };
  const result = readProjectFile(JSON.stringify(doc));
  assert.deepEqual(result.diagnostics, []);
  assert.deepEqual(
    (result.candidate?.document as Record<string, unknown>).experimentalField,
    { keep: [1, 2, 3] },
    "解析层不得静默删除未知字段",
  );
});

test("导出只含已应用配置，且能与解析往返", () => {
  const pkg = collectionAggregateDemoPackage();
  const applied = new AuthorSession(pkg).exportDocument();
  const text = exportDocumentText(applied);
  assert.ok(isWritableProjectText(text));
  const back = readProjectFile(text);
  assert.deepEqual(back.diagnostics, []);
  assert.equal(
    (back.candidate?.document as { packageId?: string }).packageId, pkg.packageId);
  assert.deepEqual(JSON.parse(writeProjectFile(text)), JSON.parse(text));
});

test("导出不再双层包装：文本进、对象出", () => {
  const text = new AuthorSession(collectionPredicateDemoPackage()).exportDocument();
  const parsed = JSON.parse(exportDocumentText(text)) as unknown;
  assert.equal(typeof parsed, "object");
  assert.ok(parsed !== null && !Array.isArray(parsed),
    "导出的顶层必须是对象，而不是被再包装的字符串");
});

test("writeProjectFile 规范化缩进并对坏输入原样返回", () => {
  assert.equal(writeProjectFile(JSON.stringify({ a: 1 })),
    `${JSON.stringify({ a: 1 }, null, 2)}\n`);
  assert.equal(writeProjectFile("坏输入"), "坏输入");
});

test("suggestedFileName 依 packageId/revision 生成，缺失时退回默认", () => {
  assert.equal(suggestedFileName(JSON.stringify({ packageId: "demo-x", revision: 3 })),
    "demo-x-r3.json");
  assert.equal(suggestedFileName(JSON.stringify({})), "author-package.json");
  assert.equal(suggestedFileName("坏"), "author-package.json");
});
