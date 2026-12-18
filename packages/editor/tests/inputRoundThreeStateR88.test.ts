/**
 * 88 · QA-EC88-ROUND01：`applyInputRound` 的**三态**（PLAN 原文）。
 *
 * PLAN：「`applyInputRound` 使用既定三态：省略取当前声明，对象用于更新，
 * `null` 明确删除。先处理 `null`，再读 `inputField`；对保留值也按新的
 * `participantRefs` 校验。……直接传 `null` 返回诊断或新状态，不抛异常。」
 *
 * C294 报的三条：
 * 1. 字段和两区全清空再应用，旧映射仍在（需要 null 才能删）；
 * 2. 模型传 null 会**抛 TypeError**；
 * 3. 省略配置又改参与者时**留下多余玩家**。
 */
import assert from "node:assert/strict";
import { test } from "node:test";

import { applyInputRound } from "../src/rules-v1/pageState.ts";

function baseDocument() {
  return {
    schemaVersion: "0.2.11",
    semanticVersion: "0.2.11",
    packageId: "three",
    revision: 1,
    definitions: [
      { kind: "region", id: "tableA", fields: ["members"] },
      { kind: "region", id: "tableB", fields: ["members"] },
      { kind: "player", id: "p1" },
      { kind: "player", id: "p2" },
      { kind: "player", id: "p3" },
    ],
    flows: [{
      id: "main",
      states: ["choose", "win"],
      inputRounds: [{
        id: "pick", stateId: "choose", mode: "all",
        participantRefs: ["p1", "p2"],
        cardChoice: {
          inputField: "cardId",
          regionByPlayer: { p1: "tableA", p2: "tableB" },
        },
      }],
    }],
    queries: [],
    events: [],
    invocations: [],
  };
}

const stateOf = (document: unknown): any => ({
  document: JSON.stringify(document),
  diagnostics: [],
  assetContents: {},
});

const roundOf = (text: string) =>
  (JSON.parse(text).flows?.[0]?.inputRounds ?? [])[0];

test("省略 cardChoice → 沿用已有（普通编辑）", () => {
  const result = applyInputRound(stateOf(baseDocument()), "main", {
    id: "pick", stateId: "choose", participants: "p1, p2",
  });
  assert.equal((result.diagnostics ?? []).length, 0,
    JSON.stringify(result.diagnostics));
  assert.deepEqual(roundOf(result.state.document).cardChoice, {
    inputField: "cardId",
    regionByPlayer: { p1: "tableA", p2: "tableB" },
  });
});

test("cardChoice: null → **明确删除**，且不抛异常", () => {
  const result = applyInputRound(stateOf(baseDocument()), "main", {
    id: "pick", stateId: "choose", participants: "p1, p2",
    cardChoice: null,
  });
  assert.equal((result.diagnostics ?? []).length, 0,
    JSON.stringify(result.diagnostics));
  const round = roundOf(result.state.document);
  // **C296**：必须是**字段缺省**（键根本不存在），不是 `cardChoice: null`。
  // 两者在下载重开时能看出差别，而契约里 `cardChoice` 是可选字段。
  assert.equal(Object.prototype.hasOwnProperty.call(round, "cardChoice"), false,
    `明确关闭要落成字段缺省，不能留一个值为 null 的键：`
    + JSON.stringify(round.cardChoice));
});

test("对象 → 更新为新值", () => {
  const result = applyInputRound(stateOf(baseDocument()), "main", {
    id: "pick", stateId: "choose", participants: "p1, p2",
    cardChoice: {
      inputField: "cardId",
      regionByPlayer: { p1: "tableB", p2: "tableA" },
    },
  });
  assert.equal((result.diagnostics ?? []).length, 0,
    JSON.stringify(result.diagnostics));
  assert.deepEqual(roundOf(result.state.document).cardChoice?.regionByPlayer,
                   { p1: "tableB", p2: "tableA" });
});

test("省略配置但**改了参与者** → 报诊断，不留下多余玩家", () => {
  const result = applyInputRound(stateOf(baseDocument()), "main", {
    id: "pick", stateId: "choose", participants: "p1, p3",
  });
  // 要么给诊断拒绝，要么写出的映射键恰等新参与者 —— 两者都不许"留下 p2"
  const round = roundOf(result.state.document);
  const keys = Object.keys(round.cardChoice?.regionByPlayer ?? {});
  if ((result.diagnostics ?? []).length > 0) {
    assert.ok(/参与者改了/.test(String(result.diagnostics[0]?.message)),
      JSON.stringify(result.diagnostics));
  } else {
    assert.deepEqual(keys.sort(), ["p1", "p3"],
      `映射键必须恰等新参与者，实际 ${JSON.stringify(keys)}`);
  }
});
