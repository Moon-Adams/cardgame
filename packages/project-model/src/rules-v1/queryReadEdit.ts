/**
 * EC-NEXT-31 31-1：**查询静态读取声明**（`queries[*].reads`）的编辑。
 *
 * 这是编译器 `_check_field_reads` 真正消费的作者结构，
 * 与表达式里的 read 节点是**两种配置**：
 * - `queries[*].reads`：声明"这个查询读了哪些字段"，编译器校验其有效性；
 * - `expression.nodes` 的 read 节点：驱动实际运行时的读取。
 *
 * 本模块**只编辑前者**，不抽象成通用文档框架，也不联动创建/删除 read 节点。
 */

/** 一次查询读取声明的编辑。 */
export type QueryReadEdit =
  | { kind: "add"; definitionId: string; field: string }
  | { kind: "update"; index: number; definitionId: string; field: string }
  | { kind: "remove"; index: number };

interface LooseRecord {
  [key: string]: unknown;
}

function asRecord(value: unknown): LooseRecord | undefined {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as LooseRecord)
    : undefined;
}

function asArray(value: unknown): unknown[] {
  return Array.isArray(value) ? value : [];
}

function text(value: unknown): string {
  return typeof value === "string" ? value : "";
}

/** 定义表里是否存在这个 (definitionId, field)，且 kind 受支持。 */
function declaredFieldExists(
  doc: LooseRecord, definitionId: string, field: string,
): boolean {
  for (const raw of asArray(doc.definitions)) {
    const definition = asRecord(raw);
    if (!definition) continue;
    // definitionId / field 都按**存储原值**精确比较，不 trim
    if (text(definition.id) !== definitionId) continue;
    const kind = text(definition.kind);
    if (kind !== "real_state" && kind !== "player") return false;
    return asArray(definition.fields).some((item) => item === field);
  }
  return false;
}

/**
 * 在 document 上编辑 `queries[queryId].reads`。
 *
 * 失败抛 `where: message`（与 `flowStateRename`/`declaredFieldEdit` 同一局部模式）。
 * 成功返回**新 document**（不改入参）。
 */
export function editQueryReadDocument(
  document: unknown,
  queryId: string,
  edit: QueryReadEdit,
): unknown {
  const doc = asRecord(document);
  if (!doc) throw new Error("document: 不是对象");

  const queries = asArray(doc.queries);
  const at = queries.findIndex((raw) => {
    const entry = asRecord(raw);
    return entry ? text(entry.id) === queryId : false;
  });
  if (at < 0) {
    throw new Error(`queries: 找不到查询「${queryId}」`);
  }

  const query = asRecord(queries[at])!;
  const rawReads = query.reads;

  // `reads` 缺省视为空列表；**已有非数组拒绝**，不静默覆盖
  let reads: unknown[];
  if (rawReads === undefined) {
    reads = [];
  } else if (Array.isArray(rawReads)) {
    reads = [...rawReads];
  } else {
    throw new Error(
      `queries.${queryId}.reads: 不是数组，拒绝编辑（不静默覆盖）`);
  }

  const checkIndex = (index: number, action: string): number => {
    if (!Number.isInteger(index) || index < 0 || index >= reads.length) {
      throw new Error(
        `queries.${queryId}.reads[${index}]: 下标无效，无法${action}`);
    }
    return index;
  };

  if (edit.kind === "add") {
    // 来源必须是真实声明；值按原样保存，不 trim
    if (!declaredFieldExists(doc, edit.definitionId, edit.field)) {
      throw new Error(
        `field: 找不到可引用的声明字段「${edit.definitionId}.${edit.field}」`);
    }
    // **追加**新行；重复条目按数组保持，不顺手去重
    reads.push({ definitionId: edit.definitionId, field: edit.field });
  } else if (edit.kind === "update") {
    const index = checkIndex(edit.index, "改源");
    const current = asRecord(reads[index]);
    if (!current) {
      // 非对象行只能明确移除，不接受更新
      throw new Error(
        `queries.${queryId}.reads[${index}]: 不是对象，只能移除，不能更新`);
    }
    if (!declaredFieldExists(doc, edit.definitionId, edit.field)) {
      throw new Error(
        `field: 找不到可引用的声明字段「${edit.definitionId}.${edit.field}」`);
    }
    // **保其其他成员**，只换这两个来源值
    reads[index] = { ...current, definitionId: edit.definitionId,
                     field: edit.field };
  } else {
    const index = checkIndex(edit.index, "移除");
    // **只移除所选下标**；剩余次序与原值保持；删最后一项留下 []
    reads.splice(index, 1);
  }

  // 只替换这一条 query 的 reads；其余属性（expression/exit 等）与顺序保持
  const nextQuery: LooseRecord = { ...query, reads };
  const nextQueries = [...queries];
  nextQueries[at] = nextQuery;
  return { ...doc, queries: nextQueries };
}
