/**
 * EC-NEXT-36 36-1：**布局元素样式**的纯表单层。
 *
 * 边界（照 EC-LAYOUT-20261124-v1 与 S07 的 `Element.style` 对象）：
 * - 只编辑**五个属性**：`text` / `color` / `backgroundColor` / `fontSize` / `shape`；
 * - **不改导入的其他 style 成员**，也不猜 CSS（透明/图片/任意 CSS 都不在本片）；
 * - 颜色只接受**六位十六进制 `#RRGGBB`**（大小写都行，**原样保存**）；
 * - `fontSize` 是**正有限逻辑像素**，**不取整**；
 * - **缺省展示值不写入 document**：读取只给"显示用"的默认，不改元素；
 * - 已有**非对象 style** 或本片已存字段**无法解析**时给诊断并**保原值**。
 */
import type { Element } from "@cardgame/project-model/rules-v1";

/** 诊断（与既有表单诊断同形）。 */
export interface StyleDiagnostic {
  where: string;
  message: string;
}

/** 元素形状（本片只支持两种）。 */
export type ElementShape = "rectangle" | "ellipse";

/** 五个可编辑属性的**文本表单**（原样保存作者输入）。 */
export interface ElementStyleTexts {
  text: string;
  color: string;
  backgroundColor: string;
  fontSize: string;
  shape: string;
}

/** 校验通过的样式值。 */
export interface ElementStyleValues {
  text: string;
  color: string;
  backgroundColor: string;
  fontSize: number;
  shape: ElementShape;
}

/** 缺省展示值（**只用于显示**，不写回 document）。 */
export const DEFAULT_STYLE = {
  text: "",
  color: "#111827",
  backgroundColor: "#e5e7eb",
  fontSize: 16,
  shape: "rectangle" as ElementShape,
};

/** 允许的形状。 */
export const SHAPES: readonly ElementShape[] = ["rectangle", "ellipse"];

type Loose = Record<string, unknown>;

function asRecord(value: unknown): Loose | undefined {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Loose)
    : undefined;
}

function text(value: unknown): string {
  return typeof value === "string" ? value : "";
}

/** 六位十六进制颜色：`#RRGGBB`（大小写均可）。**原样返回**，不改大小写。 */
export function isHexColor(value: unknown): value is string & { } {
  return typeof value === "string" && /^#[0-9a-fA-F]{6}$/.test(value);
}

/**
 * 读出一个元素的样式**原文**。
 *
 * - `style` 缺省 → 全部用**缺省展示值**（不写回）；
 * - `style` 不是对象 → 给诊断，**文本表单仍给缺省值**（作者可以就地改正）；
 * - 某属性无法解析 → 给诊断，**文本表单回填该属性原值**（保原值不丢）。
 */
export function readElementStyle(element: unknown): {
  texts: ElementStyleTexts;
  diagnostics: StyleDiagnostic[];
} {
  const diagnostics: StyleDiagnostic[] = [];
  const entity = asRecord(element);
  const style = entity?.style;
  if (style !== undefined && !asRecord(style)) {
    diagnostics.push({
      where: "style",
      message: "该元素的 style 不是对象，无法编辑样式；请先修正导入数据",
    });
    return {
      texts: {
        text: DEFAULT_STYLE.text,
        color: DEFAULT_STYLE.color,
        backgroundColor: DEFAULT_STYLE.backgroundColor,
        fontSize: String(DEFAULT_STYLE.fontSize),
        shape: DEFAULT_STYLE.shape,
      },
      diagnostics,
    };
  }
  const record = asRecord(style) ?? {};

  // text：原样（允许空、多行）；非字符串给诊断并保原文（用 String 兜底仅用于显示）
  let textValue = DEFAULT_STYLE.text;
  if (record.text !== undefined) {
    if (typeof record.text === "string") {
      textValue = record.text;
    } else {
      diagnostics.push({ where: "style.text", message: "文字必须是字符串" });
      textValue = String(record.text);
    }
  }

  const readColor = (key: "color" | "backgroundColor", fallback: string) => {
    const raw = record[key];
    if (raw === undefined) return fallback;
    if (isHexColor(raw)) return raw;                  // **原样保存**（不改大小写）
    diagnostics.push({
      where: `style.${key}`,
      message: `颜色必须是 #RRGGBB：${JSON.stringify(raw)}`,
    });
    return typeof raw === "string" ? raw : fallback;
  };
  const colorValue = readColor("color", DEFAULT_STYLE.color);
  const backgroundValue = readColor("backgroundColor", DEFAULT_STYLE.backgroundColor);

  // fontSize：正有限数，**不取整**
  let fontSizeValue = String(DEFAULT_STYLE.fontSize);
  if (record.fontSize !== undefined) {
    const raw = record.fontSize;
    if (typeof raw === "number" && Number.isFinite(raw) && raw > 0) {
      fontSizeValue = String(raw);
    } else {
      diagnostics.push({
        where: "style.fontSize",
        message: `字号必须是正有限数：${JSON.stringify(raw)}`,
      });
      fontSizeValue = typeof raw === "number" ? String(raw) : String(raw ?? "");
    }
  }

  // shape：只认两种
  let shapeValue = DEFAULT_STYLE.shape as string;
  if (record.shape !== undefined) {
    const raw = record.shape;
    if (typeof raw === "string" && (SHAPES as readonly string[]).includes(raw)) {
      shapeValue = raw;
    } else {
      diagnostics.push({
        where: "style.shape",
        message: `形状只能是 rectangle 或 ellipse：${JSON.stringify(raw)}`,
      });
      shapeValue = typeof raw === "string" ? raw : DEFAULT_STYLE.shape;
    }
  }

  return {
    texts: {
      text: textValue,
      color: colorValue,
      backgroundColor: backgroundValue,
      fontSize: fontSizeValue,
      shape: shapeValue,
    },
    diagnostics,
  };
}

/**
 * 校验作者表单，得到**五属性值**或诊断。
 *
 * 成功返回对象；失败返回诊断数组并**保作者原文**（由调用方回填）。
 */
export function parseElementStyleForm(
  form: unknown,
): { values: ElementStyleValues } | { diagnostics: StyleDiagnostic[] } {
  const raw = asRecord(form);
  if (!raw) {
    return { diagnostics: [{ where: "style", message: "样式表单不是对象" }] };
  }
  const diagnostics: StyleDiagnostic[] = [];

  // text：原样（**不 trim**，允许空与多行）
  if (typeof raw.text !== "string") {
    diagnostics.push({ where: "style.text", message: "文字必须是字符串" });
  }
  // color / backgroundColor：六位十六进制，**原样保存**
  for (const key of ["color", "backgroundColor"] as const) {
    if (!isHexColor(raw[key])) {
      diagnostics.push({
        where: `style.${key}`,
        message: `颜色必须是 #RRGGBB：${JSON.stringify(raw[key] ?? "")}`,
      });
    }
  }
  // fontSize：正有限数，**不取整**
  let fontSize: number | undefined;
  if (typeof raw.fontSize === "string" || typeof raw.fontSize === "number") {
    const trimmed = String(raw.fontSize).trim();
    const value = Number(trimmed);
    if (trimmed === "" || !Number.isFinite(value) || value <= 0) {
      diagnostics.push({
        where: "style.fontSize",
        message: `字号必须是正有限数：${JSON.stringify(trimmed)}`,
      });
    } else {
      fontSize = value;
    }
  } else {
    diagnostics.push({ where: "style.fontSize", message: "字号必须是正有限数" });
  }
  // shape
  if (typeof raw.shape !== "string"
      || !(SHAPES as readonly string[]).includes(raw.shape)) {
    diagnostics.push({
      where: "style.shape",
      message: `形状只能是 rectangle 或 ellipse：${JSON.stringify(raw.shape ?? "")}`,
    });
  }

  if (diagnostics.length > 0) return { diagnostics };
  return {
    values: {
      text: raw.text as string,
      color: raw.color as string,
      backgroundColor: raw.backgroundColor as string,
      fontSize: fontSize as number,
      shape: raw.shape as ElementShape,
    },
  };
}

/**
 * 把校验通过的五属性**合并**进元素的 `style`。
 *
 * - **只合并这五个键**；其他未知 style 成员**原样保留**；
 * - 元素其他成员（id/kind/几何/binding）与**数组位置**不动；
 * - 返回新元素对象（不改传入对象）。
 */
export function mergeElementStyle(
  element: Element, values: ElementStyleValues,
): Element {
  const record = element as unknown as Loose;
  const style = { ...(asRecord(record.style) ?? {}) };
  style.text = values.text;
  style.color = values.color;
  style.backgroundColor = values.backgroundColor;
  style.fontSize = values.fontSize;
  style.shape = values.shape;
  return { ...record, style } as unknown as Element;
}
