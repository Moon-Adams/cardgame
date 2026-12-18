/**
 * C279：0.2.9 的作者工程要能**写**额度与事件段。
 *
 * 这一组是同一个失败的多个入口：版本门在 TS 里各写一份，只有 Python 那边
 * 跟着升到 0.2.9，于是 0.2.9 工程在页面上改额度/事件段被拒
 * （C279 实测：额度 2 改 1 被拒、下载件仍是 2）。
 */
import assert from "node:assert/strict";
import { test } from "node:test";

import { QUOTA_SCHEMA_VERSIONS } from "../src/rules-v1/eventQuotaForm.ts";
import { SUPPORTED_SEGMENTS_SCHEMA_VERSIONS } from "../src/rules-v1/eventSegmentsForm.ts";
import { SEGMENTS_SCHEMA_VERSIONS } from "../src/rules-v1/eventTriggerForm.ts";
import { SEGMENT_SCHEMA_VERSIONS } from "../src/rules-v1/subscriptionVersionAction.ts";

test("额度可写版本含 0.2.9", () => {
  assert.ok((QUOTA_SCHEMA_VERSIONS as readonly string[]).includes("0.2.9"),
            `QUOTA_SCHEMA_VERSIONS = ${JSON.stringify(QUOTA_SCHEMA_VERSIONS)}`);
  // 旧的仍要在
  for (const version of ["0.2.4", "0.2.5"]) {
    assert.ok((QUOTA_SCHEMA_VERSIONS as readonly string[]).includes(version));
  }
});

test("事件段可写版本含 0.2.9（三个入口一致）", () => {
  const lists = {
    SUPPORTED_SEGMENTS_SCHEMA_VERSIONS,
    SEGMENTS_SCHEMA_VERSIONS,
    SEGMENT_SCHEMA_VERSIONS,
  };
  for (const [name, list] of Object.entries(lists)) {
    assert.ok((list as readonly string[]).includes("0.2.9"),
              `${name} = ${JSON.stringify(list)} 缺 0.2.9`);
    assert.ok((list as readonly string[]).includes("0.2.5"));
  }
});

test("三处事件段清单彼此一致", () => {
  const a = [...(SUPPORTED_SEGMENTS_SCHEMA_VERSIONS as readonly string[])].sort();
  const b = [...(SEGMENTS_SCHEMA_VERSIONS as readonly string[])].sort();
  const c = [...(SEGMENT_SCHEMA_VERSIONS as readonly string[])].sort();
  assert.deepEqual(a, b, "eventSegmentsForm 与 eventTriggerForm 不一致");
  assert.deepEqual(a, c, "eventSegmentsForm 与 subscriptionVersionAction 不一致");
});
