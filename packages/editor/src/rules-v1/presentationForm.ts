/**
 * EC-NEXT-34：**布局（presentation）的纯草稿层**。
 *
 * 分工（EC-LAYOUT-20261124-v1）：
 * `index.html` 布局控件与画布 → **本模块的单份草稿** → 既有 `presentation.ts` 几何操作
 * → `pageState.applyPresentation` → `AuthorSession.setPresentation` → `document.presentation`。
 *
 * 本模块**不含 DOM**：草稿里不保存第二份 presentation，也不拼 HTML。
 * 几何数值一律**先 trim 拒空、再 `Number`、查 finite/integer**，**不用 `parseInt` 截断**
 * （"12abc" 必须拒绝，不能悄悄变成 12）。
 */
import type { Element, Presentation } from "@cardgame/project-model/rules-v1";
import * as presentation from "./presentation.ts";
import * as styleForm from "./presentationStyleForm.ts";
import * as materialAppearance from "./materialAppearance.ts";

/** 诊断（与既有表单诊断同形）。 */
export interface PresentationDiagnostic {
  where: string;
  message: string;
}

/** 元素的几何表单原文（保存作者输入，失败时原样回填）。 */
export interface GeometryTexts {
  x: string;
  y: string;
  width: string;
  height: string;
  zIndex: string;
}

/** 一组已校验的几何。 */
export interface Geometry {
  x: number;
  y: number;
  width: number;
  height: number;
  zIndex: number;
}

/**
 * 布局草稿。
 *
 * - `baseDocument`：草稿基于哪份文档（与 `PageState.document` 比对，防跨文档误应用）；
 * - `presentation`：**唯一**的布局数据（`null` = 尚未创建）；
 * - `dirty`：是否有未应用修改；
 * - `geometryTexts`：当前选中元素的几何**原文**。
 */
export interface PresentationDraft {
  baseDocument: string;
  presentation: Presentation | null;
  selectedElementId: string;
  dirty: boolean;
  diagnostics: PresentationDiagnostic[];
  /** 当前选中元素的**几何原文**（作者输入，失败时原样保留）。 */
  geometryTexts: GeometryTexts | null;
  /** 画布尺寸的**原文**（R111-2）。 */
  canvasTexts: { width: string; height: string } | null;
  /** 当前选中元素的**样式原文**（EC-NEXT-36）。 */
  styleTexts: styleForm.ElementStyleTexts | null;
  /**
   * EC-NEXT-38-1：当前选中元素的**图片引用原文**。
   *
   * **空串 = 没有图片**（对应删掉 `style.imageAssetId` 键）。
   * 这是**原文**：库里暂时没有这张图时也原样保留，**不自动清除**。
   */
  imageTexts: string;
}

/** 新布局默认画布尺寸。 */
export const DEFAULT_CANVAS = { width: 960, height: 640 };

/** 新元素默认几何。 */
export const DEFAULT_ELEMENT = {
  x: 0, y: 0, width: 120, height: 60, zIndex: 0,
};

/** 允许**新建**的元素种类（未知导入种类按占位保留，不在本列表）。 */
export const CREATABLE_KINDS = ["region", "material", "button"] as const;

type Loose = Record<string, unknown>;

function asRecord(value: unknown): Loose | undefined {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Loose)
    : undefined;
}

function asArray(value: unknown): unknown[] {
  return Array.isArray(value) ? value : [];
}

function text(value: unknown): string {
  return typeof value === "string" ? value : "";
}

/**
 * **有限数**解析：trim 拒空 → `Number` → finite。
 *
 * 规则 04：`x`/`y` 允许**有限小数**，宽高为**正有限数**，**只有 `zIndex` 要整数**。
 * **不用 `parseInt`**（`12abc` 必须拒绝而不是变成 12）；
 * 保 `Number` 既定的 `0x10`→16、`1e3`→1000；**不截断、不四舍五入**。
 */
function parseFiniteNumber(
  raw: unknown, where: string,
): { value: number } | { error: PresentationDiagnostic } {
  const rawText = typeof raw === "string" ? raw : String(raw ?? "");
  const trimmed = rawText.trim();
  if (trimmed === "") {
    return { error: { where, message: "不能为空" } };
  }
  const value = Number(trimmed);
  if (!Number.isFinite(value)) {
    return { error: { where, message: `不是有效数字：${JSON.stringify(trimmed)}` } };
  }
  return { value };
}

/** **整数**解析：在有限数之上追加 `Number.isInteger`（只有 zIndex 用）。 */
function parseIntegerField(
  raw: unknown, where: string,
): { value: number } | { error: PresentationDiagnostic } {
  const got = parseFiniteNumber(raw, where);
  if ("error" in got) return got;
  if (!Number.isInteger(got.value)) {
    const rawText = typeof raw === "string" ? raw.trim() : String(raw ?? "").trim();
    return { error: { where, message: `必须是整数：${JSON.stringify(rawText)}` } };
  }
  return got;
}

/** 解析并校验一组几何（x/y 可负，width/height 必须为正）。 */
export function parseGeometryTexts(
  texts: Loose | undefined,
): { geometry: Geometry } | { diagnostics: PresentationDiagnostic[] } {
  // x/y/width/height：**有限数（可为小数）**；zIndex 才是整数
  const x = parseFiniteNumber(texts?.x, "x");
  if ("error" in x) return { diagnostics: [x.error] };
  const y = parseFiniteNumber(texts?.y, "y");
  if ("error" in y) return { diagnostics: [y.error] };
  const width = parseFiniteNumber(texts?.width, "width");
  if ("error" in width) return { diagnostics: [width.error] };
  const height = parseFiniteNumber(texts?.height, "height");
  if ("error" in height) return { diagnostics: [height.error] };
  const zIndex = parseIntegerField(texts?.zIndex, "zIndex");
  if ("error" in zIndex) return { diagnostics: [zIndex.error] };
  if (width.value <= 0) {
    return { diagnostics: [{ where: "width", message: "宽度必须大于 0" }] };
  }
  if (height.value <= 0) {
    return { diagnostics: [{ where: "height", message: "高度必须大于 0" }] };
  }
  return {
    geometry: {
      x: x.value, y: y.value,
      width: width.value, height: height.value,
      zIndex: zIndex.value,
    },
  };
}

/** 解析画布尺寸（两个都必须为正整数）。 */
export function parseCanvasTexts(
  widthText: unknown, heightText: unknown,
): { canvas: { width: number; height: number } }
  | { diagnostics: PresentationDiagnostic[] } {
  const width = parseFiniteNumber(widthText, "canvas.width");
  if ("error" in width) return { diagnostics: [width.error] };
  const height = parseFiniteNumber(heightText, "canvas.height");
  if ("error" in height) return { diagnostics: [height.error] };
  if (width.value <= 0) {
    return { diagnostics: [{ where: "canvas.width", message: "画布宽度必须大于 0" }] };
  }
  if (height.value <= 0) {
    return { diagnostics: [{ where: "canvas.height", message: "画布高度必须大于 0" }] };
  }
  return { canvas: { width: width.value, height: height.value } };
}

type LooseRecord = Record<string, unknown>;

function recordOrUndefined(value: unknown): LooseRecord | undefined {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as LooseRecord)
    : undefined;
}

/**
 * R111-4：**校验一份布局候选**（读入与提交两处复用）。
 *
 * schema 的 `elements` 数组**没有唯一 id 约束**，而 `moveElement` 按 id 匹配**全部**——
 * 重复 id 会让"改一个元素"变成"改所有同名元素"。这里把本片实际要求落成诊断：
 *
 * - `presentation`/`canvas` 必须是对象，`elements` 必须是数组；
 * - 元素 **id 非空且在当前数组内唯一**；
 * - 几何必须是**有限数**（坐标可小数）、宽高 `> 0`、`zIndex` 整数；
 * - **未知 kind 作为字符串占位保留**（不重写、不去重、不自动改 id）；
 * - `canvas` 缺 `width`/`height` 给**定位提醒**（允许作者补齐，其他 canvas 键保留）。
 */
export function validatePresentationCandidate(
  value: unknown,
): PresentationDiagnostic[] {
  const diagnostics: PresentationDiagnostic[] = [];
  const presentation = recordOrUndefined(value);
  if (!presentation) {
    return [{ where: "presentation", message: "布局必须是对象" }];
  }

  const canvas = recordOrUndefined(presentation.canvas);
  if (!canvas) {
    diagnostics.push({ where: "presentation.canvas", message: "布局缺少 canvas 对象" });
  } else {
    for (const key of ["width", "height"] as const) {
      const got = canvas[key];
      if (got === undefined) {
        diagnostics.push({
          where: `presentation.canvas.${key}`,
          message: `画布缺少 ${key}，请补齐`,
        });
      } else if (typeof got !== "number" || !Number.isFinite(got)) {
        diagnostics.push({
          where: `presentation.canvas.${key}`,
          message: `画布 ${key} 必须是有限数`,
        });
      } else if (got <= 0) {
        diagnostics.push({
          where: `presentation.canvas.${key}`,
          message: `画布 ${key} 必须大于 0`,
        });
      }
    }
  }

  const elements = presentation.elements;
  if (!Array.isArray(elements)) {
    diagnostics.push({
      where: "presentation.elements", message: "布局的 elements 必须是数组",
    });
    return diagnostics;
  }

  const seen = new Map<string, number[]>();
  elements.forEach((raw, index) => {
    const element = recordOrUndefined(raw);
    if (!element) {
      diagnostics.push({
        where: `presentation.elements[${index}]`, message: "元素必须是对象",
      });
      return;
    }
    const id = typeof element.id === "string" ? element.id : "";
    if (id === "") {
      diagnostics.push({
        where: `presentation.elements[${index}].id`, message: "元素 id 不能为空",
      });
    } else {
      const list = seen.get(id) ?? [];
      list.push(index);
      seen.set(id, list);
    }
    if (typeof element.kind !== "string") {
      diagnostics.push({
        where: `presentation.elements[${index}].kind`, message: "元素 kind 必须是字符串",
      });
    }
    for (const key of ["x", "y", "width", "height"] as const) {
      const got = element[key];
      if (typeof got !== "number" || !Number.isFinite(got)) {
        diagnostics.push({
          where: `presentation.elements[${index}].${key}`,
          message: `元素 ${key} 必须是有限数`,
        });
      } else if ((key === "width" || key === "height") && got <= 0) {
        diagnostics.push({
          where: `presentation.elements[${index}].${key}`,
          message: `元素 ${key} 必须大于 0`,
        });
      }
    }
    const z = element.zIndex;
    if (typeof z !== "number" || !Number.isInteger(z)) {
      diagnostics.push({
        where: `presentation.elements[${index}].zIndex`, message: "元素 zIndex 必须是整数",
      });
    }
  });

  for (const [id, indices] of seen) {
    if (indices.length > 1) {
      diagnostics.push({
        where: "presentation.elements",
        message: `元素 id 重复：${id}（出现于下标 ${indices.join("、")}）；`
          + "请先修正为唯一 id 再编辑或应用",
      });
    }
  }

  return diagnostics;
}

/**
 * 画布尺寸原文。
 *
 * **缺失就是空串**（作者需要自己填），不从默认值假装"已有"——
 * 空串会让校验给出"不能为空"，作者必须明确补齐。
 */
function canvasTextsOf(value: Presentation | null): { width: string; height: string } | null {
  const canvas = asRecord((value as unknown as Loose)?.canvas);
  if (!canvas) return null;
  return {
    width: canvas.width === undefined ? "" : String(canvas.width),
    height: canvas.height === undefined ? "" : String(canvas.height),
  };
}

/** 元素样式原文与**读入诊断**（缺省取展示默认，**不写回**）。 */
function styleReadOf(element: Element | undefined): {
  texts: styleForm.ElementStyleTexts | null;
  diagnostics: PresentationDiagnostic[];
} {
  if (!element) return { texts: null, diagnostics: [] };
  const read = styleForm.readElementStyle(element);
  return { texts: read.texts, diagnostics: read.diagnostics };
}

/** 元素样式原文（只取原文）。 */
function styleTextsOf(element: Element | undefined): styleForm.ElementStyleTexts | null {
  return styleReadOf(element).texts;
}

/** 元素当前的 `style.imageAssetId`（没有就是空串，**不写默认**）。 */
function imageTextOf(element: Element | undefined): string {
  const style = asRecord(asRecord(element)?.style);
  return text(style?.imageAssetId);
}

function findElement(
  target: Presentation | null, elementId: string,
): Element | undefined {
  return asArray(target?.elements).find(
    (one) => text(asRecord(one)?.id) === elementId,
  ) as Element | undefined;
}

function geometryTextsOf(element: Element | undefined): GeometryTexts | null {
  if (!element) return null;
  return {
    x: String(element.x ?? ""), y: String(element.y ?? ""),
    width: String(element.width ?? ""), height: String(element.height ?? ""),
    zIndex: String(element.zIndex ?? ""),
  };
}

/** 失败时**保原 presentation 与用户原始文本**，只记诊断。 */
function refuse(
  draft: PresentationDraft, diagnostics: PresentationDiagnostic[],
): { draft: PresentationDraft; diagnostics: PresentationDiagnostic[] } {
  return { draft: { ...draft, diagnostics }, diagnostics };
}

/**
 * **只读**创建草稿：从文档文本读 presentation，**不写回**。
 */
export function readPresentationDraft(documentText: unknown): PresentationDraft {
  let doc: Loose | undefined;
  try {
    doc = asRecord(typeof documentText === "string"
      ? JSON.parse(documentText)
      : documentText);
  } catch {
    doc = undefined;
  }
  const raw = asRecord(doc?.presentation);
  const value = raw ? (raw as unknown as Presentation) : null;
  // R111-4：**读入即诊断**——已有非法布局不能被当作"缺省"而点击创建覆盖
  const readDiagnostics = raw ? validatePresentationCandidate(raw) : [];
  const first = findElement(value, text(asRecord(asArray(value?.elements)[0])?.id));
  const baseDocument = typeof documentText === "string"
    ? documentText : JSON.stringify(documentText ?? null);
  return {
    baseDocument,
    presentation: value,
    selectedElementId: first ? first.id : "",
    dirty: false,
    diagnostics: [...readDiagnostics, ...styleReadOf(first).diagnostics],
    geometryTexts: geometryTextsOf(first),
    canvasTexts: canvasTextsOf(value),
    styleTexts: styleReadOf(first).texts,
    imageTexts: imageTextOf(first),
  };
}

/**
 * **明确创建**布局（作者点"创建布局"时才调用）。已存在时不覆盖。
 */
export function createPresentationDraft(
  draft: PresentationDraft, widthText?: unknown, heightText?: unknown,
): { draft: PresentationDraft; diagnostics: PresentationDiagnostic[] } {
  if (draft.presentation) {
    return refuse(draft, [
      { where: "presentation", message: "当前工程已经有布局，不需要再创建" },
    ]);
  }
  const parsed = widthText === undefined && heightText === undefined
    ? { canvas: { ...DEFAULT_CANVAS } }
    : parseCanvasTexts(widthText, heightText);
  if ("diagnostics" in parsed) {
    return refuse(draft, parsed.diagnostics);
  }
  const created = {
    canvas: { width: parsed.canvas.width, height: parsed.canvas.height },
    elements: [],
  } as unknown as Presentation;
  return {
    draft: {
      ...draft,
      presentation: created,
      selectedElementId: "",
      dirty: true,
      diagnostics: [],
      geometryTexts: null,
      styleTexts: null,
      imageTexts: "",
      // R111-2：**创建后画布原文就是刚创建的尺寸**（不是空、也不是从别处反读）
      canvasTexts: {
        width: String(parsed.canvas.width),
        height: String(parsed.canvas.height),
      },
    },
    diagnostics: [],
  };
}

/**
 * 追加**唯一**元素。id trim 后非空且**精确唯一**；kind 仅限可新建集合。
 * **不删除、不改名、不加运行绑定。**
 */
export function addPresentationElement(
  draft: PresentationDraft, spec: { id: unknown; kind: unknown } | undefined,
): { draft: PresentationDraft; diagnostics: PresentationDiagnostic[] } {
  const target = draft.presentation;
  if (!target) {
    return refuse(draft, [
      { where: "presentation", message: "还没有布局，请先创建布局" },
    ]);
  }
  const id = String(spec?.id ?? "").trim();
  if (id === "") {
    return refuse(draft, [{ where: "id", message: "元素 id 不能为空" }]);
  }
  if (findElement(target, id)) {
    return refuse(draft, [{ where: "id", message: `元素 id 已存在：${id}` }]);
  }
  const kind = String(spec?.kind ?? "").trim();
  if (!(CREATABLE_KINDS as readonly string[]).includes(kind)) {
    return refuse(draft, [
      { where: "kind", message: `不能新建这种元素：${kind || "（空）"}` },
    ]);
  }
  const element = {
    id, kind, ...DEFAULT_ELEMENT,
  } as unknown as Element;
  const next = {
    ...(target as unknown as Loose),
    elements: [...asArray(target.elements), element],
  } as unknown as Presentation;
  return {
    draft: {
      ...draft,
      presentation: next,
      selectedElementId: id,
      dirty: true,
      diagnostics: [],
      geometryTexts: geometryTextsOf(element),
      styleTexts: styleTextsOf(element),
      imageTexts: imageTextOf(element),
    },
    diagnostics: [],
  };
}

/**
 * 改一个元素的**整组**几何（一次成型，不逐属性半改）。
 *
 * 复用既有 `moveElement` / `resizeElement` / `setZIndex`；三者缺元素时抛错，
 * 这里捕获后**整体不落地**（不会出现"位置改了但尺寸没改"的中间态）。
 */
export function editPresentationGeometry(
  draft: PresentationDraft, elementId: string, texts: Loose | undefined,
): { draft: PresentationDraft; diagnostics: PresentationDiagnostic[] } {
  const target = draft.presentation;
  if (!target || !findElement(target, elementId)) {
    return refuse(draft, [
      { where: "element", message: `找不到元素：${elementId || "（未选择）"}` },
    ]);
  }
  // R111-4：**唯一身份**先行——重复 id 时绝不"挑第一个"或"改全部"
  const candidateDiagnostics = validatePresentationCandidate(target);
  if (candidateDiagnostics.some((one) => /id 重复/.test(one.message))) {
    return refuse(draft, candidateDiagnostics);
  }
  const parsed = parseGeometryTexts(texts);
  if ("diagnostics" in parsed) {
    return refuse(draft, parsed.diagnostics);
  }
  const g = parsed.geometry;

  try {
    let next = presentation.moveElement(target, elementId, g.x, g.y);
    next = presentation.resizeElement(next, elementId, g.width, g.height);
    next = presentation.setZIndex(next, elementId, g.zIndex);
    return {
      draft: {
        ...draft,
        presentation: next,
        selectedElementId: elementId,
        dirty: true,
        diagnostics: [],
        geometryTexts: geometryTextsOf(findElement(next, elementId)),
      },
      diagnostics: [],
    };
  } catch (error) {
    return refuse(draft, [
      { where: "geometry", message: (error as Error).message ?? String(error) },
    ]);
  }
}

/** 只合并 `canvas` 两属性，其他成员（elements / actorVisibility 等）原样保留。 */
export function editPresentationCanvas(
  draft: PresentationDraft, texts: Loose | undefined,
): { draft: PresentationDraft; diagnostics: PresentationDiagnostic[] } {
  const target = draft.presentation;
  if (!target) {
    return refuse(draft, [
      { where: "presentation", message: "还没有布局，请先创建布局" },
    ]);
  }
  const parsed = parseCanvasTexts(texts?.width, texts?.height);
  if ("diagnostics" in parsed) {
    return refuse(draft, parsed.diagnostics);
  }
  const next = {
    ...(target as unknown as Loose),
    canvas: {
      ...asRecord((target as unknown as Loose).canvas),
      width: parsed.canvas.width,
      height: parsed.canvas.height,
    },
  } as unknown as Presentation;
  return {
    draft: { ...draft, presentation: next, dirty: true, diagnostics: [] },
    diagnostics: [],
  };
}

/**
 * R111-2：**几何原文进入草稿**。
 *
 * 语义（照计划）：
 * 1. **先保存原始文本与 `dirty=true`**——作者一输入就算"有未应用修改"；
 * 2. **再校验**：有效 → 复用 `editPresentationGeometry` 更新唯一 presentation，
 *    并保本次原文；失败 → **保上次有效 presentation 与当前原文**，记录字段诊断。
 *
 * 因此"只填了 x=99 没点应用"时 `dirty` 已是 true → 编译/导出沿既有草稿门拒绝。
 */
export function editPresentationGeometryInput(
  draft: PresentationDraft, elementId: string, texts: Loose | undefined,
): { draft: PresentationDraft; diagnostics: PresentationDiagnostic[] } {
  const rawTexts: GeometryTexts = {
    x: String(texts?.x ?? ""),
    y: String(texts?.y ?? ""),
    width: String(texts?.width ?? ""),
    height: String(texts?.height ?? ""),
    zIndex: String(texts?.zIndex ?? ""),
  };
  // **先记原文与 dirty**，再校验 —— 失败也不回退原文
  const staged: PresentationDraft = {
    ...draft,
    geometryTexts: rawTexts,
    dirty: true,
  };
  if (!staged.presentation || !findElement(staged.presentation, elementId)) {
    return {
      draft: { ...staged, diagnostics: [
        { where: "element", message: `找不到元素：${elementId || "（未选择）"}` },
      ] },
      diagnostics: [{ where: "element", message: `找不到元素：${elementId || "（未选择）"}` }],
    };
  }
  const parsed = parseGeometryTexts(rawTexts as unknown as Loose);
  if ("diagnostics" in parsed) {
    return {
      draft: { ...staged, diagnostics: parsed.diagnostics },
      diagnostics: parsed.diagnostics,
    };
  }
  const applied = editPresentationGeometry(staged, elementId, rawTexts as unknown as Loose);
  if (applied.diagnostics.length > 0) {
    return { draft: { ...staged, diagnostics: applied.diagnostics },
             diagnostics: applied.diagnostics };
  }
  // 有效：presentation 更新，**保留作者原文**（不回填成规范文本）
  return {
    draft: { ...applied.draft, geometryTexts: rawTexts, dirty: true, diagnostics: [] },
    diagnostics: [],
  };
}

/**
 * R111-2：**画布原文进入草稿**（与几何同语义）。
 *
 * 失败时**保上次有效画布尺寸与当前原文**——作者看到的仍是自己输入的错误值，
 * 而不是被悄悄回填成 960。
 */
export function editPresentationCanvasInput(
  draft: PresentationDraft, texts: Loose | undefined,
): { draft: PresentationDraft; diagnostics: PresentationDiagnostic[] } {
  const rawTexts = {
    width: String(texts?.width ?? ""),
    height: String(texts?.height ?? ""),
  };
  const staged: PresentationDraft = { ...draft, canvasTexts: rawTexts, dirty: true };
  if (!staged.presentation) {
    const diagnostics = [{ where: "presentation", message: "还没有布局，请先创建布局" }];
    return { draft: { ...staged, diagnostics }, diagnostics };
  }
  const parsed = parseCanvasTexts(rawTexts.width, rawTexts.height);
  if ("diagnostics" in parsed) {
    return { draft: { ...staged, diagnostics: parsed.diagnostics },
             diagnostics: parsed.diagnostics };
  }
  const applied = editPresentationCanvas(staged, rawTexts);
  if (applied.diagnostics.length > 0) {
    return { draft: { ...staged, diagnostics: applied.diagnostics },
             diagnostics: applied.diagnostics };
  }
  return {
    draft: { ...applied.draft, canvasTexts: rawTexts, dirty: true, diagnostics: [] },
    diagnostics: [],
  };
}

/** 选中元素（**不 trim 已有 id**，按原样匹配）。 */
/**
 * EC-NEXT-36 36-2：**样式原文进入草稿**。
 *
 * 语义与几何/画布输入一致：
 * 1. **先保存原文与 `dirty=true`**；
 * 2. **再解析**：成功 → **只合并目标元素 style 的五属性**
 *    （保 id/kind/几何/binding/其他 style 与**数组位置**）；
 *    失败 → **保上次有效的元素与当前原文**，记字段诊断。
 *
 * 仍要求**唯一 id**：重复 id 时不挑第一个、不改全部。
 */
export function editPresentationStyleInput(
  draft: PresentationDraft, elementId: string, form: unknown,
): { draft: PresentationDraft; diagnostics: PresentationDiagnostic[] } {
  const raw = (form ?? {}) as Record<string, unknown>;
  const rawTexts: styleForm.ElementStyleTexts = {
    text: String(raw.text ?? ""),
    color: String(raw.color ?? ""),
    backgroundColor: String(raw.backgroundColor ?? ""),
    fontSize: String(raw.fontSize ?? ""),
    shape: String(raw.shape ?? ""),
  };
  const target = draft.presentation;
  const element = findElement(target, elementId);
  if (!target || !element) {
    const diagnostics = [{
      where: "element", message: `找不到元素：${elementId || "（未选择）"}`,
    }];
    return { draft: { ...draft, styleTexts: rawTexts, dirty: true,
                      diagnostics }, diagnostics };
  }
  const duplicated = validatePresentationCandidate(target)
    .some((one) => /id 重复/.test(one.message));
  if (duplicated) {
    const diagnostics = [{ where: "presentation.elements",
      message: "元素 id 重复，无法确定要改哪一个；请先修正为唯一 id" }];
    return { draft: { ...draft, styleTexts: rawTexts, dirty: true,
                      diagnostics }, diagnostics };
  }

  const parsed = styleForm.parseElementStyleForm(rawTexts);
  if ("diagnostics" in parsed) {
    // **保上次有效元素与当前原文**
    return {
      draft: { ...draft, styleTexts: rawTexts, dirty: true,
               diagnostics: parsed.diagnostics },
      diagnostics: parsed.diagnostics,
    };
  }

  const elements = asArray(target.elements).map((one) => {
    const record = asRecord(one);
    if (text(record?.id) !== elementId) return one;
    return styleForm.mergeElementStyle(one as Element, parsed.values);
  });
  const next = { ...(target as unknown as Loose), elements } as unknown as Presentation;
  return {
    draft: {
      ...draft,
      presentation: next,
      styleTexts: rawTexts,
      dirty: true,
      diagnostics: [],
    },
    diagnostics: [],
  };
}

/**
 * R113-1：**当前草稿的原文是否都合法**（只读，不改任何东西）。
 *
 * 复用现有解析器；**没有选中元素时不凭空要求几何/样式**（只编辑空画布合法）。
 */
/**
 * R114-1：**最终提交前**遍历**全部元素**的样式，给带 `elementId` 的诊断。
 *
 * 与 `validatePresentationDraftInputs` 分开：这一支**不灌进当前选择门**，
 * 否则作者会因为"另一个未选元素有错误"而选不到那个元素去修。
 */
/**
 * EC-NEXT-38-1：**最终提交前**核对元素的图片引用。
 *
 * 对每个带 `style.imageAssetId` 的元素：
 * - 必须指向 `assets` 里存在的声明；
 * - 该声明的 `packagePath` 必须**在内容库里有字节**；
 * - 声明的 `mediaType` 必须是 PNG/JPEG。
 *
 * **只用于最终提交**，不灌进当前选择门（作者要能选中缺图的元素去修）。
 */
export function validatePresentationImageRefs(
  presentation: unknown, assets: unknown[], contents: unknown,
): PresentationDiagnostic[] {
  const diagnostics: PresentationDiagnostic[] = [];
  const record = asRecord(presentation);
  if (!record) return diagnostics;
  const bag = asRecord(contents) ?? {};
  const declared = new Map<string, Loose>();
  for (const one of asArray(assets)) {
    const asset = asRecord(one);
    const assetId = text(asset?.assetId);
    if (assetId !== "") declared.set(assetId, asset as Loose);
  }
  for (const one of asArray(record.elements)) {
    const element = asRecord(one);
    const style = asRecord(element?.style);
    const elementIdForType = text(element?.id);
    // IMAGE01 步骤二：**先判有无键与类型**——`text()` 会把数字变成空串，
    // 从而把 `imageAssetId: 7` 静默当成"没有图片"放过去。
    if (style && Object.prototype.hasOwnProperty.call(style, "imageAssetId")) {
      if (typeof style.imageAssetId !== "string") {
        diagnostics.push({
          where: `elements[${elementIdForType}].style.imageAssetId`,
          message: `图片引用必须是字符串：${JSON.stringify(style.imageAssetId)}`,
        });
        continue;
      }
    }
    const ref = text(style?.imageAssetId);
    if (ref === "") continue;
    const elementId = text(element?.id);
    const asset = declared.get(ref);
    if (!asset) {
      diagnostics.push({
        where: `elements[${elementId}].style.imageAssetId`,
        message: `引用了不存在的图片：${ref}`,
      });
      continue;
    }
    const mediaType = text(asset.mediaType);
    if (mediaType !== "image/png" && mediaType !== "image/jpeg") {
      diagnostics.push({
        where: `elements[${elementId}].style.imageAssetId`,
        message: `图片类型不可显示：${mediaType || "（空）"}`,
      });
    }
    const packagePath = text(asset.packagePath);
    if (!bag[packagePath]) {
      diagnostics.push({
        where: `elements[${elementId}].style.imageAssetId`,
        message: `图片内容缺失：${ref}（${packagePath}）`,
      });
    }
  }
  return diagnostics;
}

export function validatePresentationStyles(
  presentation: unknown,
): PresentationDiagnostic[] {
  const record = asRecord(presentation);
  if (!record) return [];
  const diagnostics: PresentationDiagnostic[] = [];
  for (const one of asArray(record.elements)) {
    const element = asRecord(one);
    if (!element) continue;
    const elementId = text(element.id);
    for (const found of styleForm.readElementStyle(one).diagnostics) {
      diagnostics.push({
        where: `elements[${elementId}].${found.where}`,
        message: found.message,
      });
    }
  }
  return diagnostics;
}

export function validatePresentationDraftInputs(
  draft: PresentationDraft | null,
  // R118-3：**可选**资产上下文。不传时退化为"只查原文与候选一致"（旧调用兼容）。
  assets?: unknown[],
): PresentationDiagnostic[] {
  if (!draft) return [];
  const diagnostics: PresentationDiagnostic[] = [];
  if (draft.presentation) {
    diagnostics.push(...validatePresentationCandidate(draft.presentation));
  }
  if (draft.canvasTexts) {
    const canvas = parseCanvasTexts(
      draft.canvasTexts.width, draft.canvasTexts.height);
    if ("diagnostics" in canvas) diagnostics.push(...canvas.diagnostics);
  }
  if (draft.selectedElementId !== "" && draft.geometryTexts) {
    const geometry = parseGeometryTexts(draft.geometryTexts as unknown as Loose);
    if ("diagnostics" in geometry) diagnostics.push(...geometry.diagnostics);
  }
  // R118-3：**存储值类型**也要在共同输入门暴露——`imageTexts` 来自 `text()`，
  // 而 `text(7)` 是空串，所以"存了 7"在原文层看不见，会一直等到最终提交才拒。
  if (draft.selectedElementId !== "") {
    const storedElement = findElement(draft.presentation, draft.selectedElementId);
    const storedStyle = asRecord(asRecord(storedElement)?.style);
    if (storedStyle
        && Object.prototype.hasOwnProperty.call(storedStyle, "imageAssetId")
        && typeof storedStyle.imageAssetId !== "string") {
      diagnostics.push({
        where: "imageAssetId",
        message: `图片引用必须是字符串：${JSON.stringify(storedStyle.imageAssetId)}`,
      });
    }
  }
  // R118-3：**图片原文进共同校验**——否则几何/画布按钮会清掉图片诊断，
  // 最终应用还会悄悄丢作者的选择。
  if (draft.selectedElementId !== "" && draft.imageTexts !== "") {
    const current = findElement(draft.presentation, draft.selectedElementId);
    const stored = imageTextOf(current);
    // (a) 原文与候选存储值必须一致：不一致就是"还没落地的原文"，属未解决输入。
    if (stored !== draft.imageTexts) {
      diagnostics.push({
        where: "imageAssetId",
        message: `图片引用尚未落到候选：原文 ${draft.imageTexts}，候选 ${stored || "（没有）"}`,
      });
    }
    // (b) 传了 assets 就**必须指向支持的 PNG/JPEG 声明**（R118-3 的实质要求）
    if (assets !== undefined) {
      const declared = asArray(assets).find(
        (one) => text(asRecord(one)?.assetId) === draft.imageTexts);
      if (!declared) {
        diagnostics.push({
          where: "imageAssetId",
          message: `图片引用指向未声明的资产：${draft.imageTexts}`,
        });
      } else {
        const mediaType = text(asRecord(declared)?.mediaType);
        if (mediaType !== "image/png" && mediaType !== "image/jpeg") {
          diagnostics.push({
            where: "imageAssetId",
            message: `图片类型不可显示：${mediaType || "（空）"}`,
          });
        }
      }
    }
  }
  if (draft.selectedElementId !== "" && draft.styleTexts) {
    const style = styleForm.parseElementStyleForm(draft.styleTexts);
    if ("diagnostics" in style) diagnostics.push(...style.diagnostics);
    // R114-1：**stored style 的类型错误**不能因显示层 String 转换消失
    const stored = findElement(draft.presentation, draft.selectedElementId);
    if (stored) {
      diagnostics.push(...styleReadOf(stored).diagnostics);
    }
  }
  return diagnostics;
}

/**
 * EC-NEXT-38-1：**编辑元素的图片引用**。
 *
 * - `assetId` **非空时必须指向库内存在且是 PNG/JPEG 的条目**；
 * - **空串表示删除** `style.imageAssetId` 键（不留空字段）；
 * - 要求**唯一元素 id**（重复时一个都不改）；
 * - 成功**只改这一个键**，保其他 style/几何/绑定与**数组位置**，并设 `dirty`；
 * - 失败**保原文与候选**；**已有缺内容引用不会被自动清除**。
 */
export function editPresentationImageInput(
  draft: PresentationDraft, elementId: string, assetId: string,
  assets: unknown[],
): { draft: PresentationDraft; diagnostics: PresentationDiagnostic[] } {
  const trimmed = text(assetId).trim();
  const target = draft.presentation;
  const element = findElement(target, elementId);
  if (!target || !element) {
    const diagnostics = [{ where: "element",
      message: `找不到元素：${elementId || "（未选择）"}` }];
    return { draft: { ...draft, imageTexts: trimmed, dirty: true, diagnostics },
             diagnostics };
  }
  const duplicated = validatePresentationCandidate(target)
    .some((one) => /id 重复/.test(one.message));
  if (duplicated) {
    const diagnostics = [{ where: "presentation.elements",
      message: "元素 id 重复，无法确定要改哪一个；请先修正为唯一 id" }];
    return { draft: { ...draft, imageTexts: trimmed, dirty: true, diagnostics },
             diagnostics };
  }

  if (trimmed !== "") {
    const hit = asArray(assets).find(
      (one) => text(asRecord(one)?.assetId) === trimmed);
    if (!hit) {
      const diagnostics = [{ where: "imageAssetId",
        message: `库里没有这张图片：${trimmed}` }];
      return { draft: { ...draft, imageTexts: trimmed, dirty: true, diagnostics },
               diagnostics };
    }
    const mediaType = text(asRecord(hit)?.mediaType);
    if (mediaType !== "image/png" && mediaType !== "image/jpeg") {
      const diagnostics = [{ where: "imageAssetId",
        message: `不是可显示的图片类型：${mediaType || "（空）"}` }];
      return { draft: { ...draft, imageTexts: trimmed, dirty: true, diagnostics },
               diagnostics };
    }
  }

  const elements = asArray(target.elements).map((one) => {
    const record = asRecord(one);
    if (text(record?.id) !== elementId) return one;
    const style = { ...(asRecord(record?.style) ?? {}) };
    if (trimmed === "") {
      delete style.imageAssetId;                 // **空 = 删键**
    } else {
      style.imageAssetId = trimmed;
    }
    return { ...(record as Loose), style };
  });
  const next = { ...(target as unknown as Loose), elements } as unknown as Presentation;
  return {
    draft: {
      ...draft,
      presentation: next,
      imageTexts: trimmed,
      dirty: true,
      diagnostics: [],
    },
    diagnostics: [],
  };
}

export function selectPresentationElement(
  draft: PresentationDraft, elementId: string,
): PresentationDraft {
  const element = findElement(draft.presentation, elementId);
  const styleRead = styleReadOf(element);
  // R114-1：选中时同样采用该元素的样式诊断；**不设 dirty**（不是作者编辑）
  const geometryErrors = geometryTextsOf(element)
    ? (() => {
      const parsed = parseGeometryTexts(
        geometryTextsOf(element) as unknown as Loose);
      return "diagnostics" in parsed ? parsed.diagnostics : [];
    })()
    : [];
  return {
    ...draft,
    selectedElementId: element ? elementId : "",
    geometryTexts: geometryTextsOf(element),
    styleTexts: styleRead.texts,
    imageTexts: imageTextOf(element),
    diagnostics: [...geometryErrors, ...styleRead.diagnostics],
  };
}

/**
 * 40-1 已发布的布局引用：`Element.binding.appearance`。
 *
 * `{ definitionRef: { kind: "material", id }, formId, faceId }`
 */
export interface MaterialAppearanceReference {
  definitionRef: { kind: "material"; id: string };
  formId: string;
  faceId: string;
}

/**
 * 40-2：**只合并/删除 `binding.appearance`**。
 *
 * 传 `reference = null` 表示**解除引用**（删掉 `binding.appearance`，其余 binding 成员保留，
 * 元素原直接 style **原样留着**，解除后自然恢复生效——这就是"明确解除后恢复原style"）。
 *
 * 校验：① 元素**精确命中一个**；② `material` 定义存在；③ form/face 存在。
 * 任一失败 → **返原草稿**（原文/候选都不动），只给诊断。
 */
export function editMaterialAppearanceBinding(
  draft: PresentationDraft,
  elementId: string,
  reference: MaterialAppearanceReference | null,
  document: unknown,
): { draft: PresentationDraft; diagnostics: PresentationDiagnostic[] } {
  const target = draft.presentation;
  if (!target) {
    return { draft, diagnostics: [{ where: "presentation",
      message: "还没有布局，无法设置牌面引用" }] };
  }
  // ① R126：**先以原数组定位唯一下标**——不再把所有条目 map 成 `{}`，
  // 否则修改 e1 时非对象条目（如 `7`）会被静默改写成 `{}`。
  const rawElements = asArray(target.elements);
  const wanted = text(elementId);
  const hitIndexes: number[] = [];
  for (let i = 0; i < rawElements.length; i += 1) {
    const record = asRecord(rawElements[i]);
    if (record && text(record.id) === wanted) hitIndexes.push(i);
  }
  if (wanted === "" || hitIndexes.length === 0) {
    return { draft, diagnostics: [{ where: `elements[${wanted}]`,
      message: `找不到布局元素：${wanted || "（空）"}` }] };
  }
  if (hitIndexes.length > 1) {
    return { draft, diagnostics: [{ where: `elements[${wanted}].id`,
      message: `元素 id 重复 ${hitIndexes.length} 处，无法确定要改哪一个` }] };
  }
  const targetIndex = hitIndexes[0]!;
  const targetRaw = rawElements[targetIndex];
  const targetElement = asRecord(targetRaw);
  if (!targetElement) {
    return { draft, diagnostics: [{ where: `elements[${targetIndex}]`,
      message: "目标元素不是对象，无法设置牌面引用" }] };
  }
  // ③ R126：原 `binding` **存在但非对象**时**定位拒绝**，不当缺省后覆盖
  const hasBindingMember = Object.prototype.hasOwnProperty.call(targetElement, "binding");
  const rawBinding = (targetElement as Loose).binding;
  if (hasBindingMember && asRecord(rawBinding) === undefined) {
    return { draft, diagnostics: [{ where: `elements[${wanted}].binding`,
      message: `binding 必须是对象，实际 ${JSON.stringify(rawBinding)}` }] };
  }
  // 解除引用时：只有当存在**可解释的** appearance 才动；否则算无变化
  if (reference === null) {
    const bindingRecord = asRecord(rawBinding);
    if (!bindingRecord
        || !Object.prototype.hasOwnProperty.call(bindingRecord, "appearance")) {
      return { draft, diagnostics: [] };
    }
  }

  // ②③ 引用目标必须精确存在
  if (reference !== null) {
    const problem = checkReference(reference, document);
    if (problem) return { draft, diagnostics: [problem] };
  }

  // R126：**只替换目标下标**，其他条目（含非对象条目）**原样返回**
  const nextElements = rawElements.map((raw, index) => {
    if (index !== targetIndex) return raw;
    const element = targetElement;
    const binding = asRecord(element.binding) ?? {};
    const nextBinding = { ...binding };
    if (reference === null) {
      // **只删这一个成员**，其他 binding 成员保留
      delete nextBinding.appearance;
    } else {
      nextBinding.appearance = {
        definitionRef: { kind: "material", id: reference.definitionRef.id },
        formId: reference.formId,
        faceId: reference.faceId,
      };
    }
    const nextElement: Loose = { ...element };
    if (Object.keys(nextBinding).length === 0) delete nextElement.binding;
    else nextElement.binding = nextBinding;
    return nextElement;
  });

  return {
    draft: {
      ...draft,
      presentation: { ...(target as unknown as Loose),
        elements: nextElements } as unknown as Presentation,
      dirty: true,
    },
    diagnostics: [],
  };
}

/** 40-2：引用目标必须存在且是 material 的那一个 form/face。 */
function checkReference(
  reference: MaterialAppearanceReference, document: unknown,
): PresentationDiagnostic | null {
  // R127：**委托同一解析**（不再自己 `find` 首项），取首诊断。
  const out = materialAppearance.resolveMaterialAppearance(document, reference);
  if ("style" in out) return null;
  const first = out.diagnostics[0];
  return { where: first ? first.where : "binding.appearance",
    message: first ? first.message : "牌面引用失效" };
}

/**
 * 40-2：**校验全部引用**（`applyPresentation` 与页面 readiness 共用）。
 *
 * 扫每个元素的 `binding.appearance`，逐条用 `checkReference` 核目标是否存在。
 * **不修改任何东西**——只报诊断；失效引用**保留原引用**（不自动回落其他面）。
 */
/** R129：**只校验布局元素的牌面引用**（不含显示条件）。 */
export function validatePresentationReferences(
  presentation: unknown, document: unknown,
): PresentationDiagnostic[] {
  const record = asRecord(presentation);
  const out: PresentationDiagnostic[] = [];
  for (const [index, raw] of asArray(record?.elements).entries()) {
    const element = asRecord(raw) ?? {};
    const binding = asRecord(element.binding);
    if (!binding || !Object.prototype.hasOwnProperty.call(binding, "appearance")) continue;
    const rawAppearance = (binding as Loose).appearance;
    // R126：**显式 null 非法**——不能当作"未配置"放过去
    if (rawAppearance === null) {
      out.push({ where: `elements[${index}].binding.appearance`,
        message: "binding.appearance 不能是 null（未配置请删掉该成员）" });
      continue;
    }
    const appearance = asRecord(rawAppearance);
    if (!appearance) {
      out.push({ where: `elements[${index}].binding.appearance`,
        message: `binding.appearance 必须是对象，实际 ${JSON.stringify(rawAppearance)}` });
      continue;
    }
    const problem = checkReference(appearance as unknown as MaterialAppearanceReference, document);
    if (problem) {
      out.push({ where: `elements[${text(element.id) || index}].${problem.where}`,
        message: problem.message });
    }
  }
  return out;
}

/** R129：**只校验已配置的显示条件**（不含牌面引用）。 */
export function validateActorVisibilityEntries(
  presentation: unknown,
): PresentationDiagnostic[] {
  const record = asRecord(presentation);
  const out: PresentationDiagnostic[] = [];
  const seenTargets = new Set<string>();
  // R130：**「存在但非数组」要单独定位**——原来 `asArray` 把它静默当成空，
  // 于是 `actorVisibility: {...}` 这种结构错一路放过（完整容器也能导入）。
  const rawEntries = record?.actorVisibility;
  if (rawEntries !== undefined && !Array.isArray(rawEntries)) {
    out.push({ where: "actorVisibility",
      message: `actorVisibility 必须是数组，实际 ${JSON.stringify(rawEntries)}` });
  }
  for (const [index, raw] of (Array.isArray(rawEntries) ? rawEntries : []).entries()) {
    const entry = asRecord(raw);
    if (!entry) {
      out.push({ where: `actorVisibility[${index}]`, message: "显示条件必须是对象" });
      continue;
    }
    const elementId = text(entry.elementId);
    if (elementId === "") {
      out.push({ where: `actorVisibility[${index}].elementId`,
        message: "显示条件必须指明 elementId" });
      continue;
    }
    if (seenTargets.has(elementId)) {
      // 42-1：条目须唯一；**不自动去重**，只定位
      out.push({ where: `actorVisibility[${index}]`,
        message: `元素 ${elementId} 的显示条件重复，无法确定以哪条为准（原值保留）` });
      continue;
    }
    seenTargets.add(elementId);
    const actors = entry.actors;
    if (!Array.isArray(actors)) {
      out.push({ where: `actorVisibility[${index}].actors`,
        message: `actors 必须是字符串数组，实际 ${JSON.stringify(actors)}` });
      continue;
    }
    const seen = new Set<string>();
    for (const [at, one] of actors.entries()) {
      if (typeof one !== "string" || String(one).trim() === "") {
        out.push({ where: `actorVisibility[${index}].actors[${at}]`,
          message: `行动者标识必须是非空字符串，实际 ${JSON.stringify(one)}` });
        continue;
      }
      if (seen.has(one)) {
        out.push({ where: `actorVisibility[${index}].actors[${at}]`,
          message: `行动者标识重复：${one}` });
      }
      seen.add(one);
    }
  }
  return out;
}

/**
 * 两者并集（**既有调用方保持不变**）。
 *
 * R129 起内部拆成 `validatePresentationReferences` 与 `validateActorVisibilityEntries`；
 * 需要只校其一时直接调对应入口。`applyPresentation` / `applyMaterialAppearance`
 * 仍用这个并集入口。
 */
export function validatePresentationBindings(
  presentation: unknown, document: unknown,
): PresentationDiagnostic[] {
  return [
    ...validatePresentationReferences(presentation, document),
    ...validateActorVisibilityEntries(presentation),
  ];
}

// ===================== R127 42：行动者显示条件（作者配置） =====================

export interface ActorVisibilityRead {
  /** 该元素**是否有**一条 actorVisibility 条目。无条目 = 不按行动者过滤。 */
  present: boolean;
  /** 原样的 actors 数组（可能存在重复/非字符串，**不自动清理**）。 */
  rawActors: unknown;   // R133：**可能是任意值**（含非数组），由调用方先判数组
  diagnostics: PresentationDiagnostic[];
}

/**
 * R127 42-2：读一个元素的显示条件。
 *
 * **无条目** → `present=false`（不按行动者过滤，照常显示）；
 * **有条目但 `actors=[]`** → `present=true` 且 `rawActors=[]`（不匹配任何行动者）。
 */
export function readActorVisibility(
  draft: PresentationDraft, elementId: string,
): ActorVisibilityRead {
  const empty: ActorVisibilityRead = { present: false, rawActors: [], diagnostics: [] };
  const presentation = draft.presentation;
  if (!presentation) {
    return { ...empty, diagnostics: [{ where: "presentation",
      message: "还没有布局" }] };
  }
  const id = text(elementId);
  const elements = asArray((presentation as unknown as Loose).elements);
  const hits = elements.filter((one) => text((asRecord(one) ?? {}).id) === id);
  if (id === "" || hits.length === 0) {
    return { ...empty, diagnostics: [{ where: `elements[${id}]`,
      message: `找不到布局元素：${id || "（空）"}` }] };
  }
  if (hits.length > 1) {
    return { ...empty, diagnostics: [{ where: `elements[${id}].id`,
      message: `元素 id 重复 ${hits.length} 处，无法确定要改哪一个` }] };
  }
  // 条目也须**唯一**；重复说明导入有问题 → 报诊断、**不去重**、不当已配置
  const av = asArray((presentation as unknown as Loose).actorVisibility);
  const entries = av.map((one) => asRecord(one)).filter((one) => one !== null) as Loose[];
  const mine = entries.filter((one) => text(one.elementId) === id);
  if (mine.length > 1) {
    return { ...empty, diagnostics: [{ where: `actorVisibility[${id}]`,
      message: `该元素的显示条件有 ${mine.length} 条，无法确定以哪条为准（原值保留，请先修导入）` }] };
  }
  if (mine.length === 0) return empty;
  const raw = mine[0]!.actors;
  if (!Array.isArray(raw)) {
    // R133：非数组也**原样返回**——调用方要能拿到原值（例如 `{legacy:'A'}`）
    return { present: true, rawActors: raw, diagnostics: [{ where: `actorVisibility[${id}].actors`,
      message: `actors 必须是字符串数组，实际 ${JSON.stringify(raw)}` }] };
  }
  // R128 VISIBILITY01：**保原数组并逐项定位**。
  // 原来这里 `filter` 掉非字符串、且对重复项不报诊断——那是"自动清理"，
  // 违反 42-1「导入错误原值保留，不自动去重」。
  const diagnostics: PresentationDiagnostic[] = [];
  const seen = new Set<string>();
  for (const [index, one] of raw.entries()) {
    if (typeof one !== "string" || one.trim() === "") {
      diagnostics.push({ where: `actorVisibility[${id}].actors[${index}]`,
        message: `行动者标识必须是非空字符串，实际 ${JSON.stringify(one)}` });
      continue;
    }
    if (seen.has(one)) {
      diagnostics.push({ where: `actorVisibility[${id}].actors[${index}]`,
        message: `行动者标识重复：${one}` });
    }
    seen.add(one);
  }
  return { present: true,
    // R133：**原样返回**（含非法项，且类型是 unknown——不假装是 string[]）
    rawActors: raw,
    diagnostics };
}

/**
 * R127 42-2：**编辑**一个元素的显示条件。`actors === null` 表示**明确解除**（删该条目）。
 *
 * 校验：目标元素**唯一**、条目**唯一**、`actors` 每项**非空字符串且无重复**。
 * 失败**返原草稿**。成功时**只替换目标条目**（保其他条目、保未知成员、**不自动去重**）。
 */
export function editActorVisibility(
  draft: PresentationDraft, elementId: string, actors: string[] | null,
): { draft: PresentationDraft; diagnostics: PresentationDiagnostic[] } {
  const presentation = draft.presentation;
  if (!presentation) {
    return { draft, diagnostics: [{ where: "presentation",
      message: "还没有布局，请先创建布局" }] };
  }
  const id = text(elementId);
  if (id === "") {
    return { draft, diagnostics: [{ where: "actorVisibility",
      message: "要设置显示条件，得先指明元素" }] };
  }
  // **目标元素必须存在**（给不存在的元素设显示条件是无意义的）
  const elements = asArray((presentation as unknown as Loose).elements);
  const elementIds = elements.map((one) => text((asRecord(one) ?? {}).id));
  if (!elementIds.includes(id)) {
    return { draft, diagnostics: [{ where: `actorVisibility[${id}]`,
      message: `布局里没有元素 ${id}，无法设置显示条件` }] };
  }
  // **元素 id 必须唯一**（重复时无法确定作用于哪个元素）
  if (elementIds.filter((one) => one === id).length > 1) {
    return { draft, diagnostics: [{ where: `elements[${id}]`,
      message: `元素 id 重复 ${elementIds.filter((one) => one === id).length} 处，`
        + "无法确定要设哪个元素的显示条件" }] };
  }
  const loose = presentation as unknown as Loose;
  const rawEntries = loose.actorVisibility;
  // **结构错单独定位**（不要静默当空）
  if (rawEntries !== undefined && !Array.isArray(rawEntries)) {
    return { draft, diagnostics: [{ where: "actorVisibility",
      message: `actorVisibility 必须是数组，实际 ${JSON.stringify(rawEntries)}` }] };
  }
  const av = Array.isArray(rawEntries) ? rawEntries : [];
  // R130：**先独立核身份唯一**——这一步只看"有几条属于本元素"，
  // **不看旧条目的 actors 内容**。原来无条件用旧值诊断拒绝，会让作者
  // 永远修不好一条本来就坏的条件（旧错被当成新输入的拒绝理由）。
  const hits = av.filter((one) => text((asRecord(one) ?? {}).elementId) === id);
  if (hits.length > 1) {
    return { draft, diagnostics: [{ where: `actorVisibility[${id}]`,
      message: `元素 ${id} 的显示条件有 ${hits.length} 条，无法确定改哪一条（请先修掉重复）` }] };
  }
  const firstEntry = hits.length === 1 ? asRecord(hits[0]!) : null;
  // R133：**原样返回 actors**（可能是 `{legacy:'A'}` 这种非数组）。
  // 原来强转成 `[]`，读取消费者只看 rawActors 就以为"没有条件"——原值丢了。
  const read = { present: hits.length === 1,
    rawActors: firstEntry ? firstEntry.actors : undefined };

  if (actors === null) {
    // **明确解除**：只删本元素那条，其他条目（含未知成员）**原样保留**
    if (!read.present) return { draft, diagnostics: [] };   // 本来就没有 → 无变化
    const next = av.filter((one) => text((asRecord(one) ?? {}).elementId) !== id);
    const nextPresentation: Loose = { ...loose };
    if (next.length === 0) delete nextPresentation.actorVisibility;
    else nextPresentation.actorVisibility = next;
    // R131：**内容真没变就不标 dirty**——否则"放弃本区恢复原值"之后 dirty 仍为真，
    // 草稿门继续拦住导出/换包，作者放弃完还是走不了。
    const changed = JSON.stringify(nextPresentation) !== JSON.stringify(loose);
    return { draft: { ...draft,
      presentation: nextPresentation as unknown as Presentation,
      dirty: changed ? true : Boolean(draft.dirty) },
      diagnostics: [] };
  }

  // 校验 actors：非空字符串、无重复
  if (!Array.isArray(actors)) {
    return { draft, diagnostics: [{ where: `actorVisibility[${id}].actors`,
      message: "actors 必须是数组" }] };
  }
  const cleaned: string[] = [];
  const seen = new Set<string>();
  for (const [index, one] of actors.entries()) {
    if (typeof one !== "string" || one.trim() === "") {
      return { draft, diagnostics: [{ where: `actorVisibility[${id}].actors[${index}]`,
        message: `行动者标识必须是非空字符串，实际 ${JSON.stringify(one)}` }] };
    }
    if (seen.has(one)) {
      return { draft, diagnostics: [{ where: `actorVisibility[${id}].actors[${index}]`,
        message: `行动者标识重复：${one}` }] };
    }
    seen.add(one);
    cleaned.push(one);
  }

  // **只替换目标条目**：保原顺序、其他条目原样、不 filter 去重
  const idx = av.findIndex((one) => text((asRecord(one) ?? {}).elementId) === id);
  let next: unknown[];
  if (idx >= 0) {
    next = av.map((one, index) => (index === idx
      ? { ...(asRecord(one) as Loose), elementId: id, actors: cleaned } : one));
  } else {
    next = [...av, { elementId: id, actors: cleaned }];
  }
  return { draft: { ...draft,
    presentation: { ...loose, actorVisibility: next } as unknown as Presentation,
    dirty: true },
    diagnostics: [] };
}

/** R127 42-1：当前元素在本草稿里的**条件条目数**（供作者区显示"须唯一"提示）。 */
export function countActorVisibilityEntries(
  draft: PresentationDraft, elementId: string,
): number {
  const presentation = draft.presentation;
  if (!presentation) return 0;
  const id = text(elementId);
  return asArray((presentation as unknown as Loose).actorVisibility)
    .map((one) => asRecord(one))
    .filter((one) => one !== null && text((one as Loose).elementId) === id).length;
}

/**
 * R136：从 `draft.baseDocument` 的**已应用 presentation** 里读集合形状。
 *
 * `undefined` = **无法解释**（空串 / 解析失败 / 文档不是对象 / 没有 presentation 对象）。
 * 调用方必须**具名拒绝**，不能把"读不出来"当成"没有这个键"。
 */
function appliedPresentationOf(baseDocument: unknown): Loose | undefined {
  if (typeof baseDocument !== "string" || baseDocument.trim() === "") return undefined;
  let parsed: unknown;
  try {
    parsed = JSON.parse(baseDocument);
  } catch {
    return undefined;
  }
  const doc = asRecord(parsed);
  return doc ? asRecord(doc.presentation) : undefined;
}

/**
 * R136：按基线的**兄弟位置**算插入下标。
 *
 * 在已应用 `actorVisibility` 里找目标位置 → 向前找**当前仍在**的最近前兄弟（插其后）→
 * 再向后找最近后兄弟（插其前）→ 都没有位置证据才追加末尾。
 * 基线顺序读不出来时同样追加：**值**是确定的，只有位置缺少证据，不编造邻居。
 */
function siblingInsertIndex(
  baseDocument: unknown, elementId: string, av: unknown[],
): number {
  const applied = appliedPresentationOf(baseDocument);
  const baseAv = applied ? applied.actorVisibility : undefined;
  if (!Array.isArray(baseAv)) return av.length;
  const targetIndex = baseAv.findIndex(
    (one) => text(asRecord(one)?.elementId) === elementId);
  if (targetIndex < 0) return av.length;
  const indexOfSibling = (sibling: string): number => (sibling === ""
    ? -1
    : av.findIndex((one) => text(asRecord(one)?.elementId) === sibling));
  for (let i = targetIndex - 1; i >= 0; i -= 1) {
    const at = indexOfSibling(text(asRecord(baseAv[i])?.elementId));
    if (at >= 0) return at + 1;
  }
  for (let i = targetIndex + 1; i < baseAv.length; i += 1) {
    const at = indexOfSibling(text(asRecord(baseAv[i])?.elementId));
    if (at >= 0) return at;
  }
  return av.length;
}

/**
 * R133 / R136：**把某个元素的显示条件恢复成基线条目**（供"放弃本区"用）。
 *
 * 与 `editActorVisibility` 的区别：那个函数**校验新输入**（`['A',7]` 里的 `7` 会被拒）；
 * 而"恢复基线"要的是**把条目原样写回**——基线里可能有**待修的历史错误**，
 * 那不是"新输入非法"。所以这里**不做值校验**，只做结构操作。
 *
 * - `baseline === null` 或 `undefined` → **明确解除**（删掉该元素那一条）；
 *   删掉**最后一条**时按 `baseDocument` 的已应用表示决定"留 `[]`"还是"删键"；
 * - 传入条目对象 → 用它的**完整内容**写回该元素那一条（**保 `actors` 原值、保扩展成员**）；
 *   该条目曾被解除时按基线**兄弟位置**插回，不一律追加末尾；
 * - 元素按字符串原值**精确命中且恰好一个**，0 个 / 多个 → **具名拒绝**；
 * - 当前 `actorVisibility` **非数组**（值不是数组）→ **具名拒绝**，不当成 `[]`；
 * - 同 elementId 多条 → **具名拒绝且不改草稿**，让作者先修重复；
 * - 结构无法解释（`baseDocument` 解析不了 / 集合表示不是数组）→ **具名拒绝**，不猜成缺省。
 *
 * 所有失败分支都**返原 `draft`**（同一对象引用），由调用方保留作者原文。
 */
export function restoreActorVisibility(
  draft: PresentationDraft,
  elementId: string,
  baseline: { actors?: unknown; [member: string]: unknown } | null | undefined,
): { draft: PresentationDraft; diagnostics: PresentationDiagnostic[] } {
  const presentation = draft.presentation;
  if (!presentation) {
    return { draft, diagnostics: [{ where: "presentation",
      message: "还没有布局，请先创建布局" }] };
  }
  const id = text(elementId);
  if (id === "") {
    return { draft, diagnostics: [{ where: "actorVisibility",
      message: "要恢复显示条件，得先指明元素" }] };
  }
  // ① **元素按字符串原值精确命中，必须恰好一个**（不 trim、不模糊匹配）
  const elements = asArray((presentation as unknown as Loose).elements);
  const hits = elements.filter((one) => text((asRecord(one) ?? {}).id) === id);
  if (hits.length === 0) {
    return { draft, diagnostics: [{ where: `elements[${id}]`,
      message: `布局里没有元素 ${id}，无法恢复显示条件` }] };
  }
  if (hits.length > 1) {
    return { draft, diagnostics: [{ where: `elements[${id}].id`,
      message: `元素 id 重复 ${hits.length} 处，无法确定要恢复哪一个` }] };
  }
  const loose = presentation as unknown as Loose;
  const rawEntries = loose.actorVisibility;
  // ② **当前 actorVisibility 必须是数组**：值不是数组时**具名拒绝**，不偷偷当 `[]`。
  // **缺键**表示"没有条目"（空集合），与"值不是数组"不同——缺键仍可插入恢复。
  if (rawEntries !== undefined && !Array.isArray(rawEntries)) {
    return { draft, diagnostics: [{ where: "actorVisibility",
      message: `actorVisibility 必须是数组，实际 ${JSON.stringify(rawEntries)}` }] };
  }
  const av = rawEntries === undefined ? [] : rawEntries;
  const mine = av.filter((one) => text((asRecord(one) ?? {}).elementId) === id);
  if (mine.length > 1) {
    return { draft, diagnostics: [{ where: `actorVisibility[${id}]`,
      message: `元素 ${id} 的显示条件有 ${mine.length} 条，无法确定恢复哪一条（请先修掉重复）` }] };
  }

  if (baseline === null || baseline === undefined) {
    if (mine.length === 0) return { draft, diagnostics: [] };   // 本来就没有 → 无变化
    const next = av.filter((one) => text((asRecord(one) ?? {}).elementId) !== id);
    const nextPresentation: Loose = { ...loose };
    if (next.length > 0) {
      // 还有别的条目 → 集合仍在，只删本元素那一条
      nextPresentation.actorVisibility = next;
    } else {
      // ④ **`[]` 与"缺省"是两回事**：删掉最后一条后，按 `baseDocument` 中
      // 已应用 presentation 的**集合表示**决定——原来有键（数组）→ 恢复 `[]`；
      // 原来缺键 → 删键；结构无法解释 → **具名拒绝，不猜成缺省**。
      const base = appliedPresentationOf(draft.baseDocument);
      if (!base) {
        return { draft, diagnostics: [{ where: "actorVisibility",
          message: "无法从 baseDocument 的已应用布局判断 actorVisibility 该恢复成 [] "
            + "还是删掉这个键（解析失败或 presentation 结构不是对象）；"
            + "不猜成缺省，请先修好文档" }] };
      }
      if (Object.prototype.hasOwnProperty.call(base, "actorVisibility")) {
        if (!Array.isArray(base.actorVisibility)) {
          return { draft, diagnostics: [{ where: "actorVisibility",
            message: "baseDocument 的已应用 actorVisibility 不是数组，实际 "
              + `${JSON.stringify(base.actorVisibility)}，`
              + "无法判断该恢复成 [] 还是删掉这个键" }] };
        }
        nextPresentation.actorVisibility = [];
      } else {
        delete nextPresentation.actorVisibility;
      }
    }
    const changed = JSON.stringify(nextPresentation) !== JSON.stringify(loose);
    return { draft: { ...draft,
      presentation: nextPresentation as unknown as Presentation,
      dirty: changed ? true : Boolean(draft.dirty) }, diagnostics: [] };
  }

  // ③ **原样写回**：不校验 `actors`（历史错误值 `['A',7]` 照写）、不 trim、
  // 不删扩展成员；只把 `elementId` 定为本次目标（其余成员逐个展开保留）。
  const baselineRecord = asRecord(baseline);
  if (!baselineRecord) {
    return { draft, diagnostics: [{ where: `actorVisibility[${id}]`,
      message: `基线条目必须是对象，实际 ${JSON.stringify(baseline)}` }] };
  }
  const entry: Loose = { ...baselineRecord, elementId: id };
  let next: unknown[];
  if (mine.length === 1) {
    // 已有条目 → **原位替换**，兄弟顺序与内容不动
    const index = av.indexOf(mine[0]!);
    next = av.map((one, at) => (at === index ? entry : one));
  } else {
    // ⑤ **解除后再恢复按兄弟位置插回**（基线中仍存在的前/后兄弟），
    // 不一律追加末尾；其它条目顺序与内容保持
    const at = siblingInsertIndex(draft.baseDocument, id, av);
    next = [...av.slice(0, at), entry, ...av.slice(at)];
  }
  // 只换 `actorVisibility` 这一项，**不整表覆盖**其它草稿成员
  const nextPresentation: Loose = { ...loose, actorVisibility: next };
  const changed = JSON.stringify(nextPresentation) !== JSON.stringify(loose);
  return { draft: { ...draft,
    presentation: nextPresentation as unknown as Presentation,
    dirty: changed ? true : Boolean(draft.dirty) }, diagnostics: [] };
}

/**
 * R127 41-2：**删除一个布局元素**（纯草稿动作）。
 *
 * 只移除该元素本身——**不动业务定义/牌面/素材/实例**；内嵌 `binding` 随元素一起移除；
 * **其他元素与顺序保持**；`actorVisibility` 只移除 `elementId` **精确匹配**的条目。
 */
export function removePresentationElement(
  draft: PresentationDraft, elementId: string,
): { draft: PresentationDraft; diagnostics: PresentationDiagnostic[] } {
  const target = draft.presentation;
  if (!target) {
    return { draft, diagnostics: [{ where: "presentation",
      message: "还没有布局，无法删除元素" }] };
  }
  const loose = target as unknown as Loose;
  const wanted = text(elementId);
  const elements = asArray(loose.elements);

  // ① **精确命中一个**：缺失 / 重名都拒绝
  const hits: number[] = [];
  for (const [index, raw] of elements.entries()) {
    const record = asRecord(raw);
    if (record && text(record.id) === wanted) hits.push(index);
  }
  if (wanted === "" || hits.length === 0) {
    return { draft, diagnostics: [{ where: `elements[${wanted}]`,
      message: `找不到布局元素：${wanted || "（空）"}` }] };
  }
  if (hits.length > 1) {
    return { draft, diagnostics: [{ where: `elements[${wanted}].id`,
      message: `元素 id 重复 ${hits.length} 处，无法确定要删哪一个` }] };
  }

  // ② **当前选择须与目标一致**——避免误删列表里看不见的目标
  if (text(draft.selectedElementId) !== wanted) {
    return { draft, diagnostics: [{ where: `elements[${wanted}].selected`,
      message: `要删除的元素不是当前选中项（当前：${
        text(draft.selectedElementId) || "（未选择）"}），请先选中它再删` }] };
  }

  // ③ 41-1：未知绑定**非空时暂不删除**，具名提示待引用接线（不猜测、不清空）
  for (const key of ["objectBindings", "resultBindings"] as const) {
    const value = loose[key];
    if (Array.isArray(value) && value.length > 0) {
      return { draft, diagnostics: [{ where: `presentation.${key}`,
        message: `${key} 还有 ${value.length} 条未解释的元素引用，`
          + "本片暂不执行删除（待引用接线），请先人工确认这些绑定" }] };
    }
  }

  const targetIndex = hits[0]!;
  // ④ **只删该下标**，其他条目与顺序原样
  const nextElements = elements.filter((_raw, index) => index !== targetIndex);

  // ⑤ `actorVisibility` 只移除 **elementId 精确匹配** 的条目；其他条目（含未知成员）保留
  const nextLoose: Loose = { ...loose, elements: nextElements };
  if (Array.isArray(loose.actorVisibility)) {
    const kept = loose.actorVisibility
      .filter((one) => text((asRecord(one) ?? {}).elementId) !== wanted);
    if (kept.length === 0) delete nextLoose.actorVisibility;
    else nextLoose.actorVisibility = kept;
  }

  // ⑥ **重算剩余结构诊断**：用剩余内容重新校验。
  //
  // R128 REMOVE01：原来这里**整个替换** diagnostics，把保留下来的 `canvasTexts` 的
  // 解析错误（例如作者把 width 填成 `bad`，旧 canvas 仍是 960）**冲掉了**。
  // 画布原文留着，就必须把它的诊断**一起重算并合并**——删元素不清另一组错误。
  const recomputed = validatePresentationCandidate(nextLoose);
  const canvasDiagnostics: PresentationDiagnostic[] = (() => {
    const texts = draft.canvasTexts;
    if (!texts) return [];
    const parsed = parseCanvasTexts(String(texts.width ?? ""), String(texts.height ?? ""));
    return "diagnostics" in parsed ? parsed.diagnostics : [];
  })();
  const nextPresentation = nextLoose as unknown as Presentation;

  return {
    draft: {
      ...draft,
      presentation: nextPresentation,
      // 删除是**明确放弃该元素的局部输入**
      selectedElementId: "",
      geometryTexts: null,
      styleTexts: null,
      imageTexts: "",
      // **保 canvasTexts**（画布原文是另一个区，不动），
      // 并把它的诊断一起合并回来（R128 REMOVE01）
      diagnostics: [...recomputed, ...canvasDiagnostics],
      dirty: true,
    },
    diagnostics: [],
  };
}
