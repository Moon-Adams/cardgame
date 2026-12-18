/**
 * 89 · QA-EC88-ROUND01：普通表单再次应用**不能把已有 cardChoice 删掉**。
 *
 * C293 原话：「已有选牌轮经普通表单参数再次应用，原 cardChoice 被无诊断删除。
 * 显式传入配置则完整保留。现有页面只提交 id/stateId/participants。」
 *
 * 这是"整轮替换"造成的数据丢失：作者只改参与者，取牌区配置就没了，
 * **而且没有任何诊断** —— 文档静默变化比报错更危险。
 */
import assert from "node:assert/strict";
import { test } from "node:test";

import { applyInputRound } from "../src/rules-v1/pageState.ts";

function documentWithRound() {
  return {
    schemaVersion: "0.2.11",
    semanticVersion: "0.2.11",
    packageId: "round01",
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

function roundOf(documentText: string) {
  return (JSON.parse(documentText).flows?.[0]?.inputRounds ?? [])[0];
}

test("只改参与者再次应用：**已有 cardChoice 必须保留**", () => {
  // 页面当前只提交 id/stateId/participants（C293 说的正是这个）
  const result = applyInputRound(stateOf(documentWithRound()), "main", {
    id: "pick", stateId: "choose", participants: "p1, p2",
  });
  assert.equal((result.diagnostics ?? []).length, 0,
    JSON.stringify(result.diagnostics));
  const round = roundOf(result.state.document);
  assert.deepEqual(round.cardChoice, {
    inputField: "cardId",
    regionByPlayer: { p1: "tableA", p2: "tableB" },
  }, "普通再应用把取牌区删掉了 —— 那就是无诊断的数据丢失");
});

test("改参与者后仍保留 cardChoice 的**字段名**", () => {
  const result = applyInputRound(stateOf(documentWithRound()), "main", {
    id: "pick", stateId: "choose", participants: "p1, p2",
  });
  const round = roundOf(result.state.document);
  assert.equal(round.cardChoice?.inputField, "cardId",
    "输入字段也必须一起保住");
});

test("显式传入配置时按新值写（旧值不残留）", () => {
  const result = applyInputRound(stateOf(documentWithRound()), "main", {
    id: "pick", stateId: "choose", participants: "p1, p2",
    cardChoice: {
      inputField: "cardId",
      regionByPlayer: { p1: "tableB", p2: "tableA" },
    },
  });
  assert.equal((result.diagnostics ?? []).length, 0,
    JSON.stringify(result.diagnostics));
  const round = roundOf(result.state.document);
  assert.deepEqual(round.cardChoice?.regionByPlayer,
                   { p1: "tableB", p2: "tableA" });
});

test("原本就没有 cardChoice 的轮次：再应用也不会凭空出现", () => {
  const document = documentWithRound();
  delete (document.flows[0] as any).inputRounds[0].cardChoice;
  const result = applyInputRound(stateOf(document), "main", {
    id: "pick", stateId: "choose", participants: "p1, p2",
  });
  const round = roundOf(result.state.document);
  assert.equal("cardChoice" in round, false,
    "没配过的轮次不该因为再应用而长出一个空的 cardChoice");
});
