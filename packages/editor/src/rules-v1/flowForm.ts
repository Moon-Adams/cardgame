/**
 * EC-06 最小流程表单（编辑器侧）。
 *
 * 补齐「流程」这一类能力的作者入口：流程标识、实状态序列（首项为入口）、
 * 当前状态选择。表单产出补丁交给 `AuthorSession` 应用，不直接改配置对象。
 *
 * 结构依据 0.2.0 `author-package.schema.json#/$defs/FlowDefinition`：
 * 编译器与运行端使用 `id` 与 `states`，`states` 首项是入口状态。
 */

import type { FlowDefinition } from "@cardgame/project-model/rules-v1";

export interface FlowForm {
  id: string;
  /** 实状态定义 id 序列；首项为入口。 */
  states: string[];
}

export interface FlowDiagnostic {
  where: string;
  message: string;
}

/** 读取流程为表单值；缺失时返回空白表单，便于新建。 */
export function readFlowForm(flow: FlowDefinition | undefined): FlowForm {
  if (!flow) return { id: "", states: [] };
  return { id: flow.id, states: [...(flow.states ?? [])] };
}

/** 表单值 → 流程声明（不改运行代码，只产出配置）。 */
export function applyFlowForm(form: FlowForm): FlowDefinition {
  // 与 `checkFlowForm`、`entryState` 消费**同一套取值**：trim 但不去空项。
  // 空项会被 check 报错，若这里静默过滤，就会出现「检查通过、保存却不同」的错位。
  return { id: form.id.trim(), states: form.states.map((item) => item.trim()) };
}

/** 保存前检查：错误要能定位到具体字段。 */
export function checkFlowForm(form: FlowForm, existing: readonly string[] = []): FlowDiagnostic[] {
  const problems: FlowDiagnostic[] = [];
  const id = form.id.trim();
  if (!id) {
    problems.push({ where: "id", message: "flow needs an id" });
  } else if (existing.includes(id)) {
    problems.push({ where: "id", message: `flow ${id} already exists` });
  }
  // 逐项检查、**保留原下标**：空项必须报出它在 states 里的位置，
  // 否则作者看不出是哪一项空（QA-EC06-01）。
  form.states.forEach((item, index) => {
    if (!item.trim()) {
      problems.push({
        where: `states[${index}]`,
        message: `state at index ${index} is blank`,
      });
    }
  });
  if (form.states.length === 0) {
    problems.push({ where: "states", message: "flow needs at least one state" });
  }
  // 同一状态定义可以出现多次：列表重复本身**不触发重入**，只有真正
  // `enter_state` 才分配新实例身份（见 docs/15）。因此这里不禁止重复，
  // 但也不声称“重复就是重入”。
  return problems;
}

/**
 * 入口状态：`states` 的**原首项**（trim 后）。
 *
 * 首项为空时返回 `undefined` 表示「未就绪」——**不把第二项提升为入口**（R29-01b）。
 * 运行端初始化读的就是首项，预览若跳过空项，作者看到的入口和实际保存的入口就会不同。
 */
export function entryState(form: FlowForm): string | undefined {
  if (form.states.length === 0) return undefined;
  const first = form.states[0]?.trim();
  if (!first) return undefined;
  return first;
}

/**
 * 追加一个实状态。允许把**同一状态定义**再次加入——
 * 但列表重复本身**不触发重入**：重入是运行期 `enter_state` 的行为，
 * 只有真正进入才产生新的实例身份。
 */
export function appendState(form: FlowForm, state: string): FlowForm {
  const value = state.trim();
  if (!value) return { ...form, states: [...form.states] };
  return { ...form, states: [...form.states, value] };
}

/** 删除指定下标的实状态；入口状态不可删除。 */
export function removeState(form: FlowForm, index: number): FlowForm {
  if (index <= 0 || index >= form.states.length) return { ...form, states: [...form.states] };
  const states = [...form.states];
  states.splice(index, 1);
  return { ...form, states };
}
