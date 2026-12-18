/** R196-83：段与事件表单接受 0.2.2 与 0.2.3（不能只认 0.2.2，也不能拒掉 0.2.2）。 */
import { test } from "node:test";
import assert from "node:assert/strict";

import {
  createEventDefinitionDocument,
  EVENTS_SEGMENT_VERSIONS,
} from "../src/rules-v1/eventDefinitionForm.ts";
import {
  SUPPORTED_SEGMENTS_SCHEMA_VERSIONS,
  supportsSavedSegments,
} from "../src/rules-v1/eventSegmentsForm.ts";

function doc(version: string): string {
  return JSON.stringify({
    schemaVersion: version,
    semanticVersion: version,
    packageId: "p",
    revision: 1,
    definitions: [{ kind: "region", id: "table" }],
    flows: [{ id: "main", states: ["s1", "s2"] }],
    queries: [],
    events: [],
    invocations: [],
  }, null, 2);
}

const DRAFT = {
  id: "ev1", flowId: "main", sourceState: "s1", targetState: "s2", priority: 1,
};

test("集合：0.2.2 起承载事件段，更早版本不承载", () => {
  // 依据：事件段由 **0.2.2** 引入（`event.paymentInvocationIds` /
  // `resultInvocationIds`），0.2.3（trigger）、0.2.4（quota）、0.2.5 及之后**继承**。
  // 所以断言写成「包含 0.2.2 起的已发布版本，且不含 0.2.2 之前的版本」，
  // 不把集合钉成固定几项 —— 否则每加一个继承版本这条就会误报。
  // （C258：原断言写死 ["0.2.2","0.2.3"]，实际含 0.2.4/0.2.5。）
  for (const list of [SUPPORTED_SEGMENTS_SCHEMA_VERSIONS,
                      EVENTS_SEGMENT_VERSIONS]) {
    const versions = [...list];
    for (const expected of ["0.2.2", "0.2.3", "0.2.4", "0.2.5"]) {
      assert.ok(versions.includes(expected),
                `应包含 ${expected}，实际 ${JSON.stringify(versions)}`);
    }
    for (const older of ["0.2.0", "0.2.1"]) {
      assert.ok(!versions.includes(older),
                `0.2.2 之前不承载事件段，但列表含 ${older}`);
    }
  }
});

test("supportsSavedSegments：两个版本都是 true", () => {
  assert.equal(supportsSavedSegments(doc("0.2.2")), true);
  assert.equal(supportsSavedSegments(doc("0.2.3")), true);
});

test("supportsSavedSegments：旧版本仍是 false（不放行）", () => {
  assert.equal(supportsSavedSegments(doc("0.2.1")), false);
  assert.equal(supportsSavedSegments(doc("0.2.0")), false);
  assert.equal(supportsSavedSegments(doc("0.1.9")), false);
});

test("新建事件在 0.2.2 上写两空 segments", () => {
  const created = createEventDefinitionDocument(doc("0.2.2"), DRAFT);
  assert.equal(created.ok, true, JSON.stringify(created.diagnostics));
  const after = JSON.parse(created.document) as {
    events: Array<{ segments?: unknown }>;
  };
  assert.deepEqual(after.events[0]!.segments,
                   { paymentInvocationIds: [], resultInvocationIds: [] });
});

test("新建事件在 0.2.3 上也写两空 segments（本批的关鍵）", () => {
  const created = createEventDefinitionDocument(doc("0.2.3"), DRAFT);
  assert.equal(created.ok, true, JSON.stringify(created.diagnostics));
  const after = JSON.parse(created.document) as {
    events: Array<{ segments?: unknown }>;
  };
  assert.deepEqual(after.events[0]!.segments,
                   { paymentInvocationIds: [], resultInvocationIds: [] });
});

test("新建事件在 0.2.1 上**不写** segments（保持旧行为）", () => {
  const created = createEventDefinitionDocument(doc("0.2.1"), DRAFT);
  const after = JSON.parse(created.document) as {
    events: Array<{ segments?: unknown }>;
  };
  assert.equal(after.events[0]!.segments, undefined);
});
