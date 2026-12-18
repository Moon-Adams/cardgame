/**
 * 89 · 作者能通过输入轮表单配「取牌区」（`cardChoice`）。
 *
 * PLAN 第 1 条：「表单由作者选参与者、现有区域与字段，写稳定 ID」；
 * 「核对参与者映射键恰等 participantRefs、区域确实存在」。
 *
 * 这些校验放在作者层，是因为它们是**作者能看错**的那几类：
 * 字段名空、映射键多一个少一个、区域指向不存在的定义。
 */
import assert from "node:assert/strict";
import { test } from "node:test";

import { applyInputRound } from "../src/rules-v1/pageState.ts";

function state(document: any): any {
  return {
    document: JSON.stringify(document),
    diagnostics: [],
    assetContents: {},
  };
}

function doc(extra: any = {}) {
  return {
    schemaVersion: "0.2.11",
    semanticVersion: "0.2.11",
    packageId: "cc",
    revision: 1,
    definitions: [
      { kind: "region", id: "tableA", fields: ["members"] },
      { kind: "region", id: "tableB", fields: ["members"] },
      { kind: "player", id: "p1" },
      { kind: "player", id: "p2" },
    ],
    flows: [{ id: "main", states: ["choose", "win"] }],
    queries: [],
    events: [],
    invocations: [],
    ...extra,
  };
}

const base = {
  id: "pick", stateId: "choose", participants: "p1, p2",
};

function firstRound(documentText: string) {
  const parsed = JSON.parse(documentText);
  return (parsed.flows?.[0]?.inputRounds ?? [])[0];
}

test("不配 cardChoice 时行为不变（声明里没有这个键）", () => {
  const result = applyInputRound(state(doc()), "main", { ...base });
  assert.equal((result.diagnostics ?? []).length, 0,
    JSON.stringify(result.diagnostics));
  const round = firstRound(result.state.document);
  assert.equal("cardChoice" in round, false,
    "没配就不该凭空出现 cardChoice");
});

test("配上 cardChoice 会写进声明", () => {
  const result = applyInputRound(state(doc()), "main", {
    ...base,
    cardChoice: {
      inputField: "cardId",
      regionByPlayer: { p1: "tableA", p2: "tableB" },
    },
  });
  assert.equal((result.diagnostics ?? []).length, 0,
    JSON.stringify(result.diagnostics));
  const round = firstRound(result.state.document);
  assert.deepEqual(round.cardChoice, {
    inputField: "cardId",
    regionByPlayer: { p1: "tableA", p2: "tableB" },
  });
});

test("字段名为空要拒", () => {
  const result = applyInputRound(state(doc()), "main", {
    ...base,
    cardChoice: { inputField: "  ", regionByPlayer: { p1: "tableA", p2: "tableB" } },
  });
  assert.ok((result.diagnostics ?? []).length > 0, "空字段名不该放过");
  assert.ok(result.diagnostics.some(
    (one: any) => one.where === "cardChoice.inputField"),
    JSON.stringify(result.diagnostics));
});

test("某个参与者没选取牌区要拒", () => {
  const result = applyInputRound(state(doc()), "main", {
    ...base,
    cardChoice: { inputField: "cardId", regionByPlayer: { p1: "tableA" } },
  });
  assert.ok(result.diagnostics.some(
    (one: any) => one.where === "cardChoice.p2"),
    JSON.stringify(result.diagnostics));
});

test("区域不存在要拒（笔误不该写进去）", () => {
  const result = applyInputRound(state(doc()), "main", {
    ...base,
    cardChoice: {
      inputField: "cardId",
      regionByPlayer: { p1: "tableA", p2: "noSuchRegion" },
    },
  });
  assert.ok(result.diagnostics.some(
    (one: any) => /没有区域 noSuchRegion/.test(String(one.message))),
    JSON.stringify(result.diagnostics));
});

test("映射里多出非参与者要拒（否则会拿到别人的区）", () => {
  const result = applyInputRound(state(doc()), "main", {
    ...base,
    cardChoice: {
      inputField: "cardId",
      regionByPlayer: { p1: "tableA", p2: "tableB", p3: "tableA" },
    },
  });
  assert.ok(result.diagnostics.some(
    (one: any) => /多余的参与者/.test(String(one.message))),
    JSON.stringify(result.diagnostics));
});
