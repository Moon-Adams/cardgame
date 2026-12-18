/**
 * 87 / 0.2.11 · 预算表单（`applyAutoChainStepLimit`）。
 *
 * 判据来自契约：
 * - 空白 → **删除**可选键（不是写 0、不是写 1000）；
 * - 正整数 → 写为 **JSON 数字**；
 * - 非正整数 / 无法精确表示 / 旧版本 → **字段原因**，**原文返回**（草稿保留）；
 * - **只改预算字段**。
 */
import assert from "node:assert/strict";
import { test } from "node:test";

import {
  applyAutoChainStepLimit,
  autoChainStepLimitText,
} from "../src/rules-v1/autoChainBudgetForm.ts";

/** 取第一条诊断的消息；没有诊断就直接失败，避免"可能 undefined"。 */
const firstMessage = (diagnostics: readonly { message: string }[]): string => {
  assert.ok(diagnostics.length > 0, "应当有诊断");
  return diagnostics[0]!.message;
};

const doc = (extra = {}) => JSON.stringify({
  schemaVersion: "0.2.11",
  semanticVersion: "0.2.11",
  packageId: "p1",
  revision: 1,
  definitions: [],
  flows: [{ id: "main", states: ["s1"] }],
  events: [],
  invocations: [],
  queries: [],
  ...extra,
});

test("正整数写成 JSON 数字", () => {
  const result = applyAutoChainStepLimit(doc(), "1");
  assert.equal(result.ok, true, JSON.stringify(result.diagnostics));
  const parsed = JSON.parse(result.documentText);
  assert.equal(parsed.autoChainStepLimit, 1);
  assert.equal(typeof parsed.autoChainStepLimit, "number", "必须是数字而不是字符串");
});

test("空白删除可选键（不写 0、不写 1000）", () => {
  const before = doc({ autoChainStepLimit: 5 });
  const result = applyAutoChainStepLimit(before, "   ");
  assert.equal(result.ok, true, JSON.stringify(result.diagnostics));
  const parsed = JSON.parse(result.documentText);
  assert.equal("autoChainStepLimit" in parsed, false,
    "空白必须是删除键，而不是写一个值");
});

test("零与负数被拒", () => {
  for (const bad of ["0", "-3"]) {
    const result = applyAutoChainStepLimit(doc(), bad);
    assert.equal(result.ok, false, `${bad} 应被拒`);
    assert.match(firstMessage(result.diagnostics), /正整数/);
    assert.equal(result.documentText, doc(), "拒绝时必须原样返回原文");
  }
});

test("无法精确表示的输入被拒", () => {
  const before = doc();
  const result = applyAutoChainStepLimit(before, "9007199254740993");
  assert.equal(result.ok, false);
  assert.match(firstMessage(result.diagnostics), /安全整数范围/);
  assert.equal(result.documentText, before, "拒绝时必须原样返回原文");
});

test("非数字字样被拒", () => {
  for (const bad of ["1.5", "abc", "1e3", "+2"]) {
    const result = applyAutoChainStepLimit(doc(), bad);
    assert.equal(result.ok, false, `${bad} 应被拒`);
  }
});

test("0.2.9 上合法值**一次应用成功**（同时写格式与预算）", () => {
  // **C286 / QA-EC87-AUTHOR01**：不再要求先单独点升级。
  const before = JSON.stringify({ ...JSON.parse(doc()), schemaVersion: "0.2.9",
                                  semanticVersion: "0.2.9" });
  const result = applyAutoChainStepLimit(before, "1");
  assert.equal(result.ok, true, JSON.stringify(result.diagnostics));
  assert.equal(result.changed, true);
  const parsed = JSON.parse(result.documentText);
  assert.equal(parsed.autoChainStepLimit, 1, "预算要写进去");
  assert.equal(parsed.schemaVersion, "0.2.11", "格式要一起升");
  assert.equal(parsed.semanticVersion, "0.2.9",
    "semanticVersion 与 schemaVersion **独立**，不跟着改");
});

test("0.2.9 上空白：成功且**不改文档**", () => {
  const before = JSON.stringify({ ...JSON.parse(doc()), schemaVersion: "0.2.9" });
  const result = applyAutoChainStepLimit(before, "   ");
  assert.equal(result.ok, true, JSON.stringify(result.diagnostics));
  assert.equal(result.changed, false);
  assert.equal(result.documentText, before, "没有要写的值就不改格式");
});

test("0.2.9 上非法值：保留输入、报原因、不改文档", () => {
  const before = JSON.stringify({ ...JSON.parse(doc()), schemaVersion: "0.2.9" });
  const result = applyAutoChainStepLimit(before, "0");
  assert.equal(result.ok, false);
  assert.match(firstMessage(result.diagnostics), /正整数/);
  assert.equal(result.documentText, before);
});

test("只改预算字段，别的不动", () => {
  const before = doc({ autoChainStepLimit: 1, note: "keep-me" });
  const result = applyAutoChainStepLimit(before, "7");
  assert.equal(result.ok, true);
  const parsed = JSON.parse(result.documentText);
  assert.equal(parsed.autoChainStepLimit, 7);
  assert.equal(parsed.note, "keep-me", "其它字段必须原样保留");
  assert.equal(parsed.packageId, "p1");
});

test("读回控件文本：有键给值、缺键给空串", () => {
  assert.equal(autoChainStepLimitText(doc({ autoChainStepLimit: 3 })), "3");
  assert.equal(autoChainStepLimitText(doc()), "");
  // 非法值也要照原样显示，作者才看得见自己写了什么
  assert.equal(
    autoChainStepLimitText(doc({ autoChainStepLimit: "oops" })), "oops");
});
