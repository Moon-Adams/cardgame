/** AuthorPackage 编辑会话（TASK-07）：apply/undo/redo/snapshot/export/import。

复用 legacy ProjectSession 的补丁与快照模式；每个补丁对 AuthorPackage 做不可变更新，
并同步更新引用（重命名/移除定义时更新 invocations 的 receiver 引用）。
 */
import type {
  AuthorPackage,
  Definition,
  FlowDefinition,
  InputRoundDeclaration,
  Presentation,
} from "./types.ts";
import {
  removeDeclaredFieldDocument,
  renameDeclaredFieldDocument,
} from "./declaredFieldEdit.ts";
import {
  editQueryReadDocument,
  type QueryReadEdit,
} from "./queryReadEdit.ts";
import { renameFlowStateDocument } from "./flowStateRename.ts";

export type Patch =
  | { type: "addDefinition"; definition: Definition }
  | { type: "updateDefinition"; id: string; patch: Partial<Definition> }
  | { type: "removeDefinition"; id: string }
  | { type: "renameDefinition"; id: string; newId: string }
  // EC-05：判定节点与正常出口的编辑（作者改阈值/比较符/目标后保存重载）
  | {
      type: "setExpression";
      expressionId: string;
      graph: unknown;
      collection?: "queries" | "patterns";
    }
  | {
      type: "updateExpressionNode";
      expressionId: string;
      nodeId: string;
      patch: Record<string, unknown>;
      collection?: "queries" | "patterns";
    }
  | { type: "addFlow"; flow: FlowDefinition }
  /**
   * EC-NEXT-12 12-1：**仅追加一条查询**（给已有状态配首个条件图）。
   *
   * 复用 `addFlowWithQuery` 的查询 id 非空/冲突检查；失败不写文档。
   * **不把 `setExpression` 改成"找不到则创建"** —— 写入与修改保持两条命令。
   */
  | { type: "addQuery"; query: { id: string; expression: unknown } }
  /**
   * EC-NEXT-15 15-1：**移除一条查询图**。
   *
   * 只定义 queries 集合的删除：不泛化任意集合、不扫字符串替换、
   * **不级联删对象或状态**、不动 flows/inputRounds/definitions/events/invocations。
   */
  | { type: "removeQuery"; queryId: string }
  /**
   * EC-NEXT-16 16-1：**给查询图改名**。
   *
   * 只改目标条目的 `id`；保留 `expression` 与未知扩展字段、其他集合。
   * **不自动扫描/改写任意同名字符串**——不另改出口 id 或节点 id。
   */
  | { type: "renameQuery"; queryId: string; newId: string }
  /**
   * EC-NEXT-20 20-1：**给所选流程的状态改名**（同流程全部出现位置）。
   *
   * 委托纯函数 `flowStateRename.renameFlowStateDocument` 一次返回候选；
   * 共享事件冲突等不支持情形抛定位错误、文档不变。
   */
  | { type: "renameFlowState"; flowId: string; stateId: string; newId: string }
  | {
      /** EC-NEXT-29 29-2：改字段声明名并同步全部静态引用（**一次成型**）。 */
      type: "renameDefinitionField";
      definitionId: string;
      field: string;
      newField: string;
    }
  | {
      /** EC-NEXT-30 30-2：删除未被引用的字段声明（**一次成型**）。 */
      type: "removeDefinitionField";
      definitionId: string;
      field: string;
    }
  | {
      /** EC-NEXT-31 31-2：编辑当前查询的静态读取声明（**一次成型**）。 */
      type: "editQueryRead";
      queryId: string;
      edit: QueryReadEdit;
    }
  | {
      /** EC-NEXT-33 33-1：只合并 name/description/tags 到 metadata（**一次成型**）。 */
      type: "setProjectMetadataFields";
      name: string;
      description: string;
      tags: string[];
    }
  | {
      /** EC-NEXT-34：替换整份布局（**已验证**的候选，一次动作）。 */
      type: "setPresentation";
      presentation: Presentation;
    }
  /**
   * EC-NEXT-11 11-1：**原子**新建「一条流程 + 绑定它入口的条件图」。
   *
   * 先校验两项（流程重名/非空状态、查询 id 不与既有冲突），
   * **再在同一个返回文档里追加 flows 与 queries**——
   * 所以失败不会留下"半个创建"，也不需要通用事务层。
   *
   * 这是**内部作者 API**：不增加任何机器 schema 字段。
   */
  | {
      type: "addFlowWithQuery";
      flow: FlowDefinition;
      query: { id: string; expression: unknown };
    }
  | { type: "updateFlow"; id: string; patch: Partial<FlowDefinition> }
  /**
   * 新增或替换一条输入收集声明。
   *
   * **必须带 `flowId`**：声明是 `flow.inputRounds`，不是作者包顶层数组。
   * 同 `id` 已存在时按 `id` 替换，否则追加。
   */
  | {
      type: "setInputRound";
      flowId: string;
      declaration: InputRoundDeclaration;
    }
  /** 删除一条输入收集声明。 */
  | { type: "removeInputRound"; flowId: string; id: string }
  | {
      type: "updateFlowExit";
      expressionId: string;
      exitId: string;
      patch: Record<string, unknown>;
      collection?: "queries" | "patterns";
    };

function clone<T>(v: T): T {
  return JSON.parse(JSON.stringify(v)) as T;
}

// 语义引用键：值等于定义 ID 时随改名更新。
const REFERENCE_KEYS = new Set(["instanceId", "region", "objectRef", "definitionId", "player", "member"]);

function _rewriteRefs(node: unknown, fromId: string, toId: string): unknown {
  if (Array.isArray(node)) return node.map((x) => _rewriteRefs(x, fromId, toId));
  if (node && typeof node === "object") {
    const out: Record<string, unknown> = {};
    for (const [k, v] of Object.entries(node as Record<string, unknown>)) {
      if (REFERENCE_KEYS.has(k) && v === fromId) out[k] = toId;
      else if (k === "members" && Array.isArray(v)) {
        out[k] = v.map((x) => (x === fromId ? toId : x));
      } else out[k] = _rewriteRefs(v, fromId, toId);
    }
    return out;
  }
  return node;
}

interface ExpressionEntry {
  id?: string;
  expression?: {
    nodes?: Array<Record<string, unknown>>;
    exits?: Array<Record<string, unknown>>;
    [key: string]: unknown;
  };
  [key: string]: unknown;
}

function _collection(collection: "queries" | "patterns" = "queries"): string {
  return collection;
}

/** 找到（或创建）指定 id 的表达式条目下标。 */
function _findExpression(list: ExpressionEntry[], expressionId: string): number {
  return list.findIndex((item) => item && item.id === expressionId);
}

function _withExpressionPatch(
  doc: AuthorPackage,
  patch: Extract<Patch, { expressionId: string }>,
  mutate: (entry: ExpressionEntry) => void,
): AuthorPackage {
  const key = _collection(patch.collection);
  const list = clone(((doc as unknown as Record<string, unknown>)[key] ?? []) as ExpressionEntry[]);
  const index = _findExpression(list, patch.expressionId);
  if (index < 0) {
    throw new Error(`expression ${patch.expressionId} not found in ${key}`);
  }
  const entry = list[index];
  if (entry === undefined) {
    throw new Error(`expression ${patch.expressionId} could not be resolved`);
  }
  if (!entry.expression) {
    entry.expression = { nodes: [], exits: [] };
  }
  mutate(entry);
  const next = clone(doc) as unknown as Record<string, unknown>;
  next[key] = list;
  return next as unknown as AuthorPackage;
}

function applyPatch(doc: AuthorPackage, patch: Patch): AuthorPackage {
/**
 * 40-4：收集布局里**引用某物料定义**的元素（只扫 `binding.appearance.definitionRef`）。
 *
 * **不做全图引用框架**——只这一个字段，返回带 form/face 的定位串供诊断用。
 */
function _appearanceRefsOf(doc: AuthorPackage, definitionId: string): string[] {
  const presentation = (doc as unknown as { presentation?: unknown }).presentation;
  const elements = (presentation && typeof presentation === "object"
    && !Array.isArray(presentation))
    ? (presentation as { elements?: unknown }).elements : undefined;
  if (!Array.isArray(elements)) return [];
  const found: string[] = [];
  for (const [index, raw] of elements.entries()) {
    if (!raw || typeof raw !== "object" || Array.isArray(raw)) continue;
    const element = raw as { id?: unknown; binding?: unknown };
    const binding = (element.binding && typeof element.binding === "object"
      && !Array.isArray(element.binding)) ? element.binding as { appearance?: unknown } : null;
    if (!binding || !Object.prototype.hasOwnProperty.call(binding, "appearance")) continue;
    const appearance = binding.appearance;
    if (!appearance || typeof appearance !== "object" || Array.isArray(appearance)) continue;
    const ref = (appearance as { definitionRef?: unknown }).definitionRef;
    if (!ref || typeof ref !== "object" || Array.isArray(ref)) continue;
    const refId = (ref as { id?: unknown }).id;
    if (typeof refId !== "string" || refId !== definitionId) continue;
    const formId = typeof (appearance as { formId?: unknown }).formId === "string"
      ? (appearance as { formId: string }).formId : "";
    const faceId = typeof (appearance as { faceId?: unknown }).faceId === "string"
      ? (appearance as { faceId: string }).faceId : "";
    const elementId = typeof element.id === "string" ? element.id : `#${index}`;
    found.push(`${elementId}（${formId}/${faceId}）`);
  }
  return found;
}

  switch (patch.type) {
    case "setInputRound": {
      // 声明挂在 flow 上：先按 flowId 定位，再按 id 增/替。
      const target = (doc.flows ?? []).find((flow) => flow.id === patch.flowId);
      if (!target) {
        throw new Error(`setInputRound: unknown flow ${patch.flowId}`);
      }
      const current = target.inputRounds ?? [];
      const index = current.findIndex((item) => item.id === patch.declaration.id);
      const nextRounds = index >= 0
        ? current.map((item, i) => (i === index ? patch.declaration : item))
        : [...current, patch.declaration];
      const nextFlow: FlowDefinition = { ...target, inputRounds: nextRounds };
      return {
        ...doc,
        flows: (doc.flows ?? []).map((flow) =>
          flow.id === patch.flowId ? nextFlow : flow),
      };
    }
    case "removeInputRound": {
      const target = (doc.flows ?? []).find((flow) => flow.id === patch.flowId);
      if (!target) {
        throw new Error(`removeInputRound: unknown flow ${patch.flowId}`);
      }
      const current = target.inputRounds ?? [];
      const nextRounds = current.filter((item) => item.id !== patch.id);
      const nextFlow: FlowDefinition = { ...target, inputRounds: nextRounds };
      return {
        ...doc,
        flows: (doc.flows ?? []).map((flow) =>
          flow.id === patch.flowId ? nextFlow : flow),
      };
    }
    case "addFlow": {
      const flows = [...((doc.flows ?? []) as FlowDefinition[])];
      if (flows.some((item) => item.id === patch.flow.id)) {
        throw new Error(`flow ${patch.flow.id} already exists`);
      }
      if (!patch.flow.states || patch.flow.states.length === 0) {
        throw new Error(`flow ${patch.flow.id} needs at least one state`);
      }
      flows.push(clone(patch.flow));
      return { ...doc, flows } as AuthorPackage;
    }
    case "renameFlowState": {
      // 20-1：委托纯函数；失败抛错，调用方保留原文档
      return renameFlowStateDocument(
        doc as never,
        patch.flowId,
        patch.stateId,
        patch.newId,
      ) as AuthorPackage;
    }
    case "renameDefinitionField": {
      // 29-2：**单次委托纯函数**——一次得到完整候选，只返回一份新文档。
      // 不串联 updateDefinition + 若干 updateExpressionNode（会让配置经历半改状态）。
      return renameDeclaredFieldDocument(
        doc as never,
        patch.definitionId,
        patch.field,
        patch.newField,
      ) as AuthorPackage;
    }
    case "removeDefinitionField": {
      // 30-2：**单次委托纯函数**——一次得到完整候选，只返回一份新文档
      return removeDeclaredFieldDocument(
        doc as never,
        patch.definitionId,
        patch.field,
      ) as AuthorPackage;
    }
    case "editQueryRead": {
      // 31-2：**单次委托纯函数**——一次得到完整候选
      return editQueryReadDocument(
        doc as never,
        patch.queryId,
        patch.edit,
      ) as AuthorPackage;
    }
    case "setProjectMetadataFields": {
      // 33-1：**只合并这三个属性**；其他已存属性、身份与版本全部保持
      const currentMetadata = doc.metadata;
      let base: Record<string, unknown>;
      if (currentMetadata === undefined) {
        base = {};                                  // metadata 缺省则创建
      } else if (currentMetadata && typeof currentMetadata === "object"
                 && !Array.isArray(currentMetadata)) {
        base = { ...(currentMetadata as Record<string, unknown>) };
      } else {
        // **已有非对象给诊断并保文档**，不静默覆盖导入异常
        throw new Error("metadata: 现有 metadata 不是对象，拒绝覆盖");
      }
      const next = {
        ...doc,
        metadata: {
          ...base,
          name: patch.name,
          description: patch.description,
          tags: [...patch.tags],
        },
      } as AuthorPackage;
      // **不自动递增 revision**
      return next;
    }
    case "setPresentation": {
      // 34-2：**深拷贝**候选后只换 presentation；其他包属性与 revision 不动
      const cloned = JSON.parse(JSON.stringify(patch.presentation)) as Presentation;
      const next = { ...doc, presentation: cloned } as AuthorPackage;
      return next;
    }

    case "renameQuery": {
      // 16-1：只改目标 id；newId 沿 addQuery 的 trim/非空/唯一口径
      const list = [...((doc.queries ?? []) as Array<{ id?: string; [key: string]: unknown }>)];
      const from = String(patch.queryId ?? "").trim();
      const to = String(patch.newId ?? "").trim();
      if (!from) throw new Error("query needs an id");
      if (!to) throw new Error("new query id cannot be empty");
      const at = list.findIndex((one) => String(one.id ?? "") === from);
      if (at < 0) throw new Error(`query ${from} not found`);
      // 改为原 id：视为成功不变（不报「已存在」）
      if (to !== from
          && list.some((one, index) => index !== at && String(one.id ?? "") === to)) {
        throw new Error(`query ${to} already exists`);
      }
      const renamed = { ...list[at], id: to };
      list[at] = renamed;
      // 只动 queries；expression 与未知扩展字段随 `...list[at]` 保留
      return { ...doc, queries: list } as AuthorPackage;
    }
    case "removeQuery": {
      // 15-1：只移除 queries 中对应条目；其他集合与字段原样
      const list = [...((doc.queries ?? []) as Array<{ id?: string }>)];
      const wanted = String(patch.queryId ?? "").trim();
      if (!wanted) {
        throw new Error("query needs an id");
      }
      const at = list.findIndex((one) => String(one.id ?? "") === wanted);
      if (at < 0) {
        throw new Error(`query ${wanted} not found`);
      }
      list.splice(at, 1);
      // 允许删到空 queries（可保存工程；运行没有图时停留）
      return { ...doc, queries: list } as AuthorPackage;
    }
    case "addQuery": {
      // 12-1：与 addFlowWithQuery 用**同一套**检查口径
      const queries = [...((doc.queries ?? []) as Array<{ id?: string }>)];
      const id = patch.query?.id;
      if (typeof id !== "string" || id.trim() === "") {
        throw new Error("query needs an id");
      }
      if (queries.some((item) => String(item.id ?? "") === id)) {
        throw new Error(`query ${id} already exists`);
      }
      queries.push({ id, expression: clone(patch.query.expression) } as never);
      // 只动 queries；flows 与其他字段原样保留
      return { ...doc, queries } as AuthorPackage;
    }
    case "addFlowWithQuery": {
      // 11-1：**先检查两项**，再一次性追加——失败不留半个创建。
      const flows = [...((doc.flows ?? []) as FlowDefinition[])];
      if (flows.some((item) => item.id === patch.flow.id)) {
        throw new Error(`flow ${patch.flow.id} already exists`);
      }
      if (!patch.flow.states || patch.flow.states.length === 0) {
        throw new Error(`flow ${patch.flow.id} needs at least one state`);
      }

      const queries = [...((doc.queries ?? []) as Array<{ id?: string }>)];
      const queryId = patch.query?.id;
      if (typeof queryId !== "string" || queryId.trim() === "") {
        throw new Error("query needs an id");
      }
      // 沿用现有查询 id 定位口径：同 id 即冲突（不静默覆盖）
      if (queries.some((item) => String(item.id ?? "") === queryId)) {
        throw new Error(`query ${queryId} already exists`);
      }

      // 两项都通过后才构造返回：flows 与 queries 在**同一次**返回里追加
      flows.push(clone(patch.flow));
      queries.push({
        id: queryId,
        expression: clone(patch.query.expression),
      } as never);
      return { ...doc, flows, queries } as AuthorPackage;
    }
    case "updateFlow": {
      let found = false;
      const flows = ((doc.flows ?? []) as FlowDefinition[]).map((item) => {
        if (item.id !== patch.id) return item;
        found = true;
        const next = { ...item, ...clone(patch.patch) } as FlowDefinition;
        if (!next.states || next.states.length === 0) {
          throw new Error(`flow ${patch.id} needs at least one state`);
        }
        return next;
      });
      if (!found) throw new Error(`flow ${patch.id} not found`);
      return { ...doc, flows } as AuthorPackage;
    }
    case "setExpression":
      return _withExpressionPatch(doc, patch, (entry) => {
        entry.expression = clone(patch.graph) as ExpressionEntry["expression"];
      });
    case "updateExpressionNode":
      return _withExpressionPatch(doc, patch, (entry) => {
        const nodes = (entry.expression?.nodes ?? []) as Array<Record<string, unknown>>;
        const target = nodes.find((node) => node.id === patch.nodeId);
        if (!target) throw new Error(`node ${patch.nodeId} not found`);
        Object.assign(target, clone(patch.patch));
        entry.expression = { ...entry.expression, nodes };
      });
    case "updateFlowExit":
      return _withExpressionPatch(doc, patch, (entry) => {
        const exits = (entry.expression?.exits ?? []) as Array<Record<string, unknown>>;
        const target = exits.find((item) => item.id === patch.exitId);
        if (!target) throw new Error(`exit ${patch.exitId} not found`);
        Object.assign(target, clone(patch.patch));
        entry.expression = { ...entry.expression, exits };
      });
    case "addDefinition": {
      if (doc.definitions?.some((d) => d.id === patch.definition.id)) {
        throw new Error(`definition ${patch.definition.id} already exists`);
      }
      return { ...doc, definitions: [...(doc.definitions ?? []), patch.definition] };
    }
    case "updateDefinition": {
      // QA-R3-10：普通 update 禁止改 ID，改名走 renameDefinition
      if (patch.patch && "id" in patch.patch && patch.patch.id !== patch.id) {
        throw new Error("updateDefinition cannot change id; use renameDefinition");
      }
      const defs = (doc.definitions ?? []).map((d) =>
        d.id === patch.id ? { ...d, ...patch.patch } : d,
      );
      return { ...doc, definitions: defs };
    }
    case "removeDefinition": {
      // 40-4：**仍被布局使用的定义具名拒绝**，作者先解除引用
      const appearances = _appearanceRefsOf(doc, patch.id);
      if (appearances.length > 0) {
        throw new Error(
          `definition ${patch.id} is referenced by layout elements: `
          + `${appearances.join("、")}；请先在布局里解除牌面引用`,
        );
      }
      const defs = (doc.definitions ?? []).filter((d) => d.id !== patch.id);
      // 接收者被删除后该调用无法解析：**删掉这条调用**，而不是留下半条
      // `receiverBinding: null` 的记录——后者既不符合声明的形状，也会让下游误以为调用还在。
      const invocations = (doc.invocations ?? []).filter(
        (inv) => inv.receiverBinding?.instanceId !== patch.id,
      );
      return { ...doc, definitions: defs, invocations };
    }
    case "renameDefinition": {
      // QA-R3-10：新 ID 不得与既有其他定义冲突
      if (patch.newId !== patch.id &&
          (doc.definitions ?? []).some((d) => d.id === patch.newId)) {
        throw new Error(`definition ${patch.newId} already exists`);
      }
      const defs = (doc.definitions ?? []).map((d) =>
        d.id === patch.id ? { ...d, id: patch.newId } : d,
      );
      // QA-R3-10/R03：同步接收者、参数 members/target、actorSelector、initialSetup 的引用
      const invocations = (doc.invocations ?? []).map(
        (inv) => _rewriteRefs(inv, patch.id, patch.newId) as typeof inv,
      );
      const initialSetup = doc.initialSetup
        ? (_rewriteRefs(doc.initialSetup, patch.id, patch.newId) as Record<string, unknown>)
        : doc.initialSetup;
      // 40-4：**改名原子维护** `binding.appearance.definitionRef.id`
      // （只改这一个字段；form/face 与其他 binding 成员、元素几何一律不动）
      const presentationRaw = (doc as unknown as { presentation?: unknown }).presentation;
      let presentation = presentationRaw;
      if (presentationRaw && typeof presentationRaw === "object"
          && !Array.isArray(presentationRaw)) {
        const holder = presentationRaw as { elements?: unknown };
        if (Array.isArray(holder.elements)) {
          const nextElements = holder.elements.map((raw) => {
            if (!raw || typeof raw !== "object" || Array.isArray(raw)) return raw;
            const element = raw as { binding?: unknown };
            const binding = (element.binding && typeof element.binding === "object"
              && !Array.isArray(element.binding))
              ? element.binding as { appearance?: unknown } : null;
            if (!binding || !Object.prototype.hasOwnProperty.call(binding, "appearance")) {
              return raw;
            }
            const appearance = binding.appearance;
            if (!appearance || typeof appearance !== "object" || Array.isArray(appearance)) {
              return raw;
            }
            const ref = (appearance as { definitionRef?: unknown }).definitionRef;
            if (!ref || typeof ref !== "object" || Array.isArray(ref)) return raw;
            if ((ref as { id?: unknown }).id !== patch.id) return raw;
            return {
              ...(raw as Record<string, unknown>),
              binding: {
                ...binding,
                appearance: {
                  ...(appearance as Record<string, unknown>),
                  definitionRef: { ...(ref as Record<string, unknown>), id: patch.newId },
                },
              },
            };
          });
          presentation = { ...(presentationRaw as Record<string, unknown>),
            elements: nextElements };
        }
      }
      return { ...doc, definitions: defs, invocations, initialSetup,
        presentation: presentation as unknown as typeof doc.presentation };
    }
  }
}

export class AuthorSession {
  private history: AuthorPackage[];
  private index: number;

  constructor(initial: AuthorPackage) {
    this.history = [clone(initial)];
    this.index = 0;
  }

  get current(): AuthorPackage {
    // QA-R3-11：返回深拷贝，避免外部修改当前历史对象
    return clone(this.history[this.index]!);
  }

  get canUndo(): boolean {
    return this.index > 0;
  }

  get canRedo(): boolean {
    return this.index < this.history.length - 1;
  }

  apply(patch: Patch): AuthorPackage {
    const next = applyPatch(this.current, patch);
    this.history = this.history.slice(0, this.index + 1);
    this.history.push(clone(next));
    this.index += 1;
    return next;
  }

  undo(): AuthorPackage {
    if (!this.canUndo) throw new Error("nothing to undo");
    this.index -= 1;
    return this.current;
  }

  redo(): AuthorPackage {
    if (!this.canRedo) throw new Error("nothing to redo");
    this.index += 1;
    return this.current;
  }

  snapshot(): AuthorPackage {
    return clone(this.current);
  }

  exportDocument(): string {
    return JSON.stringify(this.current, null, 2);
  }

  static importDocument(json: string): AuthorSession {
    return new AuthorSession(JSON.parse(json) as AuthorPackage);
  }
}
