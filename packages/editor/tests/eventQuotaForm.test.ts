/**
 * R211/86：**限次表单模型**（`eventQuotaForm`）。
 *
 * 纪律（与 `eventTriggerForm` 同）：
 * - **省略 = 不限次**，所以"清除"必须**删掉字段**，不能写 `{"max":0}`；
 * - **版本门**：`quota` 只在 0.2.4 合法，旧版要显式升级，**不改文档**；
 * - 失败时**返回原文**（页面据此保留作者输入）。
 */
import { test } from "node:test";
import assert from "node:assert/strict";

import {
  QUOTA_SCHEMA_VERSION,
  applyEventQuota,
  isQuotaDraftComplete,
  quotaDraftProblem,
  quotaValueOf,
  enableQuotaVersion,
  readEventQuota,
  type EventQuotaDraft,
} from "../src/rules-v1/eventQuotaForm.ts";

function doc(version: string, quota?: unknown, extraEvents = false): string {
  const events: Record<string, unknown>[] = [
    { id: "ev1", flowId: "main", binding: { state: "s1" },
      control: { transition: "s2" } },
  ];
  if (quota !== undefined) events[0]!.quota = quota;
  if (extraEvents) {
    events.push({ id: "ev2", flowId: "main", binding: { state: "s1" },
                  control: { transition: "s2" } });
  }
  return JSON.stringify({ schemaVersion: version, semanticVersion: version,
    events }, null, 2);
}

function draft(overrides: Partial<EventQuotaDraft> = {}): EventQuotaDraft {
  return {
    enabled: true,
    max: "1",
    periodKind: "",
    periodRoundId: "",
    ownerKind: "",
    ownerExpr: "",
    ...overrides,
  };
}

test("省略 quota 是合法的：present=false、ok=true、不限次", () => {
  const read = readEventQuota(doc("0.2.4"), "ev1");
  assert.equal(read.present, false);
  assert.equal(read.ok, true);
  assert.equal(read.writable, true);
  assert.equal(read.draft.enabled, false);
});

test("读出最小例 {max:1}", () => {
  const read = readEventQuota(doc("0.2.4", { max: 1 }), "ev1");
  assert.equal(read.present, true);
  assert.equal(read.ok, true);
  assert.equal(read.draft.max, "1");
  assert.equal(read.draft.periodKind, "");
  assert.equal(read.draft.ownerKind, "");
});

test("读出 period / owner 的三种形状", () => {
  const withPeriod = readEventQuota(
    doc("0.2.4", { max: 1, period: "match" }), "ev1");
  assert.equal(withPeriod.draft.periodKind, "match");

  const withRound = readEventQuota(
    doc("0.2.4", { max: 1, period: { roundId: "r1" } }), "ev1");
  assert.equal(withRound.draft.periodKind, "roundId");
  assert.equal(withRound.draft.periodRoundId, "r1");

  const withActor = readEventQuota(
    doc("0.2.4", { max: 1, owner: "actor" }), "ev1");
  assert.equal(withActor.draft.ownerKind, "actor");

  const withExpr = readEventQuota(
    doc("0.2.4", { max: 1, owner: { playersExpr: "q1" } }), "ev1");
  assert.equal(withExpr.draft.ownerKind, "playersExpr");
  assert.equal(withExpr.draft.ownerExpr, "q1");
});

test("旧版本的 quota 读得出来但不 writable，并给显式升级诊断", () => {
  const read = readEventQuota(doc("0.2.3", { max: 1 }), "ev1");
  assert.equal(read.present, true);
  assert.equal(read.ok, false);
  assert.equal(read.writable, false);
  const codes = read.diagnostics.map((one) => one.code);
  assert.ok(codes.includes("quota_version_unsupported"));
  assert.ok(read.diagnostics.some((one) => one.message.includes("0.2.4")));
});

test("坏的 max 给定位诊断", () => {
  for (const bad of [-1, 1.5, "1", null, true]) {
    const read = readEventQuota(doc("0.2.4", { max: bad }), "ev1");
    assert.equal(read.ok, false, `max=${JSON.stringify(bad)}`);
    assert.ok(read.diagnostics.some((one) => one.path === "quota.max"),
      `max=${JSON.stringify(bad)} 应定位 quota.max`);
  }
});

test("max:0 是合法的（始终超限是运行期语义）", () => {
  const read = readEventQuota(doc("0.2.4", { max: 0 }), "ev1");
  assert.equal(read.ok, true);
  assert.equal(read.draft.max, "0");
});

test("写最小例", () => {
  const result = applyEventQuota(doc("0.2.4"), "ev1", draft({ max: "1" }));
  assert.equal(result.ok, true, JSON.stringify(result.diagnostics));
  const parsed = JSON.parse(result.documentText) as {
    events: Array<Record<string, unknown>> };
  assert.deepEqual(parsed.events[0]!.quota, { max: 1 });
});

test("写 period/owner 的四种组合", () => {
  const cases: Array<[Partial<EventQuotaDraft>, Record<string, unknown>]> = [
    [{ periodKind: "match" }, { max: 1, period: "match" }],
    [{ periodKind: "roundId", periodRoundId: "r1" },
      { max: 1, period: { roundId: "r1" } }],
    [{ ownerKind: "actor" }, { max: 1, owner: "actor" }],
    [{ ownerKind: "playersExpr", ownerExpr: "q1" },
      { max: 1, owner: { playersExpr: "q1" } }],
  ];
  for (const [overrides, expected] of cases) {
    const result = applyEventQuota(doc("0.2.4"), "ev1", draft(overrides));
    assert.equal(result.ok, true, JSON.stringify(overrides));
    const parsed = JSON.parse(result.documentText) as {
      events: Array<Record<string, unknown>> };
    assert.deepEqual(parsed.events[0]!.quota, expected);
  }
});

test("清除限次要**删掉字段**，不是写 max:0", () => {
  const result = applyEventQuota(
    doc("0.2.4", { max: 1 }), "ev1", draft({ enabled: false }));
  assert.equal(result.ok, true);
  const parsed = JSON.parse(result.documentText) as {
    events: Array<Record<string, unknown>> };
  assert.equal("quota" in parsed.events[0]!, false,
    "清除后不该留 quota 键（省略才是「不限次」）");
});

test("旧版本拒绝写入且**返回原文**", () => {
  const original = doc("0.2.3");
  const result = applyEventQuota(original, "ev1", draft());
  assert.equal(result.ok, false);
  assert.equal(result.documentText, original, "失败时必须返回原文");
  assert.ok(result.diagnostics.some(
    (one) => one.code === "quota_version_unsupported"));
});

test("草稿没填完时拒绝并返回原文（页面保留输入）", () => {
  const original = doc("0.2.4");
  for (const bad of ["", "abc", "-1", "1.5"]) {
    const result = applyEventQuota(original, "ev1", draft({ max: bad }));
    assert.equal(result.ok, false, `max=${JSON.stringify(bad)}`);
    assert.equal(result.documentText, original);
    assert.ok(result.diagnostics.some(
      (one) => one.code === "quota_draft_incomplete"));
  }
});

test("roundId 形状缺 id 时不完整", () => {
  assert.equal(isQuotaDraftComplete(
    draft({ periodKind: "roundId", periodRoundId: "" })), false);
  assert.equal(isQuotaDraftComplete(
    draft({ periodKind: "roundId", periodRoundId: "r1" })), true);
});

test("表达式形状缺 id 时不完整", () => {
  assert.equal(isQuotaDraftComplete(
    draft({ ownerKind: "playerExpr", ownerExpr: "" })), false);
  assert.equal(isQuotaDraftComplete(
    draft({ ownerKind: "playerExpr", ownerExpr: "q1" })), true);
});

test("quotaValueOf：enabled=false 返回 undefined（删字段的信号）", () => {
  assert.equal(quotaValueOf(draft({ enabled: false })), undefined);
  assert.deepEqual(quotaValueOf(draft({ max: "2" })), { max: 2 });
});

test("改限次不动别的事件", () => {
  const result = applyEventQuota(doc("0.2.4", undefined, true), "ev1", draft());
  const parsed = JSON.parse(result.documentText) as {
    events: Array<Record<string, unknown>> };
  assert.equal(parsed.events.length, 2);
  assert.equal("quota" in parsed.events[1]!, false, "ev2 不该被写进 quota");
});

test("事件不存在/重复：拒绝且不任选", () => {
  const missing = applyEventQuota(doc("0.2.4"), "nope", draft());
  assert.equal(missing.ok, false);
  assert.ok(missing.diagnostics.some((one) => one.code === "quota_event_missing"));

  const duplicated = JSON.stringify({
    schemaVersion: "0.2.4",
    events: [{ id: "ev1", quota: { max: 1 } }, { id: "ev1" }],
  });
  const read = readEventQuota(duplicated, "ev1");
  assert.equal(read.ok, false);
  assert.ok(read.diagnostics.some((one) => one.code === "quota_event_ambiguous"));
});

test("写进去再读回来一致（往返）", () => {
  const written = applyEventQuota(doc("0.2.4"), "ev1", draft({
    max: "3", periodKind: "state", ownerKind: "proposer",
  }));
  assert.equal(written.ok, true);
  const read = readEventQuota(written.documentText, "ev1");
  assert.equal(read.ok, true);
  assert.equal(read.draft.max, "3");
  assert.equal(read.draft.periodKind, "state");
  assert.equal(read.draft.ownerKind, "proposer");
});

test("协议常量是 0.2.4", () => {
  assert.equal(QUOTA_SCHEMA_VERSION, "0.2.4");
});

// ============ 显式升级到 0.2.4（`enableQuotaVersion`）============
//
// 为什么不复用 `subscriptionVersionAction`：那个动作**写死 0.2.3**，
// 传 0.2.4 会被它拒；改它的常量会动到既有语义。所以限次自己有一份。

test("升级：必须显式（不自动升）", () => {
  const text = doc("0.2.3");
  const result = enableQuotaVersion(text, { baseDocument: text });
  assert.equal(result.ok, false);
  assert.equal(result.changed, false);
  assert.ok(result.diagnostics.some(
    (one) => one.code === "quota_upgrade_not_explicit"));
  assert.equal(result.documentText, text);
});

test("升级：草稿必须基于当前文档", () => {
  const text = doc("0.2.3");
  const result = enableQuotaVersion(text, {
    explicit: true, baseDocument: text + " ",
  });
  assert.equal(result.ok, false);
  assert.ok(result.diagnostics.some(
    (one) => one.code === "quota_upgrade_stale_draft"));
});

test("升级：0.2.3 → 0.2.4，只改两个版本字段", () => {
  const text = doc("0.2.3", { max: 1 }, true);
  const result = enableQuotaVersion(text, { explicit: true, baseDocument: text });
  assert.equal(result.ok, true);
  assert.equal(result.status, "upgraded");
  assert.equal(result.changed, true);
  const before = JSON.parse(text) as Record<string, unknown>;
  const after = JSON.parse(result.documentText) as Record<string, unknown>;
  assert.equal(after.schemaVersion, "0.2.4");
  assert.equal(after.semanticVersion, "0.2.4");
  // **其余一个字节都不动**
  assert.deepEqual(after.events, before.events);
  assert.deepEqual(after.packageId, before.packageId);
});

test("升级：已是 0.2.4 → already_enabled 且**一个字节都不改**", () => {
  const text = doc("0.2.4", { max: 1 });
  const result = enableQuotaVersion(text, { explicit: true, baseDocument: text });
  assert.equal(result.ok, true);
  assert.equal(result.status, "already_enabled");
  assert.equal(result.changed, false);
  assert.equal(result.documentText, text, "已启用时绝不改写（不降级、不重复改）");
});

test("升级：更高/未知版本 → unsupported 且保原文", () => {
  const versions = ["0.9.0", "9.0.0", "0.2.5", "0.1.999"];
  for (const version of versions) {
    const text = doc(version);
    const result = enableQuotaVersion(text, { explicit: true, baseDocument: text });
    assert.equal(result.ok, false, version);
    assert.equal(result.status, "unsupported", version);
    assert.equal(result.documentText, text, `${version} 不该被改写`);
  }
});

test("升级：0.1.9 这类旧版本能升", () => {
  const text = doc("0.1.9");
  const result = enableQuotaVersion(text, { explicit: true, baseDocument: text });
  assert.equal(result.ok, true);
  assert.equal(result.status, "upgraded");
  const parsed = JSON.parse(result.documentText) as { schemaVersion?: string };
  assert.equal(parsed.schemaVersion, "0.2.4");
});

test("升级后可以写限次（端到端）", () => {
  const oldText = doc("0.2.3");
  const upgraded = enableQuotaVersion(oldText, {
    explicit: true, baseDocument: oldText,
  });
  assert.equal(upgraded.ok, true);
  const written = applyEventQuota(upgraded.documentText, "ev1", draft({ max: "2" }));
  assert.equal(written.ok, true, JSON.stringify(written.diagnostics));
  const read = readEventQuota(written.documentText, "ev1");
  assert.equal(read.present, true);
  assert.equal(read.draft.max, "2");
});

// ============ R213-QUOTAFORM01：精确保存 / 未知字段 / 共用判据 ============

test("大整数**不能静默丢精度**：超出安全整数就拒绝并保原文", () => {
  // `Number("9007199254740993")` 会变成 9007199254740992（丢 1）。
  // 注意：`Number(BigInt(...))` 也一样丢 —— 所以判据必须是
  // `Number.isSafeInteger`，不能靠"转一圈看是否相等"。
  const unsafe = "9007199254740993";
  assert.equal(Number(unsafe), 9007199254740992, "前提：这个数确实会被舍入");
  assert.equal(Number.isSafeInteger(Number(unsafe)), false,
    "前提：它超出安全整数范围");

  const original = doc("0.2.4");
  const result = applyEventQuota(original, "ev1", draft({ max: unsafe }));
  assert.equal(result.ok, false, "超出安全整数必须拒绝");
  assert.equal(result.documentText, original, "拒绝时必须保原文");
  assert.ok(result.diagnostics.some(
    (one) => one.code === "quota_draft_incomplete"));
  assert.ok(result.diagnostics.some(
    (one) => one.message.includes("无法精确保存")),
    "提示要说清是精度问题");

  const parsed = readEventQuota(original, "ev1");
  assert.equal(parsed.present, false, "拒绝后文档里不该留下 quota");
});

test("安全整数可以正常写入", () => {
  for (const text of ["0", "1", "2", "9007199254740991"]) {
    const written = applyEventQuota(doc("0.2.4"), "ev1", draft({ max: text }));
    assert.equal(written.ok, true, `max=${text}`);
    const parsed = JSON.parse(written.documentText) as {
      events: Array<Record<string, unknown>> };
    const quota = parsed.events[0]!.quota as { max: number };
    assert.equal(quota.max, Number(text), `max=${text}`);
  }
});

test("quota 未知字段要具名指出（不是静默丢掉）", () => {
  const read = readEventQuota(
    doc("0.2.4", { max: 1, maximun: 3 }), "ev1");
  assert.equal(read.ok, false);
  const diag = read.diagnostics.find(
    (one) => one.code === "quota_unknown_field");
  assert.ok(diag, JSON.stringify(read.diagnostics));
  assert.equal(diag?.path, "quota");
  assert.ok(diag?.message.includes("maximun"), "要点名是哪个字段");
});

test("period 对象未知字段同样具名", () => {
  const read = readEventQuota(
    doc("0.2.4", { max: 1, period: { roundId: "r1", extra: 1 } }), "ev1");
  assert.equal(read.ok, false);
  const diag = read.diagnostics.find(
    (one) => one.code === "quota_unknown_field");
  assert.ok(diag);
  assert.equal(diag?.path, "quota.period");
});

test("未知字段不影响**已有有效部分**的读出（仍可查看并显式修）", () => {
  // 带未知字段时整体 ok=false，但 max 仍读得出来 —— 作者看得见原值才能修
  const read = readEventQuota(
    doc("0.2.4", { max: 7, junk: true }), "ev1");
  assert.equal(read.ok, false);
  assert.equal(read.draft.max, "7");
  assert.equal(read.draft.enabled, true);
});

test("isQuotaDraftComplete 与 applyEventQuota 用**同一判据**", () => {
  const cases = [
    draft({ max: "" }),
    draft({ max: "abc" }),
    draft({ max: "-1" }),
    draft({ max: "1.5" }),
    draft({ max: "9007199254740993" }),
    draft({ periodKind: "roundId", periodRoundId: "" }),
    draft({ ownerKind: "playerExpr", ownerExpr: "" }),
  ];
  for (const one of cases) {
    assert.equal(isQuotaDraftComplete(one), false, JSON.stringify(one));
    const result = applyEventQuota(doc("0.2.4"), "ev1", one);
    assert.equal(result.ok, false, JSON.stringify(one));
    assert.equal(result.diagnostics[0]?.code, "quota_draft_incomplete");
  }
  // 正例两边都放行
  assert.equal(isQuotaDraftComplete(draft({ max: "1" })), true);
  assert.equal(applyEventQuota(doc("0.2.4"), "ev1", draft({ max: "1" })).ok, true);
});

test("诊断把**具体原因**带给作者（不是笼统一句）", () => {
  const cases: Array<[Partial<EventQuotaDraft>, string]> = [
    [{ max: "" }, "max 必填"],
    [{ max: "abc" }, "非负整数"],
    [{ periodKind: "roundId", periodRoundId: "" }, "轮 id 必填"],
    [{ ownerKind: "playersExpr", ownerExpr: "" }, "表达式 id 必填"],
  ];
  for (const [overrides, expected] of cases) {
    const result = applyEventQuota(doc("0.2.4"), "ev1", draft(overrides));
    assert.equal(result.ok, false, JSON.stringify(overrides));
    assert.ok(result.diagnostics[0]?.message.includes(expected),
      `${JSON.stringify(overrides)} 的提示应含「${expected}」，实得 `
      + result.diagnostics[0]?.message);
  }
});
