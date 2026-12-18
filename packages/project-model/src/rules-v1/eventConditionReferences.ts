/**
 * EC-NEXT-R184-77①：**已配置事件条件的状态改名计划**（纯函数，不改入参）。
 *
 * 背景：76 把条件保存成**内联快照**（`event.condition.graph` 是 `ExpressionGraph` 的拷贝），
 * 所以 `flowStateRename.ts` 既有的"改 queries/patterns 的 exits"**碰不到这份快照** ——
 * 快照会留着旧状态名，与改名后的 `event.binding`/`control` 脱节。
 *
 * B 决定（agent_decided）：
 * - **不改布尔判定内容**；只精确更新 `condition.graph.exits` 里
 *   **`flow` 命中**且 **`state`/`target` 等于旧名**的字段；
 * - **节点 `literal`/`read` 字段和未知扩展字符串保持原样**（不递归替换字符串）；
 * - 复杂多出口、`else`、其他 `basis`、无法识别的图 → **具名拒绝并保原文**；
 * - 跨流程共享事件沿 75 的统一检查继续拒绝（**不能因为图可维护就放宽**）。
 *
 * 本片只维护 **76 实际产出的单普通出口图**；完整图维护按批准范围后续补。
 */

interface LooseRecord {
  [key: string]: unknown;
}

/** 与 `eventConditionForm.ts` 同一形状的定位诊断。 */
export interface ConditionRenameDiagnostic {
  where: string;
  message: string;
}

export interface ConditionRenamePlan {
  ok: boolean;
  /** 成功时是**新的图副本**；无变化时是入参同一个对象（不含改动）。 */
  graph: unknown;
  changed: boolean;
  diagnostics: ConditionRenameDiagnostic[];
}

function asArray(value: unknown): LooseRecord[] {
  return Array.isArray(value) ? (value as LooseRecord[]) : [];
}

function text(value: unknown): string {
  return typeof value === "string" ? value : "";
}

function isPlainObject(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function reject(where: string, message: string): ConditionRenamePlan {
  return { ok: false, graph: null, changed: false,
           diagnostics: [{ where, message }] };
}

/**
 * 计划一次状态改名对**单个事件条件图**的影响。
 *
 * @param event   事件对象（只读；不会被修改）
 * @param flowId  正在改名的流程
 * @param oldName 旧状态名
 * @param newName 新状态名
 */
export function planEventConditionStateRename(
  event: unknown,
  flowId: string,
  oldName: string,
  newName: string,
): ConditionRenamePlan {
  const wantedFlow = text(flowId);
  const from = text(oldName);
  const to = text(newName);
  if (wantedFlow === "") return reject("flowId", "需要明确的流程 id");
  if (from === "") return reject("stateId", "需要明确的状态名");
  if (to === "") return reject("newId", "新状态名不能为空");

  const eventRecord = isPlainObject(event) ? event : null;
  if (eventRecord === null) return reject("event", "事件不是对象");

  const condition = eventRecord.condition;
  // **没有条件就无需维护**（不是失败）
  if (!isPlainObject(condition) || !("graph" in condition)) {
    return { ok: true, graph: null, changed: false, diagnostics: [] };
  }

  const rawGraph = condition.graph;
  if (!isPlainObject(rawGraph)) {
    return reject("condition.graph",
      "事件条件的 graph 不是对象，无法安全改名（先修好或清除它）");
  }

  // ---- basis：本片只维护 committed_state ----
  const basis = text(rawGraph.basis);
  if (basis !== "committed_state") {
    return reject("condition.graph.basis",
      `事件条件的 basis 是「${basis || "未声明"}」，本片只维护 committed_state`);
  }

  // ---- nodes 必须是数组 ----
  if (!Array.isArray(rawGraph.nodes)) {
    return reject("condition.graph.nodes", "事件条件的 nodes 不是数组");
  }
  const nodes = asArray(rawGraph.nodes);

  // ---- exits：必须恰一个**普通**出口 ----
  const exits = asArray(rawGraph.exits);
  if (exits.length === 0) {
    return reject("condition.graph.exits",
      "事件条件没有出口，无法确定要改哪一条");
  }
  if (exits.length > 1) {
    return reject("condition.graph.exits",
      `事件条件有 ${exits.length} 个出口；本片只维护单普通出口图，`
      + "多出口/else 暂不改名");
  }
  const exit = exits[0]!;
  if (exit.isElse === true) {
    return reject("condition.graph.exits",
      "事件条件的出口是 else 出口；本片只维护单普通出口图");
  }

  // ---- 出口的 condition 必须指向唯一的 bool 节点 ----
  const conditionId = text(exit.condition);
  if (conditionId === "") {
    return reject("condition.graph.exits",
      "事件条件的出口没有 condition 节点 id");
  }
  const matches = nodes.filter((one) => text(one.id) === conditionId);
  if (matches.length !== 1) {
    return reject("condition.graph.nodes",
      matches.length === 0
        ? `出口的 condition 节点「${conditionId}」在 nodes 里不存在`
        : `出口的 condition 节点「${conditionId}」在 nodes 里出现 ${matches.length} 次`);
  }
  const node = matches[0]!;
  const nodeType = isPlainObject(node.type) ? text(node.type.type) : "";
  if (nodeType !== "bool") {
    return reject("condition.graph.nodes",
      `出口的 condition 节点「${conditionId}」类型是「${nodeType || "未声明"}」，`
      + "事件条件必须是布尔节点");
  }

  // ---- 出口归属必须与原事件一致（否则是失配图，不该悄悄改）----
  const binding = isPlainObject(eventRecord.binding) ? eventRecord.binding : {};
  const control = isPlainObject(eventRecord.control) ? eventRecord.control : {};
  const liveSource = text(binding.state);
  const liveTarget = text(control.transition);
  if (text(exit.flow) !== wantedFlow) {
    return reject("condition.graph.exits",
      `事件条件的出口 flow 是「${text(exit.flow)}」，与流程「${wantedFlow}」不一致`);
  }
  if (text(exit.state) !== liveSource) {
    return reject("condition.graph.exits",
      `事件条件的出口 state 是「${text(exit.state)}」，与事件源状态「${liveSource}」不一致`);
  }
  if (text(exit.target) !== liveTarget) {
    return reject("condition.graph.exits",
      `事件条件的出口 target 是「${text(exit.target)}」，与事件目标「${liveTarget}」不一致`);
  }

  // ---- 是否受影响 ----
  const hitsState = text(exit.state) === from;
  const hitsTarget = text(exit.target) === from;
  if (!hitsState && !hitsTarget) {
    // **不受影响**：原图原样返回，不算变化
    return { ok: true, graph: rawGraph, changed: false, diagnostics: [] };
  }

  // ---- 在**深拷贝**上只改 state/target ----
  const next = JSON.parse(JSON.stringify(rawGraph)) as LooseRecord;
  const nextExits = asArray(next.exits);
  const nextExit = nextExits[0]!;
  if (text(nextExit.state) === from) nextExit.state = to;
  if (text(nextExit.target) === from) nextExit.target = to;

  return { ok: true, graph: next, changed: true, diagnostics: [] };
}
