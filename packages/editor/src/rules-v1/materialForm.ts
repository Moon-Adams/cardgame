/**
 * 物料定义与开局物料实例的表单模型（0.2.9）。
 *
 * 契约要点（author-package 0.2.9 第 1、2 条）：
 * - 定义仍是 `kind: "material"`；非卡物料的类别写 `body.materialKind`
 *   （`map`/`pawn`/`site_piece`/`die`/`marker`/`resource`）；牌写 `body.cardAttributes`。
 * - 地图的可用地点写 `body.map.locations`：有序、唯一、非空。
 * - 开局实例写 `initialSetup.materials[]`，每项 `{id, definitionId}`；
 *   **实例 id 与定义 id 是两套命名空间**，实例 id 跨牌与物料不得重复。
 *
 * 本模块只做**读写与校验**，不持有界面状态；页面/表单负责取值与展示，
 * 失败一律返回原文（`CardWriteResult` 形状），供界面保留可修草稿。
 */

import type { CardDiagnostic, CardWriteResult } from "./cardForm.ts";

/** 非卡物料的合法类别（与契约 `body.materialKind` 一致）。 */
export const MATERIAL_KINDS = [
  "map", "pawn", "site_piece", "die", "marker", "resource",
] as const;
export type MaterialKind = (typeof MATERIAL_KINDS)[number];

/** 有开局物料实例的版本。 */
export const MATERIAL_INSTANCE_VERSIONS = ["0.2.9", "0.2.11"] as const;

/** 一条物料定义的读结果。 */
export interface MaterialDefinitionRead {
  id: string;
  /** `card` 表示牌（走 `cardAttributes`）；其余为 `materialKind`。 */
  kind: MaterialKind | "card";
  /** 地图可用地点（仅 `kind === "map"` 非空）。 */
  locations: readonly string[];
}

/** 一个开局物料实例。 */
export interface MaterialInstanceDraft {
  id: string;
  definitionId: string;
}

/** 物料定义的整体读结果。 */
export interface MaterialDefinitionResult {
  ok: boolean;
  materials: readonly MaterialDefinitionRead[];
  diagnostics: readonly CardDiagnostic[];
}

/** 物料实例的整体读结果。 */
export interface MaterialInstanceRead {
  ok: boolean;
  instances: readonly MaterialInstanceDraft[];
  diagnostics: readonly CardDiagnostic[];
}

/** 位置选择项：某张地图实例及其可用地点。 */
export interface LocationTarget {
  /** 地图**实例** id（作者在位置上写的 `mapId`）。 */
  mapId: string;
  /** 该实例对应地图定义声明的地点（顺序即声明顺序）。 */
  locations: readonly string[];
  /** 供界面显示：地图实例的来源定义。 */
  definitionId: string;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function parseDocument(text: string): Record<string, unknown> | null {
  try {
    const parsed: unknown = JSON.parse(text);
    return isRecord(parsed) ? parsed : null;
  } catch {
    return null;
  }
}

function versionOf(doc: Record<string, unknown>): string {
  return typeof doc.schemaVersion === "string" ? doc.schemaVersion : "";
}

function kindOfMaterial(body: Record<string, unknown>): MaterialKind | "card" | null {
  const declared = body.materialKind;
  if (typeof declared === "string"
      && (MATERIAL_KINDS as readonly string[]).includes(declared)) {
    return declared as MaterialKind;
  }
  if (isRecord(body.cardAttributes)) return "card";
  return null;
}

function locationsOf(body: Record<string, unknown>): string[] {
  const map = isRecord(body.map) ? body.map : null;
  const raw = map !== null ? map.locations : undefined;
  if (!Array.isArray(raw)) return [];
  return raw.filter((one): one is string => typeof one === "string");
}

/**
 * 读出物料定义（含地图地点）。
 *
 * 牌（`cardAttributes`）也列出来，`kind` 标成 `"card"`，这样界面可以只列非卡物料，
 * 又不必两次解析同一份文档。
 */
export function readMaterialDefinitions(documentText: string): MaterialDefinitionResult {
  const doc = parseDocument(documentText);
  if (doc === null) {
    return {
      ok: false, materials: [],
      diagnostics: [{ code: "material_document_invalid", path: "document",
                      message: "文档不是可解析的 JSON 对象" }],
    };
  }
  const diagnostics: CardDiagnostic[] = [];
  const materials: MaterialDefinitionRead[] = [];
  const definitions = Array.isArray(doc.definitions) ? doc.definitions : [];
  for (const [index, one] of definitions.entries()) {
    if (!isRecord(one)) continue;
    if (one.kind !== "material") continue;
    const id = typeof one.id === "string" ? one.id : "";
    if (id === "") {
      diagnostics.push({
        code: "material_id_missing",
        path: `definitions[${index}].id`,
        message: "物料定义缺少 id",
      });
      continue;
    }
    const body = isRecord(one.body) ? one.body : {};
    const kind = kindOfMaterial(body);
    if (kind === null) {
      diagnostics.push({
        code: "material_kind_missing",
        path: `definitions[${index}].body.materialKind`,
        message: `物料定义 ${id} 既没有 body.cardAttributes，`
          + `也没有 body.materialKind（{${MATERIAL_KINDS.join("/")}}）`,
      });
      continue;
    }
    if (kind === "map") {
      const locations = locationsOf(body);
      if (locations.length === 0) {
        diagnostics.push({
          code: "material_map_locations_missing",
          path: `definitions[${index}].body.map.locations`,
          message: `地图定义 ${id} 必须声明非空的地点数组 body.map.locations`,
        });
        continue;
      }
      if (new Set(locations).size !== locations.length) {
        diagnostics.push({
          code: "material_map_locations_duplicate",
          path: `definitions[${index}].body.map.locations`,
          message: `地图定义 ${id} 的地点 id 必须唯一`,
        });
        continue;
      }
      if (locations.some((one) => one.trim() === "")) {
        diagnostics.push({
          code: "material_map_locations_blank",
          path: `definitions[${index}].body.map.locations`,
          message: `地图定义 ${id} 的地点 id 必须是非空字符串`,
        });
        continue;
      }
      materials.push({ id, kind, locations });
      continue;
    }
    materials.push({ id, kind, locations: [] });
  }
  return { ok: diagnostics.length === 0, materials, diagnostics };
}

/** 读出开局物料实例（`initialSetup.materials`）。 */
export function readMaterialInstances(documentText: string): MaterialInstanceRead {
  const doc = parseDocument(documentText);
  if (doc === null) {
    return {
      ok: false, instances: [],
      diagnostics: [{ code: "material_document_invalid", path: "document",
                      message: "文档不是可解析的 JSON 对象" }],
    };
  }
  const diagnostics: CardDiagnostic[] = [];
  if (!(MATERIAL_INSTANCE_VERSIONS as readonly string[])
    .includes(versionOf(doc))) {
    const setup = isRecord(doc.initialSetup) ? doc.initialSetup : null;
    const raw = setup !== null ? setup.materials : undefined;
    if (raw !== undefined) {
      diagnostics.push({
        code: "material_version_unsupported",
        path: "initialSetup.materials",
        message: `当前契约 ${versionOf(doc) || "（未标）"} 不承载开局物料实例，`
          + `请显式升级到 ${MATERIAL_INSTANCE_VERSIONS[0]}`,
      });
    }
    if (raw === undefined) return { ok: true, instances: [], diagnostics: [] };
  }
  const setup = isRecord(doc.initialSetup) ? doc.initialSetup : null;
  const raw = setup !== null ? setup.materials : undefined;
  if (raw === undefined) return { ok: true, instances: [], diagnostics: [] };
  if (!Array.isArray(raw)) {
    return {
      ok: false, instances: [],
      diagnostics: [...diagnostics, {
        code: "material_instances_not_array",
        path: "initialSetup.materials",
        message: "initialSetup.materials 必须是数组",
      }],
    };
  }
  const instances: MaterialInstanceDraft[] = [];
  for (const [index, one] of raw.entries()) {
    if (!isRecord(one)) {
      diagnostics.push({
        code: "material_instance_not_object",
        path: `initialSetup.materials[${index}]`,
        message: "每个物料实例必须是对象",
      });
      continue;
    }
    const id = typeof one.id === "string" ? one.id : "";
    const definitionId = typeof one.definitionId === "string"
      ? one.definitionId : "";
    if (id === "") {
      diagnostics.push({
        code: "material_instance_id_missing",
        path: `initialSetup.materials[${index}].id`,
        message: "物料实例 id 必填",
      });
      continue;
    }
    if (definitionId === "") {
      diagnostics.push({
        code: "material_instance_definition_missing",
        path: `initialSetup.materials[${index}].definitionId`,
        message: `物料实例 ${id} 必须写 definitionId`,
      });
      continue;
    }
    instances.push({ id, definitionId });
  }
  return { ok: diagnostics.length === 0, instances, diagnostics };
}

/**
 * 一条对某张地图实例的**字段引用**。
 *
 * 与 `cardForm.collectCardReferences` 的分工：那个收集的是"牌实例被读取/被摆放"，
 * 这里收集的是"牌字段的**值**指向某张地图"，两者用途不同（后者用于删除地图前的保护）。
 */
export interface MapReference {
  /** 引用者：牌实例 id；`""` 表示来自**模板定义默认值**（不绑某张牌）。 */
  cardId: string;
  /** 牌的定义 id。 */
  definitionId: string;
  /** 字段名。 */
  field: string;
  /** 值来自定义默认值还是实例覆盖。 */
  from: "default" | "override";
  /** 字段声明的 refKind：`map` 指向地图 id，`location` 指向地图地点。 */
  refKind: string;
}

/** 从一个字段值里取出所有 `mapId`（兼容单值复合键与集合两种形状）。 */
/** 一个字段声明的形状：判定"这个值算不算引用"只看这三项。 */
interface FieldShape {
  type: string;
  refKind: string;
  itemType: string;
}

/** 声明表键：同一字段名在不同定义下含义不同，必须按定义区分。 */
function shapeKey(definitionId: string, field: string): string {
  return `${definitionId}\u0000${field}`;
}

/**
 * 从**当前作者文档**读出 `(定义, 字段) -> 形状`。
 *
 * 这是"按声明识别引用"的唯一来源：`refKind:"map"` 存的是地图**实例 id**字符串，
 * `refKind:"location"` 存的是 `{mapId, locationId}`。两者形状不同，扫法也不同。
 */
function readFieldShapes(doc: Record<string, unknown>): Map<string, FieldShape> {
  const shapes = new Map<string, FieldShape>();
  const definitions = Array.isArray(doc.definitions) ? doc.definitions : [];
  for (const definition of definitions) {
    if (!isRecord(definition) || definition.kind !== "material") continue;
    const definitionId = typeof definition.id === "string" ? definition.id : "";
    if (definitionId === "") continue;
    const body = isRecord(definition.body) ? definition.body : {};
    const attributes = isRecord(body.cardAttributes) ? body.cardAttributes : null;
    if (attributes === null) continue;
    for (const [field, decl] of Object.entries(attributes)) {
      if (!isRecord(decl)) continue;
      shapes.set(shapeKey(definitionId, field), {
        type: typeof decl.type === "string" ? decl.type : "",
        refKind: typeof decl.refKind === "string" ? decl.refKind : "",
        itemType: typeof decl.itemType === "string" ? decl.itemType : "",
      });
    }
  }
  return shapes;
}

/**
 * 一个值里引用到的地图实例 id，按声明判定。
 *
 * - 单值 `refKind:"map"`：值本身就是地图实例 id；
 * - 单值 `refKind:"location"`：取 `{mapId}`；
 * - 集合（`bounded_set`）：按 `itemType` 复用上面两条元素规则；
 * - 其它类型（`enum`/`integer`/`bool`、`refKind` 不是 map/location）**一律不算引用**
 *   —— 这条让"枚举里恰好有同名串"不再误锁删除。
 */
function mapIdsInValue(shape: FieldShape | undefined, value: unknown,
                       out: string[]): void {
  if (shape === undefined) return;
  if (shape.type === "bounded_set") {
    if (!Array.isArray(value)) return;
    const element: FieldShape = {
      type: "ref",
      refKind: shape.refKind !== "" ? shape.refKind : "",
      itemType: shape.itemType,
    };
    for (const one of value) mapIdsInValue(element, one, out);
    return;
  }
  if (shape.type !== "ref") return;
  if (shape.refKind === "map") {
    if (typeof value === "string" && value !== "") out.push(value);
    return;
  }
  if (shape.refKind === "location") {
    if (!isRecord(value)) return;
    const mapId = value.mapId;
    if (typeof mapId === "string" && mapId !== "") out.push(mapId);
  }
}

/**
 * 找出**当前作者文档**里引用某张地图实例的位置。
 *
 * 扫描范围：每个牌定义里字段的 `default`（按该字段自己的声明判定），以及
 * 每个牌实例 `values` 里的覆盖（先按 `definitionId` + 字段名找到**同一条**声明，
 * 找不到声明就不算引用——因为未声明字段本身不承载语义）。
 * 只读文档，不看编译产物（`cardIndex` 可能尚未生成或已过期）。
 */
export function collectMapReferences(
  documentText: string,
  mapInstanceId: string,
): MapReference[] {
  const doc = parseDocument(documentText);
  if (doc === null) return [];
  const shapes = readFieldShapes(doc);
  const found: MapReference[] = [];
  const definitions = Array.isArray(doc.definitions) ? doc.definitions : [];

  const scan = (definitionId: string, fields: unknown, cardId: string,
                from: "default" | "override"): void => {
    if (!isRecord(fields)) return;
    for (const [field, raw] of Object.entries(fields)) {
      const shape = shapes.get(shapeKey(definitionId, field));
      if (shape === undefined) continue;
      const value = from === "default"
        ? (isRecord(raw) ? raw.default : undefined)
        : raw;
      const ids: string[] = [];
      mapIdsInValue(shape, value, ids);
      if (ids.includes(mapInstanceId)) {
        found.push({
          cardId, definitionId, field, from,
          refKind: shape.refKind,
        });
      }
    }
  };

  for (const definition of definitions) {
    if (!isRecord(definition) || definition.kind !== "material") continue;
    const definitionId = typeof definition.id === "string" ? definition.id : "";
    if (definitionId === "") continue;
    const body = isRecord(definition.body) ? definition.body : {};
    scan(definitionId, body.cardAttributes, "", "default");
  }

  const setup = isRecord(doc.initialSetup) ? doc.initialSetup : null;
  const cards = setup !== null && Array.isArray(setup.cards) ? setup.cards : [];
  for (const card of cards) {
    if (!isRecord(card)) continue;
    const cardId = typeof card.id === "string" ? card.id : "";
    const definitionId = typeof card.definitionId === "string"
      ? card.definitionId : "";
    scan(definitionId, card.values, cardId, "override");
  }
  return found;
}

export function describeMapReferences(references: readonly MapReference[]): string {
  return references.map((one) => one.cardId === ""
    ? `模板默认（定义 ${one.definitionId} 的字段 ${one.field}）`
    : `牌 ${one.cardId}（定义 ${one.definitionId} 的字段 ${one.field}）`)
    .join("；");
}


/**
 * 改名一个物料实例（地图）：**有人引用旧 id 就拒绝**，不自动改写其他牌。
 *
 * 为什么不自动改写：作者把两张牌指向同一张地图时，"改名"与"把其中一张改指另一张地图"是
 * 两个不同意图；静默改写会把后者变成前者。解除引用后再改名即可。
 */
export function renameMaterialInstance(
  documentText: string,
  fromId: string,
  toId: string,
): CardWriteResult {
  const reject = (code: string, path: string, message: string): CardWriteResult => ({
    ok: false, documentText, diagnostics: [{ code, path, message }],
  });
  const nextId = toId.trim();
  if (nextId === "") {
    return reject("material_instance_id_missing", "initialSetup.materials",
      "新实例 id 必填。");
  }
  if (/\s/.test(nextId)) {
    return reject("material_instance_id_invalid", `initialSetup.materials.${nextId}`,
      "实例 id 不能含空白。");
  }
  const current = readMaterialInstances(documentText);
  if (current.instances.every((one) => one.id !== fromId)) {
    return reject("material_instance_not_found", `initialSetup.materials.${fromId}`,
      `实例 ${fromId} 不存在。`);
  }
  if (nextId !== fromId
      && current.instances.some((one) => one.id === nextId)) {
    return reject("material_instance_duplicate", `initialSetup.materials.${nextId}`,
      `实例 id ${nextId} 已存在。`);
  }
  const references = collectMapReferences(documentText, fromId);
  if (references.length > 0) {
    return reject("material_instance_in_use", `initialSetup.materials.${fromId}`,
      `实例 ${fromId} 仍被引用，不能改名：${describeMapReferences(references)}。`
      + "请先改掉这些位置，或保留这张地图。");
  }
  const renamed = current.instances.map((one) => one.id === fromId
    ? { id: nextId, definitionId: one.definitionId }
    : { id: one.id, definitionId: one.definitionId });
  return applyMaterialInstances(documentText, renamed);
}

/**
 * 列出可选的**位置目标**：每张地图实例及其地点。
 *
 * 卡片表单的地点选单只从**已声明的地图实例**取，因此作者不会写出
 * "地点属于另一张地图"或"地图实例不存在"的值。
 */
export function listLocationTargets(documentText: string): LocationTarget[] {
  const defined = readMaterialDefinitions(documentText);
  const read = readMaterialInstances(documentText);
  const byId = new Map(defined.materials.map((one) => [one.id, one]));
  const out: LocationTarget[] = [];
  for (const instance of read.instances) {
    const definition = byId.get(instance.definitionId);
    if (definition === undefined || definition.kind !== "map") continue;
    out.push({
      mapId: instance.id,
      locations: definition.locations,
      definitionId: instance.definitionId,
    });
  }
  return out;
}

/**
 * 给**已有地图定义**追加地点（R330 第 1 条）。
 *
 * 语义只有一条：**在 `body.map.locations` 尾部追加**，不删、不改名、不重排。
 * 拒绝时返回输入原文（界面据此保留草稿与工程）：
 * - 版本不在 `MATERIAL_INSTANCE_VERSIONS`；JSON 不可解析；
 * - `definitionId` 在 `definitions` 里不是**唯一**命中，或不是 `material`/`map`；
 * - 原 `body.map.locations` 不是"非空、唯一、非空字符串"的数组（**读原始 JSON**，
 *   不用 `readMaterialDefinitions` 的过滤结果掩盖坏旧数据）；
 * - 新列表为空、含空项、新项之间重名、或与旧地点重名。
 *
 * 新项只做 `trim` 与非空/唯一校验 —— 与 `definitionForm` 新建地图时的规则一致，
 * 不另加 ID 格式约束。
 */
export function appendMapLocations(
  documentText: string,
  definitionId: string,
  locations: readonly string[],
): CardWriteResult {
  const reject = (code: string, path: string, message: string): CardWriteResult => ({
    ok: false, documentText,
    diagnostics: [{ code, path, message }] as CardDiagnostic[],
  });
  const doc = parseDocument(documentText);
  if (doc === null) {
    return reject("material_document_invalid", "document",
      "文档不是可解析的 JSON 对象");
  }
  const version = typeof doc.schemaVersion === "string" ? doc.schemaVersion : "";
  if (!(MATERIAL_INSTANCE_VERSIONS as readonly string[]).includes(version)) {
    return reject("material_version_unsupported", "definitions",
      `当前 ${version || "（未标版本）"} 不在此物料入口支持范围（`
      + `${MATERIAL_INSTANCE_VERSIONS.join("、")}）；不会自动改写版本。`);
  }
  const wanted = String(definitionId ?? "").trim();
  if (wanted === "") {
    return reject("material_definition_missing", "definitions", "先选一个地图定义");
  }
  const definitions = Array.isArray(doc.definitions) ? doc.definitions : [];
  const allHits = definitions.filter((one) => isRecord(one) && one.id === wanted);
  if (allHits.length === 0) {
    return reject("material_definition_not_found", "definitions",
      `找不到定义 ${wanted}`);
  }
  if (allHits.length > 1) {
    return reject("material_definition_ambiguous", "definitions",
      `定义 id ${wanted} 在 definitions 里出现 ${allHits.length} 次，不能任选一个追加地点`);
  }
  const hit = allHits[0];
  const index = definitions.indexOf(hit);
  const path = `definitions[${wanted}].body.map.locations`;
  if (String((hit as Record<string, unknown>).kind ?? "") !== "material") {
    return reject("material_definition_not_material", path,
      `定义 ${wanted} 是 ${String((hit as Record<string, unknown>).kind ?? "未声明 kind")}，`
      + "不是物料定义，不能追加地点");
  }
  const body = isRecord((hit as Record<string, unknown>).body)
    ? (hit as Record<string, unknown>).body as Record<string, unknown> : {};
  if (String(body.materialKind ?? "") !== "map") {
    return reject("material_definition_not_map", path,
      `定义 ${wanted} 不是地图（materialKind = ${String(body.materialKind ?? "未声明")}），`
      + "不能追加地点");
  }
  const map = isRecord(body.map) ? body.map as Record<string, unknown> : {};
  const rawLocations = map.locations;
  if (!Array.isArray(rawLocations) || rawLocations.length === 0
      || rawLocations.some((one) => typeof one !== "string" || one.trim() === "")
      || new Set(rawLocations.map((one) => String(one))).size !== rawLocations.length) {
    return reject("material_map_locations_invalid", path,
      `地图定义 ${wanted} 的旧地点必须是非空、唯一、非空字符串数组；`
      + `收到 ${JSON.stringify(rawLocations ?? null)}`);
  }
  const old = rawLocations.map((one) => String(one));
  const added: string[] = [];
  for (const one of locations) {
    const text = String(one ?? "").trim();
    if (text === "") {
      return reject("material_location_blank", path,
        "追加的地点里有空项；删掉多余的分隔符再试");
    }
    if (old.includes(text)) {
      return reject("material_location_duplicated", path,
        `地点 ${text} 已经在该地图定义里；只能追加新地点`);
    }
    if (added.includes(text)) {
      return reject("material_location_duplicated", path,
        `追加列表里 ${text} 出现了两次；请去重`);
    }
    added.push(text);
  }
  if (added.length === 0) {
    return reject("material_locations_missing", path,
      "至少写一个新地点（逗号分隔）");
  }
  const nextDefinitions = definitions.slice();
  nextDefinitions[index] = {
    ...(hit as Record<string, unknown>),
    body: { ...body, map: { ...map, locations: [...old, ...added] } },
  };
  return {
    ok: true,
    documentText: JSON.stringify({ ...doc, definitions: nextDefinitions }, null, 2),
    diagnostics: [],
  };
}

/**
 * 写入开局物料实例（**整体替换** `initialSetup.materials`）。
 *
 * 校验：版本支持、id/definitionId 非空、**实例不能借用定义 id**、
 * 定义必须存在且不是牌、实例 id 在物料与牌之间不得重复。
 * 失败返回原文，界面据此保留可修草稿。
 */
export function applyMaterialInstances(
  documentText: string,
  drafts: readonly MaterialInstanceDraft[],
): CardWriteResult {
  const doc = parseDocument(documentText);
  if (doc === null) {
    return {
      ok: false, documentText,
      diagnostics: [{
        code: "material_document_invalid", path: "document",
        message: "文档不是可解析的 JSON 对象",
      }],
    };
  }
  const reject = (code: string, path: string, message: string): CardWriteResult => ({
    ok: false, documentText, diagnostics: [{ code, path, message }],
  });
  if (!(MATERIAL_INSTANCE_VERSIONS as readonly string[])
    .includes(versionOf(doc))) {
    return reject("material_version_unsupported", "initialSetup.materials",
      `当前契约 ${versionOf(doc) || "（未标）"} 不承载开局物料实例，`
      + `请显式升级到 ${MATERIAL_INSTANCE_VERSIONS[0]}`);
  }
  const defined = readMaterialDefinitions(documentText);
  const materialById = new Map(defined.materials.map((one) => [one.id, one]));
  // **`definitionIds`：全部定义的 id** —— 与 `cardForm.applyCardInstances`
  // 用同一口径。原来这里只查 `materialById`（物料定义），于是
  // "物料实例占用一个 region 定义 id"会**通过**（实测：`board` 无诊断），
  // 而同一个仓库里卡牌实例那边是会拦的 —— **两条路径两个答案**。
  // C225 第 1 条要的是「实例与定义不能同名」，不分定义类别。
  const definitionIds = new Set<string>();
  for (const one of (Array.isArray(doc.definitions) ? doc.definitions : [])) {
    if (isRecord(one) && typeof one.id === "string" && one.id !== "") {
      definitionIds.add(one.id);
    }
  }
  const cardIds = new Set<string>();
  for (const instance of readCardInstanceIds(doc)) {
    cardIds.add(instance);
  }

  const built: Array<Record<string, unknown>> = [];
  const seen = new Set<string>();
  for (const [index, one] of drafts.entries()) {
    const id = one.id.trim();
    const definitionId = one.definitionId.trim();
    if (id === "") {
      return reject("material_instance_id_missing",
                    `initialSetup.materials[${index}].id`, "物料实例 id 必填");
    }
    if (definitionId === "") {
      return reject("material_instance_definition_missing",
                    `initialSetup.materials[${index}].definitionId`,
                    `物料实例 ${id} 必须写 definitionId`);
    }
    if (definitionIds.has(id)) {
      // 定义 id 与实例 id 是两套命名空间：同名会让"定义冒充实例"变得无法分辨。
      // **看全部定义**（不只物料）：region / card / player 等同样不能被实例占用。
      const ownerKind = materialById.has(id) ? "物料定义" : "定义";
      return reject("material_instance_shadows_definition",
                    `initialSetup.materials[${index}].id`,
                    `实例 id ${id} 与${ownerKind} id 同名；定义 id 不能代替实例 id`);
    }
    if (cardIds.has(id)) {
      return reject("material_instance_duplicates_card",
                    `initialSetup.materials[${index}].id`,
                    `实例 id ${id} 已被开局卡牌占用（牌与物料共用 id 空间）`);
    }
    if (seen.has(id)) {
      return reject("material_instance_duplicate",
                    `initialSetup.materials[${index}].id`,
                    `实例 id ${id} 重复`);
    }
    const definition = materialById.get(definitionId);
    if (definition === undefined) {
      return reject("material_definition_not_found",
                    `initialSetup.materials[${index}].definitionId`,
                    `引用的物料定义 ${definitionId} 不存在（悬空引用）`);
    }
    if (definition.kind === "card") {
      return reject("material_definition_is_card",
                    `initialSetup.materials[${index}].definitionId`,
                    `定义 ${definitionId} 是牌；牌实例应写在 initialSetup.cards`);
    }
    seen.add(id);
    built.push({ id, definitionId });
  }

  // **删除保护**：被牌字段引用的地图/物料实例不允许被移除 —— 否则作者保存后
  // 工程里留下指向不存在实例的地址，重开或试玩时才炸，且原值已丢。
  // 这里在**写出之前**用当前文档核对，并指出具体是谁在用；失败保留原工程。
  const kept = new Set(built.map((one) => String(one.id)));
  const removed = readMaterialInstancesUnchecked(doc).filter((id) => !kept.has(id));
  for (const instanceId of removed) {
    const references = collectMapReferences(documentText, instanceId);
    if (references.length > 0) {
      return reject("material_instance_in_use", `initialSetup.materials.${instanceId}`,
        `实例 ${instanceId} 仍被引用，无法删除：${describeMapReferences(references)}。`
        + `请先改掉这些位置，或保留这张地图。`);
    }
  }

  const setup: Record<string, unknown> = isRecord(doc.initialSetup)
    ? { ...doc.initialSetup } : {};
  if (built.length === 0) delete setup.materials;
  else setup.materials = built;
  const next: Record<string, unknown> = { ...doc };
  if (Object.keys(setup).length === 0) delete next.initialSetup;
  else next.initialSetup = setup;
  return {
    ok: true,
    documentText: JSON.stringify(next, null, 2),
    diagnostics: [],
  };
}

/**
 * **批量登记同一非卡物料定义的多个实例**（R336 第 1 条）。
 *
 * 与 `applyMaterialInstances` 的分工很重要：
 * 后者是"**整体替换**"（它会把每行重建成 `{id, definitionId}`，旧行上的未知字段会丢），
 * 所以这里**只用它做冲突/定义合法性判定**，真正的写出是"**原 JSON 的 materials
 * 数组尾部追加**" —— 旧对象的每个字段、顺序、以及 `definitions`/`cards`/`placements`
 * 等其它 setup 键全部原样保留。
 *
 * 拒绝时返回**输入原文**；不做改名、删改、替换定义或位置迁移。
 */
export function appendMaterialInstances(
  documentText: string,
  definitionId: string,
  ids: readonly string[],
): CardWriteResult {
  const reject = (code: string, path: string, message: string): CardWriteResult => ({
    ok: false, documentText, diagnostics: [{ code, path, message }],
  });
  const doc = parseDocument(documentText);
  if (doc === null) {
    return reject("material_document_invalid", "document",
      "文档不是可解析的 JSON 对象");
  }
  if (!(MATERIAL_INSTANCE_VERSIONS as readonly string[]).includes(versionOf(doc))) {
    return reject("material_version_unsupported", "initialSetup.materials",
      `当前契约 ${versionOf(doc) || "（未标）"} 不承载开局物料实例；`
      + `本入口只写 ${MATERIAL_INSTANCE_VERSIONS.join("/")}，不会自动改写版本。`);
  }
  // **原表必须读得出来**：`readMaterialInstances` 遇坏行会返回 ok:false
  //（它把每行都检查一遍、不跳过），所以这里据它拒绝，而不是"忽略坏行继续追加"。
  const defined = readMaterialDefinitions(documentText);
  if (!defined.ok) {
    return reject("material_definitions_unreadable", "definitions",
      `现有物料定义读不出来，未登记：${defined.diagnostics[0]?.message ?? "未知原因"}`);
  }
  const read = readMaterialInstances(documentText);
  if (!read.ok) {
    return reject("material_instances_unreadable", "initialSetup.materials",
      `现有开局物料实例读不出来，未登记：${read.diagnostics[0]?.message ?? "未知原因"}`);
  }
  const wanted = String(definitionId ?? "").trim();
  if (wanted === "") {
    return reject("material_definition_missing", "initialSetup.materials",
      "先选一个物料定义");
  }
  const hits = defined.materials.filter((one) => one.id === wanted);
  if (hits.length === 0) {
    return reject("material_definition_not_found", "definitions",
      `找不到物料定义 ${wanted}`);
  }
  if (hits.length > 1) {
    return reject("material_definition_ambiguous", "definitions",
      `定义 id ${wanted} 在 definitions 里出现 ${hits.length} 次，不能任选一个登记实例`);
  }
  if (hits[0]?.kind === "card") {
    return reject("material_definition_is_card", "definitions",
      `定义 ${wanted} 是牌；牌实例请用卡牌区的批量登记`);
  }
  const added: string[] = [];
  for (const [index, raw] of Array.from(ids ?? []).entries()) {
    const id = String(raw ?? "").trim();
    if (id === "") {
      return reject("material_instance_id_missing",
        `initialSetup.materials[?].id`,
        `第 ${index + 1} 行是空的：批量登记不接受空行/空 ID`);
    }
    added.push(id);
  }
  if (added.length === 0) {
    return reject("material_instance_id_missing", "initialSetup.materials",
      "至少写一个实例 ID（一行一个）");
  }
  // 交给**既有**判定（版本/空 ID/占用定义/占用卡牌/批内重复/定义存在且非牌）。
  const verdict = applyMaterialInstances(documentText, [
    ...read.instances.map((one) => ({ ...one })),
    ...added.map((id) => ({ id, definitionId: wanted })),
  ]);
  if (!verdict.ok) return verdict;
  // 用**原 JSON** 的 materials 数组尾部追加：旧对象字段与顺序都不动。
  const rawSetup = isRecord(doc.initialSetup) ? doc.initialSetup : {};
  const rawMaterials = Array.isArray(rawSetup.materials) ? rawSetup.materials : [];
  const next: Record<string, unknown> = {
    ...doc,
    initialSetup: {
      ...rawSetup,
      materials: [
        ...rawMaterials,
        ...added.map((id) => ({ id, definitionId: wanted })),
      ],
    },
  };
  return {
    ok: true,
    documentText: JSON.stringify(next, null, 2),
    diagnostics: [],
  };
}

/** 取开局**物料**实例 id（删除保护用）。 */
function readMaterialInstancesUnchecked(doc: Record<string, unknown>): string[] {
  const setup = isRecord(doc.initialSetup) ? doc.initialSetup : null;
  const materials = setup !== null ? setup.materials : undefined;
  if (!Array.isArray(materials)) return [];
  const out: string[] = [];
  for (const one of materials) {
    if (isRecord(one) && typeof one.id === "string" && one.id !== "") {
      out.push(one.id);
    }
  }
  return out;
}

/** 取开局**牌**实例 id（牌与物料共用 id 空间，冲突检查用）。 */
function readCardInstanceIds(doc: Record<string, unknown>): string[] {
  const setup = isRecord(doc.initialSetup) ? doc.initialSetup : null;
  const cards = setup !== null ? setup.cards : undefined;
  if (!Array.isArray(cards)) return [];
  const out: string[] = [];
  for (const one of cards) {
    if (isRecord(one) && typeof one.id === "string" && one.id !== "") {
      out.push(one.id);
    }
  }
  return out;
}
