/**
 * EC-06 验收：流程这一类能力现在有真实作者入口——
 * 定型 schema、TS 类型、会话补丁、编辑器表单，四段都通。
 */
import { test } from "node:test";
import "./support/installDeps.ts";
import assert from "node:assert/strict";

import { AuthorSession } from "@cardgame/project-model/rules-v1";
import type { AuthorPackage, FlowDefinition } from "@cardgame/project-model/rules-v1";
import {
  appendState,
  applyFlowForm,
  checkFlowForm,
  entryState,
  readFlowForm,
  removeState,
} from "../src/rules-v1/flowForm.ts";

function base(): AuthorPackage {
  return {
    schemaVersion: "0.2.0",
    semanticVersion: "0.2.0",
    packageId: "ec06",
    revision: 1,
    definitions: [{ kind: "real_state", id: "game", fields: ["pc"] }],
    flows: [{ id: "main", states: ["s1", "s2"] }],
  } as unknown as AuthorPackage;
}

test("form reads the declared flow", () => {
  const form = readFlowForm({ id: "main", states: ["s1", "s2"] });
  assert.equal(form.id, "main");
  assert.deepEqual(form.states, ["s1", "s2"]);
});

test("entry state is the first declared state", () => {
  const form = readFlowForm({ id: "main", states: ["s1", "s2", "s3"] });
  assert.equal(entryState(form), "s1");
});

test("blank form is returned when the flow is missing", () => {
  assert.deepEqual(readFlowForm(undefined), { id: "", states: [] });
});

test("form rejects a blank id and an empty state list", () => {
  const problems = checkFlowForm({ id: "  ", states: [] });
  const messages = problems.map((p) => p.message).join(" | ");
  assert.match(messages, /flow needs an id/);
  assert.match(messages, /at least one state/);
});

test("form rejects a duplicate flow id", () => {
  const problems = checkFlowForm({ id: "main", states: ["s1"] }, ["main"]);
  assert.match(problems.map((p) => p.message).join(" | "), /already exists/);
});

test("valid flow passes the form check", () => {
  assert.deepEqual(checkFlowForm({ id: "round", states: ["idle", "play"] }), []);
});

test("a new flow can be added through the session", () => {
  const session = new AuthorSession(base());
  const form = applyFlowForm({ id: "round", states: ["idle", "play"] });
  session.apply({ type: "addFlow", flow: form });
  const saved = session.snapshot() as unknown as Record<string, unknown>;
  const flows = saved.flows as FlowDefinition[] | undefined;
  assert.ok(flows);
  assert.equal(flows.length, 2);
  const added = flows[1];
  assert.ok(added);
  assert.deepEqual(added.states, ["idle", "play"]);
});

test("adding a duplicate flow is rejected", () => {
  const session = new AuthorSession(base());
  assert.throws(
    () => session.apply({ type: "addFlow", flow: { id: "main", states: ["s1"] } }),
    /already exists/,
  );
});

test("updating a flow edits it in place and keeps other flows", () => {
  const session = new AuthorSession(base());
  session.apply({ type: "updateFlow", id: "main", patch: { states: ["s1", "s2", "s3"] } });
  const saved = session.snapshot() as unknown as Record<string, unknown>;
  const flows = saved.flows as FlowDefinition[];
  const first = flows[0];
  assert.ok(first);
  assert.deepEqual(first.states, ["s1", "s2", "s3"]);
});

test("a flow cannot be reduced to zero states", () => {
  const session = new AuthorSession(base());
  assert.throws(
    () => session.apply({ type: "updateFlow", id: "main", patch: { states: [] } }),
    /at least one state/,
  );
});

test("appending the same state definition again is allowed", () => {
  // 同一定义再次进入是**重入**，运行期会分配新实例身份，不是重复定义
  const form = readFlowForm({ id: "main", states: ["s1", "s2"] });
  const next = appendState(form, "s2");
  assert.deepEqual(next.states, ["s1", "s2", "s2"]);
  assert.deepEqual(checkFlowForm(next, []), []);
});

test("the entry state cannot be removed", () => {
  const form = readFlowForm({ id: "main", states: ["s1", "s2", "s3"] });
  assert.deepEqual(removeState(form, 0).states, ["s1", "s2", "s3"]);
  assert.deepEqual(removeState(form, 2).states, ["s1", "s2"]);
});

test("saved flow is what the runtime would use as entry", () => {
  const session = new AuthorSession(base());
  session.apply({ type: "updateFlow", id: "main", patch: { states: ["start", "end"] } });
  const saved = session.snapshot() as unknown as Record<string, unknown>;
  const flows = saved.flows as FlowDefinition[];
  const first = flows[0];
  assert.ok(first);
  assert.equal(entryState(readFlowForm(first)), "start");
});
