/**
 * R25-03 验收：TS 消费者接受 0.2.0 候选作者包与带 expressions 的产物，
 * 并能按显式版本装载校验器（默认仍 0.1.9）。
 */
import { test } from "node:test";
import assert from "node:assert/strict";

import { buildValidator, schemaDirFor, SUPPORTED_SCHEMA_VERSIONS } from "../src/rules-v1/index.ts";
import type {
  AuthorPackage,
  CompiledExpressionEntry,
  CompiledPackage,
} from "../src/rules-v1/index.ts";

const ENTRY: CompiledExpressionEntry = {
  id: "q1",
  collection: "queries",
  basis: "committed_state",
  graph: {
    basis: "committed_state",
    nodes: [
      { id: "t", kind: "constant", type: { type: "integer" }, literal: { type: "integer", value: 3 } },
      { id: "c", kind: "tool", type: { type: "bool" }, tool: "ge",
        args: [{ param: "a", from: "t" }, { param: "b", from: "t" }] },
    ],
    exits: [{ id: "e1", flow: "main", state: "s1", condition: "c", target: "s2" }],
  },
};

const AUTHOR: AuthorPackage = {
  schemaVersion: "0.2.0",
  semanticVersion: "0.2.0",
  packageId: "candidate-1",
  revision: 1,
  definitions: [],
  flows: [],
  events: [],
  invocations: [],
  queries: [],
  patterns: [],
  assets: [],
  resultViews: [],
} as AuthorPackage;

test("author package type admits the candidate version", () => {
  assert.equal(AUTHOR.schemaVersion, "0.2.0");
  assert.ok(SUPPORTED_SCHEMA_VERSIONS.includes("0.2.0"));
});

test("compiled package type admits the expressions field", () => {
  const compiled = {
    schemaVersion: "0.2.0",
    semanticVersion: "0.2.0",
    packageId: "candidate-1",
    authorDigest: "sha256-x",
    compilerVersion: "0.1.2",
    expressions: [ENTRY],
  } as unknown as CompiledPackage;
  assert.equal(compiled.expressions?.length, 1);
  const first = compiled.expressions?.[0];
  assert.ok(first);
  assert.equal(first.collection, "queries");
  assert.equal(first.basis, "committed_state");
});

test("buildValidator loads the frozen version by default", () => {
  const ajv = buildValidator();
  const schema = ajv.getSchema("https://cardgame.local/rules-v1/0.1.9/author-package.schema.json");
  assert.ok(schema, "frozen author schema should be registered");
});

test("buildValidator can load the candidate version explicitly", () => {
  const ajv = buildValidator("0.2.0");
  const schema = ajv.getSchema(
    "https://cardgame.local/rules-v1/0.2.0/compiled-package.schema.json",
  );
  assert.ok(schema, "candidate compiled schema should be registered");
  const payload = {
    schemaVersion: "0.2.0",
    semanticVersion: "0.2.0",
    packageId: "candidate-1",
    authorDigest: "sha256-x",
    compilerVersion: "0.1.2",
    capabilityProfile: {},
    definitionIndex: {},
    methodBindings: [],
    flowIndex: {},
    eventIndex: {},
    readPlans: [],
    budgets: {},
    sourceMap: {},
    expressions: [ENTRY],
  };
  assert.equal(schema!(payload), true, JSON.stringify(schema!.errors ?? []));
});

test("candidate compiled schema rejects an empty graph", () => {
  const ajv = buildValidator("0.2.0");
  const schema = ajv.getSchema(
    "https://cardgame.local/rules-v1/0.2.0/compiled-package.schema.json",
  );
  assert.ok(schema);
  const payload = {
    schemaVersion: "0.2.0",
    semanticVersion: "0.2.0",
    packageId: "candidate-1",
    authorDigest: "sha256-x",
    compilerVersion: "0.1.2",
    capabilityProfile: {},
    definitionIndex: {},
    methodBindings: [],
    flowIndex: {},
    eventIndex: {},
    readPlans: [],
    budgets: {},
    sourceMap: {},
    expressions: [{ id: "q1", collection: "queries", basis: "committed_state", graph: {} }],
  };
  assert.equal(schema!(payload), false, "empty graph must be rejected");
});

test("schema dir resolves per version", () => {
  assert.match(schemaDirFor("0.1.9"), /rules-v1[/\\]0\.1\.9$/);
  assert.match(schemaDirFor("0.2.0"), /rules-v1[/\\]0\.2\.0$/);
});
