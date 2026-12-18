/**
 * R275-2：`applyInvocationForm` 按方法写 `parameters` 的形状。
 *
 * 依据 0.2.9 `author-package.schema.json` 的 `$defs.Invocation.allOf`：
 * `T.CARD_FLIP` / `T.FORM` / `H.WRITE` 三个条款都把 `parameters` 声明为
 * `"type": "object"`，而旧方法仍是**对象数组**。原来一律写 `[parameters]`，
 * 于是卡牌方法的导出件**重开时被契约拒绝**。
 */
import assert from "node:assert/strict";
import { test } from "node:test";

import {
  applyInvocationForm,
  readInvocationForm,
} from "../src/rules-v1/invocationForm.ts";

const BASE = {
  schemaVersion: "0.2.9",
  semanticVersion: "0.2.9",
  packageId: "p1",
  revision: 1,
  definitions: [
    { kind: "material", id: "playingCard", body: { materialKind: "card" } },
    { kind: "region", id: "board", fields: ["members"] },
  ],
  initialSetup: {
    cards: [{ id: "left", definitionId: "playingCard" }],
    players: [],
    regions: [],
  },
  flows: [{ id: "main", states: ["s1"] }],
  queries: [],
  events: [],
  invocations: [],
};

const CARD_FLIP_METHOD = {
  methodId: "T.CARD_FLIP",
  parameters: [{ name: "facing", type: "enum" }],
};

function formFor(
  methodId: string,
  method: { methodId: string; parameters: Array<{ name: string; type: string }> } | null,
  parameters: Record<string, string>,
) {
  return {
    index: -1,
    id: "turnLeft",
    methodId,
    receiverId: "left",
    receiverKind: "material",
    flowId: "main",
    eventId: "",
    parameters,
    ...(method ? {} : {}),
  };
}

test("T.CARD_FLIP 写对象（不是数组）", () => {
  const doc = applyInvocationForm(
    structuredClone(BASE),
    formFor("T.CARD_FLIP", CARD_FLIP_METHOD, { facing: "face_down" }),
    CARD_FLIP_METHOD) as { invocations: Array<Record<string, any>> };
  const inv = doc.invocations[0]!;
  assert.equal(Array.isArray(inv.parameters), false,
               "卡牌方法的 parameters 必须是对象");
  assert.equal(inv.parameters.facing, "face_down");
});

test("T.FORM 写对象", () => {
  const method = { methodId: "T.FORM", parameters: [{ name: "form", type: "enum" }] };
  const doc = applyInvocationForm(
    structuredClone(BASE),
    formFor("T.FORM", method, { form: "strong" }),
    method) as { invocations: Array<Record<string, any>> };
  const inv = doc.invocations[0]!;
  assert.equal(Array.isArray(inv.parameters), false);
  assert.equal(inv.parameters.form, "strong");
});

test("旧方法仍写对象数组（保持既有形状）", () => {
  const method = {
    methodId: "Z.ADJUST",
    parameters: [{ name: "kind", type: "enum" }, { name: "delta", type: "integer" }],
  };
  const doc = applyInvocationForm(
    structuredClone(BASE),
    formFor("Z.ADJUST", method, { kind: "x", delta: "1" }),
    method) as { invocations: Array<Record<string, any>> };
  const inv = doc.invocations[0]!;
  assert.equal(Array.isArray(inv.parameters), true,
               "旧方法应保持对象数组");
  assert.equal(inv.parameters.length, 1);
  assert.equal(inv.parameters[0].kind, "x");
});

test("写出的卡牌调用能被 readInvocationForm 读回（对象形式）", () => {
  const doc = applyInvocationForm(
    structuredClone(BASE),
    formFor("T.CARD_FLIP", CARD_FLIP_METHOD, { facing: "face_down" }),
    CARD_FLIP_METHOD) as { invocations: Array<Record<string, any>> };
  const read = readInvocationForm(doc, 0)!;
  assert.equal(read.parameters.facing, "face_down",
               "对象形式的 parameters 必须能读回");
});

test("写出的旧方法调用仍能读回（数组形式）", () => {
  const method = { methodId: "Z.ADJUST", parameters: [{ name: "kind", type: "enum" }] };
  const doc = applyInvocationForm(
    structuredClone(BASE),
    formFor("Z.ADJUST", method, { kind: "x" }),
    method) as { invocations: Array<Record<string, any>> };
  const read = readInvocationForm(doc, 0)!;
  assert.equal(read.parameters.kind, "x");
});
