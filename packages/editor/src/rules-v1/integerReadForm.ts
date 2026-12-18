/**
 * EC-NEXT-21 21-1：**整数读取的纯配置与试玩适配**（type import，浏览器值依赖纯函数）。
 *
 * 依据规则书/编辑器能力 01 §1、03 §1/4：
 * - 复用现有 `readFrom`/`readField`、`graph.basis = committed_state`、`integer` 类型及请求 `values`；
 * - **不发布新 schema、不新增工具、不改读取资格与秘密可见性**；
 * - 试玩值由作者本地输入供既有 driver 读取，**不写回作者配置或业务对象**；
 * - 本片**只新建 `committed_state` 整数读取**；其他依据/类型保持原支持范围，**不暗改 `graph.basis`**。
 */

import type { AuthorPackage } from "@cardgame/project-model/rules-v1";
// 26-3：复用既有整数集合解析（**值导入**；`collectionForm` 不依赖 Node）
import * as collectionForm from "./collectionForm.ts";

interface LooseRecord {
  [key: string]: unknown;
}

function asArray(value: unknown): LooseRecord[] {
  return Array.isArray(value) ? (value as LooseRecord[]) : [];
}

function text(value: unknown): string {
  return typeof value === "string" ? value : "";
}

export interface DeclaredField {
  objectId: string;
  field: string;
}

export interface PlayField {
  objectId: string;
  field: string;
  nodeIds: string[];
}

export interface PlayFieldDiagnostic {
  where: string;
  message: string;
}

/** 对象/字段对的稳定键（不拼字符串，避免分隔符歧义）。 */
export function fieldKey(objectId: string, field: string): string {
  return JSON.stringify([objectId, field]);
}

/**
 * 列出**已声明**的对象字段。
 *
 * 只取 `definitions` 的实际 id 与 `fields` 里的字符串项，**保留存储身份**；
 * 不把 `body` 的任意键当字段，**不自动造 `game.pc`**。
 * 本列表只表示「已声明字段」，**不声称定义已声明 integer 类型**——读取类型由本次节点明确选择。
 */
export function listDeclaredFields(document_: AuthorPackage): DeclaredField[] {
  const doc = document_ as unknown as LooseRecord;
  const seen = new Set<string>();
  const out: DeclaredField[] = [];
  for (const definition of asArray(doc.definitions)) {
    const objectId = text(definition.id);
    if (!objectId) continue;
    const rawFields = definition.fields;
    if (!Array.isArray(rawFields)) continue;
    for (const field of rawFields as unknown[]) {
      // fields 是字符串数组；只收字符串项
      if (typeof field !== "string") continue;
      // R96-2：字段是**已存字符串身份**，原样输出——trim 会造出与定义不匹配的新身份。
      // 空项只按「明确非空」跳过（不引入字符白名单、不静默改名）。
      if (field === "") continue;
      const name = field;
      const key = fieldKey(objectId, name);
      if (seen.has(key)) continue;
      seen.add(key);
      out.push({ objectId, field: name });
    }
  }
  return out;
}

/**
 * 收集**这条普通字段试玩路径上**实际需要的整数字段。
 *
 * 只取 `queries`/`patterns` 中 `exit.flow` 等于**明确所选流程**的出口，
 * 从其 `condition` 沿本图 `args.from` 找读取依赖；按对象/字段对去重。
 * **不收其他流程**、**不要求未连接的闲置节点提供值**。
 *
 * 对这条路径上的非 `committed_state` 或非 `integer` 读取给**局部「本入口未支持」**说明，
 * **不偷偷换依据**。
 */
/**
 * EC-NEXT-24 24-2：读取字段的**类型化**收集结果。
 *
 * `valueType` 由读取节点自己声明（`integer` 或 `bool`），**不推断字段类型**。
 */
export interface ReadPlayField {
  objectId: string;
  field: string;
  nodeIds: string[];
  valueType: "integer" | "bool" | "text" | "bounded_set";
  /** 只有 `bounded_set` 才有；28-1 起支持 `integer`、`bool` 与 `text`。 */
  itemType?: "integer" | "bool" | "text";
}

/**
 * 24-2：收集这条普通字段试玩路径上**实际需要**的读取字段（integer 与 bool）。
 *
 * 与 21 的整数版共用同一套图遍历（这里只多带 `valueType` 与冲突检查）：
 * 只取 `exit.flow === 所选流程` 的出口，从 `condition` 沿 `args.from` 找读取依赖；
 * 按对象/字段去重；**同对象字段出现不同读取类型 → 冲突诊断**（不挑第一个、不造两份值）。
 */
export function collectReadPlayFields(
  document_: AuthorPackage,
  flowId: string,
): { fields: ReadPlayField[]; diagnostics: PlayFieldDiagnostic[] } {
  const doc = document_ as unknown as LooseRecord;
  const wantedFlow = text(flowId).trim();
  const diagnostics: PlayFieldDiagnostic[] = [];
  if (!wantedFlow) {
    return {
      fields: [],
      diagnostics: [{ where: "flowId", message: "需要明确的流程 id" }],
    };
  }

  const byKey = new Map<string, ReadPlayField>();
  const unsupported = new Set<string>();
  const conflicts = new Set<string>();

  for (const collection of ["queries", "patterns"] as const) {
    for (const entry of asArray(doc[collection])) {
      const graph = entry.expression as LooseRecord | undefined;
      if (!graph) continue;
      const basis = text(graph.basis);
      const nodes = asArray(graph.nodes);
      const byId = new Map<string, LooseRecord>();
      for (const node of nodes) {
        const id = text(node.id);
        if (id) byId.set(id, node);
      }
      for (const exit of asArray(graph.exits)) {
        if (text(exit.flow) !== wantedFlow) continue;
        const visited = new Set<string>();
        const stack = [text(exit.condition)];
        while (stack.length > 0) {
          const id = stack.pop()!;
          if (!id || visited.has(id)) continue;
          visited.add(id);
          const node = byId.get(id);
          if (!node) continue;
          if (text(node.kind) === "read") {
            const nodeType = node.type as LooseRecord | undefined;
            const type = text(nodeType?.type);
            const itemType = text(nodeType?.itemType);
            const objectId = text(node.readFrom);
            const field = text(node.readField);
            // 26-3：**类型签名的完整形态**——集合要带上 itemType，
            // 否则 bounded_set(integer) 与 bounded_set(bool) 会被当成同一种
            const signature = type === "bounded_set" ? `${type}<${itemType}>` : type;
            if (basis !== "committed_state") {
              unsupported.add(`依据 ${basis || "（空）"} 的读取本入口未支持`);
            } else if (type === "bounded_set"
                       && itemType !== "integer" && itemType !== "bool"
                       && itemType !== "text") {
              unsupported.add(
                `类型 集合<${itemType || "（空）"}> 的读取本入口未支持`);
            } else if (type !== "integer" && type !== "bool"
                       && type !== "text" && type !== "bounded_set") {
              unsupported.add(`类型 ${type || "（空）"} 的读取本入口未支持`);
            } else if (objectId && field) {
              const key = fieldKey(objectId, field);
              const existing = byKey.get(key);
              if (existing) {
                const existingSignature = existing.valueType === "bounded_set"
                  ? `${existing.valueType}<${existing.itemType}>`
                  : existing.valueType;
                if (existingSignature !== signature) {
                  // 同一对象字段被声明成两种类型：不挑第一个、不造两份值
                  conflicts.add(
                    `${objectId}.${field} 被声明为 ${existingSignature} 与 ${signature}`);
                } else if (!existing.nodeIds.includes(id)) {
                  existing.nodeIds.push(id);
                }
              } else {
                byKey.set(key, type === "bounded_set"
                  ? { objectId, field, nodeIds: [id],
                      valueType: "bounded_set" as const,
                      itemType: itemType as "integer" | "bool" | "text" }
                  : { objectId, field, nodeIds: [id],
                      valueType: type as "integer" | "bool" | "text" });
              }
            } else {
              // R108-4：**已由出口遍历到的** read 却缺来源/字段——
              // 明确给定位诊断，让"空 fields"只代表"本次无必需字段"。
              // 闲置 read 不会被遍历到这里，因此不会新增运行需求。
              const nodeName = id || "（无 id）";
              const missing = !objectId && !field
                ? "缺少来源对象与字段"
                : (!objectId ? "缺少来源对象" : "缺少字段");
              // R109-4：带上 entry.id，解决不同查询里同名节点的定位歧义
              const holderId = text(entry.id);
              unsupported.add(
                `${collection}${holderId ? ` ${holderId}` : ""} 的读取节点 `
                + `${nodeName} ${missing}（readFrom/readField 为空）`);
            }
          }
          for (const arg of asArray(node.args)) {
            const from = text(arg.from);
            if (from) stack.push(from);
          }
        }
      }
    }
  }

  for (const message of unsupported) {
    diagnostics.push({ where: "read", message });
  }
  for (const message of conflicts) {
    diagnostics.push({ where: "valueType", message });
  }
  // 有冲突时不返回半套字段，避免调用方拿错值继续跑
  if (conflicts.size > 0) {
    return { fields: [], diagnostics };
  }
  return { fields: [...byKey.values()], diagnostics };
}

/**
 * 24-2：按字段类型解析作者填写的内容。
 *
 * - `integer`：`trim → Number → 安全整数`；空白表示未提供（不补 0）；
 * - `bool`：**只接受 `""` / `"false"` / `"true"`**——`""` 省略键、其余给布尔值。
 *   **不能用 `Boolean(text)`**、**缺值不能变 false**、**不接受 `0`/`1`**。
 * - 只为实际填写项构造 `values[objectId][field]`。
 */
export function parseReadPlayValues(
  fields: ReadPlayField[],
  rawMap: Record<string, string>,
  providedTextKeys?: ReadonlySet<string>,
) : { values: Record<string, Record<string, number | boolean | string | number[] | boolean[] | string[]>>;
      diagnostics: PlayFieldDiagnostic[] } {
  const values: Record<string, Record<string, number | boolean | string
                                        | number[] | boolean[] | string[]>> = {};
  const diagnostics: PlayFieldDiagnostic[] = [];
  const provided = providedTextKeys ?? new Set<string>();

  for (const item of fields) {
    // 26-3：**整数集合**——空白表示未提供；显式 `[]` 是有效空集合
    if (item.valueType === "bounded_set") {
      const rawSet = String(rawMap[fieldKey(item.objectId, item.field)] ?? "");
      if (rawSet.trim() === "") continue;      // 未提供：省略键
      // 27-2：**按 itemType 调用对应解析器**；未知 itemType 不猜
      let parsed: number[] | boolean[] | string[]
        | collectionForm.CollectionDiagnostic[];
      if (item.itemType === "integer") {
        parsed = collectionForm.parseIntegerCollection(rawSet);
      } else if (item.itemType === "bool") {
        parsed = collectionForm.parseBooleanCollection(rawSet);
      } else if (item.itemType === "text") {
        // 28-1：文本集合——成员原样保留（空串合法，不 trim）
        parsed = collectionForm.parseTextCollection(rawSet);
      } else {
        diagnostics.push({
          where: `${item.objectId}.${item.field}`,
          message: `集合的元素类型不受支持：${String(item.itemType)}`,
        });
        continue;
      }
      if (collectionForm.isCollectionDiagnostics(parsed)) {
        const first = parsed[0];
        diagnostics.push({
          where: `${item.objectId}.${item.field}`,
          message: first ? first.message : "集合无法解析",
        });
        continue;
      }
      // 原顺序数组（**不去重、不排序**）
      (values[item.objectId] ??= {})[item.field] = parsed;
      continue;
    }
    const key = fieldKey(item.objectId, item.field);
    const raw = String(rawMap[key] ?? "");
    if (item.valueType === "text") {
      // 25-3：**只有明确"提供本次值"才写**（勾选决定是否发送）。
      // 提供时写入**原字符串**——不 trim、不把 `""` 当成未提供。
      if (!provided.has(key)) continue;
      (values[item.objectId] ??= {})[item.field] = raw;
      continue;
    }
    if (item.valueType === "bool") {
      if (raw === "") continue;                    // 未提供：省略键
      if (raw !== "false" && raw !== "true") {
        diagnostics.push({
          where: `${item.objectId}.${item.field}`,
          message: `布尔字段只接受未提供 / false / true，实际 ${JSON.stringify(raw)}`,
        });
        continue;
      }
      (values[item.objectId] ??= {})[item.field] = raw === "true";
      continue;
    }
    const trimmed = raw.trim();
    if (trimmed === "") continue;
    const parsed = Number(trimmed);
    if (!Number.isFinite(parsed) || !Number.isSafeInteger(parsed)) {
      diagnostics.push({
        where: `${item.objectId}.${item.field}`,
        message: `需要整数，实际 ${JSON.stringify(trimmed)}`,
      });
      continue;
    }
    (values[item.objectId] ??= {})[item.field] = parsed;
  }

  return { values, diagnostics };
}

export function collectIntegerPlayFields(
  document_: AuthorPackage,
  flowId: string,
): { fields: PlayField[]; diagnostics: PlayFieldDiagnostic[] } {
  // 24-2：薄包装——维持原接口与 integer 限定，内部复用类型化收集
  const got = collectReadPlayFields(document_, flowId);
  const fields: PlayField[] = [];
  const diagnostics: PlayFieldDiagnostic[] = [...got.diagnostics];
  for (const item of got.fields) {
    if (item.valueType === "integer") {
      fields.push({ objectId: item.objectId, field: item.field,
                    nodeIds: item.nodeIds });
    } else {
      diagnostics.push({
        where: "read",
        message: `类型 ${item.valueType} 的读取不在整数入口范围内`,
      });
    }
  }
  return { fields, diagnostics };
}

/**
 * 把作者填写的文本解析成本次试玩的 `values`。
 *
 * `rawMap` 的键是 `fieldKey(objectId, field)`，值是文本：
 * - **空白表示本次未提供**，不补 0；
 * - 非空 trim → Number → **必须是安全整数**（`0`、`+3`、`3.0`、`1e3` 按既有整数口径接受）；
 * - 拒绝小数/非法值，**定位到对象字段**；
 * - **只为实际填写项**构造 `values[objectId][field]`。
 *
 * 缺少实际需要的值由**既有运行**给定位错误——本函数不预先要求所有分支都有值。
 */
export function parseIntegerPlayValues(
  fields: PlayField[],
  rawMap: Record<string, string>,
): { values: Record<string, Record<string, number>>; diagnostics: PlayFieldDiagnostic[] } {
  const values: Record<string, Record<string, number>> = {};
  const diagnostics: PlayFieldDiagnostic[] = [];

  for (const item of fields) {
    const key = fieldKey(item.objectId, item.field);
    const raw = String(rawMap[key] ?? "").trim();
    if (raw === "") continue;          // 空白：本次未提供
    const parsed = Number(raw);
    if (!Number.isFinite(parsed) || !Number.isSafeInteger(parsed)) {
      diagnostics.push({
        where: `${item.objectId}.${item.field}`,
        message: `需要整数，实际 ${JSON.stringify(raw)}`,
      });
      continue;
    }
    (values[item.objectId] ??= {})[item.field] = parsed;
  }

  return { values, diagnostics };
}
