/**
 * R203/R205 / PLAN 84 第 3 步：**批次条件响应的消费者判据**。
 *
 * 三处必须分开解释（PLAN 明写）：
 * 1. 外层 `ok` 只表示"请求处理完成"，**不是**条件都成立；
 * 2. `batch.ok` 与 `batch.hasErrors` 是两件事；
 * 3. 每项 `conditionKind` 各自解释，`ok` 只对该项有意义。
 *
 * 形状差异也不许猜成同一种：`batch.flowStates` 是**键值对数组**，外层是 **map**。
 *
 * **R205（TYPE01）**：本文件不再对 `batch` 做任何强转。构造一律走**带类型的
 * 工厂**（`makeItem` / `makeBatch` / `makeReply`），参数类型就是产品声明的类型。
 * 早先版本用 `(out.batch as { items: unknown[] }).items` 把只读数组塞进可变类型，
 * 出现三处 TS2352；改用 `as unknown as` 只是**掩盖**类型问题，按要求一并去掉。
 */
import { test } from "node:test";
import assert from "node:assert/strict";

import {
  conditionBatchKindLabel,
  conditionBatchUsable,
  type ConditionBatchBody,
  type ConditionBatchItem,
  type ConditionBatchKind,
  type ConditionBatchResponse,
} from "../src/rules-v1/regionEventExperiment.ts";

/** 一条「记录 × 事件」——**返回产品声明的类型**，不做任何断言。 */
function makeItem(overrides: Partial<ConditionBatchItem> = {}): ConditionBatchItem {
  return {
    recordId: "rec1",
    eventId: "ev1",
    targetInstance: "main#1",
    segment: "payment",
    evaluated: true,
    conditionKind: "candidate",
    ok: true,
    reason: "",
    exitId: "go",
    target: "s2",
    diagnostics: [],
    conflicted: [],
    ...overrides,
  };
}

/** `batch` 这一层——同样返回产品类型。 */
function makeBatch(overrides: Partial<ConditionBatchBody> = {}): ConditionBatchBody {
  return {
    ok: true,
    sessionId: "rs-1",
    matchId: "m1",
    authorDigest: "d1",
    revision: 2,
    // batch 里是**有序键值对**
    flowStates: [["main", "s1"]],
    flowInstances: [["main", "main#1"]],
    recordCount: 1,
    hasErrors: false,
    items: [makeItem()],
    diagnostics: [],
    ...overrides,
  };
}

/** 整份回包——外层 `flowStates` 是 **map**。 */
function makeReply(overrides: Partial<ConditionBatchResponse> = {}): ConditionBatchResponse {
  return {
    ok: true,
    sessionId: "rs-1",
    matchId: "m1",
    authorDigest: "d1",
    revision: 2,
    flowStates: { main: "s1" },
    flowInstances: { main: "main#1" },
    recordCount: 1,
    batch: makeBatch(),
    ...overrides,
  };
}

test("外层 ok=true 且 batch.ok=true → 可用", () => {
  assert.equal(conditionBatchUsable(makeReply()), true);
});

test("外层 ok=false 一律不可用（不当条件结论）", () => {
  assert.equal(conditionBatchUsable(makeReply({ ok: false })), false);
});

test("batch 缺失或 batch.ok 非 true → 不可用", () => {
  assert.equal(conditionBatchUsable(makeReply({ batch: undefined })), false);
  assert.equal(
    conditionBatchUsable(makeReply({ batch: makeBatch({ ok: false }) })),
    false);
});

test("null / 非对象 → 不可用，不抛", () => {
  assert.equal(conditionBatchUsable(null), false);
  assert.equal(conditionBatchUsable(undefined as unknown as null), false);
});

test("hasErrors 与 batch.ok 是两件事：可求值但有 error 项仍算可用", () => {
  const out = makeReply({
    batch: makeBatch({
      hasErrors: true,
      items: [makeItem({
        conditionKind: "error",
        ok: false,
        diagnostics: ["exit go: field not readable: table.members"],
      })],
    }),
  });
  // 批次本身求出来了 → 可用；hasErrors 让消费者知道不能整批当可用
  assert.equal(conditionBatchUsable(out), true);
  assert.equal(out.batch?.hasErrors, true);
  assert.equal(out.batch?.items[0]?.diagnostics.length, 1);
});

test("六种 kind 的标签各不相同（含未求值的原因）", () => {
  const kinds: ConditionBatchKind[] = [
    "candidate", "hold", "conflict", "error", "not_configured", "unsupported",
  ];
  const labels = kinds.map((kind) =>
    conditionBatchKindLabel(makeItem({ conditionKind: kind })));
  assert.deepEqual(labels,
    ["条件成立", "保持", "冲突", "错误", "未配置条件", "不支持"]);
  // 未求值的三种（evaluated=false）
  assert.equal(conditionBatchKindLabel(makeItem({
    evaluated: false, conditionKind: "delivery_closed" })), "已关闭");
  assert.equal(conditionBatchKindLabel(makeItem({
    evaluated: false, conditionKind: "not_matched" })), "不接收");
  assert.equal(conditionBatchKindLabel(makeItem({
    evaluated: false, conditionKind: "missing" })), "缺记录");
});

test("未知 kind 原样显示，不假装成某个已知结论", () => {
  assert.equal(
    conditionBatchKindLabel(makeItem({ conditionKind: "something_new" })),
    "something_new");
});

test("diagnostics 是字符串列表、conflicted 是独立列表", () => {
  const out = makeReply({
    batch: makeBatch({
      items: [makeItem({
        conditionKind: "conflict",
        ok: false,
        conflicted: ["yes", "also"],
      })],
    }),
  });
  const one = out.batch?.items[0];
  assert.deepEqual([...(one?.conflicted ?? [])], ["yes", "also"]);
  assert.deepEqual([...(one?.diagnostics ?? [])], []);
});

test("candidate 的 ok 只对该项有意义，不代表整批获选", () => {
  const out = makeReply({
    batch: makeBatch({
      items: [
        makeItem({ conditionKind: "candidate", ok: true }),
        makeItem({ conditionKind: "hold", ok: false }),
      ],
    }),
  });
  const items = out.batch?.items ?? [];
  assert.equal(items[0]?.ok, true);
  assert.equal(items[1]?.ok, false);
  // 整批的"可用"与"某项成立"是两件事
  assert.equal(conditionBatchUsable(out), true);
});

test("两种 flowStates 形状照实区分（数组 vs map）", () => {
  const out = makeReply();
  // batch 层：只读键值对数组
  assert.ok(Array.isArray(out.batch?.flowStates));
  // 外层：map（不是数组）
  assert.ok(!Array.isArray(out.flowStates));
  assert.equal(out.flowStates?.main, "s1");
  assert.deepEqual([...(out.batch?.flowStates ?? [])], [["main", "s1"]]);
});
