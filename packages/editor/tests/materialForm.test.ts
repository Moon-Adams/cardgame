/**
 * `materialForm` 的用例：预期取自 0.2.9 契约与 B 发布的作者例，
 * 不从实现反推。作者例见
 * `reports/codex/TASK-00-15/20261129-round255/material-author-example.json`。
 */

import { strict as assert } from "node:assert";
import { test } from "node:test";

import { addDefinitionFromForm } from "../src/rules-v1/definitionForm.ts";
import {
  applyMaterialInstances,
  listLocationTargets,
  readMaterialDefinitions,
  readMaterialInstances,
} from "../src/rules-v1/materialForm.ts";

/** 与契约作者例同形的 0.2.9 工程（两张同模板牌、两张都有 port 的地图）。 */
function authorExample(): string {
  return JSON.stringify({
    schemaVersion: "0.2.9",
    semanticVersion: "0.2.9",
    packageId: "compare-two-cards",
    revision: 1,
    definitions: [
      { kind: "material", id: "black",
        body: { cardAttributes: {
          berth: { type: "ref", refKind: "location",
                   default: { mapId: "boardA", locationId: "port" } },
        } } },
      { kind: "material", id: "route",
        body: { materialKind: "map",
                map: { locations: ["start", "port"] } } },
      { kind: "material", id: "ship", body: { materialKind: "pawn" } },
    ],
    flows: [{ id: "main", states: ["tie"] }],
    initialSetup: {
      cards: [{ id: "left", definitionId: "black" },
              { id: "right", definitionId: "black",
                values: { berth: { mapId: "boardB", locationId: "port" } } }],
      materials: [
        { id: "boardA", definitionId: "route" },
        { id: "boardB", definitionId: "route" },
        { id: "boat", definitionId: "ship" },
      ],
    },
    events: [],
    invocations: [],
  }, null, 2);
}

test("读出物料定义：牌与两种非卡物料，地点按声明顺序", () => {
  const read = readMaterialDefinitions(authorExample());
  assert.equal(read.ok, true, JSON.stringify(read.diagnostics));
  const byId = new Map(read.materials.map((one) => [one.id, one]));
  assert.equal(byId.get("black")?.kind, "card");
  assert.equal(byId.get("ship")?.kind, "pawn");
  assert.equal(byId.get("route")?.kind, "map");
  assert.deepEqual([...(byId.get("route")?.locations ?? [])],
                   ["start", "port"]);
});

test("读出开局物料实例", () => {
  const read = readMaterialInstances(authorExample());
  assert.equal(read.ok, true, JSON.stringify(read.diagnostics));
  assert.deepEqual(read.instances.map((one) => one.id),
                   ["boardA", "boardB", "boat"]);
  assert.equal(read.instances[0]?.definitionId, "route");
});

test("地点选单只列已声明的地图实例，并带各自地点", () => {
  const targets = listLocationTargets(authorExample());
  assert.deepEqual(targets.map((one) => one.mapId), ["boardA", "boardB"]);
  for (const one of targets) {
    assert.deepEqual([...one.locations], ["start", "port"]);
    assert.equal(one.definitionId, "route");
  }
});

test("缺少 materialKind 与 cardAttributes 的定义报错", () => {
  const text = JSON.stringify({
    schemaVersion: "0.2.9",
    definitions: [{ kind: "material", id: "mystery", body: {} }],
  });
  const read = readMaterialDefinitions(text);
  assert.equal(read.ok, false);
  assert.ok(read.diagnostics.some((one) => one.code === "material_kind_missing"));
});

test("地图没有地点、地点重复或空白都报错", () => {
  for (const [locations, code] of [
    [[], "material_map_locations_missing"],
    [["port", "port"], "material_map_locations_duplicate"],
    [["port", "  "], "material_map_locations_blank"],
  ] as const) {
    const text = JSON.stringify({
      schemaVersion: "0.2.9",
      definitions: [{ kind: "material", id: "route",
                      body: { materialKind: "map", map: { locations } } }],
    });
    const read = readMaterialDefinitions(text);
    assert.equal(read.ok, false, `应拒绝 ${JSON.stringify(locations)}`);
    assert.ok(read.diagnostics.some((one) => one.code === code),
              `期望 ${code}，实际 ${JSON.stringify(read.diagnostics)}`);
  }
});

test("0.2.6 不承载 initialSetup.materials，给显式升级诊断", () => {
  const text = JSON.stringify({
    schemaVersion: "0.2.6",
    initialSetup: { materials: [{ id: "boardA", definitionId: "route" }] },
  });
  const read = readMaterialInstances(text);
  assert.equal(read.ok, false);
  assert.ok(read.diagnostics.some(
    (one) => one.code === "material_version_unsupported"));
});

test("写入物料实例后能重新读出（保存重开）", () => {
  const before = authorExample();
  const read = readMaterialInstances(before);
  const written = applyMaterialInstances(before, read.instances);
  assert.equal(written.ok, true, JSON.stringify(written.diagnostics));
  const again = readMaterialInstances(written.documentText);
  assert.deepEqual(again.instances, read.instances);
  // 地点联动仍可用
  assert.deepEqual(listLocationTargets(written.documentText)
                     .map((one) => one.mapId), ["boardA", "boardB"]);
});

test("实例借用定义 id 被拒", () => {
  const written = applyMaterialInstances(authorExample(),
    [{ id: "route", definitionId: "route" }]);
  assert.equal(written.ok, false);
  assert.equal(written.diagnostics[0]?.code, "material_instance_shadows_definition");
  // 失败保留原文
  assert.equal(written.documentText, authorExample());
});

test("实例与开局卡牌 id 冲突被拒", () => {
  const written = applyMaterialInstances(authorExample(),
    [{ id: "left", definitionId: "route" }]);
  assert.equal(written.ok, false);
  assert.equal(written.diagnostics[0]?.code, "material_instance_duplicates_card");
});

test("重复实例 id、悬空定义、指向牌都被拒", () => {
  const cases: Array<[string, string, string]> = [
    ["material_instance_duplicate", "boardA", "route"],
    ["material_definition_not_found", "boardZ", "ghost"],
    ["material_definition_is_card", "copy", "black"],
  ];
  for (const [code, id, definitionId] of cases) {
    const written = applyMaterialInstances(authorExample(),
      [{ id, definitionId }, { id: "boardA", definitionId: "route" }]);
    assert.equal(written.ok, false, `应拒绝 ${id}/${definitionId}`);
    assert.equal(written.diagnostics[0]?.code, code,
                 `期望 ${code}，实际 ${written.diagnostics[0]?.code}`);
  }
});

test("0.2.6 写入物料实例被拒", () => {
  const text = JSON.stringify({ schemaVersion: "0.2.6", definitions: [] });
  const written = applyMaterialInstances(text,
    [{ id: "boardA", definitionId: "route" }]);
  assert.equal(written.ok, false);
  assert.equal(written.diagnostics[0]?.code, "material_version_unsupported");
});

test("创建地图定义时写入类别与有序地点", () => {
  const doc = JSON.parse(authorExample());
  doc.definitions = doc.definitions.filter(
    (one: { id: string }) => one.id !== "route");
  const result = addDefinitionFromForm(doc as never, {
    id: "route", kind: "material", materialKind: "map",
    locations: ["start", "port"],
  });
  assert.deepEqual(result.diagnostics, []);
  const body = (result.definition as unknown as {
    body: { materialKind: string; map: { locations: string[] } } }).body;
  assert.equal(body.materialKind, "map");
  assert.deepEqual(body.map.locations, ["start", "port"]);
});

test("创建物料定义的非法输入都被拒", () => {
  const doc = JSON.parse(authorExample());
  const cases: Array<[Record<string, unknown>, string]> = [
    [{ id: "m1", kind: "material", materialKind: "castle" }, "materialKind"],
    [{ id: "m2", kind: "material", materialKind: "map", locations: [] },
     "locations"],
    [{ id: "m3", kind: "material", materialKind: "map",
       locations: ["port", "port"] }, "locations"],
    [{ id: "m4", kind: "material", materialKind: "map",
       locations: ["port", "  "] }, "locations"],
  ];
  for (const [input, where] of cases) {
    const result = addDefinitionFromForm(doc as never, input as never);
    assert.equal(result.definition, null, JSON.stringify(input));
    assert.equal(result.diagnostics[0]?.where, where,
                 JSON.stringify(input) + " -> " + JSON.stringify(result.diagnostics));
  }
});
