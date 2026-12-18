/** R196-83：事件发生订阅（`event.trigger`）作者表单的直接检查。 */
import { test } from "node:test";
import assert from "node:assert/strict";

import {
  applyEventTrigger,
  clearEventTrigger,
  findTriggerSubscribers,
  isTriggerDraftComplete,
  readEventTrigger,
  SEGMENTS_SCHEMA_VERSIONS,
  TRIGGER_KIND,
} from "../src/rules-v1/eventTriggerForm.ts";

function doc(over: Record<string, unknown> = {}): string {
  return JSON.stringify({
    schemaVersion: "0.2.3",
    semanticVersion: "0.2.3",
    packageId: "p",
    revision: 1,
    definitions: [{ kind: "region", id: "table" }],
    flows: [{ id: "main", states: ["s1", "s2"] }],
    queries: [],
    events: [
      {
        id: "ev1", priority: 1, flowId: "main",
        binding: { state: "s1" }, control: { transition: "s2" },
        segments: { paymentInvocationIds: [], resultInvocationIds: [] },
      },
      {
        id: "ev2", priority: 2, flowId: "main",
        binding: { state: "s2" }, control: { transition: "s1" },
        segments: { paymentInvocationIds: [], resultInvocationIds: [] },
      },
    ],
    invocations: [],
    ...over,
  }, null, 2);
}

function draft(base: string, eventId = "ev1", segment = "payment") {
  return { baseDocument: base, eventId, segment };
}

test("没有 trigger 时是未配置（合法状态，不是错误）", () => {
  const text = doc();
  const read = readEventTrigger(text, "ev1");
  assert.equal(read.ok, true);
  assert.equal(read.present, false);
  assert.equal(read.configured, false);
  assert.deepEqual(read.diagnostics, []);
});

test("已配置时读回三个字段", () => {
  const text = doc();
  const applied = applyEventTrigger(text, "ev1", draft(text));
  assert.equal(applied.ok, true);
  const read = readEventTrigger(applied.documentText, "ev1");
  assert.equal(read.ok, true);
  assert.equal(read.present, true);
  assert.equal(read.kind, TRIGGER_KIND);
  assert.equal(read.eventId, "ev1");
  assert.equal(read.segment, "payment");
});

test("trigger=null 是非法，不能当未配置", () => {
  const base = JSON.parse(doc()) as { events: Array<Record<string, unknown>> };
  base.events[0]!.trigger = null;
  const read = readEventTrigger(JSON.stringify(base), "ev1");
  assert.equal(read.ok, false);
  assert.equal(read.present, true);
  assert.equal(read.diagnostics[0]!.where, "trigger");
});

test("未知字段与非法 segment 各自具名", () => {
  const base = JSON.parse(doc()) as { events: Array<Record<string, unknown>> };
  base.events[0]!.trigger = {
    kind: TRIGGER_KIND, eventId: "ev1", segment: "control", matchId: "x",
  };
  const read = readEventTrigger(JSON.stringify(base), "ev1");
  assert.equal(read.ok, false);
  const wheres = read.diagnostics.map((one: { where: string }) => one.where);
  assert.ok(wheres.includes("trigger"));
  assert.ok(wheres.includes("trigger.segment"));
});

test("重名事件不能被当成唯一事件", () => {
  const base = JSON.parse(doc()) as { events: Array<Record<string, unknown>> };
  base.events.push({ ...base.events[0]! });
  const read = readEventTrigger(JSON.stringify(base), "ev1");
  assert.equal(read.ok, false);
  assert.ok(read.diagnostics[0]!.message.includes("重名"));
});

test("只改当前事件的 trigger，别的字段与别的事件都不动", () => {
  const text = doc();
  const before = JSON.parse(text) as Record<string, any>;
  const applied = applyEventTrigger(text, "ev1", draft(text));
  assert.equal(applied.ok, true);
  const after = JSON.parse(applied.documentText) as Record<string, any>;
  assert.deepEqual(after.events[0].trigger, {
    kind: TRIGGER_KIND, eventId: "ev1", segment: "payment",
  });
  assert.deepEqual(after.events[1], before.events[1]);
  assert.deepEqual(after.definitions, before.definitions);
  assert.equal(after.packageId, before.packageId);
  assert.equal(after.schemaVersion, before.schemaVersion);
  assert.deepEqual(after.events[0].binding, before.events[0].binding);
  assert.deepEqual(after.events[0].segments, before.events[0].segments);
});

test("草稿不是基于当前文档 → 拒绝且原文原样回", () => {
  const older = doc();
  const newer = doc({ packageId: "p2" });
  const applied = applyEventTrigger(newer, "ev1", draft(older));
  assert.equal(applied.ok, false);
  assert.equal(applied.documentText, newer);
  assert.equal(applied.diagnostics[0]!.where, "draft");
});

test("旧契约 0.2.2 + trigger → 显式升级错误，不是静默放行", () => {
  const old = doc({ schemaVersion: "0.2.2", semanticVersion: "0.2.2" });
  const applied = applyEventTrigger(old, "ev1", draft(old));
  assert.equal(applied.ok, false);
  assert.equal(applied.documentText, old);
  assert.ok(applied.diagnostics[0]!.message.includes("0.2.3"));
});

test("来源事件不存在 → 拒绝", () => {
  const text = doc();
  const applied = applyEventTrigger(text, "ev1", draft(text, "ghost"));
  assert.equal(applied.ok, false);
  assert.equal(applied.documentText, text);
  assert.equal(applied.diagnostics[0]!.where, "trigger.eventId");
});

test("自订阅允许：来源可以是本事件", () => {
  const text = doc();
  const applied = applyEventTrigger(text, "ev1", draft(text, "ev1", "result"));
  assert.equal(applied.ok, true);
  const read = readEventTrigger(applied.documentText, "ev1");
  assert.equal(read.eventId, "ev1");
  assert.equal(read.segment, "result");
});

test("草稿不完整 → 拒绝", () => {
  const text = doc();
  assert.equal(isTriggerDraftComplete(draft(text, "", "payment")), false);
  const applied = applyEventTrigger(text, "ev1", draft(text, "", "payment"));
  assert.equal(applied.ok, false);
  assert.equal(applied.diagnostics[0]!.where, "draft");
});

test("段只接受 payment / result", () => {
  const text = doc();
  const applied = applyEventTrigger(text, "ev1", draft(text, "ev1", "control"));
  assert.equal(applied.ok, false);
});

test("清除是删掉字段，不是写 null 或空对象", () => {
  const text = doc();
  const applied = applyEventTrigger(text, "ev1", draft(text));
  const cleared = clearEventTrigger(applied.documentText, "ev1",
                                    draft(applied.documentText));
  assert.equal(cleared.ok, true);
  const after = JSON.parse(cleared.documentText) as Record<string, any>;
  assert.equal(Object.prototype.hasOwnProperty.call(after.events[0]!, "trigger"),
               false);
  assert.equal(after.events[0]!.trigger, undefined);
});

test("已经是未配置时清除是幂等成功，不改文档", () => {
  const text = doc();
  const cleared = clearEventTrigger(text, "ev1", draft(text));
  assert.equal(cleared.ok, true);
  assert.equal(cleared.documentText, text);
});

test("清除也守草稿基线", () => {
  const text = doc();
  const cleared = clearEventTrigger(text, "ev1", draft(doc({ packageId: "z" })));
  assert.equal(cleared.ok, false);
  assert.equal(cleared.documentText, text);
});

test("列出订阅方与段，不做隐藏修复", () => {
  const text = doc();
  const one = applyEventTrigger(text, "ev1", draft(text, "ev2", "payment"));
  const two = applyEventTrigger(one.documentText, "ev2",
                                draft(one.documentText, "ev2", "result"));
  const subscribers = findTriggerSubscribers(two.documentText, "ev2");
  assert.equal(subscribers.length, 2);
  assert.deepEqual(
    subscribers.map((x: { subscriberId: string }) => x.subscriberId).sort(),
    ["ev1", "ev2"]);
});

test("没人订阅时返回空数组", () => {
  assert.deepEqual(findTriggerSubscribers(doc(), "ev2"), []);
});

test("段版本集合包含 0.2.2 与 0.2.3（两个都能承载事件段）", () => {
  assert.deepEqual([...SEGMENTS_SCHEMA_VERSIONS].sort(), ["0.2.2", "0.2.3"]);
});
