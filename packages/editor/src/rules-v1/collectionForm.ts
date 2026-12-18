/**
 * EC-NEXT-05 05-1 · 整数集合字段的解析（独立适配，先于页面集成）。
 *
 * QUEUE 05-1：「`parseIntegerCollection(text)` → `number[]` 或 `DraftDiagnostic[]`。
 * 明确输入整数列表，例如 `[3,3,4]`，显式 `[]` 有效；空文本/非数组/混入 `true`、
 * 非整数或超安全范围给**本字段**诊断；**不去重、不排序**、不把失败转 `[]`。」
 *
 * 为什么单独文件：QUEUE 说「**独立解析/适配准备可先做**，共享页面集成在当前 R75+04 后」。
 */

/** 与 `expressionForm` 同形的字段诊断（`where` + `message`）。 */
export interface CollectionDiagnostic {
  where: string;
  message: string;
}

/**
 * 解析整数列表文本。
 *
 * 接受**严格 JSON 数组字面量**：`[3,3,4]`、`[]`、`[ 3 , 4 ]`。
 * 拒绝：空文本、非数组（含对象/数字/字符串）、含非整数、含布尔、
 * 超出安全整数范围、语法错误。
 *
 * **保留顺序与重复项**：`[3,3,4]` 与 `[4,3,3]` 是不同输入，
 * 集合语义（同值/互异/包含）由工具自己判定，适配层不改写数值。
 */
export function parseIntegerCollection(
  text: string,
): number[] | CollectionDiagnostic[] {
  const raw = String(text ?? "").trim();
  if (raw === "") {
    return [{
      where: "collection",
      message: "请输入整数列表，例如 [3,3,4]；显式空列表写作 []",
    }];
  }
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch {
    return [{ where: "collection", message: `不是合法的 JSON 数组：${raw}` }];
  }
  if (!Array.isArray(parsed)) {
    return [{ where: "collection", message: `必须是 JSON 数组：${raw}` }];
  }
  const out: number[] = [];
  for (let index = 0; index < parsed.length; index += 1) {
    const item = parsed[index] as unknown;
    // 布尔不是整数：`true` 会被 `Number()` 变成 1，这里必须显式拒绝
    if (typeof item === "boolean") {
      return [{
        where: `collection[${index}]`,
        message: `第 ${index} 项是布尔值 ${String(item)}；整数集合不接受布尔`,
      }];
    }
    if (typeof item !== "number" || !Number.isSafeInteger(item)) {
      return [{
        where: `collection[${index}]`,
        message: `第 ${index} 项不是安全整数：${JSON.stringify(item)}`,
      }];
    }
    out.push(item);
  }
  // 有意**不去重、不排序**：重复项本身是「同值/互异」判定的输入
  return out;
}

/**
 * EC-NEXT-27 27-2：**布尔列表**解析。
 *
 * 只接受**严格 JSON 数组**，且每个元素都必须是布尔；`[]` 合法。
 * `0`/`1`、`"true"`/`"false"`、`null` 一律拒绝——布尔集合不是"能转成布尔的东西"。
 * 保持**顺序与重复项**。
 *
 * 与 `parseIntegerCollection` 共享同一套诊断形状，但**不改动**原整数实现。
 */
export function parseBooleanCollection(
  text: string,
): boolean[] | CollectionDiagnostic[] {
  const raw = String(text ?? "").trim();
  if (raw === "") {
    return [{
      where: "collection",
      message: "请输入布尔列表，例如 [true,false]；显式空列表写作 []",
    }];
  }
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch {
    return [{ where: "collection", message: `不是合法的 JSON 数组：${raw}` }];
  }
  if (!Array.isArray(parsed)) {
    return [{ where: "collection", message: `必须是 JSON 数组：${raw}` }];
  }
  const out: boolean[] = [];
  for (let index = 0; index < parsed.length; index += 1) {
    const item = parsed[index] as unknown;
    if (typeof item !== "boolean") {
      return [{
        where: `collection[${index}]`,
        message: `第 ${index} 项不是布尔值：${JSON.stringify(item)}`
          + "（布尔集合只接受 true/false）",
      }];
    }
    out.push(item);
  }
  return out;
}

/**
 * EC-NEXT-28 28-1：**文本列表**解析。
 *
 * 仅接受 **JSON 数组**，且每项 `typeof === "string"`；`[]` 有效。
 * **成员原样保留**：空字符串合法、首尾空白与换行都不改写。
 * 数字/布尔/null/嵌套对象一律定位拒绝——**不用 `String()` 强转成员**。
 * 与整数/布尔解析共享诊断形状，但**不建通用解析框架**。
 */
export function parseTextCollection(
  text: string,
): string[] | CollectionDiagnostic[] {
  const raw = String(text ?? "").trim();
  if (raw === "") {
    return [{
      where: "collection",
      message: "请输入文本列表，例如 [\"A\",\"B\"]；显式空列表写作 []",
    }];
  }
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch {
    return [{ where: "collection", message: `不是合法的 JSON 数组：${raw}` }];
  }
  if (!Array.isArray(parsed)) {
    return [{ where: "collection", message: `必须是 JSON 数组：${raw}` }];
  }
  const out: string[] = [];
  for (let index = 0; index < parsed.length; index += 1) {
    const item = parsed[index] as unknown;
    // 成员必须**本身就是字符串**——数字/布尔/null 不做强转
    if (typeof item !== "string") {
      return [{
        where: `collection[${index}]`,
        message: `第 ${index} 项不是字符串：${JSON.stringify(item)}`
          + "（文本集合只接受 JSON 字符串）",
      }];
    }
    out.push(item);
  }
  // 有意**不去重、不排序**：顺序与重复项是 contains/count 的输入
  return out;
}

/** 文本集合值的显示文本（与解析互逆，保持顺序与重复项）。 */
export function formatTextCollection(values: readonly string[]): string {
  return JSON.stringify([...values]);
}

/** 布尔集合值的显示文本（与解析互逆，保持顺序与重复项）。 */
export function formatBooleanCollection(values: readonly boolean[]): string {
  return JSON.stringify([...values]);
}

/** 整数集合值的显示文本（与解析互逆，保持顺序与重复项）。 */
export function formatIntegerCollection(values: readonly number[]): string {
  return JSON.stringify([...values]);
}

/** 判断解析结果是诊断数组还是数值数组。 */
export function isCollectionDiagnostics(
  got: number[] | boolean[] | string[] | CollectionDiagnostic[],
): got is CollectionDiagnostic[] {
  // 空数组既可能是「有效空集合」也可能是「无诊断」；这里靠元素形状判别
  return Array.isArray(got) && got.length > 0
    && typeof (got[0] as CollectionDiagnostic)?.message === "string"
    && typeof (got[0] as unknown as number) !== "number";
}
