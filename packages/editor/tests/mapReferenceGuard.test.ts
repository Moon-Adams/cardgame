/**
 * 在用地图的**删除保护**（QA-EC89-CARDFORM01）。
 *
 * 预期取自 C259 的完成点：「删除使用中的地图时要指出谁在引用，并保留原工程」。
 * 输入用 89 的验收形状：两张同模板牌、两张都有 port 的地图，模板默认 boardA、
 * 只把 right 覆盖到 boardB。
 */

import { strict as assert } from "node:assert";
import { test } from "node:test";

import {
  applyMaterialInstances,
  collectMapReferences,
  describeMapReferences,
  readMaterialInstances,
} from "../src/rules-v1/materialForm.ts";

/** 模板默认 boardA、right 覆盖 boardB 的 0.2.9 工程。 */
function acceptanceDocument(): string {
  return JSON.stringify({
    schemaVersion: "0.2.9",
    semanticVersion: "0.2.9",
    packageId: "two-maps",
    revision: 1,
    definitions: [
      { kind: "material", id: "black", body: { cardAttributes: {
        berth: { type: "ref", refKind: "location",
                 default: { mapId: "boardA", locationId: "port" } },
      } } },
      { kind: "material", id: "markerBlack", body: { cardAttributes: {
        spots: { type: "bounded_set", itemType: "ref", refKind: "location",
                 maxCount: 2,
                 default: [{ mapId: "boardA", locationId: "port" }] },
      } } },
      { kind: "material", id: "route", body: {
        materialKind: "map", map: { locations: ["start", "port"] } } },
    ],
    flows: [{ id: "main", states: ["tie"] }],
    initialSetup: {
      cards: [
        { id: "left", definitionId: "black" },
        { id: "right", definitionId: "black",
          values: { berth: { mapId: "boardB", locationId: "port" } } },
      ],
      materials: [
        { id: "boardA", definitionId: "route" },
        { id: "boardB", definitionId: "route" },
      ],
    },
  }, null, 2);
}

test("模板默认里的地图被识别为引用（来自默认值，不绑某张牌）", () => {
  const refs = collectMapReferences(acceptanceDocument(), "boardA");
  assert.ok(refs.length >= 1);
  const fromDefault = refs.filter((one) => one.from === "default");
  assert.ok(fromDefault.length >= 1, JSON.stringify(refs));
  assert.equal(fromDefault[0]?.cardId, "");
  assert.equal(fromDefault[0]?.definitionId, "black");
  assert.equal(fromDefault[0]?.field, "berth");
});

test("集合默认里的地图也被识别", () => {
  const refs = collectMapReferences(acceptanceDocument(), "boardA");
  assert.ok(refs.some((one) => one.field === "spots"),
            `集合默认未被识别：${JSON.stringify(refs)}`);
});

test("实例覆盖里的地图被识别为引用（绑到那张牌）", () => {
  const refs = collectMapReferences(acceptanceDocument(), "boardB");
  assert.equal(refs.length, 1, JSON.stringify(refs));
  assert.deepEqual(
    { cardId: refs[0]?.cardId, definitionId: refs[0]?.definitionId,
      field: refs[0]?.field, from: refs[0]?.from },
    { cardId: "right", definitionId: "black", field: "berth",
      from: "override" });
});

test("无人引用的地图返回空", () => {
  const doc = JSON.parse(acceptanceDocument());
  doc.initialSetup.materials.push({ id: "spare", definitionId: "route" });
  assert.deepEqual(collectMapReferences(JSON.stringify(doc, null, 2), "spare"), []);
});

test("说明文字指出谁在引用", () => {
  const text = describeMapReferences(
    collectMapReferences(acceptanceDocument(), "boardB"));
  assert.ok(text.includes("right"), text);
  assert.ok(text.includes("berth"), text);
});

test("删除仍被引用的地图被拒，且原工程一字不变", () => {
  const before = acceptanceDocument();
  const instances = readMaterialInstances(before).instances
    .filter((one) => one.id !== "boardB");      // 试图删掉 boardB
  const result = applyMaterialInstances(before, instances);
  assert.equal(result.ok, false);
  assert.equal(result.diagnostics[0]?.code, "material_instance_in_use");
  assert.ok((result.diagnostics[0]?.message ?? "").includes("right"),
            `提示应指出引用者：${result.diagnostics[0]?.message}`);
  // **失败不落地**：原文不动
  assert.equal(result.documentText, before);
});

test("删除无人引用的地图可以成功", () => {
  const doc = JSON.parse(acceptanceDocument());
  doc.initialSetup.materials.push({ id: "spare", definitionId: "route" });
  const before = JSON.stringify(doc, null, 2);
  const instances = readMaterialInstances(before).instances
    .filter((one) => one.id !== "spare");
  const result = applyMaterialInstances(before, instances);
  assert.equal(result.ok, true, JSON.stringify(result.diagnostics));
  const after = readMaterialInstances(result.documentText).instances
    .map((one) => one.id);
  assert.deepEqual(after, ["boardA", "boardB"]);
  // 被引用的地图仍在
  assert.deepEqual(collectMapReferences(result.documentText, "boardB").length, 1);
});

test("先改掉引用再删同一张地图即可通过（保护不是永久锁）", () => {
  const doc = JSON.parse(acceptanceDocument());
  // 把 right 的覆盖改回 boardA，boardB 就没人引用了
  doc.initialSetup.cards[1].values.berth = { mapId: "boardA", locationId: "port" };
  const before = JSON.stringify(doc, null, 2);
  assert.deepEqual(collectMapReferences(before, "boardB"), []);
  const instances = readMaterialInstances(before).instances
    .filter((one) => one.id !== "boardB");
  const result = applyMaterialInstances(before, instances);
  assert.equal(result.ok, true, JSON.stringify(result.diagnostics));
});
