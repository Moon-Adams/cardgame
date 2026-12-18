/** R31-02/03/04：页面输入与状态一致性。 */
import { test } from "node:test";
import assert from "node:assert/strict";
import "./support/installDeps.ts";

import { currentThreshold, edit, open, selectExit } from "../src/rules-v1/pageState.ts";

test("open() leaves the exit unselected when several exist", () => {
  const state = open();
  assert.equal(state.exitId, null);
  assert.equal(state.form, null);
  assert.match(state.notice ?? "", /select an exit/);
});

test("selecting an exit twice is idempotent", () => {
  const first = selectExit(open(), "e1");
  const again = selectExit(first, "e1");
  assert.equal(again.form?.value, first.form?.value);
});

test("an explicit zero threshold is accepted and stays zero", () => {
  const state = edit(selectExit(open(), "e1"), { value: 0 });
  assert.equal(state.diagnostics.length, 0, JSON.stringify(state.diagnostics));
  assert.equal(currentThreshold(state), 0);
});

test("a non-integer threshold is rejected with a located diagnostic", () => {
  const state = edit(selectExit(open(), "e1"), { value: 1.5 });
  assert.ok(state.diagnostics.length > 0);
  assert.ok(state.diagnostics.every((item) => typeof item.where === "string"));
});

test("a rejected edit leaves the stored threshold untouched", () => {
  const good = edit(selectExit(open(), "e1"), { value: 2 });
  assert.equal(currentThreshold(good), 2);
  const bad = edit(good, { value: 1.5 });
  // 诊断存在时不得写进文档
  assert.equal(currentThreshold(bad), 2);
});

test("editing changes the document so a stale compile is detectable", () => {
  const a = edit(selectExit(open(), "e1"), { value: 2 });
  const b = edit(a, { value: 5 });
  assert.notEqual(a.document, b.document);
  assert.equal(currentThreshold(a), 2);
  assert.equal(currentThreshold(b), 5);
});
