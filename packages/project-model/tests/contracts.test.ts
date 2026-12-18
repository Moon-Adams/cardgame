/** TASK-01 契约校验测试（TypeScript 端，读取与 Python 端相同的共享夹具）。 */

import { test } from "node:test";
import assert from "node:assert/strict";
import { runContractCases, SCHEMA_DIR, FIXTURES_DIR, buildValidator } from "../src/rules-v1/validate.ts";
import { readFileSync } from "node:fs";
import { join } from "node:path";

test("version entry", () => {
  const version = JSON.parse(readFileSync(join(SCHEMA_DIR, "version.json"), "utf-8"));
  assert.equal(version.schemaVersion, "0.1.9");
  assert.equal(version.baseline, "RB-2026-11-19-R4");
  assert.equal(version.frozen, true);
});

test("shared manifest cases match expectation", () => {
  const manifest = JSON.parse(readFileSync(join(FIXTURES_DIR, "manifest.json"), "utf-8"));
  const total = manifest.cases.length;
  const { passed, failed } = runContractCases();
  assert.equal(failed.length, 0, JSON.stringify(failed));
  assert.equal(passed.length, total);
});

test("required fixtures present", () => {
  // QA-T02-06：独立校验必需夹具 ID 与非空，避免清空 manifest 仍通过。
  const manifest = JSON.parse(readFileSync(join(FIXTURES_DIR, "manifest.json"), "utf-8"));
  const ids = new Set(manifest.cases.map((c: { id: string }) => c.id));
  const required = [
    "objectref.valid", "objectref.invalid-missing-matchid", "objectref.invalid-unknown-field",
    "typedvalue.invalid-type", "author-package.invalid-version", "scenario-l0",
    "scenario-payment-failure", "scenario-three-way-conflict", "scenario-secret-dual-state",
  ];
  for (const id of required) {
    assert.ok(ids.has(id), `missing required fixture: ${id}`);
  }
  assert.ok(manifest.cases.length >= 20, "manifest cases should be non-empty");
});

test("unsafe counter rejected in TS", () => {
  // QA-T02-01：9007199254740993 经 JSON 解析成 9007199254740992，仍应被 maximum 拒绝
  const ajv = buildValidator();
  const validate = ajv.compile({ $ref: "https://cardgame.local/rules-v1/0.1.9/invocation.schema.json#/$defs/InvocationRequest" });
  const bad = JSON.parse('{"requestId":"Q","matchId":"m1","stateInstance":"S_wait","invocationSpecId":"Q","inputVersion":9007199254740993,"viewGeneration":0}');
  assert.equal(validate(bad), false);
  const good = { requestId: "Q", matchId: "m1", stateInstance: "S_wait", invocationSpecId: "Q", inputVersion: 5, viewGeneration: 0 };
  assert.equal(validate(good), true);
});
