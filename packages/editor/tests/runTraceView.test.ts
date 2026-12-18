/**
 * 45-1 runTraceView 测试：真实运行结果 → 只读行列表。
 *
 * 覆盖面：两回合的 turnIndex/stepIndex、path 原顺序、
 * 没有出口时 exitId 为 null（不编造）、有出口时是原值、
 * flowId 取自传入的 submittedFlowId、diagnostics 原样保留（浅拷贝）、
 * null/undefined/非对象/turns 非数组/steps 非数组/path 非数组都不抛、
 * 传入的 run 前后深比较相同、summary 只放真实值。
 *
 * 夹具形状照 `tools/compile_run_driver.py` 的真实输出
 * （`run.path` 与 `run.turns[].steps` 都是 `_step_summary` 的字段）。
 */
import { test } from "node:test";
import assert from "node:assert/strict";

import { buildRunTraceRows } from "../src/rules-v1/runTraceView.ts";
import type { RunTraceRow, RunTraceView } from "../src/rules-v1/runTraceView.ts";

/** 取第 index 行；缺行直接失败（避免 `| undefined` 干扰断言）。 */
function rowAt(view: RunTraceView, index: number): RunTraceRow {
  const row = view.rows[index];
  assert.ok(row, `缺少第 ${index} 行`);
  return row;
}

/** 一步摘要：真没出口（`exitId` 是 null，不是空串/猜测）。 */
function heldStep() {
  return {
    kind: "held",
    exitId: null,
    selected: [] as string[],
    outcomeKind: "held",
    conflicted: [] as string[],
    diagnostics: [] as unknown[],
  };
}

/** 一步摘要：真走了出口。 */
function awardedStep(exitId: string) {
  return {
    kind: "awarded",
    exitId,
    selected: [exitId],
    outcomeKind: "awarded",
    conflicted: [] as string[],
    diagnostics: [] as unknown[],
  };
}

/**
 * 两回合运行：第 1 回合两步（停留 → e1），第 2 回合一步（e2）。
 * 顶层 `stopReason` / 回合 `player` 用真实键名。
 *
 * `path` 照真实驱动给空数组：`turnValues` 分支里 `accumulated_steps` 是空、
 * `outcome` 是 None，所以 `run.path` 恒为 `[]`，步骤只落在 `turns[].steps`。
 */
function twoTurnRun() {
  return {
    flowId: "main",
    before: "s1",
    after: "s2",
    changed: true,
    beforeInstance: "main#1",
    afterInstance: "main#3",
    stopReason: "settled",
    exhausted: false,
    instance: "main#3",
    revision: 2,
    stepCount: 3,
    path: [] as unknown[],
    turns: [
      {
        turn: 1,
        player: "p1",
        before: "s1",
        after: "s1",
        changed: false,
        stopReason: "settled",
        exhausted: false,
        paused: false,
        instance: "main#1",
        revision: 0,
        conflicted: [],
        diagnostics: [],
        steps: [heldStep(), awardedStep("e1")],
      },
      {
        turn: 2,
        player: "p2",
        before: "s1",
        after: "s2",
        changed: true,
        stopReason: "settled",
        exhausted: false,
        paused: false,
        instance: "main#3",
        revision: 2,
        conflicted: [],
        diagnostics: [],
        steps: [awardedStep("e2")],
      },
    ],
  };
}

test("两回合运行：turnIndex/stepIndex 按 turns 与 steps 的数组下标", () => {
  const run = twoTurnRun();
  const view = buildRunTraceRows(run, "main");

  assert.deepEqual(
    view.rows.map((row) => [row.turnIndex, row.stepIndex]),
    [[0, 0], [0, 1], [1, 0]],
  );
  assert.deepEqual(view.rows.map((row) => row.kind), ["held", "awarded", "awarded"]);
  assert.deepEqual(
    view.rows.map((row) => row.outcomeKind),
    ["held", "awarded", "awarded"],
  );
  assert.deepEqual(view.rows.map((row) => row.exitId), [null, "e1", "e2"]);
  // 行数与真实 stepCount 一致（turnValues 模式 path 为空，步骤只在 turns 里）
  assert.equal(view.rows.length, run.stepCount);
  assert.deepEqual(view.path, []);
});

test("path 保持原顺序与原条数：对象条目取本次请求的 flowId", () => {
  // 单值（values）模式的真实形状：步骤在 path 里，turns 为空数组
  const run = { path: [heldStep(), awardedStep("e1"), awardedStep("e2")], turns: [] };
  const view = buildRunTraceRows(run, "main");

  assert.equal(view.path.length, run.path.length);
  assert.deepEqual(view.path, ["main", "main", "main"]);

  // 条目自己带 flowId 时用它的原值，不重排
  const mixed = {
    path: [{ flowId: "other", kind: "awarded", exitId: "x1" }, { kind: "held" }],
  };
  assert.deepEqual(buildRunTraceRows(mixed, "main").path, ["other", "main"]);
});

test("path 是字符串数组时原样保留顺序", () => {
  const view = buildRunTraceRows({ path: ["s1", "s2", "s3"] }, "main");
  assert.deepEqual(view.path, ["s1", "s2", "s3"]);
});

test("path 不是数组（含 null/字符串/对象）给空数组", () => {
  for (const path of [null, "main", { 0: "s1" }, 3]) {
    const view = buildRunTraceRows({ path }, "main");
    assert.deepEqual(view.path, []);
  }
});

test("步骤没有出口时 exitId 是 null，不编造", () => {
  const run = {
    turns: [{
      player: "p1",
      steps: [
        { kind: "held" },                                          // 连键都没有
        { kind: "paused", exitId: "", conflicted: [] },             // 空串按缺失
        { kind: "paused", exitId: null, conflicted: ["e1", "e2"] }, // 只冲突、无单一出口
      ],
    }],
  };
  const view = buildRunTraceRows(run, "main");

  assert.equal(rowAt(view, 0).exitId, null);
  assert.equal(rowAt(view, 1).exitId, null);
  assert.equal(rowAt(view, 2).exitId, null);
  // 冲突出口名只体现在布尔位与摘要里，不冒充 exitId
  assert.equal(rowAt(view, 2).conflicted, true);
  assert.equal(rowAt(view, 0).conflicted, false);
});

test("步骤有出口时 exitId 与 selected 是原值", () => {
  const run = {
    turns: [{
      player: "p1",
      steps: [
        { kind: "awarded", exitId: "e1", selected: ["e1"], outcomeKind: "awarded" },
        { kind: "awarded", exitId: "e2", selected: ["e1", "e2"], outcomeKind: "awarded" },
        { kind: "invoke", exitId: 7, selected: "e3" },
      ],
    }],
  };
  const view = buildRunTraceRows(run, "main");

  assert.equal(rowAt(view, 0).exitId, "e1");
  assert.equal(rowAt(view, 0).selected, "e1");
  assert.equal(rowAt(view, 1).exitId, "e2");
  assert.equal(rowAt(view, 1).selected, "e1,e2");
  assert.equal(rowAt(view, 2).exitId, "7");
  assert.equal(rowAt(view, 2).selected, "e3");
});

test("flowId 等于传入的 submittedFlowId，非字符串或空串给空串", () => {
  const run = twoTurnRun();

  const view = buildRunTraceRows(run, "flow-alpha");
  assert.ok(view.rows.length > 0);
  assert.ok(view.rows.every((row) => row.flowId === "flow-alpha"));

  assert.ok(buildRunTraceRows(run, "").rows.every((row) => row.flowId === ""));
  assert.ok(buildRunTraceRows(run, undefined).rows.every((row) => row.flowId === ""));
  assert.ok(buildRunTraceRows(run, 42).rows.every((row) => row.flowId === ""));
});

test("diagnostics 原样保留：元素不改写，数组是浅拷贝", () => {
  const diagnostic = { where: "pc", message: "read failed" };
  const step = {
    kind: "paused",
    exitId: null,
    selected: [],
    outcomeKind: "error",
    conflicted: [],
    diagnostics: [diagnostic, "plain text"],
  };
  const run = { turns: [{ player: "p1", steps: [step] }] };
  const view = buildRunTraceRows(run, "main");
  const row = rowAt(view, 0);

  assert.deepEqual(row.diagnostics, [diagnostic, "plain text"]);
  assert.notEqual(row.diagnostics, step.diagnostics); // 浅拷贝：不是同一数组
  assert.equal(row.diagnostics[0], diagnostic);       // 元素仍是原对象（不改写）

  row.diagnostics.push("后加的一条");
  assert.equal(step.diagnostics.length, 2);           // 改返回值不影响 run
});

test("run 为 null/undefined/非对象：空视图且不抛", () => {
  const cases: unknown[] = [null, undefined, 42, "run", true, [], () => {}];
  for (const bad of cases) {
    let view: RunTraceView | null = null;
    assert.doesNotThrow(() => { view = buildRunTraceRows(bad, "main"); });
    assert.deepEqual(view, { path: [], rows: [], stoppedReason: null, playerId: null });
  }
});

test("turns 不是数组：不抛；path 也为空时 rows 为空", () => {
  for (const turns of [null, undefined, "turns", 3, {}]) {
    const read = () => buildRunTraceRows({ turns }, "main");
    assert.doesNotThrow(read);
    const view = read();
    assert.deepEqual(view.rows, []);
    assert.equal(view.stoppedReason, null);
    assert.equal(view.playerId, null);
  }

  // turns 不是数组但 path 有内容：按 path 合成（与 turns 为空同一处理）
  const fallback = buildRunTraceRows(
    { turns: "not an array", path: [awardedStep("e1")] },
    "main",
  );
  assert.deepEqual(
    fallback.rows.map((row) => [row.turnIndex, row.stepIndex, row.exitId]),
    [[0, 0, "e1"]],
  );
});

test("某个 steps 不是数组 / 回合或步骤不是对象：跳过但下标仍是真实下标", () => {
  const run = {
    turns: [
      { player: "p1", steps: "not an array" },                       // 该回合无行
      {
        player: "p2",
        steps: [
          { kind: "awarded", exitId: "e1" },
          null,                                                      // 跳过，下标留空
          { kind: "held", exitId: null },
        ],
      },
      "not a turn",                                                  // 跳过
    ],
  };
  const view = buildRunTraceRows(run, "main");

  assert.deepEqual(
    view.rows.map((row) => [row.turnIndex, row.stepIndex]),
    [[1, 0], [1, 2]],
  );
  assert.deepEqual(view.rows.map((row) => row.exitId), ["e1", null]);
});

test("单值模式（turns 为空）：用 path 合成行，turnIndex 恒 0、stepIndex 用 path 下标", () => {
  const run = { path: [awardedStep("e1"), heldStep()], turns: [] };
  const view = buildRunTraceRows(run, "main");

  assert.equal(view.rows.length, 2);
  assert.deepEqual(view.rows.map((row) => row.turnIndex), [0, 0]);
  assert.deepEqual(view.rows.map((row) => row.stepIndex), [0, 1]);
  assert.deepEqual(view.rows.map((row) => row.exitId), ["e1", null]);
  assert.deepEqual(view.rows.map((row) => row.kind), ["awarded", "held"]);
  // 合成不改 path：仍是原顺序原条数
  assert.deepEqual(view.path, ["main", "main"]);
});

test("turns 与 path 都为空：没有步骤，rows 为 []", () => {
  for (const run of [{ turns: [], path: [] }, {}, { turns: [] }]) {
    const view = buildRunTraceRows(run, "main");
    assert.deepEqual(view.rows, []);
    assert.deepEqual(view.path, []);
  }
});

test("turns 非空时不再用 path 合成（不重复出行）", () => {
  const run = {
    path: [awardedStep("e9")],
    turns: [{ player: "p1", steps: [awardedStep("e1")] }],
  };
  const view = buildRunTraceRows(run, "main");

  assert.deepEqual(view.rows.map((row) => row.exitId), ["e1"]);
  assert.equal(view.rows.length, 1);
  assert.deepEqual(view.path, ["main"]);
});

test("停止原因与玩家 id 按真实键名读取：顶层 stopReason、回合 player", () => {
  // 真实驱动：顶层 stopReason，玩家在每回合的 player 上（顶层没有 playerId）
  const real = {
    stopReason: "conflict",
    turns: [{ player: "p2", stopReason: "budget", steps: [] }],
  };
  const view = buildRunTraceRows(real, "main");
  assert.equal(view.stoppedReason, "conflict");
  assert.equal(view.playerId, "p2");

  // 顶层缺失时回落到最后一个回合的 stopReason
  assert.equal(
    buildRunTraceRows({ turns: [{ player: "p1", stopReason: "error" }] }, "main")
      .stoppedReason,
    "error",
  );

  // 顶层显式给出时优先（stoppedReason / playerId 两种键都认）
  const explicit = {
    stoppedReason: "budget",
    stopReason: "settled",
    playerId: "p9",
    player: "p8",
    turns: [{ player: "p1" }],
  };
  const explicitView = buildRunTraceRows(explicit, "main");
  assert.equal(explicitView.stoppedReason, "budget");
  assert.equal(explicitView.playerId, "p9");

  // 都没有就是 null
  const empty = buildRunTraceRows({ turns: [] }, "main");
  assert.equal(empty.stoppedReason, null);
  assert.equal(empty.playerId, null);
});

test("不改传入的 run（前后深比较相同）", () => {
  const run = twoTurnRun();
  const before: unknown = JSON.parse(JSON.stringify(run));

  buildRunTraceRows(run, "main");

  assert.deepEqual(run, before);
});

test("属性读取本身会抛异常的输入也不抛，给空视图", () => {
  const hostile = () => {
    const value: Record<string, unknown> = {};
    Object.defineProperty(value, "path", {
      enumerable: true,
      get() { throw new Error("boom: path"); },
    });
    Object.defineProperty(value, "turns", {
      enumerable: true,
      get() { throw new Error("boom: turns"); },
    });
    return buildRunTraceRows(value, "main");
  };

  assert.doesNotThrow(hostile);
  const view = hostile();
  assert.deepEqual(view, { path: [], rows: [], stoppedReason: null, playerId: null });
});

test("summary 只放真实值：kind/exitId/outcomeKind，冲突与诊断不被改写", () => {
  const run = {
    turns: [{
      player: "p1",
      steps: [
        { kind: "awarded", exitId: "e1", selected: ["e1"], outcomeKind: "awarded",
          conflicted: [], diagnostics: [] },
        { kind: "paused", exitId: null, selected: [], outcomeKind: "conflict",
          conflicted: ["e1", "e2"], diagnostics: ["both exits hold"] },
      ],
    }],
  };
  const view = buildRunTraceRows(run, "main");

  const first = rowAt(view, 0);
  assert.match(first.summary, /回合 1 第 1 步/);
  assert.match(first.summary, /kind=awarded/);
  assert.match(first.summary, /exitId=e1/);
  assert.match(first.summary, /outcomeKind=awarded/);
  assert.match(first.summary, /selected=e1/);

  const second = rowAt(view, 1);
  assert.match(second.summary, /exitId=无/);
  assert.match(second.summary, /outcomeKind=conflict/);
  assert.match(second.summary, /冲突出口=e1、e2/);
  assert.match(second.summary, /诊断 1 条/);
  assert.doesNotMatch(second.summary, /成功/);
});
