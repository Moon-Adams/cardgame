/**
 * 核 QA-EC83-VERSION01：「0.2.6/.9 新建事件缺两段」这条**现在**还成不成立。
 *
 * 不看清单，**真的**用 `createEventDefinitionDocument` 建一个事件，
 * 看产物里有没有 `segments` 两个空数组。每个版本各建一次。
 */
import assert from "node:assert/strict";
import { test } from "node:test";

import {
  createEventDefinitionDocument,
} from "../src/rules-v1/eventDefinitionForm.ts";

const base = (version: string) => JSON.stringify({
  schemaVersion: version,
  semanticVersion: version,
  packageId: "v",
  revision: 1,
  definitions: [
    { kind: "region", id: "table", fields: ["members"] },
  ],
  flows: [{ id: "main", states: ["s1", "s2"] }],
  queries: [],
  events: [],
  invocations: [],
});

const draft = () => ({
  id: "newEvent",
  flowId: "main",
  sourceState: "s1",
  targetState: "s2",
  priority: 1,
});

const VERSIONS = ["0.2.2", "0.2.3", "0.2.4", "0.2.5", "0.2.6", "0.2.9", "0.2.11"];

for (const version of VERSIONS) {
  test(`${version} 新建事件带两段空数组`, () => {
    const result = createEventDefinitionDocument(base(version), draft());
    assert.equal(result.ok, true,
      `${version} 建事件失败：${JSON.stringify(result.diagnostics)}`);
    const parsed = JSON.parse(result.document);
    const created = (parsed.events ?? []).find((one: any) => one.id === "newEvent");
    assert.ok(created, `${version} 没建出事件`);
    assert.ok(created.segments, `${version} 的事件缺 segments`);
    assert.deepEqual(created.segments.paymentInvocationIds, [],
      `${version} 支付段不是空数组`);
    assert.deepEqual(created.segments.resultInvocationIds, [],
      `${version} 结果段不是空数组`);
  });
}

test("缺 segments 的版本不该存在（这条是 VERSION01 的本体）", () => {
  const missing = [];
  for (const version of VERSIONS) {
    const result = createEventDefinitionDocument(base(version), draft());
    if (result.ok !== true) { missing.push(`${version}:建不出来`); continue; }
    const parsed = JSON.parse(result.document);
    const created = (parsed.events ?? []).find((one: any) => one.id === "newEvent");
    if (!created?.segments) missing.push(version);
  }
  assert.deepEqual(missing, [],
    `这些版本新建事件缺两段：${missing.join(", ")}`);
});
