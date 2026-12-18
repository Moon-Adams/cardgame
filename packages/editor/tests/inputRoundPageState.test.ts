/**
 * 页面状态层：输入收集声明的读/应用（S5a）。
 *
 * 按 PLAN 的四项必要检查组织：
 * ① 应用后同 flow 保存恢复；
 * ② 未知 flow 拒绝且原文不变；
 * ③ 另一个 flow 的同 id 不误改；
 * ④ 四区（条件/方法/流程排序/容量）的草稿与诊断保留。
 *
 * 与真实浏览器点击分开取证：状态层通过不等于页面点击通过。
 */
import { test } from "node:test";
import "./support/installDeps.ts";
import assert from "node:assert/strict";

import {
  applyInputRound, demoPackage, edit, editFlowOrder, editRegionMemberCapacity,
  open, readInputRound, reload, selectExit,
} from "../src/rules-v1/pageState.ts";
import type { AuthorPackage } from "../../project-model/src/rules-v1/types.ts";

function twoFlowDocument(): string {
  const base = demoPackage() as AuthorPackage;
  const doc: AuthorPackage = {
    ...base,
    definitions: [
      ...(base.definitions ?? []),
      { id: "p1", kind: "player", fields: ["answer"] },
      { id: "p2", kind: "player", fields: ["answer"] },
    ],
    flows: [
      { id: "main", states: ["s1", "s2"] },
      { id: "other", states: ["a1", "a2"] },
    ],
  };
  return JSON.stringify(doc, null, 2);
}

function openWith(document: string) {
  return { ...open(demoPackage()), document };
}

test("① 应用后从保存的 JSON 能读回同样的声明", () => {
  const state = openWith(twoFlowDocument());
  const applied = applyInputRound(state, "main", {
    id: "ask", stateId: "s1", participants: "p1, p2",
  });
  assert.deepEqual(applied.diagnostics, []);
  const back = readInputRound(applied.state.document, "main", "ask");
  assert.ok(back);
  assert.equal(back.id, "ask");
  assert.equal(back.stateId, "s1");
  assert.deepEqual(
    back.participants.split(/,\s*/).sort(), ["p1", "p2"]);
});

test("② 未知 flow 拒绝，且 document 原文一字不变", () => {
  const state = openWith(twoFlowDocument());
  const before = state.document;
  const result = applyInputRound(state, "nope", {
    id: "ask", stateId: "s1", participants: "p1",
  });
  assert.ok(result.diagnostics.length > 0);
  assert.equal(result.state.document, before);
  const first = result.diagnostics[0];
  assert.ok(first, "should have a diagnostic");
  assert.match(first.message, /没有流程|unknown flow/i);
});

test("③ 另一个 flow 的同 id 声明不被改动", () => {
  let state = openWith(twoFlowDocument());
  const first = applyInputRound(state, "main", {
    id: "ask", stateId: "s1", participants: "p1",
  });
  assert.deepEqual(first.diagnostics, []);
  const second = applyInputRound(first.state, "other", {
    id: "ask", stateId: "a1", participants: "p2",
  });
  assert.deepEqual(second.diagnostics, []);

  const main = readInputRound(second.state.document, "main", "ask");
  const other = readInputRound(second.state.document, "other", "ask");
  assert.equal(main?.stateId, "s1");
  assert.equal(main?.participants, "p1");
  assert.equal(other?.stateId, "a1");
  assert.equal(other?.participants, "p2");
});

test("④ 四区字段在应用输入声明后原样保留", () => {
  let state = openWith(twoFlowDocument());
  // 制造四区各自的状态：条件选中、流程排序改过、容量有诊断
  state = selectExit(state, "e1");
  const ordered = editFlowOrder(state, "main", ["s2", "s1"]);
  assert.deepEqual(ordered.diagnostics, [], JSON.stringify(ordered.diagnostics));
  state = ordered.state;
  const capacity = editRegionMemberCapacity(state, "H", "8");
  state = capacity.state ?? state;

  const before = {
    exitId: state.exitId,
    form: state.form,
    diagnostics: state.diagnostics,
    document: state.document,
  };
  const applied = applyInputRound(state, "main", {
    id: "ask", stateId: "s1", participants: "p1, p2",
  });
  assert.deepEqual(applied.diagnostics, []);
  assert.equal(applied.state.exitId, before.exitId);
  assert.deepEqual(applied.state.form, before.form);
  assert.deepEqual(applied.state.diagnostics, before.diagnostics);
  // 只有 document 变了
  assert.notEqual(applied.state.document, before.document);
});

test("形状错误留在本区诊断，不改 document", () => {
  const state = openWith(twoFlowDocument());
  const before = state.document;

  for (const form of [
    { id: "", stateId: "s1", participants: "p1" },
    { id: "ask", stateId: "", participants: "p1" },
    { id: "ask", stateId: "s1", participants: "" },
    { id: "ask", stateId: "s1", participants: "p1, p1" },
  ]) {
    const result = applyInputRound(state, "main", form);
    assert.ok(result.diagnostics.length > 0, JSON.stringify(form));
    assert.equal(result.state.document, before);
  }
});

test("读不存在的声明返回 null，不编造空表单", () => {
  const state = openWith(twoFlowDocument());
  assert.equal(readInputRound(state.document, "main", "missing"), null);
  assert.equal(readInputRound(state.document, "nope", "ask"), null);
  assert.equal(readInputRound("{ not json", "main", "ask"), null);
});

test("保存重载后声明仍在（同一 document）", () => {
  let state = openWith(twoFlowDocument());
  state = applyInputRound(state, "main", {
    id: "ask", stateId: "s1", participants: "p1, p2",
  }).state;
  const reloaded = reload(state);
  const back = readInputRound(reloaded.document, "main", "ask");
  assert.ok(back);
  assert.equal(back.stateId, "s1");
});
