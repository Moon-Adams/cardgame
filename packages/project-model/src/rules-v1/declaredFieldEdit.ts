/**
 * EC-NEXT-29 29-1 / EC-NEXT-30 30-1：**字段声明改名与删除的引用维护**。
 *
 * 专门处理这两个作者操作（**不建通用引用框架**，也不做递归字符串替换）。
 *
 * 语义来源 `新规则书/编辑器能力/03-配置编译与试玩闭环.md`：
 * 改的是「所选定义内的**字段声明名称**」，不是显示标题、对象定义 id 或节点 id。
 */

/** 一处静态字段引用的位置。 */
export interface FieldUse {
  /** 引用所在的集合。 */
  collection: "queries" | "patterns";
  /** `queries[i].id` / `patterns[i].id`（缺失时用下标）。 */
  entryId: string;
  /** 精确定位到具体成员，便于作者找到并处理。 */
  where: string;
  /** 表达式节点引用时给出节点 id。 */
  nodeId?: string;
}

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

/** 表达式里的 read 节点是否指向 (definitionId, field)。 */
function readPointsAt(node: LooseRecord, definitionId: string, field: string): boolean {
  // 只有 read 节点承载静态字段引用；其余 kind 即使同名也不动
  if (text(node.kind) !== "read") return false;
  return text(node.readFrom) === definitionId && text(node.readField) === field;
}

/**
 * 列出某定义的某字段**全部静态引用**。
 *
 * 三条路径都必须扫到（漏掉任何一条，改名后规则就会指向不存在的字段）：
 * 1. `queries[*].expression.nodes[*]`（含**未连接出口**的 read 节点）
 * 2. `patterns[*].expression.nodes[*]`
 * 3. `queries[*].reads[*]`——`compiler._check_field_reads` 仍消费的独立声明
 *
 * 只读输入；**保留重复引用位置**（同一节点被多次引用也如实列出）。
 */
export function listDeclaredFieldUses(
  document: unknown,
  definitionId: string,
  field: string,
): FieldUse[] {
  const doc = asRecord(document) ?? {};
  const uses: FieldUse[] = [];

  const collect = (holder: string, entry: unknown, entryIndex: number) => {
    const row = asRecord(entry);
    if (!row) return;
    const entryId = text(row.id) || `#${entryIndex}`;

    // ① / ② 表达式读取节点
    const expression = asRecord(row.expression);
    const nodes = asArray(expression?.nodes);
    for (let i = 0; i < nodes.length; i += 1) {
      const node = asRecord(nodes[i]);
      if (!node) continue;
      if (!readPointsAt(node, definitionId, field)) continue;
      const nodeId = text(node.id) || `#${i}`;
      uses.push({
        collection: holder === "queries" ? "queries" : "patterns",
        entryId,
        where: `expression.nodes[${i}].readField`,
        nodeId,
      });
    }

    // ③ queries[*].reads[*]（patterns 的 reads 当前无消费语义，不列为引用）
    if (holder === "queries") {
      const reads = asArray(row.reads);
      for (let i = 0; i < reads.length; i += 1) {
        const read = asRecord(reads[i]);
        if (!read) continue;
        if (text(read.definitionId) !== definitionId) continue;
        if (text(read.field) !== field) continue;
        uses.push({
          collection: "queries",
          entryId,
          where: `reads[${i}].field`,
        });
      }
    }
  };

  asArray(doc.queries).forEach((entry, index) => collect("queries", entry, index));
  asArray(doc.patterns).forEach((entry, index) => collect("patterns", entry, index));
  return uses;
}

/** 定义里是否存在这个字段字符串（`fields` 必须是数组）。 */
function hasDeclaredField(
  definition: LooseRecord | undefined, field: string,
): boolean {
  const fields = asArray(definition?.fields);
  return fields.some((item) => item === field);
}

/** 找到目标定义（kind 必须是 real_state 或 player）。 */
function findFieldTarget(
  doc: LooseRecord, definitionId: string,
): LooseRecord | undefined {
  for (const raw of asArray(doc.definitions)) {
    const definition = asRecord(raw);
    if (!definition) continue;
    if (text(definition.id) !== definitionId) continue;
    const kind = text(definition.kind);
    if (kind !== "real_state" && kind !== "player") return undefined;
    return definition;
  }
  return undefined;
}

/**
 * 在 document 上把 (definitionId, field) 改名成 newField，并**同步全部静态引用**。
 *
 * 失败抛 `where: message`（与 `flowStateRename` 一致的局部模式）。
 * 成功返回**新 document**（不改入参），其余字段/扩展项/顺序保持。
 */
export function renameDeclaredFieldDocument(
  document: unknown,
  definitionId: string,
  field: string,
  newField: string,
): unknown {
  const doc = asRecord(document);
  if (!doc) throw new Error("document: 不是对象");

  const target = findFieldTarget(doc, definitionId);
  if (!target) {
    throw new Error(
      `definitions: 找不到可改名的定义「${definitionId}」（只支持 real_state/player）`);
  }
  if (!Array.isArray(target.fields)) {
    throw new Error(`definitions.${definitionId}.fields: 不是数组`);
  }
  if (!hasDeclaredField(target, field)) {
    throw new Error(
      `definitions.${definitionId}.fields: 没有字段「${field}」`);
  }

  // 新名沿**新增字段**的既定口径：trim 后必须非空
  const wanted = newField.trim();
  if (wanted === "") {
    throw new Error("newField: 新字段名不能为空");
  }
  // 原名输入视为成功不变（不做无意义写入，也不报成功修改）
  if (wanted === field) return document;
  // 同定义重名拒绝
  if (hasDeclaredField(target, wanted)) {
    throw new Error(
      `definitions.${definitionId}.fields: 已有字段「${wanted}」`);
  }

  // ---- 构造候选：定义与两个集合逐层保留扩展项 ----
  const definitions = asArray(doc.definitions).map((raw) => {
    const definition = asRecord(raw);
    if (!definition) return raw;
    if (definition !== target) return raw;
    // **字段数组是作者原始数据**：只替换精确相同的字符串项，
    // 保其余元素、顺序与非字符串扩展项；同一字符串重复出现时一起处理
    const fields = asArray(definition.fields).map(
      (item) => (item === field ? wanted : item));
    return { ...definition, fields };
  });

  /**
   * 改写一个 query/pattern 条目。
   *
   * **`rewriteQueryReads` 区分两个集合的引用范围**：
   * 只有 `queries[*].reads` 是编译器消费的独立声明，改名必须同步；
   * `patterns[*].reads` 当前**没有消费语义**，属于作者扩展数据，**必须原样保留**
   * （QA-EC08-FIELD03 就是漏了这个区分）。
   *
   * 两个集合的 **expression read 节点**都按同一规则更新。
   */
  const rewriteEntry = (raw: unknown, rewriteQueryReads: boolean): unknown => {
    const entry = asRecord(raw);
    if (!entry) return raw;

    // 记录**实际变更了什么**，返回时只设置这些属性，
    // 不给原本缺少 expression/reads 的条目新增 undefined 键
    let expressionChanged = false;
    let readsChanged = false;

    const expression = asRecord(entry.expression);
    let nextExpression = entry.expression;
    if (expression) {
      const nodes = asArray(expression.nodes).map((rawNode) => {
        const node = asRecord(rawNode);
        if (!node) return rawNode;
        if (!readPointsAt(node, definitionId, field)) return rawNode;
        expressionChanged = true;
        // 只换 readField；type 完整对象、id、args、位置全部保持
        return { ...node, readField: wanted };
      });
      if (expressionChanged) nextExpression = { ...expression, nodes };
    }

    let nextReads = entry.reads;
    // **只在 queries 上处理 reads**；patterns.reads 不动
    if (rewriteQueryReads && Array.isArray(entry.reads)) {
      nextReads = asArray(entry.reads).map((rawRead) => {
        const read = asRecord(rawRead);
        if (!read) return rawRead;
        if (text(read.definitionId) !== definitionId) return rawRead;
        if (text(read.field) !== field) return rawRead;
        readsChanged = true;
        return { ...read, field: wanted };
      });
    }

    if (!expressionChanged && !readsChanged) return raw;

    // 只挂真正变了的属性
    const next: LooseRecord = { ...entry };
    if (expressionChanged) next.expression = nextExpression;
    if (readsChanged) next.reads = nextReads;
    return next;
  };

  const queries = asArray(doc.queries).map((entry) => rewriteEntry(entry, true));
  const patterns = asArray(doc.patterns).map((entry) => rewriteEntry(entry, false));

  return { ...doc, definitions, queries, patterns };
}

/**
 * EC-NEXT-30 30-1：删除一个**未被静态引用**的字段声明。
 *
 * - 只作用于 `real_state`/`player`；
 * - **有引用就定位拒绝**，并把全部引用位置写进错误（界面可逐条显示）；
 *   判断包含**闲置 read 节点**与 `queries.reads`——不因当前流程未用就放行；
 * - 无引用时**仅过滤 `fields` 中 `=== field` 的字符串项**，
 *   保其余条目、顺序、`body` 与所有图；**删完为空数组合法**，定义本身保留；
 * - **不级联**删节点/查询/规则，也不调用 `removeDefinition`。
 *
 * 失败抛 `where: message`（与改名同一局部模式）。
 */
export function removeDeclaredFieldDocument(
  document: unknown,
  definitionId: string,
  field: string,
): unknown {
  const doc = asRecord(document);
  if (!doc) throw new Error("document: 不是对象");

  const target = findFieldTarget(doc, definitionId);
  if (!target) {
    throw new Error(
      `definitions: 找不到可删除字段的定义「${definitionId}」（只支持 real_state/player）`);
  }
  if (!Array.isArray(target.fields)) {
    throw new Error(`definitions.${definitionId}.fields: 不是数组`);
  }
  if (!hasDeclaredField(target, field)) {
    // 不能"删不到也成功"
    throw new Error(
      `definitions.${definitionId}.fields: 没有字段「${field}」，无法删除`);
  }

  // **有引用就拒绝**：把全部位置作为诊断内容返回（不修改文档）
  const uses = listDeclaredFieldUses(doc, definitionId, field);
  if (uses.length > 0) {
    const listed = uses.map((use) => `${use.entryId}@${use.where}`).join("、");
    throw new Error(
      `uses: 字段「${field}」仍被 ${uses.length} 处静态引用，先改源或移除读取节点：${listed}`);
  }

  // 无引用：只过滤精确相同的字符串项，其余原样保留
  const definitions = asArray(doc.definitions).map((raw) => {
    const definition = asRecord(raw);
    if (!definition || definition !== target) return raw;
    const fields = asArray(definition.fields).filter((item) => item !== field);
    return { ...definition, fields };
  });

  return { ...doc, definitions };
}
