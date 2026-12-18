/**
 * `readCardForms` / `applyCardForms`（0.2.9 `material.body.cardForms`）。
 *
 * 依据：0.2.9 `author-package.schema.json` `$defs.CardFormRules`
 * （initial/transitions 均必填、transition 只允许 from/to/set）；R267-1 的判重口径
 * （按 `(from,to)`，同一起点可去不同目标）与 `set` 授权要求。
 */
import assert from "node:assert/strict";
import { test } from "node:test";

import {
  applyCardForms,
  readCardForms,
} from "../src/rules-v1/cardForm.ts";

/** 取第一条诊断码；没有诊断时返回空串（测试里只关心"是哪一条"）。 */
function firstCode(result: { readonly diagnostics: readonly { code: string }[] }): string {
  return result.diagnostics[0]?.code ?? "";
}

function doc(cardForms?: unknown): string {
  const body: Record<string, unknown> = {
    materialKind: "card",
    appearance: {
      version: "1.0.0",
      forms: [
        { formId: "plain", faces: [{ faceId: "front", style: { text: "p" } }] },
        { formId: "strong", faces: [{ faceId: "front", style: { text: "s" } }] },
      ],
    },
    cardAttributes: {
      rank: { type: "integer", default: 3, integerMin: 0, integerMax: 10,
              writes: { "T.FORM": ["set"] } },
    },
  };
  if (cardForms !== undefined) body.cardForms = cardForms;
  return JSON.stringify({
    schemaVersion: "0.2.9", semanticVersion: "0.2.9",
    packageId: "p1", revision: 1,
    definitions: [{ kind: "material", id: "card_t", body }],
    flows: [{ id: "main", states: ["s1"] }],
    events: [], invocations: [], initialSetup: { cards: [] },
  }, null, 2);
}

test("省略 cardForms 是合法的：读回空表、无诊断", () => {
  const read = readCardForms(doc());
  assert.equal(read.ok, true);
  assert.deepEqual(read.rules, []);
});

test("写入后能读回同一份规则", () => {
  const written = applyCardForms(doc(), "card_t", {
    initial: "plain",
    transitions: [{ from: "plain", to: "strong", set: { rank: 8 } }],
  });
  assert.equal(written.ok, true, JSON.stringify(written.diagnostics));
  const read = readCardForms(written.documentText);
  assert.equal(read.ok, true);
  assert.equal(read.rules.length, 1);
  const only = read.rules[0]!;
  assert.equal(only.rules.initial, "plain");
  assert.deepEqual(only.rules.transitions,
                   [{ from: "plain", to: "strong", set: { rank: 8 } }]);
});

test("未知 initial 被拒，文档不变", () => {
  const before = doc();
  const result = applyCardForms(before, "card_t", {
    initial: "ghost", transitions: [],
  });
  assert.equal(result.ok, false);
  assert.equal(result.documentText, before);
  assert.equal(firstCode(result), "card_forms_initial_unknown");
});

test("未知目标形态被拒且指向 transitions[0].to", () => {
  const result = applyCardForms(doc(), "card_t", {
    initial: "plain",
    transitions: [{ from: "plain", to: "ghost" }],
  });
  assert.equal(result.ok, false);
  assert.equal(firstCode(result), "card_form_transition_unknown_form");
  assert.match(result.diagnostics[0]?.path ?? "", /transitions\[0\]\.to$/);
});

test("同一 (from,to) 重复被拒；同起点到不同目标允许", () => {
  const dup = applyCardForms(doc(), "card_t", {
    initial: "plain",
    transitions: [{ from: "plain", to: "strong" },
                  { from: "plain", to: "strong" }],
  });
  assert.equal(dup.ok, false);
  assert.equal(firstCode(dup), "card_form_transition_duplicated");

  const ok = applyCardForms(doc(), "card_t", {
    initial: "plain",
    transitions: [{ from: "plain", to: "strong" },
                  { from: "strong", to: "plain" }],
  });
  assert.equal(ok.ok, true, JSON.stringify(ok.diagnostics));
});

test("set 未声明字段被拒", () => {
  const result = applyCardForms(doc(), "card_t", {
    initial: "plain",
    transitions: [{ from: "plain", to: "strong", set: { ghost: 8 } }],
  });
  assert.equal(result.ok, false);
  assert.equal(firstCode(result), "card_form_set_undeclared_field");
});

test("set 未授权 T.FORM 被拒", () => {
  const text = JSON.stringify({
    schemaVersion: "0.2.9", semanticVersion: "0.2.9",
    packageId: "p1", revision: 1,
    definitions: [{ kind: "material", id: "card_t", body: {
      materialKind: "card",
      appearance: { version: "1.0.0", forms: [
        { formId: "plain", faces: [{ faceId: "f", style: {} }] },
        { formId: "strong", faces: [{ faceId: "f", style: {} }] },
      ] },
      cardAttributes: { rank: { type: "integer", default: 3,
                               writes: { "H.WRITE": ["set"] } } },
    } }],
    flows: [], events: [], invocations: [], initialSetup: { cards: [] },
  }, null, 2);
  const result = applyCardForms(text, "card_t", {
    initial: "plain",
    transitions: [{ from: "plain", to: "strong", set: { rank: 8 } }],
  });
  assert.equal(result.ok, false);
  assert.equal(firstCode(result), "card_form_set_not_granted");
});

test("传 null 删除 cardForms", () => {
  const withRules = applyCardForms(doc(), "card_t", {
    initial: "plain", transitions: [],
  });
  const removed = applyCardForms(withRules.documentText, "card_t", null);
  assert.equal(removed.ok, true);
  assert.deepEqual(readCardForms(removed.documentText).rules, []);
});

test("没有 appearance.forms 时拒绝写转换", () => {
  const text = JSON.stringify({
    schemaVersion: "0.2.9", semanticVersion: "0.2.9",
    packageId: "p1", revision: 1,
    definitions: [{ kind: "material", id: "card_t", body: {
      materialKind: "card",
      cardAttributes: { rank: { type: "integer", default: 3 } },
    } }],
    flows: [], events: [], invocations: [], initialSetup: { cards: [] },
  }, null, 2);
  const result = applyCardForms(text, "card_t", {
    initial: "plain", transitions: [],
  });
  assert.equal(result.ok, false);
  assert.equal(firstCode(result), "card_forms_no_appearance");
});
