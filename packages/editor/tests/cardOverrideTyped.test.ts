/**
 * 实例覆盖的类型化编辑（R260 QA-EC89-CARDFORM01）。
 *
 * 表示只有一种（`CardOverrideValue`）：
 * - 省略字段 = 保留原覆盖；
 * - `""` = 清除，回到模板默认；
 * - 字符串 = 整数；`{mapId, locationId}` = 位置；数组 = 集合。
 *
 * 重点验证：只改一张牌的一个字段时，**其他牌与其他字段已有的类型化覆盖原样保留**。
 */

import { strict as assert } from "node:assert";
import { test } from "node:test";

import type { CardOverrideValue } from "../src/rules-v1/cardForm.ts";
import {
  applyCardAttributes,
  applyCardInstancePatch,
  applyCardInstances,
  readCardInstances,
  resolveCardValue,
  writableFieldTypes,
} from "../src/rules-v1/cardForm.ts";

/** 0.2.9 文档：模板声明整数 + 位置 + 位置集合；两张牌。 */
function doc(): string {
  return JSON.stringify({
    schemaVersion: "0.2.9",
    semanticVersion: "0.2.9",
    packageId: "typed-overrides",
    revision: 1,
    definitions: [
      { kind: "material", id: "black", body: { cardAttributes: {
        amount: { type: "integer", default: 1 },
        berth: { type: "ref", refKind: "location",
                 default: { mapId: "boardA", locationId: "port" } },
        spots: { type: "bounded_set", itemType: "ref", refKind: "location",
                 maxCount: 3,
                 default: [{ mapId: "boardA", locationId: "port" }] },
      } } },
      { kind: "material", id: "route", body: {
        materialKind: "map", map: { locations: ["start", "port"] } } },
    ],
    flows: [{ id: "main", states: ["tie"] }],
    initialSetup: {
      cards: [
        { id: "left", definitionId: "black" },
        { id: "right", definitionId: "black" },
      ],
      materials: [
        { id: "boardA", definitionId: "route" },
        { id: "boardB", definitionId: "route" },
      ],
    },
  }, null, 2);
}

test("位置覆盖写入并读回（对象，不被压成字符串）", () => {
  const result = applyCardInstancePatch(doc(), {
    id: "right",
    overrides: { berth: { mapId: "boardB", locationId: "port" } },
  });
  assert.equal(result.ok, true, JSON.stringify(result.diagnostics));
  const values = JSON.parse(result.documentText).initialSetup.cards[1].values;
  assert.deepEqual(values, { berth: { mapId: "boardB", locationId: "port" } });

  // 读回仍是对象（往返不丢结构）
  const read = readCardInstances(result.documentText);
  assert.deepEqual(read.cards[1]?.overrides.berth,
                   { mapId: "boardB", locationId: "port" });
});

test("集合覆盖写入并读回（数组，不被压成 \"boardA,boardB\"）", () => {
  const result = applyCardInstancePatch(doc(), {
    id: "right",
    overrides: { spots: [{ mapId: "boardB", locationId: "port" },
                         { mapId: "boardA", locationId: "start" }] },
  });
  assert.equal(result.ok, true, JSON.stringify(result.diagnostics));
  assert.equal(
    result.documentText.includes('"boardA,boardB"'), false,
    "集合被压成了字符串");
  const read = readCardInstances(result.documentText);
  assert.deepEqual(read.cards[1]?.overrides.spots,
                   [{ mapId: "boardB", locationId: "port" },
                    { mapId: "boardA", locationId: "start" }]);
});

test("只改一张牌一个字段：其他牌与其他字段的类型化覆盖原样保留", () => {
  // 先建立"丰富的"初始状态：left 有整数集合外的三个覆盖，right 有位置与集合
  let text = applyCardInstancePatch(doc(), {
    id: "left",
    overrides: { amount: "4", berth: { mapId: "boardA", locationId: "start" } },
  }).documentText;
  text = applyCardInstancePatch(text, {
    id: "right",
    overrides: { berth: { mapId: "boardB", locationId: "port" },
                 spots: [{ mapId: "boardB", locationId: "port" }] },
  }).documentText;

  const before = readCardInstances(text).cards;

  // 只改 right 的 amount
  const after = applyCardInstancePatch(text, {
    id: "right", overrides: { amount: "9" },
  });
  assert.equal(after.ok, true, JSON.stringify(after.diagnostics));
  const now = readCardInstances(after.documentText).cards;

  // left 完全不变
  assert.deepEqual(now[0], before[0]);
  // right 的 berth / spots 保留，amount 变成 9
  assert.deepEqual(now[1]?.overrides.berth,
                   { mapId: "boardB", locationId: "port" });
  assert.deepEqual(now[1]?.overrides.spots,
                   [{ mapId: "boardB", locationId: "port" }]);
  // **PLAN 325 保真**：整数覆盖在文档里是 JSON 数值，读回**就是数值**。
  // 这两条断言原来写的是字符串 `"9"`（325 之前 `String()` 压平年代的口径），
  // 依契约与 `readCardInstances` 的现行为改为数值。
  assert.equal(now[1]?.overrides.amount, 9);
});

test("省略字段 = 保留；空串 = 清除回到默认", () => {
  let text = applyCardInstancePatch(doc(), {
    id: "right",
    overrides: { amount: "7", berth: { mapId: "boardB", locationId: "port" } },
  }).documentText;

  // 只给 amount 空串：berth 应保留
  text = applyCardInstancePatch(text, {
    id: "right", overrides: { amount: "" },
  }).documentText;
  let overrides = readCardInstances(text).cards[1]?.overrides;
  assert.equal(overrides?.amount, undefined, "空串未清除 amount");
  assert.deepEqual(overrides?.berth, { mapId: "boardB", locationId: "port" });

  // 再给 berth 空串：位置覆盖也清除，回落模板默认
  text = applyCardInstancePatch(text, {
    id: "right", overrides: { berth: "" },
  }).documentText;
  overrides = readCardInstances(text).cards[1]?.overrides;
  assert.equal(overrides?.berth, undefined, "空串未清除 berth");
  const resolved = resolveCardValue(text, "right", "berth");
  assert.equal(resolved.ok, true, JSON.stringify(resolved));
  assert.deepEqual(
    resolved.ok ? resolved.value : null,
    { mapId: "boardA", locationId: "port" });
});

test("形状不符被拒：集合字段给单值、位置字段给数组、整数给对象", () => {
  const before = doc();
  const cases: Array<Record<string, CardOverrideValue>> = [
    { spots: { mapId: "boardB", locationId: "port" } },
    { berth: [{ mapId: "boardB", locationId: "port" }] },
    { amount: { mapId: "boardB", locationId: "port" } },
  ];
  for (const overrides of cases) {
    const result = applyCardInstancePatch(before, { id: "right", overrides });
    assert.equal(result.ok, false, JSON.stringify(overrides));
    assert.equal(result.documentText, before, "失败后文档被改动");
  }
});

test("overwrite 模式整体替换覆盖", () => {
  let text = applyCardInstancePatch(doc(), {
    id: "right",
    overrides: { amount: "3", berth: { mapId: "boardB", locationId: "port" } },
  }).documentText;
  text = applyCardInstancePatch(text, {
    id: "right", mode: "overwrite", overrides: { amount: "5" },
  }).documentText;
  const overrides = readCardInstances(text).cards[1]?.overrides;
  assert.equal(overrides?.amount, 5);   // PLAN 325：读回原生数值（不是 "5"）
  assert.equal(overrides?.berth, undefined, "overwrite 未清掉未给出的字段");
});

test("0.2.5 只写整数：类型化声明被拒（C260 复现的误写）", () => {
  const old = JSON.stringify({
    schemaVersion: "0.2.5", semanticVersion: "0.2.5",
    definitions: [{ kind: "material", id: "playingCard",
                    body: { cardAttributes: { rank: { type: "integer", default: 5 } } } }],
    initialSetup: { cards: [{ id: "left", definitionId: "playingCard" }] },
  }, null, 2);
  const result = applyCardAttributes(old, "playingCard", [
    { name: "rank", defaultValue: "5", declaration: { type: "bool", default: true } },
  ]);
  assert.equal(result.ok, false, "0.2.5 竟能写布尔字段");
  assert.equal(result.diagnostics[0]?.code, "card_attribute_type_unsupported");
  assert.equal(result.documentText, old, "失败后文档被改动");
});

test("0.2.9 可写位置与集合；0.2.5 的可写类型只有整数", () => {
  assert.deepEqual([...writableFieldTypes("0.2.5")], ["integer"]);
  assert.ok(writableFieldTypes("0.2.9").has("ref"));
  assert.ok(writableFieldTypes("0.2.9").has("bounded_set"));
  const wrote = applyCardAttributes(doc(), "black", [
    { name: "berth", defaultValue: "",
      declaration: { type: "ref", refKind: "location",
                     default: { mapId: "boardB", locationId: "port" } } },
  ]);
  assert.equal(wrote.ok, true, JSON.stringify(wrote.diagnostics));
});

test("整数字段写字符串仍报类型错误，不回落默认（R221 保持）", () => {
  const broken = JSON.stringify({
    schemaVersion: "0.2.9", semanticVersion: "0.2.9",
    definitions: [{ kind: "material", id: "black",
                    body: { cardAttributes: { amount: { type: "integer", default: 1 } } } }],
    initialSetup: { cards: [{ id: "left", definitionId: "black",
                              values: { amount: "4" } }] },
  }, null, 2);
  const read = readCardInstances(broken);
  assert.equal(read.ok, false);
  assert.equal(read.diagnostics[0]?.code, "card_value_invalid");
  const resolved = resolveCardValue(broken, "left", "amount");
  assert.equal(resolved.ok, false, "坏值被当成未覆盖而回落默认");
});

test("批量写实例时按声明写类型化值", () => {
  const instances = readCardInstances(doc()).cards.map((one) => one.id === "right"
    ? { ...one, overrides: { berth: { mapId: "boardB", locationId: "port" } } }
    : one);
  const result = applyCardInstances(doc(), instances);
  assert.equal(result.ok, true, JSON.stringify(result.diagnostics));
  assert.deepEqual(JSON.parse(result.documentText)
    .initialSetup.cards[1].values.berth,
    { mapId: "boardB", locationId: "port" });
});
