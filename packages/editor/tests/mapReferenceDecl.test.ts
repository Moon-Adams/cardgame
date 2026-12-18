/**
 * 声明驱动的地图引用：删除与改名保护（QA-EC89-CARDFORM01，R260）。
 *
 * 依据：C260 实测「模板默认、实例覆盖各自的单值和集合都能把正在引用的地图删掉」——
 * 因为原地实现只找 `{mapId, locationId}`，漏掉 `refKind:"map"` 存的**纯地图 id**。
 * 这里四种形状各一组，外加"同名枚举不算引用"。
 */

import { strict as assert } from "node:assert";
import { test } from "node:test";

import {
  applyMaterialInstances,
  collectMapReferences,
  readMaterialInstances,
  renameMaterialInstance,
} from "../src/rules-v1/materialForm.ts";

/** 四种引用形状 + 一个同名枚举 + 一张无人引用的地图。 */
function doc(): string {
  return JSON.stringify({
    schemaVersion: "0.2.9",
    semanticVersion: "0.2.9",
    packageId: "map-refs",
    revision: 1,
    definitions: [
      { kind: "material", id: "black", body: { cardAttributes: {
        // ① 单值 refKind:"map"（存纯 id）
        homeMap: { type: "ref", refKind: "map", default: "boardA" },
        // ② 单值 refKind:"location"（存二元地址）
        berth: { type: "ref", refKind: "location",
                 default: { mapId: "boardA", locationId: "port" } },
        // ③ 集合 refKind:"map"
        patrolMaps: { type: "bounded_set", itemType: "ref", refKind: "map",
                      maxCount: 3, default: ["boardA"] },
        // ④ 集合 refKind:"location"
        spots: { type: "bounded_set", itemType: "ref", refKind: "location",
                 maxCount: 3, default: [{ mapId: "boardA", locationId: "port" }] },
        // ⑤ 同名枚举：值恰好等于地图 id，但**不是引用**
        mode: { type: "enum", enumValues: ["boardA", "other"], default: "boardA" },
      } } },
      { kind: "material", id: "route", body: {
        materialKind: "map", map: { locations: ["start", "port"] } } },
    ],
    flows: [{ id: "main", states: ["tie"] }],
    initialSetup: {
      cards: [
        { id: "left", definitionId: "black" },
        { id: "right", definitionId: "black", values: {
          homeMap: "boardA",                                   // ⑥ 覆盖-单值 map
          spots: [{ mapId: "boardA", locationId: "port" }],     // ⑦ 覆盖-集合 location
        } },
      ],
      materials: [
        { id: "boardA", definitionId: "route" },
        { id: "boardB", definitionId: "route" },
      ],
    },
  }, null, 2);
}

function fieldsOf(text: string, mapId: string, from?: "default" | "override") {
  return collectMapReferences(text, mapId)
    .filter((one) => from === undefined || one.from === from)
    .map((one) => `${one.field}@${one.cardId || "template"}`)
    .sort();
}

test("模板默认：单值 refKind=map 的纯 id 被识别", () => {
  assert.ok(fieldsOf(doc(), "boardA", "default").includes("homeMap@template"),
            JSON.stringify(fieldsOf(doc(), "boardA", "default")));
});

test("模板默认：单值 refKind=location 的二元地址被识别", () => {
  assert.ok(fieldsOf(doc(), "boardA", "default").includes("berth@template"));
});

test("模板默认：集合 refKind=map 与集合 refKind=location 都被识别", () => {
  const found = fieldsOf(doc(), "boardA", "default");
  assert.ok(found.includes("patrolMaps@template"), JSON.stringify(found));
  assert.ok(found.includes("spots@template"), JSON.stringify(found));
});

test("实例覆盖：单值 map 与集合 location 都被识别，且绑到那张牌", () => {
  const found = fieldsOf(doc(), "boardA", "override");
  assert.ok(found.includes("homeMap@right"), JSON.stringify(found));
  assert.ok(found.includes("spots@right"), JSON.stringify(found));
});

test("同名枚举不算引用：枚举值等于地图 id 不影响删除", () => {
  const found = collectMapReferences(doc(), "boardA").map((one) => one.field);
  assert.ok(!found.includes("mode"), `枚举被误判为引用：${JSON.stringify(found)}`);
  // 枚举所在定义仍有其它真引用，但 mode 自己不在其中
  assert.ok(found.includes("berth"));
});

test("无人引用的地图返回空", () => {
  assert.deepEqual(collectMapReferences(doc(), "boardB"), []);
});

test("删除仅在用的地图：四种形状任一都能挡住，且原文不变", () => {
  const before = doc();
  const result = applyMaterialInstances(before,
    readMaterialInstances(before).instances.filter((one) => one.id !== "boardA"));
  assert.equal(result.ok, false);
  assert.equal(result.diagnostics[0]?.code, "material_instance_in_use");
  assert.ok((result.diagnostics[0]?.message ?? "").includes("homeMap"),
            `提示应含字段名：${result.diagnostics[0]?.message}`);
  assert.equal(result.documentText, before);
});

test("删除无人引用的地图成功", () => {
  const before = doc();
  const result = applyMaterialInstances(before,
    readMaterialInstances(before).instances.filter((one) => one.id !== "boardB"));
  assert.equal(result.ok, true, JSON.stringify(result.diagnostics));
});

test("改名仍在用的地图：拒绝、指出使用者、原文不变", () => {
  const before = doc();
  const result = renameMaterialInstance(before, "boardA", "boardZ");
  assert.equal(result.ok, false);
  assert.equal(result.diagnostics[0]?.code, "material_instance_in_use");
  assert.ok((result.diagnostics[0]?.message ?? "").includes("right"),
            `应指出引用者：${result.diagnostics[0]?.message}`);
  assert.equal(result.documentText, before);
});

test("解除引用后改名成功，且不自动改写其他牌", () => {
  const base = JSON.parse(doc());
  // 删掉所有指向 boardA 的引用与默认值，只留 boardB 无人引用
  for (const definition of base.definitions) {
    const attributes = definition.body?.cardAttributes;
    if (attributes === undefined) continue;
    if (attributes.homeMap) attributes.homeMap.default = "boardB";
    if (attributes.berth) attributes.berth.default = { mapId: "boardB", locationId: "port" };
    if (attributes.patrolMaps) attributes.patrolMaps.default = ["boardB"];
    if (attributes.spots) attributes.spots.default = [{ mapId: "boardB", locationId: "port" }];
    if (attributes.mode) attributes.mode.default = "other";
  }
  base.initialSetup.cards[1].values = { homeMap: "boardB" };
  const text = JSON.stringify(base, null, 2);
  assert.deepEqual(collectMapReferences(text, "boardA"), []);

  const result = renameMaterialInstance(text, "boardA", "boardZ");
  assert.equal(result.ok, true, JSON.stringify(result.diagnostics));
  const after = readMaterialInstances(result.documentText).instances
    .map((one) => one.id).sort();
  assert.deepEqual(after, ["boardB", "boardZ"]);
  // 牌上的引用**没有被改写**
  const parsed = JSON.parse(result.documentText);
  assert.equal(parsed.initialSetup.cards[1].values.homeMap, "boardB");
});

test("改名撞已有 id 被拒", () => {
  const result = renameMaterialInstance(doc(), "boardB", "boardA");
  assert.equal(result.ok, false);
  assert.equal(result.diagnostics[0]?.code, "material_instance_duplicate");
});
