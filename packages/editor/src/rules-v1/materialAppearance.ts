/**
 * EC-NEXT-39-2：物料定义的**命名牌面配置**——类型与读取。
 *
 * 契约：`editor-material-appearance/1.0.0`（已发布，frozen）。
 * 载体：`Definition(kind=material).body.appearance`。
 *
 * 本模块只做**纯读取**：把 `document` 里某个物料定义的 appearance 原值读出来，
 * 带上定位诊断。**不造默认、不补空列表**——空表示"尚未建立可预览面"。
 */
import type { AuthorPackage } from "@cardgame/project-model/rules-v1";

import * as styleForm from "./presentationStyleForm.ts";

export const APPEARANCE_VERSION = "1.0.0";

type Loose = Record<string, unknown>;

/**
 * 把**字符串或对象**统一成对象。
 *
 * `PageState.document` 是 JSON 文本；纯模块测试常直接传对象。
 * 解析失败返回 `null`（调用方给定位诊断，**不当空文档**）。
 */
function parseDocument(document: unknown): Loose | null {
  if (typeof document === "string") {
    try {
      const parsed = JSON.parse(document);
      return parsed && typeof parsed === "object" ? (parsed as Loose) : null;
    } catch { return null; }
  }
  return asRecord(document);
}

function asRecord(value: unknown): Loose | null {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Loose) : null;
}

function asArray(value: unknown): unknown[] {
  return Array.isArray(value) ? value : [];
}

function text(value: unknown): string {
  return typeof value === "string" ? value : "";
}

/** 定位诊断：`where` 带定义/形态/牌面/字段路径。 */
export interface AppearanceDiagnostic {
  where: string;
  message: string;
}

/** 一个牌面的**原值**（`style` 是原始对象，未做类型修补）。 */
export interface MaterialFaceRecord {
  faceId: string;
  style: Loose;
}

/** 一个形态的原值。 */
export interface MaterialFormRecord {
  formId: string;
  faces: MaterialFaceRecord[];
}

/** `readMaterialAppearance` 的返回。 */
export interface MaterialAppearanceRead {
  /** 定义是否存在且 `kind === "material"`。 */
  found: boolean;
  definitionId: string;
  /**
   * R122-1.1：**成员是否存在**（不是"结构是否合法"）。
   *
   * `present=false` = 定义上没有 `appearance` 成员；
   * `present=true` 但 `raw` 非法时，**原值必须保留**（`rawValue`），由诊断定位。
   */
  present: boolean;
  /**
   * **原值**（任何类型）。`present=false` 时是 `undefined`。
   * `appearance=7` 时这里是 `7`——不能替换成空对象。
   */
  rawValue: unknown;
  /**
   * 供编辑用的**合法投影**：只有结构合法时才非 null。
   * 非法结构时这里是 `null`，但 `rawValue` 仍保原值。
   */
  raw: Loose | null;
  diagnostics: AppearanceDiagnostic[];
  /** `document` 里全部物料定义的 id（供面板选定义）。 */
  materialDefinitionIds: string[];
}

/** `document.definitions` 里 `kind === "material"` 的定义 id 列表。 */
export function listMaterialDefinitionIds(document: unknown): string[] {
  const doc = parseDocument(document);
  const definitions = doc?.definitions;
  const bag = asRecord(definitions);
  const ids: string[] = [];
  if (bag) {
    for (const [key, value] of Object.entries(bag)) {
      if (text(asRecord(value)?.kind) === "material") ids.push(key);
    }
    return ids;
  }
  for (const one of asArray(definitions)) {
    const definition = asRecord(one);
    const id = text(definition?.id);
    if (id !== "" && text(definition?.kind) === "material") ids.push(id);
  }
  return ids;
}

/** 按 id 找一个定义（兼容 `definitions` 为对象或数组两种存放）。 */
function findDefinition(document: unknown, definitionId: string): Loose | null {
  const doc = parseDocument(document);
  const definitions = doc?.definitions;
  const bag = asRecord(definitions);
  if (bag) {
    const hit = asRecord(bag[definitionId]);
    if (hit) return hit;
    for (const value of Object.values(bag)) {
      const definition = asRecord(value);
      if (text(definition?.id) === definitionId) return definition;
    }
    return null;
  }
  for (const one of asArray(definitions)) {
    const definition = asRecord(one);
    if (text(definition?.id) === definitionId) return definition;
  }
  return null;
}

/**
 * EC-NEXT-39-2：**读某个物料定义的牌面配置**。
 *
 * - 定义必须存在且 `kind === "material"`；
 * - 没有 `body.appearance` → `raw: null`，**不补默认**；
 * - 结构不对 → 保留原值 + 定位诊断（`definitions[<id>].body.appearance…`）。
 */
export function readMaterialAppearance(
  document: unknown, definitionId: string,
): MaterialAppearanceRead {
  const id = text(definitionId).trim();
  const diagnostics: AppearanceDiagnostic[] = [];
  const materialDefinitionIds = listMaterialDefinitionIds(document);
  const base: MaterialAppearanceRead = {
    found: false, definitionId: id, present: false, rawValue: undefined,
    raw: null, diagnostics, materialDefinitionIds,
  };

  const definition = findDefinition(document, id);
  if (!definition) {
    diagnostics.push({ where: `definitions[${id}]`, message: `找不到定义：${id || "（空）"}` });
    return base;
  }
  if (text(definition.kind) !== "material") {
    diagnostics.push({
      where: `definitions[${id}].kind`,
      message: `只有物料定义能配置牌面，当前 kind=${text(definition.kind) || "（空）"}`,
    });
    return base;
  }

  const body = asRecord(definition.body);
  // R122-1.1：**成员是否存在**与**结构是否合法**分开
  const hasMember = body !== null
    && Object.prototype.hasOwnProperty.call(body, "appearance");
  if (!hasMember) {
    // 完全没有该成员 → 尚未建立，不造默认
    return { ...base, found: true, present: false };
  }
  const rawValue = (body as Loose).appearance;
  const appearance = asRecord(rawValue);
  if (!appearance) {
    // 有成员但**不是对象**（`7`/`null`/`"x"`）：保原值 + 定位，不当缺省
    diagnostics.push({
      where: `definitions[${id}].body.appearance`,
      message: `appearance 必须是对象，实际 ${JSON.stringify(rawValue)}`,
    });
    return { ...base, found: true, present: true, rawValue };
  }

  const version = text(appearance.version);
  if (version !== APPEARANCE_VERSION) {
    diagnostics.push({
      where: `definitions[${id}].body.appearance.version`,
      message: `牌面配置版本应为 ${APPEARANCE_VERSION}，实际 ${version || "（空）"}`,
    });
  }

  const formsRaw = appearance.forms;
  const forms: MaterialFormRecord[] = [];
  if (!Array.isArray(formsRaw)) {
    diagnostics.push({
      where: `definitions[${id}].body.appearance.forms`,
      message: "forms 必须是数组",
    });
    return { ...base, found: true, present: true, rawValue,
      raw: { ...appearance, version, forms: formsRaw } };
  }

  const seenForms = new Set<string>();
  for (const [formIndex, one] of formsRaw.entries()) {
    const form = asRecord(one);
    const at = `definitions[${id}].body.appearance.forms[${formIndex}]`;
    const formId = text(form?.formId);
    if (formId === "" || /\s/.test(formId)) {
      diagnostics.push({ where: `${at}.formId`, message: `形态 id 必须是非空且不含空白的字符串` });
    } else if (seenForms.has(formId)) {
      diagnostics.push({ where: `${at}.formId`, message: `形态 id 重复：${formId}` });
    } else {
      seenForms.add(formId);
    }

    const faces: MaterialFaceRecord[] = [];
    const facesRaw = form?.faces;
    // R124：**`faces` 必须显式数组**——缺字段非法（原来允许 undefined，
    // 构建时静默补成 [] 就"应用成功"了）；显式 `[]` 合法。
    if (!Array.isArray(facesRaw)) {
      diagnostics.push({ where: `${at}.faces`,
        message: `faces 必须是数组，实际 ${JSON.stringify(facesRaw)}` });
    }
    const seenFaces = new Set<string>();
    for (const [faceIndex, value] of asArray(facesRaw).entries()) {
      const face = asRecord(value);
      const faceAt = `${at}.faces[${faceIndex}]`;
      const faceId = text(face?.faceId);
      if (faceId === "" || /\s/.test(faceId)) {
        diagnostics.push({ where: `${faceAt}.faceId`, message: "牌面 id 必须是非空且不含空白的字符串" });
      } else if (seenFaces.has(faceId)) {
        diagnostics.push({ where: `${faceAt}.faceId`, message: `形态 ${formId} 内牌面 id 重复：${faceId}` });
      } else {
        seenFaces.add(faceId);
      }
      const style = asRecord(face?.style) ?? {};
      if (!asRecord(face?.style)) {
        diagnostics.push({ where: `${faceAt}.style`, message: "牌面 style 必须是对象" });
      }
      // 保留牌面本身的未知扩展字段
      faces.push({ ...(face as unknown as Loose), faceId, style });
    }
    // 保留形态本身的未知扩展字段
    forms.push({ ...(form as unknown as Loose), formId, faces });
  }

  return { ...base, found: true, present: true, rawValue,
    raw: { ...appearance, version, forms: formsRaw }, diagnostics };
}

/** 供其它模块复用：把 `AuthorPackage` 当 `unknown` 传即可，这里只是类型别名。 */
export type MaterialAppearanceDocument = AuthorPackage;

/**
 * R127：**唯一的目标解析**（编辑/应用与绘制共用这一条路径）。
 *
 * 严格程度：
 * ① `material` 定义必须**恰好一个**（重复即失效，不首项命中）；
 * ② `readMaterialAppearance` 的**任何诊断**都导致失效（原来被忽略）；
 * ③ 形态、牌面各自必须**恰好一个**；
 * ④ 成功只返回**样式**，**不修改源文档**。
 */
export function resolveMaterialAppearance(
  document: unknown, reference: unknown,
): { style: Loose } | { diagnostics: AppearanceDiagnostic[] } {
  if (reference === null || reference === undefined) {
    return { diagnostics: [{ where: "binding.appearance",
      message: "binding.appearance 不能是 null（未配置请删掉该成员）" }] };
  }
  const ref = asRecord(reference);
  if (!ref) {
    return { diagnostics: [{ where: "binding.appearance",
      message: `引用必须是对象，实际 ${JSON.stringify(reference)}` }] };
  }
  const definitionRef = asRecord(ref.definitionRef);
  const kind = text(definitionRef?.kind);
  const id = text(definitionRef?.id);
  const formId = text(ref.formId);
  const faceId = text(ref.faceId);
  if (kind !== "material") {
    return { diagnostics: [{ where: "binding.appearance.definitionRef.kind",
      message: `引用必须是 material，实际 ${kind || "（空）"}` }] };
  }
  if (id === "" || formId === "" || faceId === "") {
    return { diagnostics: [{ where: "binding.appearance",
      message: "引用必须同时给出定义 id、形态 id 与牌面 id" }] };
  }
  // ① 定义**恰好一个**
  const doc = parseDocument(document);
  const bag = asRecord(doc?.definitions);
  const all = Array.isArray(doc?.definitions)
    ? doc!.definitions as unknown[]
    : (bag ? Object.values(bag) : []);
  const sameId = all.map((one) => asRecord(one)).filter((one) => one !== null)
    .filter((one) => text((one as Loose).id) === id) as Loose[];
  if (sameId.length === 0) {
    return { diagnostics: [{ where: "binding.appearance.definitionRef.id",
      message: `找不到定义：${id}` }] };
  }
  if (sameId.length > 1) {
    return { diagnostics: [{ where: "binding.appearance.definitionRef.id",
      message: `定义 id 重复 ${sameId.length} 处，引用目标不唯一` }] };
  }
  const only = sameId[0]!;
  if (text(only.kind) !== "material") {
    return { diagnostics: [{ where: "binding.appearance.definitionRef.id",
      message: `定义 ${id} 不是 material（实际 ${text(only.kind) || "（空）"}）` }] };
  }
  // ② 读取阶段的**任何诊断**都算失效（不再忽略）
  const read = readMaterialAppearance(document, id);
  if (!read.found) {
    return { diagnostics: read.diagnostics.length > 0 ? read.diagnostics
      : [{ where: "binding.appearance.definitionRef.id", message: `找不到定义：${id}` }] };
  }
  if (read.diagnostics.length > 0) return { diagnostics: read.diagnostics };
  if (read.raw === null) {
    return { diagnostics: [{ where: "binding.appearance.definitionRef.id",
      message: `定义 ${id} 的牌面配置不合法` }] };
  }
  if (!read.present) {
    return { diagnostics: [{ where: "binding.appearance.definitionRef.id",
      message: `定义 ${id} 还没有牌面配置` }] };
  }
  // ③ 形态 / 牌面各自**恰好一个**
  const forms = asArray(read.raw.forms).map((one) => asRecord(one) ?? {})
    .filter((one) => text(one.formId) === formId);
  if (forms.length === 0) {
    return { diagnostics: [{ where: "binding.appearance.formId",
      message: `定义 ${id} 里找不到形态：${formId}` }] };
  }
  if (forms.length > 1) {
    return { diagnostics: [{ where: "binding.appearance.formId",
      message: `定义 ${id} 里形态 id 重复 ${forms.length} 处，引用目标不唯一` }] };
  }
  const faces = asArray(forms[0]!.faces).map((one) => asRecord(one) ?? {})
    .filter((one) => text(one.faceId) === faceId);
  if (faces.length === 0) {
    return { diagnostics: [{ where: "binding.appearance.faceId",
      message: `形态 ${formId} 里找不到牌面：${faceId}` }] };
  }
  if (faces.length > 1) {
    return { diagnostics: [{ where: "binding.appearance.faceId",
      message: `形态 ${formId} 里牌面 id 重复 ${faces.length} 处，引用目标不唯一` }] };
  }
  // ④ 只返回样式；未知扩展原样透传，**不改源文档**
  const style = asRecord(faces[0]!.style) ?? {};
  return { style: { ...style } };
}
