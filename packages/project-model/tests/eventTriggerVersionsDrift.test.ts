/**
 * 漂移测试：TS 镜像必须与 B 发布的声明文件**逐项相同**。
 *
 * 为什么要这条：浏览器、Node strip-types、tsc 三条链路对 JSON 导入属性的
 * 支持不一致（`with` / `assert` 都过不了当前 tsc 5.7），所以运行期用镜像常量。
 * 这条测试就是"单一来源"的担保 —— 谁改了 JSON 忘了改镜像（或反之），立刻红。
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { test } from "node:test";

import {
  EVENT_TRIGGER_VERSIONS,
  eventTriggerVersionList,
  supportsEventTrigger,
} from "../src/rules-v1/eventTriggerVersions.ts";

const DECLARATION = join(
  import.meta.dirname,
  "../../contracts/schema/rules-v1/event-trigger-versions.json",
);

function declared(): readonly string[] {
  const text = readFileSync(DECLARATION, "utf-8");
  const parsed = JSON.parse(text) as { eventTrigger?: unknown };
  assert.ok(Array.isArray(parsed.eventTrigger),
    "声明文件里没有 eventTrigger 数组");
  return parsed.eventTrigger as readonly string[];
}

test("镜像与 event-trigger-versions.json 逐项相同（顺序也相同）", () => {
  assert.deepEqual([...EVENT_TRIGGER_VERSIONS], [...declared()],
    "TS 镜像与 B 的声明文件不一致 —— 改一处必须同时改另一处");
});

test("声明里的每个版本都判为支持", () => {
  for (const version of declared()) {
    assert.equal(supportsEventTrigger(version), true, `${version} 应被支持`);
  }
});

test("未声明的版本判为不支持（不认识就不写）", () => {
  for (const version of ["0.2.0", "0.2.1", "0.2.2", "0.2.7", "", "9.9.9"]) {
    assert.equal(supportsEventTrigger(version), false,
      `${version || "(空)"} 不该被支持`);
  }
});

test("C288 报的原例：0.2.6 与 0.2.9 必须支持", () => {
  assert.equal(supportsEventTrigger("0.2.6"), true);
  assert.equal(supportsEventTrigger("0.2.9"), true);
});

test("清单里的人读文本与声明一致", () => {
  assert.equal(eventTriggerVersionList(), declared().join(" / "));
});
