/**
 * `resultViewForm.ts` 的三个函数（契约 `result-view-binding-v1.json`）。
 *
 * 每条断言都对着契约的一句话，不自造规则：
 * - `authorPath: resultViews[]`、`kind: compareResult`、**最多一项**；
 * - `sources`: exit / sourceEventId / lifecycle / score；
 * - `scoreSelector`: regionId **在已声明的计分区域内**，读 `result.scores[regionId]`；
 * - `visibleTo`: public 或**一个已声明的玩家**；
 * - `ordering`: fields 顺序；**零是值**；
 * - `recordSource`: 上一次提交的 result —— **不读实时余额**。
 *
 * 契约的例子（三项）也用上：公开 exit、甲看 tableA、乙看 tableB。
 */
import assert from "node:assert/strict";
import { test } from "node:test";

import {
  applyResultView,
  declaredPlayerIds,
  declaredScoringRegions,
  projectResultView,
  readResultView,
  removeResultView,
  type ResultViewField,
} from "../src/rules-v1/resultViewForm.ts";

/** 一个最小但**真实**的工程骨架：两名玩家、两个计分区域。 */
function project(extra: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    schemaVersion: "0.2.11",
    packageId: "demo",
    revision: 1,
    initialSetup: {
      players: ["p1", "p2"],
      regions: [],
      cards: [],
      placements: [],
    },
    definitions: [],
    flows: [{ id: "main", states: ["choose", "win", "loss", "tie"], inputRounds: [] }],
    invocations: [
      {
        id: "score-win", eventId: "settle-win", flowId: "main",
        receiverBinding: { instanceId: "tableA", kind: "region" },
        methodBinding: { methodId: "Z.ADJUST" },
        parameters: [{ kind: "balance" }, { key: "score" }, { delta: 1 }],
      },
      {
        id: "score-loss", eventId: "settle-loss", flowId: "main",
        receiverBinding: { instanceId: "tableB", kind: "region" },
        methodBinding: { methodId: "Z.ADJUST" },
        parameters: [{ kind: "balance" }, { key: "score" }, { delta: 1 }],
      },
      {
        id: "end-win", eventId: "settle-win", flowId: "main",
        receiverBinding: { instanceId: "$match", kind: "match" },
        methodBinding: { methodId: "M.END" },
        parameters: [{ reason: "normal" }, { source: "settle-win" }],
      },
    ],
    events: [],
    ...extra,
  };
}

/** 契约 `example` 里的三项。 */
const CONTRACT_FIELDS: ResultViewField[] = [
  { source: "exit", visibleTo: "public" },
  { source: "score", regionId: "tableA", visibleTo: "p1" },
  { source: "score", regionId: "tableB", visibleTo: "p2" },
];

/** 已提交的结果（C304 实测那份：win / settle-win / 1:0 / active）。 */
const RESULT = {
  exit: "win",
  sourceEventId: "settle-win",
  scores: { tableA: 1, tableB: 0 },
  lifecycle: "active",
};

test("readResultView：没有配置时 configured=false，且字段为空", () => {
  const read = readResultView(project());
  assert.equal(read.configured, false);
  assert.deepEqual(read.fields, []);
});

test("applyResultView：写入契约示例三项后，read 读回**同样的次序**", () => {
  const applied = applyResultView(project(), CONTRACT_FIELDS);
  assert.equal(applied.ok, true);
  if (!applied.ok) return;
  const read = readResultView(applied.document);
  assert.equal(read.configured, true);
  assert.deepEqual(read.fields, CONTRACT_FIELDS);
});

test("applyResultView：**保留其他 resultViews 项**（只碰 compareResult）", () => {
  const other = { kind: "somethingElse", note: "keep me" };
  const document = project({ resultViews: [other] });
  const applied = applyResultView(document, CONTRACT_FIELDS);
  assert.equal(applied.ok, true);
  if (!applied.ok) return;
  const views = (applied.document as Record<string, unknown>).resultViews as unknown[];
  assert.equal(views.length, 2);
  assert.deepEqual(views[0], other);
  assert.equal((views[1] as { kind: string }).kind, "compareResult");
});

test("applyResultView：**最多一项** —— 再写一次是替换，不是追加", () => {
  const first = applyResultView(project(), CONTRACT_FIELDS);
  assert.equal(first.ok, true);
  if (!first.ok) return;
  const second = applyResultView(first.document, [{ source: "lifecycle", visibleTo: "public" }]);
  assert.equal(second.ok, true);
  if (!second.ok) return;
  const views = (second.document as Record<string, unknown>).resultViews as unknown[];
  assert.equal(views.length, 1, "compareResult 只能有一项");
  assert.deepEqual(readResultView(second.document).fields,
    [{ source: "lifecycle", visibleTo: "public" }]);
});

test("applyResultView：不存在的计分区域 → 诊断指到该行，**工程不变**", () => {
  const document = project();
  const applied = applyResultView(document, [
    { source: "score", regionId: "tableZ", visibleTo: "p1" },
  ]);
  assert.equal(applied.ok, false);
  if (applied.ok) return;
  assert.equal(applied.problems.length, 1);
  const problem = applied.problems[0];
  assert.ok(problem);
  assert.match(problem.fieldPath, /fields\[0\]\.regionId/);
  assert.match(problem.message, /tableZ/);
  assert.equal((document as Record<string, unknown>).resultViews, undefined,
    "失败时工程必须保持原值");
});

test("applyResultView：不存在的玩家 → 诊断指到该行，**工程不变**", () => {
  const document = project();
  const applied = applyResultView(document, [
    { source: "exit", visibleTo: "p9" },
  ]);
  assert.equal(applied.ok, false);
  if (applied.ok) return;
  assert.ok(applied.problems[0]);
  assert.match(applied.problems[0].fieldPath, /fields\[0\]\.visibleTo/);
  assert.ok(applied.problems[0]);
  assert.match(applied.problems[0].message, /p9/);
});

test("applyResultView：score 缺 regionId → 诊断", () => {
  const applied = applyResultView(project(), [{ source: "score", visibleTo: "p1" }]);
  assert.equal(applied.ok, false);
  if (applied.ok) return;
  assert.ok(applied.problems[0]);
  assert.match(applied.problems[0].fieldPath, /fields\[0\]\.regionId/);
});

test("applyResultView：非法来源 → 诊断", () => {
  const applied = applyResultView(project(), [
    { source: "nonsense" as never, visibleTo: "public" },
  ]);
  assert.equal(applied.ok, false);
  if (applied.ok) return;
  assert.ok(applied.problems[0]);
  assert.match(applied.problems[0].message, /来源/);
});

test("applyResultView：空字段表 = **保存零项配置**（不是移除）", () => {
  // **C306 / EMPTY01 纠正**：原来这条断言"空数组 = 移除"，那是**错的**。
  // PLAN：「`applyResultView` **始终保存一项**，包括 `fields: []`」——
  // 零项是作者的明确决定（"不展示任何字段"），与被移除（回到"还没配"）不同。
  const first = applyResultView(project(), CONTRACT_FIELDS);
  assert.equal(first.ok, true);
  if (!first.ok) return;

  const zero = applyResultView(first.document, []);
  assert.equal(zero.ok, true);
  if (!zero.ok) return;
  const read = readResultView(zero.document);
  assert.equal(read.configured, true, "零项**仍然是配置**");
  assert.deepEqual(read.fields, [], "字段表为空");
  const views = (zero.document as Record<string, unknown>).resultViews as unknown[];
  assert.equal(views.length, 1, "配置项还在，不是消失了");
  assert.deepEqual(views[0], { kind: "compareResult", fields: [] });
});

test("removeResultView：**明确移除**才恢复原展示", () => {
  const first = applyResultView(project(), CONTRACT_FIELDS);
  assert.equal(first.ok, true);
  if (!first.ok) return;
  const removed = removeResultView(first.document);
  assert.equal(removed.ok, true);
  if (!removed.ok) return;
  assert.equal(readResultView(removed.document).configured, false);
  assert.equal((removed.document as Record<string, unknown>).resultViews, undefined);
});

test("removeResultView：**保留其他 kind**，只删 compareResult", () => {
  const other = { kind: "somethingElse", note: "keep me" };
  const withBoth = applyResultView(project({ resultViews: [other] }), CONTRACT_FIELDS);
  assert.equal(withBoth.ok, true);
  if (!withBoth.ok) return;
  const removed = removeResultView(withBoth.document);
  assert.equal(removed.ok, true);
  if (!removed.ok) return;
  const views = (removed.document as Record<string, unknown>).resultViews as unknown[];
  assert.deepEqual(views, [other], "别的 kind 原样保留");
});

test("removeResultView：没配置时也成功（幂等）", () => {
  const removed = removeResultView(project());
  assert.equal(removed.ok, true);
  if (!removed.ok) return;
  assert.equal(readResultView(removed.document).configured, false);
});

test("declaredScoringRegions：只认 Z.ADJUST 且 key=score 的接收区域", () => {
  assert.deepEqual(declaredScoringRegions(project()).sort(), ["tableA", "tableB"]);
  const noScore = project({
    invocations: [{
      id: "x", eventId: "e", flowId: "main",
      receiverBinding: { instanceId: "tableC", kind: "region" },
      methodBinding: { methodId: "Z.ADJUST" },
      parameters: [{ key: "hp" }, { delta: 1 }],
    }],
  });
  assert.deepEqual(declaredScoringRegions(noScore), []);
});

test("declaredPlayerIds：取自 initialSetup.players", () => {
  assert.deepEqual(declaredPlayerIds(project()), ["p1", "p2"]);
});

test("projectResultView：公开只看公开项；甲见到自己的分数", () => {
  const asPublic = projectResultView(CONTRACT_FIELDS, RESULT, { kind: "public" });
  assert.equal(asPublic.state, "ready");
  assert.deepEqual(asPublic.rows.map((one) => one.value), ["win"],
    "公开只见 exit");

  const asP1 = projectResultView(CONTRACT_FIELDS, RESULT,
    { kind: "player", playerId: "p1" });
  assert.deepEqual(asP1.rows.map((one) => one.value), ["win", 1],
    "甲还应看到 tableA=1");
});

test("projectResultView：乙看得到自己的 0 分（零值保留）", () => {
  const asP2 = projectResultView(CONTRACT_FIELDS, RESULT,
    { kind: "player", playerId: "p2" });
  assert.deepEqual(asP2.rows.map((one) => one.value), ["win", 0],
    "乙的 tableB 是 0，必须显示");
});

test("projectResultView：作者看到两项分数并可追溯来源事件", () => {
  const fields: ResultViewField[] = [
    ...CONTRACT_FIELDS,
    { source: "sourceEventId", visibleTo: "public" },
  ];
  const asAuthor = projectResultView(fields, RESULT, { kind: "author" });
  assert.deepEqual(asAuthor.rows.map((one) => one.value),
    ["win", 1, 0, "settle-win"]);
});

test("projectResultView：**没配**来源事件时，作者仍然看得到（契约 visibleTo）", () => {
  // 契约原文：「author preview sees all configured rows **and sourceEventId**」
  // —— 作者视角要**额外**看到来源事件，即使没配那一行。
  // 执行单也写：「作者可看两分和 settle-win」。
  const asAuthor = projectResultView(CONTRACT_FIELDS, RESULT, { kind: "author" });
  assert.deepEqual(asAuthor.rows.map((one) => one.value),
    ["win", 1, 0, "settle-win"],
    "作者应额外拿到 settle-win");
  assert.match(String(asAuthor.rows[3]?.label ?? ""), /来源事件/);
});

test("projectResultView：**配了**来源事件就不重复追加", () => {
  const withSource: ResultViewField[] = [
    { source: "exit", visibleTo: "public" },
    { source: "sourceEventId", visibleTo: "author" },
  ];
  const asAuthor = projectResultView(withSource, RESULT, { kind: "author" });
  assert.deepEqual(asAuthor.rows.map((one) => one.value), ["win", "settle-win"],
    "只出现一次来源事件");
  const asPublic = projectResultView(withSource, RESULT, { kind: "public" });
  assert.deepEqual(asPublic.rows.map((one) => one.value), ["win"],
    "公开视角看不到作者专属的来源事件");
});

test("projectResultView：**只读 result，不读实时余额**", () => {
  // result 里是 1，若实现去读实时余额会得到别的值 —— 这里用一份"故意不同"的
  // 记录验证：分数只能来自 result.scores。
  const asP1 = projectResultView(CONTRACT_FIELDS,
    { exit: "win", sourceEventId: "settle-win", scores: { tableA: 7, tableB: 3 },
      lifecycle: "ended" },
    { kind: "player", playerId: "p1" });
  assert.deepEqual(asP1.rows.map((one) => one.value), ["win", 7]);
});

test("projectResultView：尚无记录 → waiting（不是 0 分）", () => {
  const none = projectResultView(CONTRACT_FIELDS, null, { kind: "author" });
  assert.equal(none.state, "waiting");
  assert.deepEqual(none.rows, []);
});

test("projectResultView：字段顺序就是展示顺序", () => {
  const ordered: ResultViewField[] = [
    { source: "sourceEventId", visibleTo: "author" },
    { source: "exit", visibleTo: "public" },
    { source: "score", regionId: "tableA", visibleTo: "p1" },
  ];
  const asAuthor = projectResultView(ordered, RESULT, { kind: "author" });
  assert.deepEqual(asAuthor.rows.map((one) => one.value),
    ["settle-win", "win", 1]);
  assert.deepEqual(asAuthor.rows.map((one) => one.fieldPath),
    ["resultViews[].fields[0]", "resultViews[].fields[1]",
     "resultViews[].fields[2]"]);
});

test("readResultView：**多个 compareResult** 时如实报 conflict", () => {
  // 契约 `maxMatchingEntries: 1`；PLAN 要求「输入中多个同类视图给出原因」。
  const document = project({
    resultViews: [
      { kind: "compareResult", fields: [{ source: "exit", visibleTo: "public" }] },
      { kind: "other", note: "keep" },
      { kind: "compareResult", fields: [{ source: "lifecycle", visibleTo: "public" }] },
    ],
  });
  const read = readResultView(document);
  assert.equal(read.configured, true);
  assert.deepEqual(read.fields, [{ source: "exit", visibleTo: "public" }],
    "读出的是第一个");
  assert.ok(read.conflict, "必须报 conflict，不能静默");
  assert.match(read.conflict ?? "", /2 个 compareResult/);
  assert.match(read.conflict ?? "", /resultViews\[2\]/);
});

test("applyResultView：**多个 compareResult** 时拒绝并保留工程", () => {
  const document = project({
    resultViews: [
      { kind: "compareResult", fields: [{ source: "exit", visibleTo: "public" }] },
      { kind: "compareResult", fields: [{ source: "lifecycle", visibleTo: "public" }] },
    ],
  });
  const before = JSON.stringify(document);
  const applied = applyResultView(document, CONTRACT_FIELDS);
  assert.equal(applied.ok, false, "不该猜改哪一个");
  if (applied.ok) return;
  assert.match(applied.problems[0]?.message ?? "", /compareResult/);
  assert.match(applied.problems[0]?.fieldPath ?? "", /resultViews\[1\]/);
  assert.equal(JSON.stringify(document), before, "工程必须保持原值");
});

test("readResultView：只有一个时没有 conflict", () => {
  const applied = applyResultView(project(), CONTRACT_FIELDS);
  assert.equal(applied.ok, true);
  if (!applied.ok) return;
  assert.equal(readResultView(applied.document).conflict, undefined);
});

test("projectResultView：**零字段**时作者仍看得到来源事件（C307 EMPTY01）", () => {
  // C 原话：「零字段工程已保存正确。用该工程打一局并切作者视角，
  // **模块已投影 settle-win，页面却显示零字段提示**。」
  // 模块本来就对 —— 是页面在调用前特判把结果挡掉了。这里把模块行为钉住。
  const asAuthor = projectResultView([], RESULT, { kind: "author" });
  assert.deepEqual(asAuthor.rows.map((one) => one.value), ["settle-win"],
    "零字段 + 作者 → 仍有一行来源事件");
  assert.match(String(asAuthor.rows[0]?.label ?? ""), /来源事件/);

  const asPublic = projectResultView([], RESULT, { kind: "public" });
  assert.deepEqual(asPublic.rows, [], "零字段 + 公开 → 确实看不到任何字段");

  const asP1 = projectResultView([], RESULT, { kind: "player", playerId: "p1" });
  assert.deepEqual(asP1.rows, [], "零字段 + 玩家 → 看不到任何字段");
});

test("removeResultView：**多个 compareResult** 时拒绝（C307 DUP01）", () => {
  // C 原话：「点击移除却报告成功并把两项改成一项。」
  const document = project({
    resultViews: [
      { kind: "compareResult", fields: [{ source: "exit", visibleTo: "public" }] },
      { kind: "compareResult", fields: [{ source: "lifecycle", visibleTo: "public" }] },
    ],
  });
  const before = JSON.stringify(document);
  const removed = removeResultView(document);
  assert.equal(removed.ok, false, "不该假装成功");
  if (removed.ok) return;
  assert.match(removed.problems[0]?.message ?? "", /compareResult/);
  assert.match(removed.problems[0]?.fieldPath ?? "", /resultViews\[1\]/);
  assert.equal(JSON.stringify(document), before, "工程保持原值");
});
