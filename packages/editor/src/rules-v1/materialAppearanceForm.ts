/**
 * EC-NEXT-39-2：物料牌面配置的**可编辑草稿**与素材引用收集。
 *
 * 设计边界（照 R121 执行计划）：
 * - 数据与 DOM 分开；**不复制整套布局草稿**，只沿既有样式原文/缺省规则复用可用纯函数；
 * - `editMaterialFace` **只改目标面的有效候选**，保**非法原文**、**其他面**、**未知字段**；
 * - `buildMaterialAppearance` 返回候选或诊断（**不写 document**）；
 * - `collectMaterialAssetReferences` 扫**全部命名面**（含非当前预览面），
 *   只认正式定义字段，**不递归猜未知对象里的任意字符串**。
 */
import * as styleForm from "./presentationStyleForm.ts";
import {
  APPEARANCE_VERSION,
  listMaterialDefinitionIds,
  readMaterialAppearance,
  type AppearanceDiagnostic,
  type MaterialFaceRecord,
  type MaterialFormRecord,
} from "./materialAppearance.ts";

type Loose = Record<string, unknown>;

/**
 * 把**字符串或对象**统一成对象。
 *
 * `PageState.document` 是 JSON 文本；纯模块测试常直接传对象。
 * 解析失败返回 `null`（调用方给出定位诊断，不静默当空文档）。
 */
function parseDocument(document: unknown): Loose | null {
  if (typeof document === "string") {
    try {
      const parsed = JSON.parse(document);
      return parsed && typeof parsed === "object" ? (parsed as Loose) : null;
    } catch { return null; }
  }
  const record = asRecord(document);
  return record;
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

/**
 * 牌面样式**原文**。
 *
 * 不能直接用 `styleForm.ElementStyleTexts`——那套只有 36 的五个属性，
 * 而牌面契约含 `imageAssetId`（第六项）。
 */
export interface MaterialFaceTexts {
  text: string;
  color: string;
  backgroundColor: string;
  fontSize: string;
  shape: string;
  imageAssetId: string;
}

/** 一个牌面的草稿：**原文** + **有效候选** + 诊断。 */
export interface MaterialFaceDraft {
  faceId: string;
  /** 作者可见的文本原文（`style.text`）。 */
  texts: MaterialFaceTexts;
  /** 当前有效候选（已合并成功的部分）。 */
  candidate: Loose;
  diagnostics: AppearanceDiagnostic[];
  /** 未知扩展字段（原样保留，不解释）。 */
  extra: Loose;
}

export interface MaterialFormDraft {
  formId: string;
  faces: MaterialFaceDraft[];
  extra: Loose;
}

export interface MaterialAppearanceDraft {
  definitionId: string;
  /** `null` 表示这个定义**还没有** appearance（不是"空配置"）。 */
  present: boolean;
  version: string;
  forms: MaterialFormDraft[];
  /** 未识别的 appearance 顶层扩展（原样保留）。 */
  extra: Loose;
  diagnostics: AppearanceDiagnostic[];
  /** 相对 `document` 的基线：草稿是否已偏离。 */
  dirty: boolean;
}

/** style 里被本模块**理解**的六个字段名。 */
const KNOWN_STYLE_KEYS = new Set([
  "text", "color", "backgroundColor", "fontSize", "shape", "imageAssetId",
]);

function splitExtra(bag: Loose, known: Set<string>): Loose {
  const extra: Loose = {};
  for (const [key, value] of Object.entries(bag)) {
    if (!known.has(key)) extra[key] = value;
  }
  return extra;
}

/**
 * 原文：把**已存在的值**转成可编辑文本。
 *
 * APPEARANCE01①：原来只接受 string，导致 `fontSize: 24`（数字）被读成空串——
 * **原值丢失**。这里保留原值的文本形式（`24 → "24"`），仍不修补类型，
 * 类型问题由诊断说明。
 */
function originalText(value: unknown): string {
  if (typeof value === "string") return value;
  if (typeof value === "number" || typeof value === "boolean") return String(value);
  return "";
}

function textsOf(style: Loose): MaterialFaceTexts {
  return {
    text: originalText(style.text),
    color: originalText(style.color),
    backgroundColor: originalText(style.backgroundColor),
    fontSize: originalText(style.fontSize),
    shape: originalText(style.shape),
    imageAssetId: originalText(style.imageAssetId),
  };
}

/**
 * EC-NEXT-39-2：**读成可编辑草稿**。
 *
 * 结构错误进 `draft.diagnostics`；`present=false` 表示定义上还没有 appearance。
 */
export function createMaterialAppearanceDraft(
  document: unknown, definitionId: string,
): MaterialAppearanceDraft {
  // `PageState.document` 是**字符串**；`readMaterialAppearance` 要的是对象。
  // 这里统一解析一次，两个入口都能传（页面传 state.document，测试可传对象）。
  const parsed = parseDocument(document);
  const read = readMaterialAppearance(parsed, definitionId);
  const base: MaterialAppearanceDraft = {
    definitionId: read.definitionId,
    // R124：用**读取结果的 present**（成员是否存在），
    // 不是 `raw !== null`——`appearance=7` 时 raw 为 null 但成员存在。
    present: read.present,
    version: APPEARANCE_VERSION,
    forms: [],
    extra: {},
    diagnostics: [...read.diagnostics],
    dirty: false,
  };
  if (!read.raw) return base;

  // R123：`raw` 是**原值**（可能是非法结构），这里显式收窄后再投影
  const rawRecord = asRecord(read.raw as unknown) ?? {};
  base.version = text(rawRecord.version) || APPEARANCE_VERSION;
  // 顶层未知字段（`version`/`forms` 之外）
  base.extra = splitExtra(rawRecord, new Set(["version", "forms"]));

  base.forms = asArray(rawRecord.forms).map((one) => {
    const form = asRecord(one) ?? {};
    return {
      formId: text(form.formId),
      extra: splitExtra(form as unknown as Loose, new Set(["formId", "faces"])),
      faces: asArray(form.faces).map((rawFace) => {
        const face = asRecord(rawFace) ?? {};
        const style = asRecord(face.style) ?? {};
        return {
          faceId: text(face.faceId),
          texts: textsOf(style),
          candidate: { ...style },
          diagnostics: [],
          // **face.extra 只取 face 上除 faceId/style 之外的成员**；
          // style 的未知扩展留在 candidate（即 style 里），不提升到 face 顶层。
          extra: splitExtra(face as unknown as Loose, new Set(["faceId", "style"])),
        };
      }),
    };
  });
  return base;
}

function findForm(draft: MaterialAppearanceDraft, formId: string): MaterialFormDraft | null {
  return draft.forms.find((one) => one.formId === formId) ?? null;
}

function findFace(form: MaterialFormDraft, faceId: string): MaterialFaceDraft | null {
  return form.faces.find((one) => one.faceId === faceId) ?? null;
}

/**
 * EC-NEXT-39-2：**改一个牌面**。
 *
 * - `rawPatch` 是作者输入（字段原文）；只合并**解析成功**的字段到候选；
 * - 解析失败的字段**保原值**并把诊断挂到**这个面**上（其他面不受影响）；
 * - `imageAssetId` 传空串表示**删键**；传非空时必须指向库内 PNG/JPEG 声明；
 * - **其他面、未知扩展字段**原样保留。
 */
export function editMaterialFace(
  draft: MaterialAppearanceDraft, formId: string, faceId: string,
  rawPatch: Partial<MaterialFaceTexts>, assets: unknown[],
): { draft: MaterialAppearanceDraft; diagnostics: AppearanceDiagnostic[] } {
  const form = findForm(draft, formId);
  const face = form ? findFace(form, faceId) : null;
  if (!form || !face) {
    const diagnostics: AppearanceDiagnostic[] = [{
      where: `forms[${formId}].faces[${faceId}]`,
      message: `找不到形态/牌面：${formId || "（空）"} / ${faceId || "（空）"}`,
    }];
    return { draft, diagnostics };
  }

  const nextTexts: MaterialFaceTexts = { ...face.texts };
  const diagnostics: AppearanceDiagnostic[] = [];
  const nextCandidate: Loose = { ...face.candidate };
  /** 本轮**涉及**的字段（只替换这些字段的旧诊断）。 */
  const touched = new Set<string>();
  for (const key of Object.keys(rawPatch)) touched.add(`style.${key}`);

  // 逐字段：文本类原样落候选；受约束字段先解析，失败保原值
  if (rawPatch.text !== undefined) {
    nextTexts.text = String(rawPatch.text);
    nextCandidate.text = nextTexts.text;
  }
  if (rawPatch.color !== undefined) {
    nextTexts.color = String(rawPatch.color);
    const trimmed = nextTexts.color.trim();
    if (trimmed === "") delete nextCandidate.color;          // **空 = 不设置**
    else if (styleForm.isHexColor(trimmed)) nextCandidate.color = trimmed;
    else diagnostics.push({ where: "style.color", message: `颜色必须是 #RRGGBB：${trimmed}` });
  }
  if (rawPatch.backgroundColor !== undefined) {
    nextTexts.backgroundColor = String(rawPatch.backgroundColor);
    const trimmed = nextTexts.backgroundColor.trim();
    if (trimmed === "") delete nextCandidate.backgroundColor;  // **空 = 不设置**
    else if (styleForm.isHexColor(trimmed)) nextCandidate.backgroundColor = trimmed;
    else {
      diagnostics.push({
        where: "style.backgroundColor",
        message: `背景色必须是 #RRGGBB：${trimmed}`,
      });
    }
  }
  if (rawPatch.fontSize !== undefined) {
    nextTexts.fontSize = String(rawPatch.fontSize);
    const trimmed = nextTexts.fontSize.trim();
    const value = trimmed === "" ? Number.NaN : Number(trimmed);
    if (trimmed === "") delete nextCandidate.fontSize;          // **空 = 不设置**
    else if (Number.isFinite(value) && value > 0) nextCandidate.fontSize = value;
    else diagnostics.push({ where: "style.fontSize", message: `字号必须是正数：${trimmed}` });
  }
  if (rawPatch.shape !== undefined) {
    nextTexts.shape = String(rawPatch.shape);
    const trimmed = nextTexts.shape.trim();
    if (trimmed === "") delete nextCandidate.shape;             // **空 = 不设置**
    else if ((styleForm.SHAPES as readonly string[]).includes(trimmed)) nextCandidate.shape = trimmed;
    else diagnostics.push({ where: "style.shape", message: `不支持的形状：${trimmed}` });
  }
  if (rawPatch.imageAssetId !== undefined) {
    const wanted = String(rawPatch.imageAssetId).trim();
    nextTexts.imageAssetId = wanted;
    if (wanted === "") {
      delete nextCandidate.imageAssetId;          // **空 = 删键**
    } else {
      const declared = asArray(assets).find(
        (one) => text(asRecord(one)?.assetId) === wanted);
      if (!declared) {
        diagnostics.push({ where: "style.imageAssetId", message: `库里没有这张图片：${wanted}` });
      } else {
        const mediaType = text(asRecord(declared)?.mediaType);
        if (mediaType !== "image/png" && mediaType !== "image/jpeg") {
          diagnostics.push({
            where: "style.imageAssetId",
            message: `图片类型不可显示：${mediaType || "（空）"}`,
          });
        } else {
          nextCandidate.imageAssetId = wanted;
        }
      }
    }
  }

  // APPEARANCE01②：本轮**涉及**的字段用新诊断替换，**未涉及**的保留旧诊断
  const keptDiagnostics = (face.diagnostics ?? []).filter(
    (one) => !touched.has(String(one.where)));
  const nextFace: MaterialFaceDraft = {
    ...face, texts: nextTexts, candidate: nextCandidate,
    diagnostics: [...keptDiagnostics, ...diagnostics],
  };
  const nextForm: MaterialFormDraft = {
    ...form, faces: form.faces.map((one) => (one.faceId === faceId ? nextFace : one)),
  };
  const nextDraft: MaterialAppearanceDraft = {
    ...draft,
    present: true,
    forms: draft.forms.map((one) => (one.formId === formId ? nextForm : one)),
    // APPEARANCE01②：**保留根诊断**——原来这里写 `[]`，改一个字段就把
    // 读取阶段的结构/重复 id 诊断清掉了，于是 build 会放过结构错误。
    diagnostics: draft.diagnostics,
    dirty: true,
  };
  return { draft: nextDraft, diagnostics };
}

/** 加一个形态（id 必须非空、不含空白、定义内唯一）。 */
export function addMaterialForm(
  draft: MaterialAppearanceDraft, formId: string,
): { draft: MaterialAppearanceDraft; diagnostics: AppearanceDiagnostic[] } {
  const id = text(formId).trim();
  if (id === "" || /\s/.test(id)) {
    return { draft, diagnostics: [{ where: "formId", message: "形态 id 必须非空且不含空白" }] };
  }
  if (findForm(draft, id)) {
    return { draft, diagnostics: [{ where: "formId", message: `形态 id 已存在：${id}` }] };
  }
  const next: MaterialAppearanceDraft = {
    ...draft,
    present: true,
    forms: [...draft.forms, { formId: id, faces: [], extra: {} }],
    diagnostics: draft.diagnostics,
    dirty: true,
  };
  return { draft: next, diagnostics: [] };
}

/** 加一个牌面（id 在**该形态内**唯一）。 */
export function addMaterialFace(
  draft: MaterialAppearanceDraft, formId: string, faceId: string,
): { draft: MaterialAppearanceDraft; diagnostics: AppearanceDiagnostic[] } {
  const form = findForm(draft, formId);
  if (!form) {
    return { draft, diagnostics: [{ where: "formId", message: `找不到形态：${formId || "（空）"}` }] };
  }
  const id = text(faceId).trim();
  if (id === "" || /\s/.test(id)) {
    return { draft, diagnostics: [{ where: "faceId", message: "牌面 id 必须非空且不含空白" }] };
  }
  if (findFace(form, id)) {
    return { draft, diagnostics: [{ where: "faceId", message: `该形态内已有牌面：${id}` }] };
  }
  const face: MaterialFaceDraft = {
    faceId: id,
    texts: {
      text: "", color: "", backgroundColor: "", fontSize: "", shape: "", imageAssetId: "",
    },
    candidate: {},
    diagnostics: [],
    extra: {},
  };
  const next: MaterialAppearanceDraft = {
    ...draft,
    present: true,
    forms: draft.forms.map((one) => (one.formId === formId
      ? { ...one, faces: [...one.faces, face] } : one)),
    diagnostics: draft.diagnostics,
    dirty: true,
  };
  return { draft: next, diagnostics: [] };
}

/**
 * EC-NEXT-39-2：**生成候选**（或诊断）。
 *
 * 有任何一个面带未解决诊断 → 返回诊断、**不产出候选**（不静默丢作者输入）。
 */
/** APPEARANCE01⑤：候选里的**已知字段**必须合法（存储中已有的非法值也要拦）。 */
function candidateProblems(candidate: Loose): AppearanceDiagnostic[] {
  const out: AppearanceDiagnostic[] = [];
  if (Object.prototype.hasOwnProperty.call(candidate, "text")
      && typeof candidate.text !== "string") {
    out.push({ where: "style.text", message: "文字必须是字符串" });
  }
  for (const key of ["color", "backgroundColor"] as const) {
    if (!Object.prototype.hasOwnProperty.call(candidate, key)) continue;
    const value = candidate[key];
    if (typeof value !== "string" || !styleForm.isHexColor(value)) {
      out.push({ where: `style.${key}`, message: `${key} 必须是 #RRGGBB` });
    }
  }
  if (Object.prototype.hasOwnProperty.call(candidate, "fontSize")) {
    const value = candidate.fontSize;
    if (typeof value !== "number" || !Number.isFinite(value) || value <= 0) {
      out.push({ where: "style.fontSize", message: "字号必须是正数" });
    }
  }
  if (Object.prototype.hasOwnProperty.call(candidate, "shape")) {
    const value = candidate.shape;
    if (typeof value !== "string"
        || !(styleForm.SHAPES as readonly string[]).includes(value)) {
      out.push({ where: "style.shape", message: "形状必须是 rectangle 或 ellipse" });
    }
  }
  if (Object.prototype.hasOwnProperty.call(candidate, "imageAssetId")) {
    const value = candidate.imageAssetId;
    if (typeof value !== "string" || value.trim() === "") {
      out.push({ where: "style.imageAssetId", message: "图片引用必须是非空字符串" });
    }
  }
  return out;
}

/**
 * R122-1.2：**牌面配置的唯一校验入口**。
 *
 * 页面 readiness（`#compile`/`#run` 前）、`buildMaterialAppearance`、
 * `pageState.applyMaterialAppearance` 都复用它，**不各复制一套**。
 *
 * 检查：版本、结构、形态/牌面标识**类型与作用域唯一**、六项样式类型、
 * 以及（传 `assets` 时）图片引用必须是**已声明的 PNG/JPEG**。
 * **只解释正式字段**；未知扩展不校验、不丢弃。
 */
export function validateMaterialAppearance(
  value: unknown, assets: unknown[] | undefined, where: string,
): AppearanceDiagnostic[] {
  const out: AppearanceDiagnostic[] = [];
  const at = where === "" ? "appearance" : where;
  const record = asRecord(value);
  if (!record) {
    out.push({ where: at, message: `appearance 必须是对象，实际 ${JSON.stringify(value)}` });
    return out;
  }

  const version = record.version;
  if (version !== APPEARANCE_VERSION) {
    out.push({
      where: `${at}.version`,
      message: `版本应为 ${APPEARANCE_VERSION}，实际 ${JSON.stringify(version)}`,
    });
  }

  const formsRaw = record.forms;
  if (!Array.isArray(formsRaw)) {
    out.push({ where: `${at}.forms`, message: `forms 必须是数组，实际 ${JSON.stringify(formsRaw)}` });
    return out;
  }

  const seenForms = new Set<string>();
  for (const [formIndex, formValue] of formsRaw.entries()) {
    const form = asRecord(formValue);
    const formAt = `${at}.forms[${formIndex}]`;
    if (!form) {
      out.push({ where: formAt, message: "形态必须是对象" });
      continue;
    }
    const formId = form.formId;
    if (typeof formId !== "string" || formId === "" || /\s/.test(formId)) {
      out.push({ where: `${formAt}.formId`, message: "形态 id 必须是非空且不含空白的字符串" });
    } else if (seenForms.has(formId)) {
      out.push({ where: `${formAt}.formId`, message: `形态 id 重复：${formId}` });
    } else {
      seenForms.add(formId);
    }

    const facesRaw = form.faces;
    // R124：**`faces` 必须显式数组**——`undefined` 非法（规则 06）；
    // 显式 `[]` 合法。原来允许 undefined，构建时补成 [] 就"成功"了。
    if (!Array.isArray(facesRaw)) {
      out.push({ where: `${formAt}.faces`,
        message: `faces 必须是数组，实际 ${JSON.stringify(facesRaw)}` });
      continue;
    }
    const seenFaces = new Set<string>();
    for (const [faceIndex, faceValue] of asArray(facesRaw).entries()) {
      const face = asRecord(faceValue);
      const faceAt = `${formAt}.faces[${faceIndex}]`;
      if (!face) {
        out.push({ where: faceAt, message: "牌面必须是对象" });
        continue;
      }
      const faceId = face.faceId;
      if (typeof faceId !== "string" || faceId === "" || /\s/.test(faceId)) {
        out.push({ where: `${faceAt}.faceId`, message: "牌面 id 必须是非空且不含空白的字符串" });
      } else if (seenFaces.has(faceId)) {
        out.push({ where: `${faceAt}.faceId`, message: `牌面 id 重复：${faceId}` });
      } else {
        seenFaces.add(faceId);
      }
      const style = asRecord(face.style);
      if (!style) {
        out.push({ where: `${faceAt}.style`, message: "牌面 style 必须是对象" });
        continue;
      }
      for (const problem of candidateProblems(style)) {
        out.push({ where: `${faceAt}.${problem.where}`, message: problem.message });
      }
      // 传了 assets 才核引用（内容齐全属最终提交）
      if (assets !== undefined && typeof style.imageAssetId === "string"
          && style.imageAssetId !== "") {
        const declared = asArray(assets).find(
          (one) => text(asRecord(one)?.assetId) === style.imageAssetId);
        if (!declared) {
          out.push({
            where: `${faceAt}.style.imageAssetId`,
            message: `图片未在工程里声明：${style.imageAssetId}`,
          });
        } else {
          const mediaType = text(asRecord(declared)?.mediaType);
          if (mediaType !== "image/png" && mediaType !== "image/jpeg") {
            out.push({
              where: `${faceAt}.style.imageAssetId`,
              message: `图片类型不可显示：${mediaType || "（空）"}`,
            });
          }
        }
      }
    }
  }
  return out;
}

export function buildMaterialAppearance(
  draft: MaterialAppearanceDraft,
  // R122-2.3：传 assets 时核图片引用是否已声明（PNG/JPEG）
  assets?: unknown[],
): { candidate: Loose | null } | { diagnostics: AppearanceDiagnostic[] } {
  const diagnostics: AppearanceDiagnostic[] = [];

  // R124：**先诊断，再判断无操作**——原来 `candidate:null` 提前返回，
  // 把读取阶段的诊断（如 `appearance=7`）一起绕过了，页面于是"应用成功"。
  // 根诊断非空就不能算无操作。
  // APPEARANCE01③：**根诊断也要阻断**（读取阶段的结构错误、重复 id 等）
  for (const one of draft.diagnostics) {
    diagnostics.push({ where: one.where, message: one.message });
  }
  if (diagnostics.length > 0) return { diagnostics };
  for (const form of draft.forms) {
    for (const face of form.faces) {
      for (const one of face.diagnostics) {
        diagnostics.push({
          where: `forms[${form.formId}].faces[${face.faceId}].${one.where}`,
          message: one.message,
        });
      }
    }
  }
  if (diagnostics.length > 0) return { diagnostics };

  // R122-2.4 + R124：**缺省且未编辑 = 无操作**（在诊断之后判断）
  if (!draft.present && !draft.dirty) return { candidate: null };

  // APPEARANCE01⑤ + R122-1.2：**用统一入口复核最终候选**——
  // 存储里已有的非法值（`fontSize: -1`、`imageAssetId: 7` 等）不能被原样应用。
  const pendingCandidate = (() => {
    const forms = draft.forms.map((form) => ({
      ...form.extra,
      formId: form.formId,
      faces: form.faces.map((face) => ({
        ...face.extra, faceId: face.faceId, style: { ...face.candidate },
      })),
    }));
    return { ...draft.extra, version: APPEARANCE_VERSION, forms };
  })();
  for (const one of validateMaterialAppearance(pendingCandidate, assets, "appearance")) {
    diagnostics.push({ where: one.where, message: one.message });
  }
  if (diagnostics.length > 0) return { diagnostics };

  const forms = draft.forms.map((form) => ({
    ...form.extra,
    formId: form.formId,
    faces: form.faces.map((face) => ({
      ...face.extra,
      faceId: face.faceId,
      style: { ...face.candidate },
    })),
  }));
  // APPEARANCE01④：**不固定改写版本**——原值 9.0.0 不能被悄悄变成 1.0.0；
  // 不是当前契约版本就拒绝，让作者看见问题（新建的合法配置才用当前版本）。
  if (draft.version !== "" && draft.version !== APPEARANCE_VERSION) {
    return { diagnostics: [{
      where: "appearance.version",
      message: `牌面配置版本应为 ${APPEARANCE_VERSION}，实际 ${draft.version}`,
    }] };
  }
  return { candidate: pendingCandidate };
}

/** 一处素材引用。 */
export interface MaterialAssetReference {
  definitionId: string;
  formId: string;
  faceId: string;
  /** R122 第 3 步②：**被引用的素材 id**（消费者要按它做删除门/内容校验）。 */
  assetId: string;
  /** 字段路径，例如 `definitions[d].body.appearance.forms[0].faces[1].style.imageAssetId` */
  path: string;
}

function appearancePath(definitionId: string, formIndex: number, faceIndex: number): string {
  return `definitions[${definitionId}].body.appearance.forms[${formIndex}].faces[${faceIndex}]`;
}

/**
 * EC-NEXT-39-2：**收集全部命名面的素材引用**。
 *
 * 传 `assetId` 时只返回该素材的引用。**扫全部面**，含非当前预览面。
 * 只认 `style.imageAssetId` 这一个正式字段，**不递归猜未知对象**。
 */
export function collectMaterialAssetReferences(
  document: unknown, assetId?: string,
): MaterialAssetReference[] {
  const wanted = assetId === undefined ? null : text(assetId);
  const out: MaterialAssetReference[] = [];
  // R122 第 3 步：**字符串 document 也要能扫**（页面传的是 JSON 文本）
  const doc = parseDocument(document);
  const definitions = doc?.definitions;

  const visit = (definitionId: string, definition: Loose): void => {
    if (text(definition.kind) !== "material") return;
    const appearance = asRecord(asRecord(definition.body)?.appearance);
    if (!appearance) return;
    for (const [formIndex, formValue] of asArray(appearance.forms).entries()) {
      const form = asRecord(formValue);
      const formId = text(form?.formId);
      for (const [faceIndex, faceValue] of asArray(form?.faces).entries()) {
        const style = asRecord(asRecord(faceValue)?.style);
        if (!style || !Object.prototype.hasOwnProperty.call(style, "imageAssetId")) continue;
        const ref = style.imageAssetId;
        if (typeof ref !== "string" || ref === "") continue;
        if (wanted !== null && ref !== wanted) continue;
        out.push({
          definitionId,
          assetId: ref,
          formId,
          faceId: text(asRecord(faceValue)?.faceId),
          path: `${appearancePath(definitionId, formIndex, faceIndex)}.style.imageAssetId`,
        });
      }
    }
  };

  const bag = asRecord(definitions);
  if (bag) {
    for (const [key, value] of Object.entries(bag)) {
      const definition = asRecord(value);
      if (definition) visit(key, definition);
    }
    return out;
  }
  for (const one of asArray(definitions)) {
    const definition = asRecord(one);
    if (definition) visit(text(definition.id), definition);
  }
  return out;
}

/**
 * 页面的短名入口：列出 `document` 里可配置牌面的物料定义 id。
 *
 * 与 `materialAppearance.listMaterialDefinitionIds` 同义；这里再导一次，
 * 免得页面同时依赖两个模块。
 */
export function listMaterialIds(document: unknown): string[] {
  return listMaterialDefinitionIds(document);
}

/**
 * R126 40-4：布局里引用**某定义**的元素（只扫 `binding.appearance`，不做全图引用框架）。
 *
 * 返回 `[{ elementId, formId, faceId }]`，供 39 的删除接口做**具名拒绝**。
 */
function _layoutAppearanceRefs(
  layoutDocument: unknown, definitionId: string,
): { elementId: string; formId: string; faceId: string }[] {
  const doc = (() => {
    try {
      return typeof layoutDocument === "string" ? JSON.parse(layoutDocument) : layoutDocument;
    } catch { return null; }
  })();
  const presentation = asRecord(asRecord(doc)?.presentation);
  const elements = asArray(presentation?.elements);
  const out: { elementId: string; formId: string; faceId: string }[] = [];
  for (const [index, raw] of elements.entries()) {
    const element = asRecord(raw);
    if (!element) continue;
    const binding = asRecord(element.binding);
    if (!binding || !Object.prototype.hasOwnProperty.call(binding, "appearance")) continue;
    const appearance = asRecord(binding.appearance);
    if (!appearance) continue;
    const ref = asRecord(appearance.definitionRef);
    if (text(ref?.id) !== definitionId) continue;
    out.push({
      elementId: text(element.id) || `#${index}`,
      formId: text(appearance.formId),
      faceId: text(appearance.faceId),
    });
  }
  return out;
}

/**
 * R122-4.1：**删除一个形态**（明确动作，不是隐式建立/删除）。
 *
 * 删到 `forms=[]` 是合法的作者结果；`present` 保持（仍存在 appearance 成员），
 * `dirty=true` 让作者看见改动未应用。
 */
export function removeMaterialForm(
  draft: MaterialAppearanceDraft, formId: string,
  // R126 40-4：传布局文档时会**具名拒绝**删除仍被引用的形态（不传则跳过，保持旧调用兼容）
  layoutDocument?: unknown,
): { draft: MaterialAppearanceDraft } | { diagnostics: AppearanceDiagnostic[] } {
  const id = text(formId).trim();
  if (!draft.forms.some((one) => one.formId === id)) {
    return { diagnostics: [{ where: `forms[${id}]`, message: `找不到形态：${id}` }] };
  }
  if (layoutDocument !== undefined) {
    const refs = _layoutAppearanceRefs(layoutDocument, draft.definitionId)
      .filter((one) => one.formId === id);
    if (refs.length > 0) {
      return { diagnostics: [{ where: `forms[${id}]`,
        message: `形态 ${id} 仍被布局使用（${refs
          .map((one) => `${one.elementId}（${one.formId}/${one.faceId}）`).join("、")}）；`
          + "请先在布局里解除牌面引用" }] };
    }
  }
  return {
    draft: {
      ...draft,
      forms: draft.forms.filter((one) => one.formId !== id),
      dirty: true,
    },
  };
}

/**
 * R122-4.1：**删除一个牌面**（明确动作）。
 *
 * 删到 `faces=[]` 是合法的作者结果（如"暂无牌面内容"）。
 */
export function removeMaterialFace(
  draft: MaterialAppearanceDraft, formId: string, faceId: string,
  // R126 40-4：同上，传布局文档时**具名拒绝**删除仍被引用的牌面
  layoutDocument?: unknown,
): { draft: MaterialAppearanceDraft } | { diagnostics: AppearanceDiagnostic[] } {
  const form = text(formId).trim();
  const face = text(faceId).trim();
  const target = draft.forms.find((one) => one.formId === form);
  if (!target) {
    return { diagnostics: [{ where: `forms[${form}]`, message: `找不到形态：${form}` }] };
  }
  if (!target.faces.some((one) => one.faceId === face)) {
    return { diagnostics: [{ where: `forms[${form}].faces[${face}]`,
      message: `找不到牌面：${face}` }] };
  }
  if (layoutDocument !== undefined) {
    const refs = _layoutAppearanceRefs(layoutDocument, draft.definitionId)
      .filter((one) => one.formId === form && one.faceId === face);
    if (refs.length > 0) {
      return { diagnostics: [{ where: `forms[${form}].faces[${face}]`,
        message: `牌面 ${form}/${face} 仍被布局使用（${refs
          .map((one) => one.elementId).join("、")}）；请先在布局里解除牌面引用` }] };
    }
  }
  return {
    draft: {
      ...draft,
      forms: draft.forms.map((one) => (one.formId === form
        ? { ...one, faces: one.faces.filter((x) => x.faceId !== face) }
        : one)),
      dirty: true,
    },
  };
}

/**
 * R127：解析器**已移到 `materialAppearance.ts`**（无回环），这里只做**转导出兼容**。
 *
 * 原实现在本模块里 `find` 首 form/face 并忽略读取诊断，导致重复目标仍返回样式——
 * 那个实现已删除，现在编辑/应用与绘制走**同一条**判定。
 */
export { resolveMaterialAppearance } from "./materialAppearance.ts";

/**
 * R125：**明确清空一个可选样式字段**（删键，不是写成空串）。
 *
 * 可选字段（`color`/`backgroundColor`/`fontSize`/`shape`/`imageAssetId`）删键后
 * 就回到"未设置"；`text` 空串本身是合法文字，不走这个函数。
 */
export function clearMaterialFaceField(
  draft: MaterialAppearanceDraft, formId: string, faceId: string, field: string,
): { draft: MaterialAppearanceDraft } | { diagnostics: AppearanceDiagnostic[] } {
  const form = draft.forms.find((one) => one.formId === text(formId).trim());
  if (!form) {
    return { diagnostics: [{ where: `forms[${text(formId)}]`,
      message: `找不到形态：${text(formId)}` }] };
  }
  const face = form.faces.find((one) => one.faceId === text(faceId).trim());
  if (!face) {
    return { diagnostics: [{ where: `forms[${form.formId}].faces[${text(faceId)}]`,
      message: `找不到牌面：${text(faceId)}` }] };
  }
  const key = text(field).trim();
  if (key === "" || key === "text") {
    return { diagnostics: [{ where: "style", message: "text 不能清空（空串本身是合法文字）" }] };
  }
  const nextCandidate = { ...face.candidate };
  delete nextCandidate[key];
  const nextTexts = { ...face.texts } as unknown as Record<string, unknown>;
  if (Object.prototype.hasOwnProperty.call(nextTexts, key)) nextTexts[key] = "";
  // **只替换这个字段的旧诊断**，其他字段的保留
  const kept = (face.diagnostics ?? []).filter((one) => !String(one.where).endsWith(key));
  return {
    draft: {
      ...draft,
      forms: draft.forms.map((one) => (one.formId === form.formId
        ? { ...one, faces: one.faces.map((x) => (x.faceId === face.faceId
          ? { ...x, candidate: nextCandidate, texts: nextTexts as unknown as MaterialFaceTexts,
            diagnostics: kept }
          : x)) }
        : one)),
      dirty: true,
    },
  };
}

/**
 * R125：**本区结构重建**——把这个定义的牌面配置整体重建为空壳（`forms=[]`），
 * 供"结构坏到没法用列表修"时使用。
 *
 * **只改草稿**：`dirty=true`、可放弃；应用时走 `{...oldBody, appearance}`，
 * **body 其他成员照旧保留**（这是 applyMaterialAppearance 既有语义）。
 */
export function rebuildMaterialAppearanceDraft(
  draft: MaterialAppearanceDraft,
): MaterialAppearanceDraft {
  return {
    ...draft,
    present: true,
    version: APPEARANCE_VERSION,
    forms: [],
    extra: {},
    // 结构重建**本身**清掉结构诊断；字段级诊断随 forms 一起没了
    diagnostics: [],
    dirty: true,
  };
}
