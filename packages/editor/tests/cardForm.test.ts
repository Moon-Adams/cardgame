/**
 * R219 / PLAN 89：**卡牌属性声明与开局实例**（0.2.5 候选）。
 *
 * 契约纪律（`0.2.5/author-package.schema.json`）：
 * - `body.cardAttributes = { 字段: {type:"integer", default:<int>} }`，两键**都必填**、
 *   `additionalProperties: false`、整数 ±9007199254740991；
 * - `initialSetup.cards = [{id, definitionId, values?}]`，`values` 可省略（= 全用默认）；
 * - **省略 = 用默认值**（不是写 0）；**精确保存**（超安全整数拒绝并保原文）。
 */
import { test } from "node:test";
import assert from "node:assert/strict";

import {
  CARD_SCHEMA_VERSION,
  CARD_VALUE_MAX,
  CARD_VALUE_MIN,
  BAD_OVERRIDE,
  applyCardAttributes,
  applyCardInstances,
  applyCardPlacements,
  applyCardCompare,
  applyCardInstancePatch,
  applyCardPlacement,
  readCardCompares,
  readCardPlacements,
  collectCardReferences,
  enableCardVersion,
  parseExactInteger,
  readCardAttributes,
  readCardInstances,
  resolveCardValue,
  type CardAttributeDraft,
  type CardInstanceDraft,
} from "../src/rules-v1/cardForm.ts";

function doc(version = "0.2.5", extra: Record<string, unknown> = {}): string {
  return JSON.stringify({
    schemaVersion: version,
    semanticVersion: version,
    packageId: "pkg-cards",
    definitions: [
      // **R221**：建实例要求定义**已声明属性**，所以默认夹具带一个 rank
      { kind: "material", id: "playingCard",
        body: { cardAttributes: { rank: { type: "integer", default: 5 } } } },
      { kind: "region", id: "table" },
    ],
    ...extra,
  }, null, 2);
}

function attr(name: string, value: string): CardAttributeDraft {
  return { name, defaultValue: value };
}

function card(id: string, definitionId: string,
              overrides: Record<string, string> = {}): CardInstanceDraft {
  return { id, definitionId, overrides };
}

// ============ 精确保存 ============

test("parseExactInteger：常规整数", () => {
  const cases: Array<[string, number]> = [["5", 5], ["0", 0], ["-3", -3],
    ["+7", 7], [" 12 ", 12]];
  for (const [text, want] of cases) {
    const got = parseExactInteger(text);
    assert.equal(got.ok, true, text);
    assert.equal(got.ok === true ? got.value : null, want, text);
  }
});

test("parseExactInteger：超出安全整数必须拒绝（不静默丢精度）", () => {
  // `Number("9007199254740993")` 会变成 …992
  const unsafe = "9007199254740993";
  assert.equal(Number.isSafeInteger(Number(unsafe)), false, "前提");
  const got = parseExactInteger(unsafe);
  assert.equal(got.ok, false);
  assert.ok(got.ok === false && got.reason.includes("无法精确保存"),
    got.ok === false ? got.reason : "");
});

test("parseExactInteger：非整数与空值", () => {
  for (const text of ["", "  ", "abc", "1.5", "1e3", "0x10"]) {
    const got = parseExactInteger(text);
    assert.equal(got.ok, false, JSON.stringify(text));
  }
});

test("parseExactInteger：边界值可接受", () => {
  for (const want of [CARD_VALUE_MIN, CARD_VALUE_MAX]) {
    const got = parseExactInteger(String(want));
    assert.equal(got.ok, true, String(want));
    assert.equal(got.ok === true ? got.value : null, want);
  }
});

// ============ 读 ============

test("没有 cardAttributes 是合法的", () => {
  // 用**没有**属性的夹具（默认夹具为了建实例已经带 rank）
  const bare = JSON.stringify({
    schemaVersion: "0.2.5", semanticVersion: "0.2.5",
    definitions: [{ kind: "material", id: "playingCard" }],
  }, null, 2);
  const read = readCardAttributes(bare);
  assert.equal(read.ok, true);
  assert.deepEqual(read.attributes, []);
});

test("读出整数属性声明", () => {
  const text = doc("0.2.5", {
    definitions: [
      { kind: "material", id: "playingCard",
        body: { cardAttributes: {
          rank: { type: "integer", default: 5 },
          suit: { type: "integer", default: 0 },
        } } },
    ],
  });
  const read = readCardAttributes(text);
  assert.equal(read.ok, true, JSON.stringify(read.diagnostics));
  const fields = read.attributes[0]!.fields;
  assert.deepEqual(fields, [attr("rank", "5"), attr("suit", "0")]);
});

test("旧版本的 cardAttributes 读得出但不合法且指向升级", () => {
  const text = doc("0.2.4", {
    definitions: [{ kind: "material", id: "playingCard",
      body: { cardAttributes: { rank: { type: "integer", default: 5 } } } }],
  });
  const read = readCardAttributes(text);
  assert.equal(read.ok, false);
  assert.ok(read.diagnostics.some(
    (one) => one.code === "card_version_unsupported"));
  assert.ok(read.diagnostics.some((one) => one.message.includes("0.2.5")));
});

test("属性声明的三类坏形状都被具名指出", () => {
  const text = doc("0.2.5", {
    definitions: [{ kind: "material", id: "c1", body: { cardAttributes: {
      a: { type: "string", default: 1 },
      b: { type: "integer", default: 1, extra: true },
      d: { type: "integer", default: 1.5 },
    } } }],
  });
  const read = readCardAttributes(text);
  assert.equal(read.ok, false);
  const codes = read.diagnostics.map((one) => one.code);
  assert.ok(codes.includes("card_attribute_type_invalid"));
  assert.ok(codes.includes("card_attribute_unknown_field"));
  assert.ok(codes.includes("card_attribute_default_invalid"));
});

// ============ 写属性 ============

test("写属性：只改 schemaVersion 之外的目标定义", () => {
  const result = applyCardAttributes(doc(), "playingCard",
    [attr("rank", "5")]);
  assert.equal(result.ok, true, JSON.stringify(result.diagnostics));
  const parsed = JSON.parse(result.documentText) as {
    definitions: Array<Record<string, unknown>> };
  const card = parsed.definitions.find((one) => one.id === "playingCard")!;
  assert.deepEqual((card.body as Record<string, unknown>).cardAttributes,
    { rank: { type: "integer", default: 5 } });
  // 另一个定义不动
  const region = parsed.definitions.find((one) => one.id === "table")!;
  assert.equal("body" in region, false);
});

test("写属性：空列表要**删掉字段**（不是写空对象）", () => {
  const withAttrs = doc("0.2.5", {
    definitions: [{ kind: "material", id: "playingCard",
      body: { cardAttributes: { rank: { type: "integer", default: 5 } } } }],
  });
  const result = applyCardAttributes(withAttrs, "playingCard", []);
  assert.equal(result.ok, true);
  const parsed = JSON.parse(result.documentText) as {
    definitions: Array<Record<string, unknown>> };
  const card = parsed.definitions.find((one) => one.id === "playingCard")!;
  // **body 也一起没了**（空对象不留）
  assert.equal("body" in card, false);
});

test("写属性：重复名/空名/坏默认值都拒绝并保原文", () => {
  const original = doc();
  const cases: Array<[CardAttributeDraft[], string]> = [
    [[attr("a", "1"), attr("a", "2")], "card_attribute_name_duplicated"],
    [[attr("", "1")], "card_attribute_name_missing"],
    [[attr("a b", "1")], "card_attribute_name_invalid"],
    [[attr("a", "1.5")], "card_attribute_default_invalid"],
    [[attr("a", "9007199254740993")], "card_attribute_default_invalid"],
  ];
  for (const [fields, code] of cases) {
    const result = applyCardAttributes(original, "playingCard", fields);
    assert.equal(result.ok, false, code);
    assert.equal(result.documentText, original, `${code} 必须保原文`);
    assert.equal(result.diagnostics[0]?.code, code);
  }
});

test("写属性：旧版本拒绝且保原文", () => {
  const original = doc("0.2.4");
  const result = applyCardAttributes(original, "playingCard", [attr("rank", "5")]);
  assert.equal(result.ok, false);
  assert.equal(result.documentText, original);
  assert.equal(result.diagnostics[0]?.code, "card_version_unsupported");
});

test("写属性：定义缺失/重复不任选", () => {
  const missing = applyCardAttributes(doc(), "nope", [attr("a", "1")]);
  assert.equal(missing.ok, false);
  assert.equal(missing.diagnostics[0]?.code, "card_definition_missing");

  const dup = doc("0.2.5", {
    definitions: [{ kind: "material", id: "x" }, { kind: "material", id: "x" }],
  });
  const ambiguous = applyCardAttributes(dup, "x", [attr("a", "1")]);
  assert.equal(ambiguous.ok, false);
  assert.equal(ambiguous.diagnostics[0]?.code, "card_definition_ambiguous");
});

// ============ 写实例 ============

test("写实例：省略 values 表示全用默认值", () => {
  const result = applyCardInstances(doc(), [card("c1", "playingCard")]);
  assert.equal(result.ok, true, JSON.stringify(result.diagnostics));
  const parsed = JSON.parse(result.documentText) as {
    initialSetup: { cards: Array<Record<string, unknown>> } };
  assert.deepEqual(parsed.initialSetup.cards, [
    { id: "c1", definitionId: "playingCard" },
  ]);
  assert.equal("values" in parsed.initialSetup.cards[0]!, false,
    "省略覆盖时不该出现 values 键");
});

test("写实例：覆盖值按整数写入", () => {
  const result = applyCardInstances(doc(), [
    card("left", "playingCard", { rank: "8" }),
    card("right", "playingCard"),
  ]);
  assert.equal(result.ok, true);
  const parsed = JSON.parse(result.documentText) as {
    initialSetup: { cards: Array<Record<string, unknown>> } };
  assert.deepEqual(parsed.initialSetup.cards[0]!.values, { rank: 8 });
  assert.equal("values" in parsed.initialSetup.cards[1]!, false);
});

test("写实例：空覆盖字符串 = 不覆盖", () => {
  const result = applyCardInstances(doc(), [
    card("c1", "playingCard", { rank: "" }),
  ]);
  assert.equal(result.ok, true);
  const parsed = JSON.parse(result.documentText) as {
    initialSetup: { cards: Array<Record<string, unknown>> } };
  assert.equal("values" in parsed.initialSetup.cards[0]!, false);
});

test("写实例：id 缺失/重复、引用缺失、坏值都拒绝并保原文", () => {
  const original = doc();
  const cases: Array<[CardInstanceDraft[], string]> = [
    [[card("", "playingCard")], "card_id_missing"],
    [[card("c1", "")], "card_definition_missing"],
    [[card("c1", "playingCard"), card("c1", "playingCard")], "card_id_duplicated"],
    [[card("c1", "playingCard", { rank: "abc" })], "card_value_invalid"],
    [[card("c1", "playingCard", { rank: "9007199254740993" })], "card_value_invalid"],
  ];
  for (const [cards, code] of cases) {
    const result = applyCardInstances(original, cards);
    assert.equal(result.ok, false, code);
    assert.equal(result.documentText, original, `${code} 必须保原文`);
    assert.equal(result.diagnostics[0]?.code, code);
  }
});

// ============ 写实例：模板必须是唯一的物料模板（R315 / CARDTEMPLATE）============

/**
 * 修前这里只用 `attributesByDefinition.get(definitionId)` —— 那是
 * `readCardAttributes` 的投影、**以 definitionId 做 Map 键**，于是：
 *
 * ① **同名多定义**时 Map 只留后一个，`third → playingCard` 照样通过；
 * ② `readCardAttributes` 里 `kind` 出现 **0 次**（按 `body.cardAttributes`
 *    有就收录），于是 `table`（region）放了 `cardAttributes.rank` 之后，
 *    `third → table` 被当成合法模板。
 *
 * 这两条都是"旧工程里已经存在的错输入"：页面上选不到，但一份从别处来的
 * 工程能带进来。
 */
test("写实例：模板不是 material 要拒并保原文（R315）", () => {
  // 在 region `table` 上放一个 cardAttributes —— 它不是物料，不能当模板
  const original = JSON.stringify({
    ...JSON.parse(doc()),
    definitions: [
      { kind: "material", id: "playingCard",
        body: { cardAttributes: { rank: { type: "integer", default: 5 } } } },
      { kind: "region", id: "table",
        body: { cardAttributes: { rank: { type: "integer", default: 1 } } } },
    ],
  }, null, 2);
  const result = applyCardInstances(original,
    [card("third", "table")]);
  assert.equal(result.ok, false, "区域定义不该能当卡牌模板");
  assert.equal(result.diagnostics[0]?.code, "card_template_not_material");
  assert.equal(result.diagnostics[0]?.path, "cards[0].definitionId");
  assert.match(String(result.diagnostics[0]?.message), /table/,
               "消息里要有具体模板名");
  assert.equal(result.documentText, original, "拒绝必须保原文");
});

test("写实例：模板同名多定义要拒并保原文（R315）", () => {
  const base = JSON.parse(doc());
  const playingCard = base.definitions
    .find((one: { id: string }) => one.id === "playingCard");
  const original = JSON.stringify({
    ...base,
    // 复制一份同 id 的定义 —— 旧工程里可能已经存在
    definitions: [...base.definitions, JSON.parse(JSON.stringify(playingCard))],
  }, null, 2);
  const result = applyCardInstances(original, [
    card("left", "playingCard"),
    card("third", "playingCard"),
  ]);
  assert.equal(result.ok, false, "同名多定义不能任选一个当模板");
  assert.equal(result.diagnostics[0]?.code, "card_definition_ambiguous");
  // 「依输入顺序定位首个受影响实例」：left 是列表里第一个踩到它的
  assert.equal(result.diagnostics[0]?.path, "cards[0].definitionId");
  assert.match(String(result.diagnostics[0]?.message), /playingCard/);
  assert.equal(result.documentText, original, "拒绝必须保原文");
});

test("写实例：受影响实例的下标跟着列表偏移（R315）", () => {
  const original = JSON.stringify({
    ...JSON.parse(doc()),
    definitions: [
      { kind: "material", id: "playingCard",
        body: { cardAttributes: { rank: { type: "integer", default: 5 } } } },
      { kind: "region", id: "table",
        body: { cardAttributes: { rank: { type: "integer", default: 1 } } } },
    ],
  }, null, 2);
  // 前面先放一个**合法**实例，坏的那个在 index 2
  const result = applyCardInstances(original, [
    card("zeroth", "playingCard"),
    card("first", "playingCard"),
    card("third", "table"),
  ]);
  assert.equal(result.ok, false);
  assert.equal(result.diagnostics[0]?.path, "cards[2].definitionId",
               "下标要指向真正踩到它的那个实例");
});

test("写实例：干净工程的合法模板仍然成功（R315 对照）", () => {
  const original = doc();
  const result = applyCardInstances(original, [
    card("left", "playingCard", { rank: "8" }),
    card("right", "playingCard", { rank: "17" }),
    card("third", "playingCard"),
  ]);
  assert.equal(result.ok, true, JSON.stringify(result.diagnostics));
  const written = JSON.parse(result.documentText);
  const ids = written.initialSetup.cards.map((one: { id: string }) => one.id);
  assert.deepEqual(ids, ["left", "right", "third"]);
  // 原有覆盖不被改动
  const left = written.initialSetup.cards
    .find((one: { id: string }) => one.id === "left");
  assert.equal(left.values.rank, 8, "left 的覆盖被改动了");
});

test("写实例：空列表要删掉 initialSetup.cards", () => {
  const withCards = doc("0.2.5", {
    initialSetup: { cards: [{ id: "c1", definitionId: "playingCard" }] },
  });
  const result = applyCardInstances(withCards, []);
  assert.equal(result.ok, true);
  const parsed = JSON.parse(result.documentText) as Record<string, unknown>;
  assert.equal("initialSetup" in parsed, false);
});

// ============ 解值（实例 ID + 字段名）============

test("解值：没有覆盖时取声明默认值", () => {
  let text = applyCardAttributes(doc(), "playingCard",
    [attr("rank", "5")]).documentText;
  text = applyCardInstances(text, [card("c1", "playingCard")]).documentText;
  const got = resolveCardValue(text, "c1", "rank");
  assert.equal(got.ok, true);
  assert.equal(got.ok === true ? got.value : null, 5);
  assert.equal(got.ok === true ? got.source : "", "default");
});

test("解值：有覆盖时取实例当前值", () => {
  let text = applyCardAttributes(doc(), "playingCard",
    [attr("rank", "5")]).documentText;
  text = applyCardInstances(text, [
    card("left", "playingCard", { rank: "8" }),
    card("right", "playingCard"),
  ]).documentText;
  const left = resolveCardValue(text, "left", "rank");
  assert.equal(left.ok === true ? left.value : null, 8);
  assert.equal(left.ok === true ? left.source : "", "override");
  const right = resolveCardValue(text, "right", "rank");
  assert.equal(right.ok === true ? right.value : null, 5);
  assert.equal(right.ok === true ? right.source : "", "default");
});

test("解值：实例缺失 / 字段未声明都具名拒绝", () => {
  let text = applyCardAttributes(doc(), "playingCard",
    [attr("rank", "5")]).documentText;
  text = applyCardInstances(text, [card("c1", "playingCard")]).documentText;

  const noCard = resolveCardValue(text, "nope", "rank");
  assert.equal(noCard.ok, false);
  assert.equal(noCard.ok === false ? noCard.diagnostics[0]?.code : "",
    "card_missing");

  const noField = resolveCardValue(text, "c1", "nope");
  assert.equal(noField.ok, false);
  assert.equal(noField.ok === false ? noField.diagnostics[0]?.code : "",
    "card_field_missing");
});

// ============ 升级 ============

test("升级：0.2.4 → 0.2.5 只改两个版本字段", () => {
  const before = doc("0.2.4");
  const result = enableCardVersion(before, {
    explicit: true, baseDocument: before,
  });
  assert.equal(result.ok, true);
  assert.equal(result.status, "upgraded");
  const after = JSON.parse(result.documentText) as Record<string, unknown>;
  assert.equal(after.schemaVersion, "0.2.5");
  assert.equal(after.semanticVersion, "0.2.5");
  assert.deepEqual(after.definitions,
    (JSON.parse(before) as Record<string, unknown>).definitions);
});

test("升级：已是 0.2.5 → already_enabled 且一个字节都不改", () => {
  const before = doc("0.2.5");
  const result = enableCardVersion(before, {
    explicit: true, baseDocument: before,
  });
  assert.equal(result.status, "already_enabled");
  assert.equal(result.changed, false);
  assert.equal(result.documentText, before);
});

test("升级：必须显式、草稿须基于当前文档", () => {
  const before = doc("0.2.4");
  assert.equal(enableCardVersion(before, {}).ok, false);
  assert.equal(enableCardVersion(before, {
    explicit: true, baseDocument: before + " ",
  }).ok, false);
});

test("升级：未知版本仍拒（不凭形状放行）", () => {
  for (const version of ["0.1.999", "0.9.0", "9.0.0"]) {
    const before = doc(version);
    const result = enableCardVersion(before, {
      explicit: true, baseDocument: before,
    });
    assert.equal(result.ok, false, version);
    assert.equal(result.status, "unsupported", version);
    assert.equal(result.documentText, before, version);
  }
});

// ============ 端到端：89 的比点场景 ============

test("端到端：left 覆盖 8、right 省略 → 8/5；改 right 为 9 → 8/9", () => {
  let text = enableCardVersion(doc("0.2.4"), {
    explicit: true, baseDocument: doc("0.2.4"),
  }).documentText;
  text = applyCardAttributes(text, "playingCard", [attr("rank", "5")]).documentText;
  text = applyCardInstances(text, [
    card("left", "playingCard", { rank: "8" }),
    card("right", "playingCard"),
  ]).documentText;

  const left1 = resolveCardValue(text, "left", "rank");
  const right1 = resolveCardValue(text, "right", "rank");
  assert.equal(left1.ok === true ? left1.value : null, 8);
  assert.equal(right1.ok === true ? right1.value : null, 5);

  // 只把 right 的开局覆盖改成 9
  text = applyCardInstances(text, [
    card("left", "playingCard", { rank: "8" }),
    card("right", "playingCard", { rank: "9" }),
  ]).documentText;
  const right2 = resolveCardValue(text, "right", "rank");
  assert.equal(right2.ok === true ? right2.value : null, 9);
  const left2 = resolveCardValue(text, "left", "rank");
  assert.equal(left2.ok === true ? left2.value : null, 8, "left 不受影响");
});

test("协议常量是 0.2.5", () => {
  assert.equal(CARD_SCHEMA_VERSION, "0.2.5");
});

// ============ R226：比点作者入口（数据层）============

/** 备好两牌两状态的文档，供比点用。 */
function compareReady(): string {
  let text = applyCardAttributes(doc(), "playingCard",
    [attr("rank", "5")]).documentText;
  text = applyCardInstances(text, [
    card("left", "playingCard", { rank: "8" }),
    card("right", "playingCard"),
  ]).documentText;
  const parsed = JSON.parse(text) as Record<string, unknown>;
  parsed.flows = [{ id: "main", states: ["s1", "s2"] }];
  return JSON.stringify(parsed, null, 2);
}

function cmpDraft(over: Partial<Parameters<typeof applyCardCompare>[1]> = {}) {
  return {
    queryId: "cmpLeftWins",
    leftId: "left",
    rightId: "right",
    field: "rank",
    flowId: "main",
    stateId: "s1",
    trueTarget: "s2",
    ...over,
  };
}

test("比点：生成两 read + 一个 gt + 一条出口", () => {
  const result = applyCardCompare(compareReady(), cmpDraft());
  assert.equal(result.ok, true, JSON.stringify(result.diagnostics));
  const parsed = JSON.parse(result.documentText) as {
    queries: Array<{ id: string; expression: {
      basis: string;
      nodes: Array<Record<string, unknown>>;
      exits: Array<Record<string, unknown>> } }> };
  const query = parsed.queries.find((one) => one.id === "cmpLeftWins");
  assert.ok(query !== undefined);
  // **basis 必须是契约枚举**（不是 record）
  assert.equal(query.expression.basis, "committed_state");
  const reads = query.expression.nodes.filter((n) => n.kind === "read");
  assert.equal(reads.length, 2);
  assert.equal(reads[0]?.readFrom, "left");
  assert.equal(reads[1]?.readFrom, "right");
  assert.equal(reads[0]?.readField, "rank");
  // 出口挂在 main/s1 上
  assert.deepEqual(query.expression.exits[0], {
    id: "cmpLeftWins_true", flow: "main", state: "s1",
    condition: "cmpLeftWins_gt", target: "s2",
  });
});

test("比点：读回与写入一致", () => {
  const result = applyCardCompare(compareReady(), cmpDraft());
  const read = readCardCompares(result.documentText);
  assert.equal(read.length, 1);
  // **R227**：读回多了 `elseTarget`（没配 else 时是空串）—— 这是有意的行为变化，
  // 因为 525 支持「平局走哪条出口」，读回要能把它带出来。
  assert.deepEqual(read[0], {
    queryId: "cmpLeftWins", leftId: "left", rightId: "right",
    field: "rank", flowId: "main", stateId: "s1", trueTarget: "s2",
    elseTarget: "",
  });
});

test("比点：**悬空实例**要拒并保原文", () => {
  const text = compareReady();
  const result = applyCardCompare(text, cmpDraft({ rightId: "ghost" }));
  assert.equal(result.ok, false);
  assert.equal(result.documentText, text);
  assert.equal(result.diagnostics[0]?.code,
               "card_compare_instance_not_found");
});

test("比点：**两侧同一实例**要拒", () => {
  const result = applyCardCompare(compareReady(),
    cmpDraft({ rightId: "left" }));
  assert.equal(result.ok, false);
  assert.equal(result.diagnostics[0]?.code, "card_compare_same_instance");
});

test("比点：**未声明字段**要拒", () => {
  const result = applyCardCompare(compareReady(), cmpDraft({ field: "suit" }));
  assert.equal(result.ok, false);
  assert.equal(result.diagnostics[0]?.code,
               "card_compare_field_not_declared");
});

test("比点：**流程/状态/目标不存在**要拒", () => {
  for (const [over, code] of [
    [{ flowId: "nope" }, "card_compare_flow_not_found"],
    [{ stateId: "nope" }, "card_compare_state_not_found"],
    [{ trueTarget: "nope" }, "card_compare_target_not_found"],
  ] as const) {
    const result = applyCardCompare(compareReady(), cmpDraft(over));
    assert.equal(result.ok, false, JSON.stringify(over));
    assert.equal(result.diagnostics[0]?.code, code, JSON.stringify(over));
  }
});

test("比点：**查询 id 重名**要拒", () => {
  const first = applyCardCompare(compareReady(), cmpDraft());
  const again = applyCardCompare(first.documentText, cmpDraft());
  assert.equal(again.ok, false);
  assert.equal(again.diagnostics[0]?.code, "card_compare_id_duplicated");
});

// ============ R235：按单牌改摆放（混合桌面）============

/** C 235 的 `mixed.json` 形态：chip 在 pile 反面、right 在 table。 */
function mixedDoc(): string {
  const base = doc();
  const parsed = JSON.parse(base);
  parsed.definitions = [
    { kind: "material", id: "playingCard",
      body: { cardAttributes: {
        rank: { type: "integer", default: 5 },
        suit: { type: "integer", default: 1 } } } },
    { kind: "region", id: "table" },
    { kind: "region", id: "pile" },
    { kind: "material", id: "chip" },
  ];
  parsed.initialSetup = {
    cards: [
      { id: "left", definitionId: "playingCard", values: { rank: 8, suit: 3 } },
      { id: "right", definitionId: "playingCard", values: { rank: 9, suit: 4 } },
    ],
    placements: [
      { member: "chip", region: "pile", facing: "face_down" },
      { member: "right", region: "table" },
    ],
  };
  return JSON.stringify(parsed, null, 2);
}

test("单牌摆放：**含筹码的桌面**能新增一张牌，筹码原样保留", () => {
  const result = applyCardPlacement(mixedDoc(),
    { instanceId: "left", regionId: "table" });
  assert.equal(result.ok, true, JSON.stringify(result.diagnostics));
  // **注意**：`readCardPlacements` 的投影**只含 member/region**（C 235 指出的正是这点），
  // 所以朝向要直接看**原文 JSON**，不能指望投影带出来。
  const raw = JSON.parse(result.documentText).initialSetup.placements;
  const chip = raw.find((one: { member: string }) => one.member === "chip");
  assert.ok(chip, "筹码被弄丢了");
  assert.equal(chip.region, "pile");
  assert.equal(chip.facing, "face_down", "筹码的朝向被弄丢了");
  assert.ok(raw.some((one: { member: string }) => one.member === "right"));
  const left = raw.find((one: { member: string }) => one.member === "left");
  assert.equal(left.region, "table");
  assert.equal(raw.length, 3);
});

test("单牌摆放：移除 left **不会**连带筹码和另一张牌", () => {
  let text = applyCardPlacement(mixedDoc(),
    { instanceId: "left", regionId: "table" }).documentText;
  const result = applyCardPlacement(text, { instanceId: "left" });
  assert.equal(result.ok, true, JSON.stringify(result.diagnostics));
  const placements = readCardPlacements(result.documentText).placements;
  assert.equal(placements.length, 2, JSON.stringify(placements));
  assert.ok(placements.some((one) => one.member === "chip"));
  assert.ok(placements.some((one) => one.member === "right"));
  assert.equal(placements.some((one) => one.member === "left"), false);
});

test("单牌摆放：同牌同区只留一条", () => {
  let text = applyCardPlacement(mixedDoc(),
    { instanceId: "left", regionId: "table" }).documentText;
  text = applyCardPlacement(text,
    { instanceId: "left", regionId: "table" }).documentText;
  const placements = readCardPlacements(text).placements;
  assert.equal(placements.filter((one) => one.member === "left").length, 1,
    JSON.stringify(placements));
});

test("单牌摆放：**卡模板**要拒（不能把 playingCard 当牌摆）", () => {
  const before = mixedDoc();
  const result = applyCardPlacement(before,
    { instanceId: "playingCard", regionId: "table" });
  assert.equal(result.ok, false);
  assert.equal(result.documentText, before);
  assert.equal(result.diagnostics[0]?.code, "card_instance_unknown");
});

test("单牌摆放：未知区域要拒并保原文", () => {
  const before = mixedDoc();
  const result = applyCardPlacement(before,
    { instanceId: "left", regionId: "nowhere" });
  assert.equal(result.ok, false);
  assert.equal(result.documentText, before);
  assert.equal(result.diagnostics[0]?.code, "card_region_unknown");
});

test("单牌摆放：原 placements 损坏要拒并保原文", () => {
  const parsed = JSON.parse(mixedDoc());
  parsed.initialSetup.placements = "not-an-array";
  const before = JSON.stringify(parsed, null, 2);
  const result = applyCardPlacement(before,
    { instanceId: "left", regionId: "table" });
  assert.equal(result.ok, false);
  assert.equal(result.documentText, before);
  assert.equal(result.diagnostics[0]?.code, "placements_not_array");
});

/** 有一张覆盖了 rank 与 suit 的实例。 */
function twoFieldInstance(): string {
  let text = applyCardAttributes(doc(), "playingCard",
    [attr("rank", "5"), attr("suit", "1")]).documentText;
  text = applyCardInstances(text, [
    card("left", "playingCard", { rank: "8", suit: "3" }),
    card("right", "playingCard", { rank: "2" }),
  ]).documentText;
  return text;
}

test("就地更新：只改给出的字段，**其它字段原样保留**", () => {
  const result = applyCardInstancePatch(twoFieldInstance(), {
    id: "left", overrides: { rank: "9" },
  });
  assert.equal(result.ok, true, JSON.stringify(result.diagnostics));
  const read = readCardInstances(result.documentText);
  const left = read.cards.find((one) => one.id === "left");
  assert.equal(left?.overrides.rank, 9);
  assert.equal(left?.overrides.suit, 3, "没给出的字段该保留");
  // 别的实例完全不动
  const right = read.cards.find((one) => one.id === "right");
  assert.equal(right?.overrides.rank, 2);
});

test("就地更新：**某字段给空串 = 清掉覆盖、回落到默认**", () => {
  const result = applyCardInstancePatch(twoFieldInstance(), {
    id: "left", overrides: { suit: "" },
  });
  assert.equal(result.ok, true, JSON.stringify(result.diagnostics));
  const read = readCardInstances(result.documentText);
  const left = read.cards.find((one) => one.id === "left");
  assert.equal(left?.overrides.rank, 8, "rank 不受影响");
  assert.equal(Object.hasOwn(left?.overrides ?? {}, "suit"), false,
    "suit 的覆盖该被清掉（于是走定义默认 1）");
});

test("就地更新：`overwrite` 把这批字段整体替换", () => {
  const result = applyCardInstancePatch(twoFieldInstance(), {
    id: "left", overrides: { rank: "7" }, mode: "overwrite",
  });
  assert.equal(result.ok, true, JSON.stringify(result.diagnostics));
  const read = readCardInstances(result.documentText);
  const left = read.cards.find((one) => one.id === "left");
  assert.equal(left?.overrides.rank, 7);
  assert.equal(Object.hasOwn(left?.overrides ?? {}, "suit"), false);
});

test("就地更新：**实例不存在要拒**（不静默新增）并保原文", () => {
  const before = twoFieldInstance();
  const result = applyCardInstancePatch(before,
    { id: "ghost", overrides: { rank: "1" } });
  assert.equal(result.ok, false);
  assert.equal(result.documentText, before);
  assert.equal(result.diagnostics[0]?.code, "card_instance_not_found");
});

test("就地更新：清掉覆盖后编译产物回落到定义默认值", () => {
  const patched = applyCardInstancePatch(twoFieldInstance(), {
    id: "left", overrides: { suit: "" },
  });
  // 读回：suit 不再有覆盖
  const read = readCardInstances(patched.documentText);
  const left = read.cards.find((one) => one.id === "left");
  assert.equal(Object.hasOwn(left?.overrides ?? {}, "suit"), false);
  // 解析取值：没有覆盖 → 走定义默认（只验它能解析出 rank）
  const resolved = resolveCardValue(patched.documentText, "left", "rank");
  assert.equal(resolved.ok, true);
});

/** 取唯一比点查询的 expression 并直接改。 */
function expressionOf(text: string): {
  basis: string; nodes: Array<Record<string, unknown>>;
  exits: Array<Record<string, unknown>>;
} {
  const parsed = JSON.parse(text) as {
    queries: Array<{ expression: {
      basis: string; nodes: Array<Record<string, unknown>>;
      exits: Array<Record<string, unknown>> } }> };
  return parsed.queries[0]!.expression;
}

function rewrite(text: string,
                 mutate: (expr: ReturnType<typeof expressionOf>) => void): string {
  const parsed = JSON.parse(text) as {
    queries: Array<{ expression: Record<string, unknown> }> };
  mutate(expressionOf(text));
  // 直接改 parsed 里的那份（expressionOf 返回的是副本，要重新取）
  const expr = parsed.queries[0]!.expression;
  mutate(expr as unknown as ReturnType<typeof expressionOf>);
  return JSON.stringify(parsed, null, 2);
}

const builtCompare = () =>
  applyCardCompare(compareReady(), cmpDraft()).documentText;

test("R229：**两侧字段不同** → 不算比点（交给通用图编辑器）", () => {
  const text = rewrite(builtCompare(), (expr) => {
    for (const node of expr.nodes) {
      if (node.kind === "read" && node.readFrom === "right") {
        node.readField = "suit";
      }
    }
  });
  assert.equal(readCardCompares(text).length, 0,
    "异字段比较还原不成\"同字段比两边\"");
});

test("R229：**基准不是 committed_state** → 不算比点", () => {
  const text = rewrite(builtCompare(), (expr) => {
    expr.basis = "locked_input";
  });
  assert.equal(readCardCompares(text).length, 0,
    "别的基准读的不是本局已提交值");
});

test("R229：**两条普通出口**（三向比较）→ 交给通用图编辑器", () => {
  const text = rewrite(builtCompare(), (expr) => {
    expr.exits.push({
      id: "cmpLeftWins_lt", flow: "main", state: "s1",
      condition: "cmpLeftWins_gt", target: "s3",
    });
  });
  assert.equal(readCardCompares(text).length, 0,
    "两条普通出口不是快捷比点能表达的形态");
});

test("R229：**其余出口属于别的 flow/state** → 不算比点", () => {
  const text = rewrite(builtCompare(), (expr) => {
    expr.exits.push({
      id: "cmpLeftWins_else", flow: "other", state: "s9",
      isElse: true, condition: "cmpLeftWins_gt", target: "s3",
    });
  });
  assert.equal(readCardCompares(text).length, 0,
    "其余出口必须属于同一条比较的 flow/state");
});

/** 取出唯一那条比点查询并直接改它的 expression。 */
function rawCompare(text: string): Record<string, unknown> {
  const parsed = JSON.parse(text) as { queries: Array<Record<string, unknown>> };
  return parsed.queries[0] as Record<string, unknown>;
}

test("比点：**位置参数**（无 param 名）也能读回", () => {
  const built = applyCardCompare(compareReady(), cmpDraft()).documentText;
  const parsed = JSON.parse(built) as {
    queries: Array<{ expression: { nodes: Array<Record<string, unknown>> } }> };
  // 去掉 args 里的 param 名，只留 from（纯位置参数）
  for (const node of parsed.queries[0]!.expression.nodes) {
    if (node.kind === "tool" && Array.isArray(node.args)) {
      node.args = (node.args as Array<Record<string, unknown>>)
        .map((one) => ({ from: one.from }));
    }
  }
  const read = readCardCompares(JSON.stringify(parsed, null, 2));
  assert.equal(read.length, 1, "位置参数应当也能认出来");
  assert.equal(read[0]?.leftId, "left");
  assert.equal(read[0]?.rightId, "right");
});

test("比点：图里**有多个 gt** 时只认出口指向的那个", () => {
  const built = applyCardCompare(compareReady(), cmpDraft()).documentText;
  const parsed = JSON.parse(built) as {
    queries: Array<{ expression: { nodes: Array<Record<string, unknown>>;
                                   exits: Array<Record<string, unknown>> } }> };
  const expression = parsed.queries[0]!.expression;
  // 加一个**无关的** gt（指向另外两个 read），出口仍指向原来的 gt
  expression.nodes.push(
    { id: "noise_l", kind: "read", type: { type: "integer" },
      readFrom: "right", readField: "rank" },
    { id: "noise_r", kind: "read", type: { type: "integer" },
      readFrom: "left", readField: "rank" },
    { id: "noise_gt", kind: "tool", type: { type: "bool" }, tool: "gt",
      args: [{ param: "a", from: "noise_l" },
             { param: "b", from: "noise_r" }] },
  );
  const read = readCardCompares(JSON.stringify(parsed, null, 2));
  assert.equal(read.length, 1);
  // 出口的 condition 指向 cmpLeftWins_gt → 左右仍是 left / right
  assert.equal(read[0]?.leftId, "left",
    "该认出口指向的那个 gt，不是随便挑一个");
  assert.equal(read[0]?.rightId, "right");
});

test("比点：出口 condition 指向**非 gt** 时不算比点（交给通用图编辑器）", () => {
  const built = applyCardCompare(compareReady(), cmpDraft()).documentText;
  const parsed = JSON.parse(built) as {
    queries: Array<{ expression: { exits: Array<Record<string, unknown>> } }> };
  // 把出口条件改成指向一个 read 节点
  parsed.queries[0]!.expression.exits[0]!.condition = "cmpLeftWins_l";
  const read = readCardCompares(JSON.stringify(parsed, null, 2));
  assert.equal(read.length, 0,
    "还原不成简单比较就该交给通用图编辑器，不能硬认");
});

test("比点：给了 falseTarget 就生成 isElse 出口", () => {
  const result = applyCardCompare(compareReady(),
    cmpDraft({ trueTarget: "s2", falseTarget: "s1" }));
  assert.equal(result.ok, true, JSON.stringify(result.diagnostics));
  const parsed = JSON.parse(result.documentText) as {
    queries: Array<{ id: string; expression: {
      exits: Array<Record<string, unknown>> } }> };
  const query = parsed.queries.find((one) => one.id === "cmpLeftWins");
  assert.ok(query !== undefined);
  const exits = query.expression.exits;
  assert.equal(exits.length, 2, JSON.stringify(exits));
  // 真出口带条件
  const trueExit = exits.find((one) => one.isElse !== true);
  assert.equal(trueExit?.target, "s2");
  assert.equal(trueExit?.condition, "cmpLeftWins_gt");
  // else 出口：`isElse` 为真，但**仍带 `condition`**（契约要求，不然编译被拒）
  const elseExit = exits.find((one) => one.isElse === true);
  assert.equal(elseExit?.target, "s1");
  assert.equal(elseExit?.condition, "cmpLeftWins_gt");
});

test("比点：falseTarget 也能读回", () => {
  const result = applyCardCompare(compareReady(),
    cmpDraft({ trueTarget: "s2", falseTarget: "s1" }));
  const read = readCardCompares(result.documentText);
  assert.equal(read.length, 1);
  assert.equal(read[0]?.trueTarget, "s2");
  assert.equal(read[0]?.elseTarget, "s1");
});

test("比点：不给 falseTarget 时仍只有一条出口（521 行为不变）", () => {
  const result = applyCardCompare(compareReady(), cmpDraft());
  const parsed = JSON.parse(result.documentText) as {
    queries: Array<{ expression: { exits: unknown[] } }> };
  assert.equal(parsed.queries[0]?.expression.exits.length, 1);
});

test("比点：**两种目标可以相同**（C 228：契约没这条限制）", () => {
  const result = applyCardCompare(compareReady(),
    cmpDraft({ trueTarget: "s2", falseTarget: "s2" }));
  assert.equal(result.ok, true,
    "两个出口指向同一个合法状态是允许的："
    + JSON.stringify(result.diagnostics));
  const read = readCardCompares(result.documentText);
  assert.equal(read[0]?.trueTarget, "s2");
  assert.equal(read[0]?.elseTarget, "s2");
});

test("比点：**else 目标不存在**要拒", () => {
  const result = applyCardCompare(compareReady(),
    cmpDraft({ trueTarget: "s2", falseTarget: "nope" }));
  assert.equal(result.ok, false);
  assert.equal(result.diagnostics[0]?.code,
               "card_compare_else_target_not_found");
});

test("比点：读回**左右不颠倒**（节点数组顺序被打乱也一样）", () => {  const result = applyCardCompare(compareReady(), cmpDraft());
  const parsed = JSON.parse(result.documentText) as {
    queries: Array<{ id: string; expression: {
      nodes: Array<Record<string, unknown>> } }> };
  const query = parsed.queries.find((one) => one.id === "cmpLeftWins");
  assert.ok(query !== undefined);
  // **把 read 节点在数组里对调** —— 语义没变（gt 的 args 仍指向原节点）
  const nodes = [...query.expression.nodes];
  const readIdx = nodes.map((n, i) => (n.kind === "read" ? i : -1))
    .filter((i) => i >= 0);
  const first = readIdx[0] as number;
  const second = readIdx[1] as number;
  const tmp = nodes[first] as Record<string, unknown>;
  nodes[first] = nodes[second] as Record<string, unknown>;
  nodes[second] = tmp;
  query.expression.nodes = nodes;
  const shuffled = JSON.stringify(parsed, null, 2);

  // 打乱之后读回**仍是 left / right**（靠 gt 的 args 判，不靠数组顺序）
  const read = readCardCompares(shuffled);
  assert.equal(read.length, 1);
  assert.equal(read[0]?.leftId, "left", JSON.stringify(read[0]));
  assert.equal(read[0]?.rightId, "right", JSON.stringify(read[0]));
});

// ============ R224：开局摆放（作者入口的数据层）============

test("摆放：写入并读回", () => {
  let text = applyCardAttributes(doc(), "playingCard",
    [attr("rank", "5")]).documentText;
  text = applyCardInstances(text, [
    card("left", "playingCard", { rank: "8" }),
    card("right", "playingCard"),
  ]).documentText;

  const result = applyCardPlacements(text, [
    { member: "left", region: "table" },
    { member: "right", region: "table" },
  ]);
  assert.equal(result.ok, true, JSON.stringify(result.diagnostics));
  const parsed = JSON.parse(result.documentText) as {
    initialSetup: { placements: Array<Record<string, unknown>> } };
  assert.deepEqual(parsed.initialSetup.placements, [
    { member: "left", region: "table" },
    { member: "right", region: "table" },
  ]);
  // 读回一致
  const read = readCardPlacements(result.documentText);
  assert.equal(read.ok, true);
  assert.deepEqual(read.placements,
    [{ member: "left", region: "table" },
     { member: "right", region: "table" }]);
});

test("摆放：**悬空引用**（卡牌不存在）要拒并保原文", () => {
  let text = applyCardAttributes(doc(), "playingCard",
    [attr("rank", "5")]).documentText;
  text = applyCardInstances(text, [card("left", "playingCard")]).documentText;
  const result = applyCardPlacements(text, [{ member: "ghost", region: "table" }]);
  assert.equal(result.ok, false);
  assert.equal(result.documentText, text);
  assert.equal(result.diagnostics[0]?.code, "placement_member_not_found");
});

test("摆放：**区域不存在**要拒并保原文", () => {
  let text = applyCardAttributes(doc(), "playingCard",
    [attr("rank", "5")]).documentText;
  text = applyCardInstances(text, [card("left", "playingCard")]).documentText;
  const result = applyCardPlacements(text,
    [{ member: "left", region: "nowhere" }]);
  assert.equal(result.ok, false);
  assert.equal(result.documentText, text);
  assert.equal(result.diagnostics[0]?.code, "placement_region_not_found");
});

test("摆放：**同一张牌重复摆放**要拒", () => {
  let text = applyCardAttributes(doc(), "playingCard",
    [attr("rank", "5")]).documentText;
  text = applyCardInstances(text, [card("left", "playingCard")]).documentText;
  const result = applyCardPlacements(text, [
    { member: "left", region: "table" },
    { member: "left", region: "table" },
  ]);
  assert.equal(result.ok, false);
  assert.equal(result.diagnostics[0]?.code, "placement_duplicated");
});

test("摆放：空列表要删掉 placements", () => {
  let text = applyCardAttributes(doc(), "playingCard",
    [attr("rank", "5")]).documentText;
  text = applyCardInstances(text, [card("left", "playingCard")]).documentText;
  text = applyCardPlacements(text, [{ member: "left", region: "table" }])
    .documentText;
  const cleared = applyCardPlacements(text, []);
  assert.equal(cleared.ok, true);
  assert.equal(readCardPlacements(cleared.documentText).placements.length, 0);
});

test("摆放：与实例写入**互不破坏**", () => {
  let text = applyCardAttributes(doc(), "playingCard",
    [attr("rank", "5")]).documentText;
  text = applyCardInstances(text, [card("left", "playingCard", { rank: "8" })])
    .documentText;
  text = applyCardPlacements(text, [{ member: "left", region: "table" }])
    .documentText;
  // 再加一张牌 —— 摆放还在
  text = applyCardInstances(text, [
    card("left", "playingCard", { rank: "8" }),
    card("right", "playingCard"),
  ]).documentText;
  const read = readCardPlacements(text);
  assert.deepEqual(read.placements, [{ member: "left", region: "table" }]);
  // 牌值也还在
  assert.equal(resolveCardValue(text, "left", "rank").ok, true);
});

// ============ R221：C 报的四个真缺陷 ============

test("R221 ①：写入**拒绝悬空引用**（定义不存在）", () => {
  const original = doc();
  const result = applyCardInstances(original, [
    card("c1", "notADefinition"),
  ]);
  assert.equal(result.ok, false, "不存在的定义不该被接受");
  assert.equal(result.documentText, original, "必须保原文");
  assert.equal(result.diagnostics[0]?.code, "card_definition_not_found");
  assert.ok(result.diagnostics[0]?.message.includes("悬空引用"));
});

test("R221 ②：写入**拒绝未声明字段**", () => {
  const original = doc();          // 只声明了 rank
  const result = applyCardInstances(original, [
    card("c1", "playingCard", { suit: "3" }),
  ]);
  assert.equal(result.ok, false, "未声明字段不该被接受");
  assert.equal(result.documentText, original);
  assert.equal(result.diagnostics[0]?.code, "card_field_not_declared");
});

test("R221 ②：已声明字段仍然可以写", () => {
  const result = applyCardInstances(doc(), [
    card("c1", "playingCard", { rank: "8" }),
  ]);
  assert.equal(result.ok, true, JSON.stringify(result.diagnostics));
});

test("R221 ③：定义**没有任何属性**时不能建实例", () => {
  const bare = JSON.stringify({
    schemaVersion: "0.2.5", semanticVersion: "0.2.5",
    definitions: [{ kind: "material", id: "plain" }],
  }, null, 2);
  const result = applyCardInstances(bare, [card("c1", "plain")]);
  assert.equal(result.ok, false);
  assert.equal(result.diagnostics[0]?.code, "card_definition_has_no_attributes");
});

test("R221 ④：类型错误的覆盖值**不能**被当成默认值", () => {
  // 直接写一份坏文档（模拟手改或旧数据）：覆盖值是字符串
  const broken = JSON.stringify({
    schemaVersion: "0.2.5", semanticVersion: "0.2.5",
    definitions: [{ kind: "material", id: "playingCard",
      body: { cardAttributes: { rank: { type: "integer", default: 5 } } } }],
    initialSetup: { cards: [{ id: "c1", definitionId: "playingCard",
                              values: { rank: "8" } }] },
  }, null, 2);

  // 读的时候必须**报错**，而不是静默当成"未覆盖"
  const insts = readCardInstances(broken);
  assert.equal(insts.ok, false, "类型错误的覆盖值必须被指出");
  assert.ok(insts.diagnostics.some((one) => one.code === "card_value_invalid"));

  // **关键**：解值时不能回落到默认值 5
  const resolved = resolveCardValue(broken, "c1", "rank");
  assert.equal(resolved.ok, false, "坏覆盖值不该解析成默认值");
  assert.equal(
    resolved.ok === false ? resolved.diagnostics[0]?.code : "",
    "card_value_invalid");
});

test("R221 ④：合法的显式 0 仍然保留（不被当空值）", () => {
  let text = applyCardAttributes(doc(), "playingCard",
    [attr("rank", "5")]).documentText;
  text = applyCardInstances(text, [
    card("c1", "playingCard", { rank: "0" }),
  ]).documentText;
  const parsed = JSON.parse(text) as {
    initialSetup: { cards: Array<Record<string, unknown>> } };
  assert.deepEqual(parsed.initialSetup.cards[0]!.values, { rank: 0 });
  const got = resolveCardValue(text, "c1", "rank");
  assert.equal(got.ok === true ? got.value : null, 0);
  assert.equal(got.ok === true ? got.source : "", "override");
});

// ============ R223：删除造成的悬空引用 / 重名 / 旧包 ============

/** 造一份「有 rank 属性 + 一个 left 实例 + 一个读取节点」的 0.2.5 文档。 */
function withReadNode(readFrom: string, readField: string): string {
  let text = applyCardAttributes(doc(), "playingCard",
    [attr("rank", "5")]).documentText;
  text = applyCardInstances(text, [
    card("left", "playingCard", { rank: "8" }),
    card("right", "playingCard"),
  ]).documentText;
  const parsed = JSON.parse(text) as Record<string, unknown>;
  // 最小判定图：一个读取节点用 readFrom/readField 指向实例字段
  parsed.queries = [{
    id: "cmp",
    expression: {
      basis: "record",
      nodes: [{ id: "n1", kind: "read", type: "integer",
                readFrom, readField }],
      exits: [],
    },
  }];
  return JSON.stringify(parsed, null, 2);
}

test("R223 ①：不能删除**仍被实例覆盖值引用**的属性", () => {
  let text = applyCardAttributes(doc(), "playingCard",
    [attr("rank", "5")]).documentText;
  text = applyCardInstances(text, [
    card("left", "playingCard", { rank: "8" }),
  ]).documentText;
  // 清空属性列表 = 试图删掉 rank
  const result = applyCardAttributes(text, "playingCard", []);
  assert.equal(result.ok, false, "属性仍被实例覆盖引用，不该被删掉");
  assert.equal(result.documentText, text, "必须保原文");
  assert.equal(result.diagnostics[0]?.code, "card_field_in_use");
});

test("R223 ①：不能删除**仍被判定图读取**的属性", () => {
  // 用一个**没有覆盖值**的实例 —— 否则会先被"实例覆盖引用"那条分支拦下，
  // 就测不到"判定图读取引用"这条分支。
  let text = applyCardAttributes(doc(), "playingCard",
    [attr("rank", "5")]).documentText;
  text = applyCardInstances(text, [card("bare", "playingCard")]).documentText;
  const parsed = JSON.parse(text) as Record<string, unknown>;
  parsed.queries = [{
    id: "cmp",
    expression: {
      basis: "record",
      nodes: [{ id: "n1", kind: "read", type: "integer",
                readFrom: "bare", readField: "rank" }],
      exits: [],
    },
  }];
  const withNode = JSON.stringify(parsed, null, 2);

  const result = applyCardAttributes(withNode, "playingCard", []);
  assert.equal(result.ok, false, "属性仍被 readField 引用，不该被删掉");
  assert.equal(result.documentText, withNode);
  assert.equal(result.diagnostics[0]?.code, "card_field_in_use");
  assert.ok(result.diagnostics[0]?.message.includes("readFrom=bare"),
    result.diagnostics[0]?.message);
});

test("R223 ①：没有任何引用时可以正常删除属性", () => {
  // 属性存在但既无实例覆盖、也无读取节点
  const text = applyCardAttributes(doc(), "playingCard",
    [attr("rank", "5")]).documentText;
  const result = applyCardAttributes(text, "playingCard", []);
  assert.equal(result.ok, true, JSON.stringify(result.diagnostics));
});

test("R223 ②：不能移除**仍被判定图读取**的实例", () => {
  const text = withReadNode("left", "rank");
  // 只留 right = 试图移除 left
  const result = applyCardInstances(text, [card("right", "playingCard")]);
  assert.equal(result.ok, false, "实例仍被 readFrom 引用，不该被移除");
  assert.equal(result.documentText, text);
  assert.equal(result.diagnostics[0]?.code, "card_instance_in_use");
  assert.ok(result.diagnostics[0]?.message.includes("left"));
});

test("R223 ②：没有引用时可以正常移除实例", () => {
  let text = applyCardAttributes(doc(), "playingCard",
    [attr("rank", "5")]).documentText;
  text = applyCardInstances(text, [
    card("left", "playingCard", { rank: "8" }),
    card("right", "playingCard"),
  ]).documentText;
  const result = applyCardInstances(text, [card("right", "playingCard")]);
  assert.equal(result.ok, true, JSON.stringify(result.diagnostics));
});

test("R223 ③：**重名实例**不能被任选一个读", () => {
  // 直接造一份手改过的文档（两个同 id 实例）
  const duplicated = JSON.stringify({
    schemaVersion: "0.2.5", semanticVersion: "0.2.5",
    definitions: [{ kind: "material", id: "playingCard",
      body: { cardAttributes: { rank: { type: "integer", default: 5 } } } }],
    initialSetup: { cards: [
      { id: "left", definitionId: "playingCard", values: { rank: 8 } },
      { id: "left", definitionId: "playingCard", values: { rank: 9 } },
    ] },
  }, null, 2);
  const got = resolveCardValue(duplicated, "left", "rank");
  assert.equal(got.ok, false, "重名实例不该任选一个读");
  assert.equal(got.ok === false ? got.diagnostics[0]?.code : "",
    "card_id_ambiguous");
});

test("R223 ③：写实例时重名仍然被拒", () => {
  const original = doc();
  const result = applyCardInstances(original, [
    card("same", "playingCard", { rank: "1" }),
    card("same", "playingCard", { rank: "2" }),
  ]);
  assert.equal(result.ok, false);
  assert.equal(result.diagnostics[0]?.code, "card_id_duplicated");
});

test("R223 ④：**旧包**不能读出卡牌数字", () => {
  // 0.2.4 文档里带 cards —— 值不该被读出来
  const old = JSON.stringify({
    schemaVersion: "0.2.4", semanticVersion: "0.2.4",
    definitions: [{ kind: "material", id: "playingCard",
      body: { cardAttributes: { rank: { type: "integer", default: 5 } } } }],
    initialSetup: { cards: [
      { id: "left", definitionId: "playingCard", values: { rank: 8 } },
    ] },
  }, null, 2);
  const got = resolveCardValue(old, "left", "rank");
  assert.equal(got.ok, false, "旧包不该读出卡牌值");
  assert.equal(got.ok === false ? got.diagnostics[0]?.code : "",
    "card_version_unsupported");
  assert.ok(got.ok === false
    && got.diagnostics[0]?.message.includes("0.2.5"));
});

test("R223：collectCardReferences 能抓到 readFrom/readField", () => {
  const text = withReadNode("left", "rank");
  const refs = collectCardReferences(text);
  assert.ok(refs.readInstances.has("left"));
  assert.ok(refs.readFields.has("rank"));
  assert.deepEqual(refs.readPairs[0], ["left", "rank"]);
});

// ============ R224：摆放引用与"只认真实引用位置" ============

/** 在文档的 `initialSetup.placements` 里放一条摆放。 */
function withPlacement(text: string, member: string, field: string): string {
  const parsed = JSON.parse(text) as Record<string, unknown>;
  const setup = (parsed.initialSetup as Record<string, unknown>) ?? {};
  setup.placements = [{ member, field, regionId: "table" }];
  parsed.initialSetup = setup;
  return JSON.stringify(parsed, null, 2);
}

test("R224：**单独的摆放引用**也能拦住删除实例", () => {
  let text = applyCardAttributes(doc(), "playingCard",
    [attr("rank", "5")]).documentText;
  text = applyCardInstances(text, [
    card("left", "playingCard", { rank: "8" }),
    card("right", "playingCard"),
  ]).documentText;
  // **没有**读取节点，只有摆放
  text = withPlacement(text, "left", "rank");

  const result = applyCardInstances(text, [card("right", "playingCard")]);
  assert.equal(result.ok, false, "仅摆放引用也要拦删除");
  assert.equal(result.documentText, text, "必须保原文");
  assert.equal(result.diagnostics[0]?.code, "card_instance_in_use");
  assert.ok(result.diagnostics[0]?.message.includes("摆放"),
    result.diagnostics[0]?.message);
});

test("R224：摆放引用的字段也不能删", () => {
  let text = applyCardAttributes(doc(), "playingCard",
    [attr("rank", "5")]).documentText;
  text = applyCardInstances(text, [card("left", "playingCard")]).documentText;
  text = withPlacement(text, "left", "rank");
  const result = applyCardAttributes(text, "playingCard", []);
  assert.equal(result.ok, false);
  assert.equal(result.diagnostics[0]?.code, "card_field_in_use");
  assert.ok(result.diagnostics[0]?.message.includes("摆放"),
    result.diagnostics[0]?.message);
});

test("R224：**普通元数据里的同名字段不拦删除**（只认真实引用位置）", () => {
  let text = applyCardAttributes(doc(), "playingCard",
    [attr("rank", "5")]).documentText;
  text = applyCardInstances(text, [
    card("left", "playingCard", { rank: "8" }),
  ]).documentText;
  // 在一处**普通元数据**里放 readFrom/readField —— 不是判定图、不是摆放
  const parsed = JSON.parse(text) as Record<string, unknown>;
  parsed.metadata = { readFrom: "left", readField: "rank" };
  const withMeta = JSON.stringify(parsed, null, 2);

  const result = applyCardInstances(withMeta, []);
  assert.equal(result.ok, true,
    "普通元数据里的 readFrom 不该拦住删除："
    + JSON.stringify(result.diagnostics));
});

test("R224：**非 read 节点**带 readFrom 不算读取引用", () => {
  let text = applyCardAttributes(doc(), "playingCard",
    [attr("rank", "5")]).documentText;
  text = applyCardInstances(text, [card("left", "playingCard")]).documentText;
  const parsed = JSON.parse(text) as Record<string, unknown>;
  parsed.queries = [{
    id: "cmp",
    expression: {
      basis: "record",
      // **kind 不是 read** → 不该被当成读取引用
      nodes: [{ id: "n1", kind: "tool", type: { type: "bool" }, tool: "gt",
                readFrom: "left", readField: "rank" }],
      exits: [],
    },
  }];
  const withTool = JSON.stringify(parsed, null, 2);

  const result = applyCardInstances(withTool, []);
  assert.equal(result.ok, true,
    "非 read 节点的 readFrom 不算引用：" + JSON.stringify(result.diagnostics));
});

// **R240 / 89 第 3 条**：原 placements 里有 `null` 时，要**定位到原下标并返回原文**，
// 不能靠 `filter(isRecord)` 把它悄悄抹掉。
test("applyCardPlacement：placements 里有 null 时按原下标拒绝并保原文", () => {
  const doc = {
    schemaVersion: "0.2.5", semanticVersion: "0.2.5",
    packageId: "p", revision: 1,
    definitions: [
      { kind: "material", id: "playingCard",
        body: { cardAttributes: { rank: { type: "integer", default: 5 } } } },
      { kind: "region", id: "table" },
    ],
    flows: [{ id: "main", states: ["s1"] }],
    events: [],
    initialSetup: {
      cards: [{ id: "left", definitionId: "playingCard", values: { rank: 8 } }],
      placements: [null, { member: "left", region: "table" }],
    },
  };
  const text = JSON.stringify(doc, null, 2);
  const result = applyCardPlacement(text, { instanceId: "left", regionId: "table" });
  assert.equal(result.ok, false, "有 null 条目时不能写");
  if (result.ok) return;
  const codes = result.diagnostics.map((one) => one.code);
  assert.ok(codes.includes("placement_entry_invalid"),
    "要给 placement_entry_invalid：" + JSON.stringify(result.diagnostics));
  const where = result.diagnostics[0]?.path ?? "";
  assert.ok(where.includes("placements[0]"),
    "要定位到原下标 placements[0]，实际：" + where);
  assert.equal(result.documentText, text, "文档必须一字不改");
});
