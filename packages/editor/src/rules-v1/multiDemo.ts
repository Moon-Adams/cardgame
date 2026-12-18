/**
 * EC-NEXT-02 02-3 / EC-NEXT-03 03-4 · 多区域与多查询的演示包工厂。
 *
 * 为什么单独一个文件：这两个工厂是**纯数据**（不碰 `PageState` 内部），
 * 放在这里可以在 `pageState.ts` 受验锁定期间先完成，
 * 之后在 `pageState.ts` 里转出（`export`）即可复用，
 * 不必为了「函数在哪个文件」而违反单写入者约定。
 *
 * 两个包都**只复用既有合法形状**（`region` + `fields:["members"]`、
 * `card` 成员、`game.pc`、`main` 的 s1/s2/s3），
 * **不改** `demoPackage()` / `methodDemoPackage()` / `inputDemoPackage()` 的行为。
 * 示例数值只是演示数据，**不成为任何业务默认**。
 */

import type { AuthorPackage, ExprNode, ExpressionGraph }
  from "@cardgame/project-model/rules-v1";

/**
 * 单出口图：`state` 上 `pc >= threshold` 时转 `target`。
 *
 * `flow` 默认 `main`（既有样例不变）；多流程样例显式给 `flowA`/`flowB`。
 */
function thresholdGraph(
  state: string,
  threshold: number,
  target: string,
  flow = "main",
): ExpressionGraph {
  return {
    basis: "committed_state",
    nodes: [
      { id: "threshold", kind: "constant", type: { type: "integer" },
        literal: { type: "integer", value: threshold } },
      { id: "pcv", kind: "read", type: { type: "integer" },
        readFrom: "game", readField: "pc" },
      { id: "cmp", kind: "tool", type: { type: "bool" }, tool: "ge",
        args: [{ param: "a", from: "pcv" }, { param: "b", from: "threshold" }] },
    ],
    exits: [{ id: "e", flow, state, condition: "cmp", target }],
  };
}

/**
 * **双区域容量示例包**（EC-NEXT-02 02-3）。
 *
 * 两个 region：`tableA` 容量 3、`tableB` 容量 1；三个成员 `a`/`b`/`c`。
 * 作者可以选一个区域编辑 `members`，保存重载后两区域**各自数值保留**；
 * 试玩时明确选被测区域，真实运行按该区域定义放行/拒绝。
 *
 * 页面上「选作者编辑区域」与「选试玩区域」是**两个独立选择**，
 * 互不改写——这正是本片要验证的。
 */
export function multiRegionCapacityDemoPackage(): AuthorPackage {
  return {
    schemaVersion: "0.2.0",
    semanticVersion: "0.2.0",
    packageId: "demo-capacity-multi",
    revision: 1,
    definitions: [
      { kind: "real_state", id: "game", fields: ["pc"] },
      { kind: "region", id: "tableA", fields: ["members"],
        body: { capacities: { members: 3 } } },
      { kind: "region", id: "tableB", fields: ["members"],
        body: { capacities: { members: 1 } } },
      { kind: "material", id: "a" },
      { kind: "material", id: "b" },
      { kind: "material", id: "c" },
    ],
    flows: [{ id: "main", states: ["s1", "s2"] }],
    queries: [{
      id: "q1",
      expression: {
        basis: "committed_state",
        nodes: [
          { id: "always", kind: "constant", type: { type: "bool" },
            literal: { type: "bool", value: true } },
        ],
        exits: [{ id: "go", flow: "main", state: "s1",
                  condition: "always", target: "s2" }],
      },
    }],
    events: [],
    invocations: [],
  } as unknown as AuthorPackage;
}

/**
 * **双查询图示例包**（EC-NEXT-03 03-4）。
 *
 * `qA` 管 `main/s1`（`pc>=2` → s2），`qB` 管 `main/s2`（`pc>=5` → s3）。
 * 两图**共用节点名** `threshold`/`pcv`/`cmp`——用来检验「定位必须是
 * `queryId + nodeId`」而不是只按节点名。
 *
 * 原始行为：`pc=3` 停 s2；只把 `qB` 阈值 5 改成 2 后 `pc=3` 到 s3 且 `qA` 不变；
 * `pc=1` 仍停 s1。
 */
export function multiQueryDemoPackage(): AuthorPackage {
  return {
    schemaVersion: "0.2.0",
    semanticVersion: "0.2.0",
    packageId: "demo-query-multi",
    revision: 1,
    definitions: [{ kind: "real_state", id: "game", fields: ["pc"] }],
    flows: [{ id: "main", states: ["s1", "s2", "s3"] }],
    queries: [
      { id: "qA", expression: thresholdGraph("s1", 2, "s2") },
      { id: "qB", expression: thresholdGraph("s2", 5, "s3") },
    ],
    events: [],
    invocations: [],
  } as unknown as AuthorPackage;
}

/**
 * **双流程示例包**（EC-NEXT-04 04-1）。
 *
 * `flowA = [a1, a2]`、`flowB = [b1, b2]`；`qA` 管 `flowA/a1`、
 * `qB` 管 `flowB/b1`，都是 `pc >= 2` 转到各自第二状态。
 *
 * 用途：作者可以**选中有流程**编辑与试玩。原始行为——
 * `flowA` pc=0 起止 `a1`；`flowB` pc=0 起止 `b1`；`flowB` pc=3 由 `b1`→`b2`；
 * 仅把 `flowB` 顺序改成 `[b2, b1]` 后 `flowB` pc=0 起止 `b2`，而 `flowA` 仍 `a1`。
 *
 * **不新增/删除流程或状态**，两图共处同一包；运行端仍按 `flow/state` 选图。
 */
export function multiFlowDemoPackage(): AuthorPackage {
  return {
    schemaVersion: "0.2.0",
    semanticVersion: "0.2.0",
    packageId: "demo-flow-multi",
    revision: 1,
    definitions: [{ kind: "real_state", id: "game", fields: ["pc"] }],
    flows: [
      { id: "flowA", name: "流程 A", states: ["a1", "a2"] },
      { id: "flowB", name: "流程 B", states: ["b1", "b2"] },
    ],
    queries: [
      { id: "qA", expression: thresholdGraph("a1", 2, "a2", "flowA") },
      { id: "qB", expression: thresholdGraph("b1", 2, "b2", "flowB") },
    ],
    events: [],
    invocations: [],
  } as unknown as AuthorPackage;
}

/**
 * **集合判定示例包**（EC-NEXT-05 05-3）。
 *
 * 沿既有 `main` + `s1/s2` 与既有出口形状，用整数集合 `[3,3]` 走 `all_equal` 判定：
 * - `all_equal([3,3])` → true → 从 s1 跳 s2；
 * - 作者把集合改成 `[3,4]` 后 `all_equal` 为 false → **停在 s1**；
 * - 再建 `all_distinct` 复用同一列表改出口，`[3,4]` 互异 → 恢复跳 s2；
 * - `contains(3, [3,4])` 为 true；允许集改成 `[]` 后 false → 停 s1。
 *
 * 示例数值只是演示数据，**不成为任何业务默认**；不给作者包补隐式业务字段。
 */
export function collectionPredicateDemoPackage(): AuthorPackage {
  const collection: ExprNode = {
    id: "collection",
    kind: "constant",
    type: { type: "bounded_set", itemType: "integer" } as never,
    literal: { type: "bounded_set", value: [3, 3] } as never,
  } as ExprNode;
  return {
    schemaVersion: "0.2.0",
    semanticVersion: "0.2.0",
    packageId: "demo-collection",
    revision: 1,
    definitions: [{ kind: "real_state", id: "game", fields: ["pc"] }],
    flows: [{ id: "main", states: ["s1", "s2"] }],
    queries: [{
      id: "q1",
      expression: {
        basis: "committed_state",
        nodes: [
          collection,
          { id: "equal", kind: "tool", type: { type: "bool" },
            tool: "all_equal",
            args: [{ param: "values", from: "collection" }] },
        ],
        exits: [{
          id: "e", flow: "main", state: "s1",
          condition: "equal", target: "s2",
        }],
      } as unknown as ExpressionGraph,
    }],
    events: [],
    invocations: [],
  } as unknown as AuthorPackage;
}

/**
 * **数量/极值示例包**（EC-NEXT-06 06-3）。
 *
 * 沿既有 `main` + `s1/s2`：整数集合 `[3,3,4]` → `count` → `>= 3` → 出口。
 *
 * 演示要点（重复项**计入**数量）：
 * - `[3,3,4]` 的 `count = 3`，`>= 3` 成立 → **s1→s2**；
 * - 作者把列表改成 `[3,4]` 后 `count = 2`，`>= 3` 不成立 → **停 s1**
 *   （证明重复项没有被悄悄去掉）；
 * - 改成 `max` 与常量 3 比较（如 `[1,3,3]` 的 `max = 3`）可跳 s2；
 * - 改成 `min` 与常量 1 比较（如 `[1,3,3]` 的 `min = 1`）可跳 s2。
 *
 * 示例数值只是演示数据；**不改**其他样例，不绕过当前 flow 选择。
 */
/**
 * **数值连续示例包**（EC-NEXT-07 07-4/07-5，`schemaVersion: "0.2.1"`）。
 *
 * `values` 走 `consecutive_numeric` 决定 s1→s2：
 * - `[3,4,5]` + step 1 → **s2**（数值相邻差 1）；
 * - 改 `[3,4,7]` → **停 s1**（缺口）；
 * - `[3,5,7]` + step 1 → **false**（差 2），改 step 2 → **true**。
 *
 * 这与旧 `consecutive` 的**序位**语义不同：旧工具在同一 `values/step` 下结论相反。
 * 样例明确带 `schemaVersion: "0.2.1"`——**旧包不会被自动升级**。
 */
export function consecutiveNumericDemoPackage(): AuthorPackage {
  return {
    schemaVersion: "0.2.1",
    semanticVersion: "0.2.1",
    packageId: "demo-consecutive-numeric",
    revision: 1,
    definitions: [
      { kind: "real_state", id: "game", fields: ["pc"] },
    ],
    flows: [{ id: "main", states: ["s1", "s2"] }],
    queries: [{
      id: "q1",
      expression: {
        basis: "committed_state",
        nodes: [
          { id: "values", kind: "constant",
            type: { type: "bounded_set", itemType: "integer" },
            literal: { type: "bounded_set", value: [3, 4, 5] } },
          { id: "step", kind: "constant", type: { type: "integer" },
            literal: { type: "integer", value: 1 } },
          { id: "seq", kind: "tool", type: { type: "bool" },
            tool: "consecutive_numeric",
            args: [{ param: "values", from: "values" },
                   { param: "step", from: "step" }] },
        ],
        exits: [{ id: "go", flow: "main", state: "s1",
                  condition: "seq", target: "s2" }],
      },
    }],
    events: [],
    invocations: [],
  } as unknown as AuthorPackage;
}

export function collectionAggregateDemoPackage(): AuthorPackage {
  return {
    schemaVersion: "0.2.0",
    semanticVersion: "0.2.0",
    packageId: "demo-collection-aggregate",
    revision: 1,
    definitions: [{ kind: "real_state", id: "game", fields: ["pc"] }],
    flows: [{ id: "main", states: ["s1", "s2"] }],
    queries: [{
      id: "q1",
      expression: {
        basis: "committed_state",
        nodes: [
          {
            id: "collection",
            kind: "constant",
            type: { type: "bounded_set", itemType: "integer" } as never,
            literal: { type: "bounded_set", value: [3, 3, 4] } as never,
          } as ExprNode,
          {
            // count 的结果是 **integer**，不能直接当出口条件
            id: "n",
            kind: "tool",
            type: { type: "integer" },
            tool: "count",
            args: [{ param: "values", from: "collection" }],
          } as ExprNode,
          {
            id: "three",
            kind: "constant",
            type: { type: "integer" },
            literal: { type: "integer", value: 3 },
          } as ExprNode,
          {
            id: "cmp",
            kind: "tool",
            type: { type: "bool" },
            tool: "ge",
            args: [{ param: "a", from: "n" }, { param: "b", from: "three" }],
          } as ExprNode,
        ],
        exits: [{
          id: "e", flow: "main", state: "s1",
          condition: "cmp", target: "s2",
        }],
      } as unknown as ExpressionGraph,
    }],
    events: [],
    invocations: [],
  } as unknown as AuthorPackage;
}
