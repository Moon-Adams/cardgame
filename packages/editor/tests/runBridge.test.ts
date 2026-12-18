/** R30-05 第 4 条：编译 → 真实 MatchRuntime 运行 → 流程去向随配置改变。 */
import { test } from "node:test";
import assert from "node:assert/strict";

import { compileAuthorPackage } from "../../../tools/compile_bridge.mjs";
import type { CompileAndRunResult } from "../../../tools/compile_bridge.mjs";

type RunResult = CompileAndRunResult;

/** 构造作者包：阈值可调，出口 e1: s1 → s2 当 pc >= threshold。 */
function packageWithThreshold(threshold: number) {
  return {
    schemaVersion: "0.2.0",
    semanticVersion: "0.2.0",
    packageId: "ui-run",
    revision: 1,
    definitions: [{ kind: "real_state", id: "game", fields: ["pc"] }],
    flows: [{ id: "main", states: ["s1", "s2", "s3"] }],
    queries: [{
      id: "q1",
      expression: {
        basis: "committed_state",
        nodes: [
          { id: "threshold", kind: "constant", type: { type: "integer" },
            literal: { type: "integer", value: threshold } },
          { id: "counter", kind: "read", type: { type: "integer" },
            readFrom: "game", readField: "pc" },
          { id: "cmp", kind: "tool", type: { type: "bool" }, tool: "ge",
            args: [{ param: "a", from: "counter" }, { param: "b", from: "threshold" }] },
        ],
        exits: [
          { id: "e1", flow: "main", state: "s1", condition: "cmp", target: "s2" },
        ],
      },
    }],
  };
}

function expectRun(result: RunResult) {
  assert.equal(result.ok, true, JSON.stringify(result));
  const run = result.run;
  assert.ok(run, "run section missing");
  return run;
}

const VALUES = { game: { pc: 2 } };

test("the runtime advances the flow when the condition holds", async () => {
  const run = expectRun(await compileAuthorPackage(packageWithThreshold(2), {
    values: VALUES, flowId: "main",
  }));
  assert.equal(run.before, "s1");
  assert.equal(run.after, "s2");
  assert.equal(run.changed, true);
});

test("the runtime holds when the condition does not hold", async () => {
  const run = expectRun(await compileAuthorPackage(packageWithThreshold(3), {
    values: VALUES, flowId: "main",
  }));
  assert.equal(run.before, "s1");
  assert.equal(run.after, "s1");
  assert.equal(run.changed, false);
});

test("the same input takes different paths for different configurations", async () => {
  // 这是 R30-05 第 4 条的核心：配置改变 → 流程去向改变
  const strict = expectRun(await compileAuthorPackage(packageWithThreshold(3), {
    values: VALUES, flowId: "main",
  }));
  const loose = expectRun(await compileAuthorPackage(packageWithThreshold(2), {
    values: VALUES, flowId: "main",
  }));
  assert.notEqual(strict.after, loose.after);
});

test("the run path names the exit that fired", async () => {
  const run = expectRun(await compileAuthorPackage(packageWithThreshold(2), {
    values: VALUES, flowId: "main",
  }));
  const first = run.path[0];
  assert.ok(first, "expected at least one step");
  assert.equal(first.kind, "awarded");
  assert.equal(first.exitId, "e1");
  assert.deepEqual(first.selected, ["e1"]);
});

test("no exit fires when the condition fails", async () => {
  const run = expectRun(await compileAuthorPackage(packageWithThreshold(3), {
    values: VALUES, flowId: "main",
  }));
  assert.ok(run.path.length > 0);
  assert.ok(run.path.every((item) => item.kind !== "awarded"));
});

test("the runtime revision increases only when the flow moves", async () => {
  const moved = expectRun(await compileAuthorPackage(packageWithThreshold(2), {
    values: VALUES, flowId: "main",
  }));
  const held = expectRun(await compileAuthorPackage(packageWithThreshold(3), {
    values: VALUES, flowId: "main",
  }));
  assert.equal(moved.revision, 1);
  assert.equal(held.revision, 0);
});

test("a compile failure stops before running", async () => {
  const pkg = packageWithThreshold(2) as any;
  pkg.queries[0].expression.nodes
    .find((item: { id: string }) => item.id === "cmp").tool = "not_a_tool";
  const result = (await compileAuthorPackage(pkg, {
    values: VALUES, flowId: "main",
  })) as RunResult;
  assert.equal(result.ok, true, JSON.stringify(result));
  assert.ok((result.compile?.diagnostics.length ?? 0) > 0);
  assert.equal(result.run, null);
});

/** 两跳链：s1 → s2 → s3，用于验证连续推进而不是只走一步。 */
function packageWithChain(threshold: number) {
  const pkg = packageWithThreshold(threshold) as any;
  pkg.flows = [{ id: "main", states: ["s1", "s2", "s3"] }];
  pkg.queries[0].expression.exits = [
    { id: "e1", flow: "main", state: "s1", condition: "cmp", target: "s2" },
    { id: "e2", flow: "main", state: "s2", condition: "cmp", target: "s3" },
  ];
  return pkg;
}

test("a chain advances through every state, not just one step", async () => {
  const run = expectRun(await compileAuthorPackage(packageWithChain(2), {
    values: VALUES, flowId: "main",
  }));
  assert.equal(run.before, "s1");
  assert.equal(run.after, "s3");
  assert.equal(run.stepCount, 3);            // s1→s2, s2→s3, s3 held
});

test("the run path records each step in order", async () => {
  const run = expectRun(await compileAuthorPackage(packageWithChain(2), {
    values: VALUES, flowId: "main",
  }));
  const kinds = (run.path ?? []).map((item) => item.kind);
  assert.deepEqual(kinds, ["awarded", "awarded", "held"]);
  const exits = (run.path ?? [])
    .filter((item) => item.kind === "awarded")
    .map((item) => item.exitId);
  assert.deepEqual(exits, ["e1", "e2"]);
});

test("a blocked chain stops at the first state", async () => {
  const run = expectRun(await compileAuthorPackage(packageWithChain(3), {
    values: VALUES, flowId: "main",
  }));
  assert.equal(run.after, "s1");
  assert.equal(run.stepCount, 1);
});

test("a self-loop re-enters until the budget stops it, keeping progress", async () => {
  // R31-05：`s1 → s1` 是**重入**，会分配新实例，不等于流程没发生。
  // 因此它必须一直重入到预算耗尽，而不是"同状态名就停"。
  //
  // R34-02：预算耗尽**不再抛错**。旧断言要求 `ok:false` + 错误字符串，
  // 那等于把已执行步骤、真实实例与 revision 全部丢掉——调用方既看不到
  // 走到了哪里，也无法续跑。现在返回结构化结果，进度完整保留。
  const pkg = packageWithThreshold(2) as any;
  pkg.queries[0].expression.exits = [
    { id: "e1", flow: "main", state: "s1", condition: "cmp", target: "s1" },
  ];
  const result = await compileAuthorPackage(pkg, {
    values: VALUES, flowId: "main", maxSteps: 3,
  }) as any;
  assert.equal(result.ok, true, JSON.stringify(result).slice(0, 400));

  const run = result.run;
  assert.equal(run.stopReason, "budget");
  assert.equal(run.exhausted, true);
  // 步骤、实例、revision 都必须留下来
  assert.equal(run.stepCount, 3);
  assert.ok(run.instance, "instance must survive a budget stop");
  assert.ok(run.revision > 0, "revision must survive a budget stop");
});

/** 页面 `runRequest()` 在多值输入时构造的形状。 */
function turnValuesOf(sequence: number[]) {
  return sequence.map((pc) => ({ game: { pc } }));
}

test("turn mode rotates actors and honours per-turn input", async () => {
  const result = await compileAuthorPackage(packageWithThreshold(3), {
    turnValues: turnValuesOf([1, 5]),
    flowId: "main",
  });
  assert.equal(result.ok, true, JSON.stringify(result));
  const turns = (result as any).run.turns;
  assert.equal(turns.length, 2);
  assert.deepEqual(turns.map((item: any) => item.player), ["p1", "p2"]);
});

test("the first turn can hold while the second advances", async () => {
  const result = await compileAuthorPackage(packageWithThreshold(3), {
    turnValues: turnValuesOf([1, 5]),
    flowId: "main",
  });
  const turns = (result as any).run.turns;
  assert.equal(turns[0].changed, false);
  assert.equal(turns[0].after, "s1");
  assert.equal(turns[1].changed, true);
  assert.equal(turns[1].after, "s2");
});

test("turn mode is chosen when turnValues is present", async () => {
  const result = await compileAuthorPackage(packageWithThreshold(3), {
    turnValues: turnValuesOf([5]),
    flowId: "main",
  });
  const run = (result as any).run;
  assert.ok(Array.isArray(run.turns));
  assert.equal(run.turns.length, 1);
});

test("single-value mode still reports a step path", async () => {
  const result = await compileAuthorPackage(packageWithThreshold(2), {
    values: VALUES,
    flowId: "main",
  });
  const run = (result as any).run;
  assert.deepEqual(run.turns, []);
  assert.ok(run.path.length > 0);
});

// ---- R166-65：运行前态 beforeRegions ------------------------------------

/**
 * 最小方法目录：只声明本文件用到的 Z.FACE。
 *
 * 真实目录由 `rules_v1.model.loader.load_method_catalog()` 提供；
 * 这里内联最小声明，避免测试依赖 Python 侧的文件布局。
 */
const FACE_CATALOG = {
  methods: [{
    methodId: "Z.FACE",
    receiverType: "region",
    parameters: [
      { name: "member", type: "objectRef" },
      { name: "facing", type: "enum" },
    ],
  }],
  executable: ["Z.FACE"],
};

/** 方法样例：table 里放 member，再对该 member 调用 Z.FACE。 */
function packageWithFace(invocationMembers: string[]) {
  return {
    schemaVersion: "0.2.0",
    semanticVersion: "0.2.0",
    packageId: "ui-face",
    revision: 1,
    definitions: [
      { kind: "region", id: "table", fields: ["members"],
        body: { capacities: { members: 8 } } },
      { kind: "material", id: "a" },
      { kind: "material", id: "b" },
    ],
    flows: [{ id: "main", states: ["s1", "s2"] }],
    queries: [],
    events: [{ id: "ev1", priority: 1, flowId: "main",
      binding: { state: "s1" }, control: { transition: "s2" } }],
    invocations: [{
      id: "flipA", flowId: "main", eventId: "ev1",
      receiverBinding: { instanceId: "table", kind: "region" },
      methodBinding: { methodId: "Z.FACE" },
      parameters: [{ member: "a" }, { facing: "face_down" }],
    }],
    __setupMembers: invocationMembers,
  };
}

test("beforeRegions 记下运行前的真实朝向（face_up）", async () => {
  const { __setupMembers, ...pkg } = packageWithFace(["a", "b"]);
  const result = await compileAuthorPackage(pkg, {
    methodCatalog: FACE_CATALOG,
    setup: {
      regions: [{
        id: "table", ordered: true, members: __setupMembers,
      }],
    },
    invoke: ["flipA"],
  });
  assert.equal(result.ok, true);
  const run = result.run;
  assert.ok(run);
  assert.ok(run.beforeRegions, "beforeRegions 应该存在");
  const before = run.beforeRegions as {
    regions: Record<string, { members: string[] }>;
    placements: Record<string, { region: string | null; facing: string | null }>;
  };
  // 初始化后、运行前：a 与 b 都在 table，朝向都是 face_up
  const beforeTable = before.regions.table;
  assert.ok(beforeTable);
  assert.deepEqual(beforeTable.members, ["a", "b"]);
  const beforeA = before.placements.a;
  const beforeB = before.placements.b;
  assert.ok(beforeA);
  assert.ok(beforeB);
  assert.equal(beforeA.facing, "face_up");
  assert.equal(beforeB.facing, "face_up");
});

test("结束态是 face_down，且 beforeRegions 不被后续执行改掉", async () => {
  const { __setupMembers, ...pkg } = packageWithFace(["a", "b"]);
  const result = await compileAuthorPackage(pkg, {
    methodCatalog: FACE_CATALOG,
    setup: {
      regions: [{
        id: "table", ordered: true, members: __setupMembers,
      }],
    },
    invoke: ["flipA"],
  });
  const run = result.run;
  assert.ok(run);
  const after = run.regions as {
    placements: Record<string, { region: string | null; facing: string | null }>;
  };
  const before = run.beforeRegions as {
    placements: Record<string, { region: string | null; facing: string | null }>;
  };
  // 结束态：a 翻了
  const afterA = after.placements.a;
  const afterB = after.placements.b;
  const beforeA = before.placements.a;
  const beforeB = before.placements.b;
  assert.ok(afterA);
  assert.ok(afterB);
  assert.ok(beforeA);
  assert.ok(beforeB);
  assert.equal(afterA.facing, "face_down");
  // 前态仍是 face_up —— 证明快照没被别名改掉
  assert.equal(beforeA.facing, "face_up");
  // b 两边都没动
  assert.equal(afterB.facing, "face_up");
  assert.equal(beforeB.facing, "face_up");
});

test("调用被业务拒绝时前后状态完全一致", async () => {
  // 只放 b，但调用翻 a → 业务拒绝
  const { __setupMembers, ...pkg } = packageWithFace(["b"]);
  const result = await compileAuthorPackage(pkg, {
    methodCatalog: FACE_CATALOG,
    setup: {
      regions: [{
        id: "table", ordered: true, members: __setupMembers,
      }],
    },
    invoke: ["flipA"],
  });
  const run = result.run;
  assert.ok(run);
  // 被拒：回执是 rejected
  const invocations = run.invocations as Array<{ status: string }>;
  assert.equal(invocations.length, 1);
  const firstReceipt = invocations[0];
  assert.ok(firstReceipt);
  assert.equal(firstReceipt.status, "rejected");
  // 前后状态一致（没有任何真实变化）
  assert.deepEqual(run.beforeRegions, run.regions);
});
