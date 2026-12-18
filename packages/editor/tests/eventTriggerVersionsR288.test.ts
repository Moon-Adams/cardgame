/**
 * 88 · 0.2.6/0.9 上表单能写/读/清「ev2 订阅 ev1」（QA-EC83-VERSION01）。
 *
 * C288 报的原例：两版从真实页面给 ev2 配 ev1 的 result 订阅，**应用均拒绝
 * 并要求降到 0.2.3**；事件仍无 trigger。根因是 `eventTriggerForm.ts` 里
 * `TRIGGER_SCHEMA_VERSION = "0.2.3"` 的**精确相等**判断。
 */
import assert from "node:assert/strict";
import { test } from "node:test";

import {
  applyEventTrigger,
  clearEventTrigger,
  readEventTrigger,
} from "../src/rules-v1/eventTriggerForm.ts";

function doc(version: string) {
  return JSON.stringify({
    schemaVersion: version,
    semanticVersion: version,
    packageId: "trig",
    revision: 1,
    definitions: [
      { kind: "region", id: "table", fields: ["members"] },
    ],
    flows: [{ id: "main", states: ["s1", "s2"] }],
    queries: [],
    events: [
      { id: "ev1", priority: 1, flowId: "main", binding: { state: "s1" },
        control: { transition: "s2" },
        segments: { paymentInvocationIds: [], resultInvocationIds: [] } },
      { id: "ev2", priority: 2, flowId: "main", binding: { state: "s1" },
        control: { transition: "s2" },
        segments: { paymentInvocationIds: [], resultInvocationIds: [] } },
    ],
    invocations: [],
  });
}

const draft = (text: string, eventId: string, segment: string) => ({
  baseDocument: text, eventId, segment,
});

const SUPPORTED = ["0.2.3", "0.2.4", "0.2.5", "0.2.6", "0.2.9", "0.2.11"];

for (const version of SUPPORTED) {
  test(`${version}：给 ev2 订阅 ev1.result 能写入`, () => {
    const text = doc(version);
    const result = applyEventTrigger(text, "ev2", draft(text, "ev1", "result"));
    assert.equal(result.ok, true,
      `${version} 被拒：${JSON.stringify(result.diagnostics)}`);
    const parsed = JSON.parse(result.documentText);
    const ev2 = parsed.events.find((one: any) => one.id === "ev2");
    assert.deepEqual(ev2.trigger, {
      kind: "region_segment_committed", eventId: "ev1", segment: "result",
    });
  });

  test(`${version}：版本字段不动（保持原工程版本）`, () => {
    const text = doc(version);
    const result = applyEventTrigger(text, "ev2", draft(text, "ev1", "payment"));
    assert.equal(result.ok, true, JSON.stringify(result.diagnostics));
    const parsed = JSON.parse(result.documentText);
    assert.equal(parsed.schemaVersion, version, "schemaVersion 不该被改");
    assert.equal(parsed.semanticVersion, version, "semanticVersion 不该被改");
  });

  test(`${version}：写入后能回填、能被清除`, () => {
    const text = doc(version);
    const applied = applyEventTrigger(text, "ev2", draft(text, "ev1", "result"));
    assert.equal(applied.ok, true, JSON.stringify(applied.diagnostics));

    const back = readEventTrigger(applied.documentText, "ev2");
    assert.equal(back.eventId, "ev1", `回填的 eventId 不对：${JSON.stringify(back)}`);
    assert.equal(back.segment, "result");

    const cleared = clearEventTrigger(
      applied.documentText, "ev2",
      draft(applied.documentText, "ev2", ""));
    assert.equal(cleared.ok, true, JSON.stringify(cleared.diagnostics));
    const after = JSON.parse(cleared.documentText);
    const ev2 = after.events.find((one: any) => one.id === "ev2");
    assert.equal("trigger" in ev2, false, "清除后不该还有 trigger");
  });
}

test("0.2.2 与未知版本仍被拒（不放宽旧格式，且给字段诊断与原文）", () => {
  for (const version of ["0.2.2", "0.1.0", "9.9.9"]) {
    const text = doc(version);
    const result = applyEventTrigger(text, "ev2", draft(text, "ev1", "result"));
    assert.equal(result.ok, false, `${version} 不该被接受`);
    assert.equal(result.documentText, text, `${version}：原文必须不变`);
    assert.ok((result.diagnostics ?? []).length > 0, "要给诊断");
    assert.ok((result.diagnostics ?? []).some(
      (one: any) => one.where === "schemaVersion"),
      `诊断应落在 schemaVersion：${JSON.stringify(result.diagnostics)}`);
  }
});

test("C288 的原例：不再要求降到 0.2.3", () => {
  const text = doc("0.2.9");
  const result = applyEventTrigger(text, "ev2", draft(text, "ev1", "result"));
  const messages = (result.diagnostics ?? []).map((one: any) => one.message).join(" ");
  assert.equal(result.ok, true, messages);
  assert.equal(/降到\s*0\.2\.3/.test(messages), false,
    `不该再出现"降到 0.2.3"：${messages}`);
});
