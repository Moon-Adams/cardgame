/**
 * R281-1：额度草稿要**完整识别** `periodKind` / `ownerKind` 的合法值。
 *
 * C281 实测：公共写入对两个字段各传 `unknown` 都返回 `ok` 并写入无效字符串。
 * 这里固定住：未知选项**拒绝写入并返回原文**；`max=0` 与合法 period/owner
 * 仍可保存。
 */
import assert from "node:assert/strict";
import { test } from "node:test";

import {
  applyEventQuota,
  quotaDraftProblem,
} from "../src/rules-v1/eventQuotaForm.ts";

const DOC = {
  schemaVersion: "0.2.9",
  semanticVersion: "0.2.9",
  packageId: "p1",
  revision: 1,
  definitions: [],
  flows: [{ id: "main", states: ["s1"] }],
  queries: [],
  invocations: [],
  events: [{ id: "ev2", flowId: "main", binding: { state: "s1" },
             control: { transition: "s1" },
             segments: { paymentInvocationIds: [], resultInvocationIds: [] } }],
};

const draft = (over: Record<string, unknown>) => ({
  enabled: true,
  max: "1",
  periodKind: "",
  periodRoundId: "",
  ownerKind: "",
  ownerExpr: "",
  ...over,
});

const text = () => JSON.stringify(DOC);

test("periodKind 未知 → 草稿判为不合法", () => {
  const problem = quotaDraftProblem(draft({ periodKind: "unknown" }));
  assert.ok(problem !== null, "未知 periodKind 必须被拒");
  assert.match(String(problem), /period/);
});

test("ownerKind 未知 → 草稿判为不合法", () => {
  const problem = quotaDraftProblem(draft({ ownerKind: "unknown" }));
  assert.ok(problem !== null, "未知 ownerKind 必须被拒");
  assert.match(String(problem), /owner/);
});

test("未知 periodKind 写入被拒且原样返回原文", () => {
  const before = text();
  const result = applyEventQuota(before, "ev2", draft({ periodKind: "unknown" }));
  assert.equal(result.ok, false);
  assert.equal(result.documentText, before, "拒绝时必须原样返回原文");
  assert.ok(result.diagnostics.length > 0);
});

test("未知 ownerKind 写入被拒且原样返回原文", () => {
  const before = text();
  const result = applyEventQuota(before, "ev2", draft({ ownerKind: "unknown" }));
  assert.equal(result.ok, false);
  assert.equal(result.documentText, before);
});

test("max=0 仍可保存", () => {
  const result = applyEventQuota(text(), "ev2", draft({ max: "0" }));
  assert.equal(result.ok, true, JSON.stringify(result.diagnostics));
  const parsed = JSON.parse(result.documentText);
  const ev2 = parsed.events.find((one: any) => one.id === "ev2");
  assert.equal(ev2.quota.max, 0, "0 必须写进去，不能当成未设置");
});

test("合法的 period 与 owner 仍可保存", () => {
  for (const periodKind of ["state", "flow", "match"]) {
    const result = applyEventQuota(text(), "ev2", draft({ periodKind }));
    assert.equal(result.ok, true, `${periodKind}: ${JSON.stringify(result.diagnostics)}`);
    const ev2 = JSON.parse(result.documentText).events.find((one: any) => one.id === "ev2");
    assert.equal(ev2.quota.period, periodKind);
  }
  for (const ownerKind of ["actor", "proposer"]) {
    const result = applyEventQuota(text(), "ev2", draft({ ownerKind }));
    assert.equal(result.ok, true, `${ownerKind}: ${JSON.stringify(result.diagnostics)}`);
    const ev2 = JSON.parse(result.documentText).events.find((one: any) => one.id === "ev2");
    assert.equal(ev2.quota.owner, ownerKind);
  }
});

test("roundId 与 playerExpr 走对象形状仍可保存", () => {
  const round = applyEventQuota(text(), "ev2",
    draft({ periodKind: "roundId", periodRoundId: "r1" }));
  assert.equal(round.ok, true, JSON.stringify(round.diagnostics));
  const roundEv2 = JSON.parse(round.documentText).events.find((one: any) => one.id === "ev2");
  assert.deepEqual(roundEv2.quota.period, { roundId: "r1" });

  const players = applyEventQuota(text(), "ev2",
    draft({ ownerKind: "playersExpr", ownerExpr: "q1" }));
  assert.equal(players.ok, true, JSON.stringify(players.diagnostics));
  const playersEv2 = JSON.parse(players.documentText).events.find((one: any) => one.id === "ev2");
  assert.deepEqual(playersEv2.quota.owner, { playersExpr: "q1" });
});
