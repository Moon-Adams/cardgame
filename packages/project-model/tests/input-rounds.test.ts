/** TASK-14 S4：输入收集声明的作者层编辑（`flow.inputRounds`）。
 *
 * 重点不是「能加一条」，而是：
 * ① 声明真的挂在 flow 上（不是顶层字段）；
 * ② 同 `id` 是替换而不是追加；
 * ③ 只改目标 flow，别的 flow 不动；
 * ④ 未知 flowId 明确报错，不静默成功；
 * ⑤ 撤销能回到改之前。
 */
import { test } from "node:test";
import assert from "node:assert/strict";
import { AuthorSession } from "../src/rules-v1/session.ts";
import type { AuthorPackage, InputRoundDeclaration } from "../src/rules-v1/types.ts";

function base(): AuthorPackage {
  return {
    schemaVersion: "0.2.0",
    semanticVersion: "0.2.0",
    packageId: "pkg-input",
    revision: 0,
    definitions: [
      { kind: "player", id: "p1", fields: ["answer"] },
      { kind: "player", id: "p2", fields: ["answer"] },
    ],
    flows: [
      { id: "main", states: ["s1", "s2"] },
      { id: "other", states: ["a1"] },
    ],
  };
}

const declaration: InputRoundDeclaration = {
  id: "ask",
  stateId: "s1",
  mode: "all",
  participantRefs: ["p1", "p2"],
  default: null,
};

test("setInputRound 把声明挂在 flow 上，不产生顶层字段", () => {
  const s = new AuthorSession(base());
  s.apply({ type: "setInputRound", flowId: "main", declaration });
  const main = s.current.flows?.find((f) => f.id === "main");
  assert.deepEqual(main?.inputRounds?.map((r) => r.id), ["ask"]);
  // 顶层不得出现 inputRounds（schema 顶层 additionalProperties: false 会拒）
  assert.equal("inputRounds" in s.current, false);
});

test("同 id 再设置是替换，不是追加", () => {
  const s = new AuthorSession(base());
  s.apply({ type: "setInputRound", flowId: "main", declaration });
  s.apply({
    type: "setInputRound",
    flowId: "main",
    declaration: { ...declaration, participantRefs: ["p1"] },
  });
  const rounds = s.current.flows?.find((f) => f.id === "main")?.inputRounds;
  assert.ok(rounds, "rounds should exist");
  assert.equal(rounds.length, 1);
  const first = rounds[0];
  assert.ok(first, "first round should exist");
  assert.deepEqual(first.participantRefs, ["p1"]);
});

test("只改目标 flow，另一个 flow 保持原样", () => {
  const s = new AuthorSession(base());
  s.apply({ type: "setInputRound", flowId: "main", declaration });
  const other = s.current.flows?.find((f) => f.id === "other");
  assert.equal(other?.inputRounds, undefined);
});

test("多个不同 id 会各自追加", () => {
  const s = new AuthorSession(base());
  s.apply({ type: "setInputRound", flowId: "main", declaration });
  s.apply({
    type: "setInputRound",
    flowId: "main",
    declaration: { ...declaration, id: "ask2", stateId: "s2" },
  });
  const ids = s.current.flows?.find((f) => f.id === "main")?.inputRounds?.map((r) => r.id);
  assert.deepEqual(ids, ["ask", "ask2"]);
});

test("removeInputRound 删掉指定 id", () => {
  const s = new AuthorSession(base());
  s.apply({ type: "setInputRound", flowId: "main", declaration });
  s.apply({ type: "removeInputRound", flowId: "main", id: "ask" });
  const rounds = s.current.flows?.find((f) => f.id === "main")?.inputRounds;
  assert.deepEqual(rounds, []);
});

test("未知 flowId 明确报错，不静默成功", () => {
  const s = new AuthorSession(base());
  assert.throws(
    () => s.apply({ type: "setInputRound", flowId: "nope", declaration }),
    /unknown flow/,
  );
});

test("撤销能回到设置之前", () => {
  const s = new AuthorSession(base());
  s.apply({ type: "setInputRound", flowId: "main", declaration });
  s.undo();
  const rounds = s.current.flows?.find((f) => f.id === "main")?.inputRounds;
  assert.equal(rounds, undefined);
});
