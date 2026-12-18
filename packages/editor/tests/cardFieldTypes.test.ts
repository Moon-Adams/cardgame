/**
 * 类型化字段声明（89：模板字段与实例覆盖的编辑与回显）。
 *
 * 契约依据：`author-package.schema.json` 的 `$defs.CardField` —— `type` 取
 * integer/bool/enum/ref/bounded_set，`refKind` 含 location，位置值是
 * `{mapId, locationId}` 的 CardAtom。预期取自 C259 的完成点：模板默认指向第一张
 * 地图，只覆盖第二张牌；重开、编译、建局读回各牌正确的地图实例。
 */

import { strict as assert } from "node:assert";
import { test } from "node:test";

import {
  applyCardAttributes,
  readCardAttributes,
  CARD_FIELD_REF_KINDS,
} from "../src/rules-v1/cardForm.ts";

function baseDocument(): string {
  return JSON.stringify({
    schemaVersion: "0.2.9",
    semanticVersion: "0.2.9",
    packageId: "typed-fields",
    revision: 1,
    definitions: [
      { kind: "material", id: "black", body: { cardAttributes: {} } },
      { kind: "material", id: "route", body: {
        materialKind: "map", map: { locations: ["start", "port"] } } },
    ],
    flows: [{ id: "main", states: ["tie"] }],
    initialSetup: {
      cards: [{ id: "left", definitionId: "black" }],
      materials: [
        { id: "boardA", definitionId: "route" },
        { id: "boardB", definitionId: "route" },
      ],
    },
  }, null, 2);
}

const LOCATION_FIELD = {
  name: "berth",
  defaultValue: "",
  declaration: {
    type: "ref",
    refKind: "location",
    default: { mapId: "boardA", locationId: "port" },
  },
};

test("location 声明被写入并原样读回（模板默认）", () => {
  const result = applyCardAttributes(baseDocument(), "black", [LOCATION_FIELD]);
  assert.equal(result.ok, true, JSON.stringify(result.diagnostics));
  const doc = JSON.parse(result.documentText);
  assert.deepEqual(
    doc.definitions[0].body.cardAttributes.berth,
    { type: "ref", refKind: "location",
      default: { mapId: "boardA", locationId: "port" } });

  // 回显：读出来带 declaration，界面据此显示类型与默认地图/地点
  const read = readCardAttributes(result.documentText);
  assert.equal(read.ok, true, JSON.stringify(read.diagnostics));
  const field = read.attributes[0]?.fields[0];
  assert.equal(field?.name, "berth");
  assert.deepEqual(field?.declaration?.default,
                   { mapId: "boardA", locationId: "port" });
});

test("整数属性走原路径，行为不变", () => {
  const result = applyCardAttributes(baseDocument(), "black",
    [{ name: "rank", defaultValue: "5" }]);
  assert.equal(result.ok, true);
  const doc = JSON.parse(result.documentText);
  assert.deepEqual(doc.definitions[0].body.cardAttributes.rank,
                   { type: "integer", default: 5 });
  const field = readCardAttributes(result.documentText).attributes[0]?.fields[0];
  assert.equal(field?.defaultValue, "5");
  assert.equal(field?.declaration, undefined);
});

test("整数与位置可同时声明，互不覆盖", () => {
  const result = applyCardAttributes(baseDocument(), "black",
    [{ name: "rank", defaultValue: "7" }, LOCATION_FIELD]);
  assert.equal(result.ok, true, JSON.stringify(result.diagnostics));
  const attrs = JSON.parse(result.documentText)
    .definitions[0].body.cardAttributes;
  assert.deepEqual(attrs.rank, { type: "integer", default: 7 });
  assert.equal(attrs.berth.refKind, "location");
});

test("位置值缺 mapId 被拒，文档不动", () => {
  const before = baseDocument();
  const result = applyCardAttributes(before, "black", [{
    name: "berth", defaultValue: "",
    declaration: { type: "ref", refKind: "location",
                   default: { locationId: "port" } },
  }]);
  assert.equal(result.ok, false);
  assert.equal(result.diagnostics[0]?.code, "card_attribute_default_invalid");
  assert.equal(result.documentText, before);
});

test("位置值多余键被拒，文档不动", () => {
  const before = baseDocument();
  const result = applyCardAttributes(before, "black", [{
    name: "berth", defaultValue: "",
    declaration: { type: "ref", refKind: "location",
                   default: { mapId: "boardA", locationId: "port", extra: 1 } },
  }]);
  assert.equal(result.ok, false);
  assert.equal(result.documentText, before);
});

test("ref 缺 refKind 被拒", () => {
  const result = applyCardAttributes(baseDocument(), "black", [{
    name: "berth", defaultValue: "",
    declaration: { type: "ref", default: "boardA" },
  }]);
  assert.equal(result.ok, false);
  assert.equal(result.diagnostics[0]?.code, "card_attribute_refkind_missing");
});

test("未知声明键被拒", () => {
  const result = applyCardAttributes(baseDocument(), "black", [{
    name: "berth", defaultValue: "",
    declaration: { type: "ref", refKind: "location", bogus: true },
  }]);
  assert.equal(result.ok, false);
  assert.equal(result.diagnostics[0]?.code, "card_attribute_unknown_field");
});

test("集合的位置默认必须是数组", () => {
  const result = applyCardAttributes(baseDocument(), "black", [{
    name: "spots", defaultValue: "",
    declaration: { type: "bounded_set", itemType: "ref", refKind: "location",
                   maxCount: 2, default: { mapId: "boardA", locationId: "port" } },
  }]);
  assert.equal(result.ok, false);
  assert.equal(result.diagnostics[0]?.code, "card_attribute_default_invalid");
});

test("集合的位置默认数组被接受", () => {
  const result = applyCardAttributes(baseDocument(), "black", [{
    name: "spots", defaultValue: "",
    declaration: { type: "bounded_set", itemType: "ref", refKind: "location",
                   maxCount: 2,
                   default: [{ mapId: "boardA", locationId: "port" }] },
  }]);
  assert.equal(result.ok, true, JSON.stringify(result.diagnostics));
});

test("契约的 refKind 含 location，且不含臆造值", () => {
  assert.ok(CARD_FIELD_REF_KINDS.has("location"));
  assert.ok(CARD_FIELD_REF_KINDS.has("map"));
  assert.ok(!CARD_FIELD_REF_KINDS.has("banana"));
});

test("模板默认 boardA + 第二张牌覆盖 boardB 的工程可读回各自位置", () => {
  const written = applyCardAttributes(baseDocument(), "black", [LOCATION_FIELD]);
  assert.equal(written.ok, true);
  const doc = JSON.parse(written.documentText);
  doc.initialSetup.cards.push({
    id: "right", definitionId: "black",
    values: { berth: { mapId: "boardB", locationId: "port" } },
  });
  const text = JSON.stringify(doc, null, 2);

  const read = readCardAttributes(text);
  assert.equal(read.ok, true, JSON.stringify(read.diagnostics));
  assert.deepEqual(read.attributes[0]?.fields[0]?.declaration?.default,
                   { mapId: "boardA", locationId: "port" });

  const after = JSON.parse(text);
  assert.deepEqual(after.initialSetup.cards[0].values,
                   undefined, "left 用模板默认，不写覆盖");
  assert.deepEqual(after.initialSetup.cards[1].values.berth,
                   { mapId: "boardB", locationId: "port" });
});
