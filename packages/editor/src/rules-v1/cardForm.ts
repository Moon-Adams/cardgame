/**
 * R219 / PLAN 89：**卡牌属性声明与开局实例**（0.2.5 候选）的作者模块。
 *
 * 契约（`packages/contracts/schema/rules-v1/0.2.5/author-package.schema.json`）：
 *
 * - **属性声明**在 `definitions[].body.cardAttributes`：
 *   `{ 字段名: { "type": "integer", "default": <整数> } }`，两个键都**必填**、
 *   `additionalProperties: false`；整数范围 ±9007199254740991（JS 安全整数）。
 * - **开局实例**在 `initialSetup.cards`：
 *   `[{ "id", "definitionId", "values": { 字段名: <整数> } }]`，
 *   只有 `id`/`definitionId` 必填，`values` 可省略（省略 = 全用声明的 `default`）。
 *
 * 本模块的纪律（与 `eventQuotaForm` 同）：
 * - **纯函数**：吃文档文本、吐新文本或诊断，不碰 DOM/网络；
 * - **不猜**：只写作者真选/真填的，没填就不写；
 * - **省略 = 用默认值**（不是写 0）；
 * - **精确保存**：十进制转数字前先确认能精确表示，否则**拒绝并保原文**；
 * - **保留作者输入**：失败时返回原文。
 */

/** 卡牌属性从 **0.2.5** 起合法；0.2.6 扩成有类型字段，0.2.9 追加物料与地图地点。 */
export const CARD_SCHEMA_VERSION = "0.2.5";

/**
 * 能承载卡牌属性与开局实例的版本集合。
 *
 * - `0.2.5`：整数属性 + `initialSetup.cards`（已验原例，保持原解释）；
 * - `0.2.6`：字段声明扩成有类型（`source`/`bool`/`enum`/`ref`/`bounded_set`…）；
 * - `0.2.9`：再加物料类别 `body.materialKind`、地图地点 `body.map.locations`
 *   与开局物料实例 `initialSetup.materials`（本批 89 的实施版本）。
 *
 * 旧版本仍按各自版本读，不在这里放行新语义。
 */
export const CARD_SCHEMA_VERSIONS = ["0.2.5", "0.2.6", "0.2.9", "0.2.11"] as const;

/** 有**物料实例**（`initialSetup.materials`）的版本。 */
export const MATERIAL_INSTANCE_VERSIONS = ["0.2.9", "0.2.11"] as const;

/** JSON 安全整数范围（与契约的 `minimum`/`maximum` 一致）。 */
export const CARD_VALUE_MIN = -9007199254740991;
export const CARD_VALUE_MAX = 9007199254740991;

/**
 * **坏覆盖值的哨兵**。
 *
 * `readCardInstances` 遇到类型错误的覆盖值时写这个值，`resolveCardValue` 见到它就**报错**
 * —— 不能像以前那样写 `""`，那会被解读成"未覆盖"、**回落成默认值**（R221 的缺陷）。
 * 用不可打印字符开头，保证不会与作者可能输入的合法整数字面量相撞。
 */
export const BAD_OVERRIDE = "\u0000bad-override";

/**
 * 契约 `CardField.type` 的取值（`author-package.schema.json` 的 `$defs.CardField`）。
 * 整数是"简单标量"路径，其余类型经 `CardAttributeDraft.declaration` 原样承载。
 */
export const CARD_FIELD_TYPES: ReadonlySet<string> = new Set([
  "integer", "bool", "enum", "ref", "bounded_set",
]);

/** 契约 `CardField` 允许的键；出现其它键说明作者写错了字段名。 */
export const CARD_FIELD_KEYS: ReadonlySet<string> = new Set([
  "default", "derive", "description", "enumValues", "integerMax", "integerMin",
  "itemType", "label", "maxCount", "minCount", "nullable", "refKind", "resets",
  "source", "type", "unit", "writes",
]);

/** 契约 `CardField.refKind` 的取值。 */
export const CARD_FIELD_REF_KINDS: ReadonlySet<string> = new Set([
  "match", "player", "region", "flow", "real_state", "card", "map", "pawn",
  "site_piece", "die", "marker", "resource", "location",
]);

/**
 * 每个契约版本**能写**哪些字段类型（取自各版 `author-package.schema.json`）。
 *
 * - `0.2.5` 的 `$defs.CardAttributes` 把值钉成 `{type:"integer" (const),
 *   default: integer}` 且 `additionalProperties:false` —— 所以 **0.2.5 只写整数**。
 *   （C260 实测：0.2.5 表单能写出该版契约不接受的布尔字段，就是这里没按版本拦。）
 * - `0.2.6` 起引入 `$defs.CardField`，五类 type 与含 `location` 的 refKind 一致。
 */
export const WRITABLE_FIELD_TYPES: ReadonlyMap<string, ReadonlySet<string>> =
  new Map([
    ["0.2.5", new Set(["integer"])],
    ["0.2.6", CARD_FIELD_TYPES],
    ["0.2.7", CARD_FIELD_TYPES],
    ["0.2.8", CARD_FIELD_TYPES],
    ["0.2.9", CARD_FIELD_TYPES],
    // **PLAN 326 模板**：0.2.11 的 `$defs.CardField` 与 0.2.9 一致（五类 type、
    // 含 `location` 的 refKind）。此前这里漏登记，于是**最新版本反而只能写整数**：
    // 作者在 0.2.11 工程里声明集合会被这里拦下，等于集合能力只在旧版本可用。
    ["0.2.11", CARD_FIELD_TYPES],
  ]);

/** 某版本允许写的类型；未登记的版本按"只写整数"处理（保守且与旧行为一致）。 */
export function writableFieldTypes(version: string): ReadonlySet<string> {
  return WRITABLE_FIELD_TYPES.get(version) ?? new Set(["integer"]);
}

/**
 * **这个卡牌入口在各版本上能写什么**（R328 第 4 条）。
 *
 * 作者被拒时需要的是"能力清单"，不是"升级到 0.2.5"这种**反向指引**：
 * `CARD_SCHEMA_VERSION` 是**升级器**的目标版本（0.2.5），把它当成"能写的最高版本"
 * 会让 0.2.7/0.2.8/0.2.10 的作者以为升级就能写，实际那三个版本不在本入口白名单。
 *
 * 两行清单**从现有表推**（`CARD_SCHEMA_VERSIONS` × `WRITABLE_FIELD_TYPES`），
 * **不用数值比较**推断"连续版本"—— 0.2.7/0.2.8/0.2.10 没有登记，就不能出现在清单里。
 */
export function cardVersionCapabilityMessage(version: string): string {
  const integerVersions: string[] = [];
  const typedVersions: string[] = [];
  for (const one of CARD_SCHEMA_VERSIONS) {
    const types = writableFieldTypes(one);
    if (types.has("integer")) integerVersions.push(one);
    if (types.has("bool") || types.has("enum") || types.has("ref")
        || types.has("bounded_set")) {
      typedVersions.push(one);
    }
  }
  return `当前 ${version || "（未标版本）"} 不在此卡牌入口支持范围；`
    + `整数支持 ${integerVersions.join("、")}；`
    + `bool/enum/ref/集合支持 ${typedVersions.join("、")}。`
    + "不会自动改写版本。";
}

export interface CardDiagnostic {
  /** 稳定的机器判据（页面**不靠** message 做判断）。 */
  code: string;
  /** 定位：`cardAttributes` / `cardAttributes.rank.default` / `cards[0].values` … */
  path: string;
  message: string;
}

/** 一条属性的草稿。 */
export interface CardAttributeDraft {
  /** 字段名（作者填，非空、无空白）。 */
  name: string;
  /** 默认值（字符串承载表单输入）。 */
  defaultValue: string;
  /**
   * **非整数字段**的完整契约声明（如
   * `{type:"ref", refKind:"location", default:{mapId, locationId}}`）。
   *
   * 省略时走**整数**路径（`defaultValue` 解析成整数），既有调用方与页面行为不变；
   * 提供时按声明原样写入，`defaultValue` 被忽略。类型化字段因此是**增量能力**，
   * 不改变任何现有作者文件或调用点。
   */
  declaration?: Record<string, unknown>;
}

/**
 * 实例覆盖值的**唯一表示**（读取、修改、写回共用）。
 *
 * - 省略某字段 = 保留原覆盖；
 * - 空字符串 `""` = **清除**该字段的覆盖，回到模板默认；
 * - 字符串 = 整数字段的值（沿用既有表单输入）；
 * - `{mapId, locationId}` = 位置字段；数组 = 位置/整数**集合**字段。
 *
 * 用同一种表示是为了避免"读出来是字符串、写回去是对象"的往返丢失——
 * 集合曾在读取时被 `String()` 压平，回填再保存就变成 `"boardA,boardB"`。
 */
export type CardOverrideSetElement =
  | number
  | boolean
  | string
  | { mapId: string; locationId: string };

export type CardOverrideValue =
  | string
  | number
  | boolean
  | null
  | { mapId: string; locationId: string }
  | Array<CardOverrideSetElement>;

/**
 * **字段值**（`cardForms.transitions[].set` 用）。
 *
 * 与 `CardOverrideValue` 的区别：覆盖是**作者输入**（一律字符串或位置对），
 * 而 `set` 写的是**已解析的值**，整数/布尔必须能原样表达（R267-1 的
 * rank 0—10 → 8 就依赖这一点）。
 */
export type CardFieldValue =
  | number
  | boolean
  | string
  | { mapId: string; locationId: string }
  | Array<string | { mapId: string; locationId: string }>;

/** 一个开局实例的草稿。 */
export interface CardInstanceDraft {
  id: string;
  definitionId: string;
  /** 字段名 → 覆盖值。**省略 = 保留原覆盖**，**空串 = 清除回到默认**。 */
  overrides: Record<string, CardOverrideValue>;
}

export interface CardAttributeRead {
  ok: boolean;
  /** 定义 id → 属性草稿（保持文档里的顺序）。 */
  attributes: Array<{ definitionId: string; fields: CardAttributeDraft[] }>;
  diagnostics: readonly CardDiagnostic[];
}

export interface CardInstanceRead {
  ok: boolean;
  cards: CardInstanceDraft[];
  diagnostics: readonly CardDiagnostic[];
}

export interface CardWriteResult {
  ok: boolean;
  documentText: string;
  diagnostics: readonly CardDiagnostic[];
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function parseDocument(documentText: string): Record<string, unknown> | null {
  let parsed: unknown;
  try {
    parsed = JSON.parse(documentText);
  } catch {
    return null;
  }
  return isRecord(parsed) ? parsed : null;
}

function schemaVersionOf(doc: Record<string, unknown>): string {
  const value = doc.schemaVersion;
  return typeof value === "string" ? value : "";
}

/**
 * 校验一条**非整数**字段声明，返回可写入的声明。
 *
 * 判据全部取自 `author-package.schema.json` 的 `$defs.CardField`：类型、
 * `refKind`、`itemType` 的枚举与允许的键集。位置值只检查形状（`mapId`/`locationId`
 * 两个非空字符串、无多余键）——**"地点是否属于该地图"由编译期核**，这里不重复实现。
 */
/** `enumValues` 的唯一判据：非空字符串、不重复（契约与编译器同一份规则）。 */
function enumValuesProblem(choices: unknown): string {
  if (!Array.isArray(choices) || choices.length === 0) {
    return "必须是非空数组";
  }
  const texts = choices.map((one) => String(one));
  if (texts.some((one) => one.trim() === "")) {
    return "不能含空字符串";
  }
  if (new Set(texts).size !== texts.length) {
    return `不能重复（${texts.join("/")}）`;
  }
  return "";
}

function checkFieldDeclaration(name: string, declaration: Record<string, unknown>):
  | { ok: true; declaration: Record<string, unknown> }
  | { ok: false; code: string; suffix: string; reason: string } {
  const fail = (code: string, suffix: string, reason: string) =>
    ({ ok: false as const, code, suffix, reason });

  const type = String(declaration.type ?? "");
  if (!CARD_FIELD_TYPES.has(type)) {
    return fail("card_attribute_type_invalid", ".type",
      `类型只支持 ${[...CARD_FIELD_TYPES].join("/")}，收到 ${JSON.stringify(declaration.type)}`);
  }
  if (type === "integer") {
    // **R269-3**：整数字段仍然走"默认值"输入，但**允许带 `writes`** ——
    // 契约里 `$defs.CardField.writes` 对整数字段同样生效，卡牌 `H.WRITE`
    // 的授权就写在整数声明上；除此之外的键仍拒绝。
    const extra = Object.keys(declaration)
      .filter((key) => !["type", "default", "writes"].includes(key));
    if (extra.length > 0) {
      return fail("card_attribute_type_invalid", ".type",
        "整数字段只允许带 default 与 writes，"
        + `不接受 ${extra.join("/")}（其它类型才能用声明）`);
    }
    if (declaration.writes !== undefined) {
      const writes = declaration.writes;
      if (typeof writes !== "object" || writes === null
          || Array.isArray(writes)) {
        return fail("card_attribute_writes_invalid", ".writes",
                    "writes 必须是 {方法 id: [操作…]}");
      }
    }
    // **PLAN 326 模板**：整数的 `default` 也是契约里的整数，不能是字符串。
    // 原来这里只验键集，于是 `{type:"integer", default:"5"}` 能写进工程，
    // 直到编译期才报错。
    if (declaration.default !== undefined) {
      const value = declaration.default;
      if (typeof value !== "number" || !Number.isSafeInteger(value)) {
        return fail("card_attribute_default_invalid", ".default",
          `整数 default 必须是可精确保存的安全整数，收到 ${JSON.stringify(value)}`);
      }
    }
    return { ok: true, declaration };
  }
  const unknown = Object.keys(declaration).filter(
    (key) => !CARD_FIELD_KEYS.has(key));
  if (unknown.length > 0) {
    return fail("card_attribute_unknown_field", "",
      `声明含未知字段 ${unknown.join("、")}；允许 ${[...CARD_FIELD_KEYS].join("/")}`);
  }
  const refKind = declaration.refKind;
  if (refKind !== undefined) {
    if (!CARD_FIELD_REF_KINDS.has(String(refKind))) {
      return fail("card_attribute_refkind_invalid", ".refKind",
        `refKind 只支持 ${[...CARD_FIELD_REF_KINDS].join("/")}，收到 ${JSON.stringify(refKind)}`);
    }
  }
  if (type === "ref" && refKind === undefined) {
    return fail("card_attribute_refkind_missing", ".refKind",
      "ref 字段必须声明 refKind（引用哪类对象）");
  }
  const itemType = declaration.itemType;
  if (type === "bounded_set") {
    if (!["integer", "bool", "enum", "ref"].includes(String(itemType))) {
      return fail("card_attribute_itemtype_invalid", ".itemType",
        `集合必须声明 itemType（integer/bool/enum/ref），收到 ${JSON.stringify(itemType)}`);
    }
    if (declaration.default !== undefined && !Array.isArray(declaration.default)) {
      return fail("card_attribute_default_invalid", ".default",
        "集合的 default 必须是数组");
    }
    // **schema 必填项**：`bounded_set` 的 `itemType` 与 `maxCount` 由契约强制，
    // `default` 在非 `derived` 时也必填（空集合写 `[]`）。编辑器按作者**显式**声明写，
    // 不替作者按成员数猜容量 —— 少一个键就产出编译器拒收的工程。
    if (declaration.maxCount === undefined) {
      return fail("card_attribute_count_invalid", ".maxCount",
        "集合必须声明 maxCount（最多几项）；契约要求它必填");
    }
    if (String(declaration.source ?? "") !== "derived"
        && !Array.isArray(declaration.default)) {
      return fail("card_attribute_default_invalid", ".default",
        "集合必须有 default 数组（空集合写 []）");
    }
    // **PLAN 326 模板第 1 条**：`enum`/`ref` 成员必须给出配置，
    // 上下界必须是非负整数且 `min <= max`，`default` 的原生类型/唯一性/长度
    // 一律复用 `writeOverrideValue` 的集合分支（不复制成员规则）。
    if (itemType === "enum") {
      const problem = enumValuesProblem(declaration.enumValues);
      if (problem !== "") {
        return fail("card_attribute_enum_missing", ".enumValues",
          `枚举集合的 enumValues ${problem}`);
      }
    }
    if (itemType === "ref") {
      if (refKind === undefined) {
        return fail("card_attribute_refkind_missing", ".refKind",
          "引用集合必须声明 refKind（引用哪类对象）");
      }
      if (String(refKind) !== "location") {
        // 非位置引用：本批复用既有合法 ID/编译检查边界，
        // `listCardSetReferenceIds` 在页面提供候选，但声明本身不强制候选表。
      }
    }
    const bounds: Array<[string, string]> = [["minCount", ".minCount"],
                                            ["maxCount", ".maxCount"]];
    for (const [key, suffix] of bounds) {
      const value = declaration[key];
      if (value === undefined) continue;
      if (typeof value !== "number" || !Number.isSafeInteger(value) || value < 0) {
        return fail("card_attribute_count_invalid", suffix,
          `${key} 必须是非负整数，收到 ${JSON.stringify(value)}`);
      }
    }
    const minCount = declaration.minCount;
    const maxCount = declaration.maxCount;
    if (typeof minCount === "number" && typeof maxCount === "number"
        && minCount > maxCount) {
      return fail("card_attribute_count_invalid", ".minCount",
        `minCount（${minCount}）不能大于 maxCount（${maxCount}）`);
    }
    if (Array.isArray(declaration.default)) {
      const members = writeOverrideValue(
        { name, defaultValue: "", declaration: declaration as never },
        declaration.default as never, `${name} 的默认成员`, ".default");
      if (!members.ok) {
        return fail(members.code, ".default", members.reason);
      }
    }
  } else if (itemType !== undefined) {
    return fail("card_attribute_itemtype_invalid", ".itemType",
      `itemType 只用于 bounded_set，${type} 不该有`);
  }
  if (type === "enum") {
    const problem = enumValuesProblem(declaration.enumValues);
    if (problem !== "") {
      return fail("card_attribute_enum_missing", ".enumValues",
        `枚举字段的 enumValues ${problem}`);
    }
  }
  // **R328 第 1 条**：单值 `bool`/`enum`/`ref` 的 `default` 也要按契约核。
  // 原来只核了 `enumValues` 配置，于是 `default:"false"`（字符串）、
  // `default:"green"`（不在枚举里）、`default:5`（引用写成数字）都能存进工程，
  // 到编译期才报错。
  const defaultGiven = "default" in declaration;
  const allowsNull = declaration.nullable === true;
  const acceptNull = (value: unknown) => allowsNull && value === null;
  if (type === "bool" && defaultGiven && !acceptNull(declaration.default)
      && typeof declaration.default !== "boolean") {
    return fail("card_attribute_default_invalid", ".default",
      `布尔字段的 default 必须是 true/false（JSON 布尔），收到 `
      + `${JSON.stringify(declaration.default)}`);
  }
  if (type === "enum" && defaultGiven && !acceptNull(declaration.default)) {
    const choices = Array.isArray(declaration.enumValues)
      ? declaration.enumValues.map((one) => String(one)) : [];
    if (typeof declaration.default !== "string"
        || !choices.includes(declaration.default)) {
      return fail("card_attribute_default_invalid", ".default",
        `枚举字段的 default 必须是 enumValues 之一（${choices.join("/")}），收到 `
        + `${JSON.stringify(declaration.default)}`);
    }
  }
  // **R338 第 1 条**：`default: null` 只有声明 `nullable: true` 才合法。
  // 原来位置的 `default: null` 既不进字符串检查、形状检查又跳过 null，
  // 于是"没有 nullable 的空默认"能存进工程 —— 这正是本片要挡住的反例
  //（`nonnullable-null.json`）。空值不是"缺键"，必须显式允许。
  if (defaultGiven && declaration.default === null && !allowsNull) {
    return fail("card_attribute_default_invalid", ".default",
      `字段 ${name} 的 default 是 null，但声明没有 nullable: true；`
      + "空默认必须显式允许空值");
  }
  if (type === "ref" && String(refKind ?? "") !== "location"
      && defaultGiven && !acceptNull(declaration.default)) {
    const value = declaration.default;
    if (typeof value !== "string" || value.trim() === "") {
      return fail("card_attribute_default_invalid", ".default",
        `引用字段的 default 必须是${String(refKind ?? "") || "对象"}的作者 ID 字符串，`
        + `收到 ${JSON.stringify(value)}`);
    }
  }
  // 位置值的形状（不属于某张地图的判断留给编译期）
  const locations: unknown[] = type === "bounded_set"
    ? (Array.isArray(declaration.default) ? declaration.default : [])
    : [declaration.default];
  if (refKind === "location" || (type === "ref" && refKind === "location")
      || (type === "bounded_set" && itemType === "ref" && refKind === "location")) {
    for (const one of locations) {
      if (one === undefined || one === null) continue;
      if (!isRecord(one) || !isLocationShape(one)) {
        return fail("card_attribute_default_invalid", ".default",
          `位置必须是 {mapId, locationId} 两个非空字符串，收到 ${JSON.stringify(one)}`);
      }
    }
  }
  return { ok: true as const, declaration: { ...declaration } };
}

/** 位置复合键的**形状**判据（键集恰好是 mapId/locationId 且都非空）。 */
function isLocationShape(value: Record<string, unknown>): boolean {
  const keys = Object.keys(value);
  if (keys.length !== 2) return false;
  for (const key of keys) {
    const one = value[key];
    if (typeof one !== "string" || one.trim() === "") return false;
  }
  return keys.includes("mapId") && keys.includes("locationId");
}

/**
 * **精确保存**地解析一个整数字面量。
 *
 * `Number("9007199254740993")` 会**悄悄变成 …992** —— 绝不能那样写进作者包。
 * 判据只能是 `Number.isSafeInteger` 加范围检查，**不能靠"转一圈看是否相等"**
 * （`Number(BigInt(x))` 同样丢精度）。
 */
export function parseExactInteger(text: string):
  { ok: true; value: number } | { ok: false; reason: string } {
  const trimmed = text.trim();
  if (trimmed === "") return { ok: false, reason: "必填" };
  if (!/^[+-]?\d+$/.test(trimmed)) return { ok: false, reason: "必须是整数" };
  const value = Number(trimmed);
  if (!Number.isFinite(value)) return { ok: false, reason: "超出可表示范围" };
  if (!Number.isSafeInteger(value)) {
    return { ok: false, reason: "超出安全整数范围（无法精确保存）" };
  }
  if (value < CARD_VALUE_MIN || value > CARD_VALUE_MAX) {
    return { ok: false, reason: "超出契约允许的整数范围" };
  }
  return { ok: true, value };
}

/** 读出各定义的卡牌属性声明。 */
export function readCardAttributes(documentText: string): CardAttributeRead {
  const empty: CardAttributeRead = { ok: true, attributes: [], diagnostics: [] };
  const doc = parseDocument(documentText);
  if (doc === null) {
    return {
      ok: false, attributes: [],
      diagnostics: [{ code: "card_document_invalid", path: "document",
                      message: "文档不是可解析的 JSON 对象" }],
    };
  }
  const diagnostics: CardDiagnostic[] = [];
  const writable = (CARD_SCHEMA_VERSIONS as readonly string[])
    .includes(schemaVersionOf(doc));
  const out: Array<{ definitionId: string; fields: CardAttributeDraft[] }> = [];
  for (const one of Array.isArray(doc.definitions) ? doc.definitions : []) {
    if (!isRecord(one)) continue;
    const body = isRecord(one.body) ? one.body : null;
    const raw = body !== null ? body.cardAttributes : undefined;
    if (raw === undefined) continue;                 // **省略是合法的**
    const definitionId = typeof one.id === "string" ? one.id : "";
    if (!writable) {
      diagnostics.push({
        code: "card_version_unsupported",
        path: `definitions[${definitionId}].body.cardAttributes`,
        message: `旧契约不能承载卡牌属性（cardAttributes）。`
          + cardVersionCapabilityMessage(schemaVersionOf(doc)),
      });
    }
    if (!isRecord(raw)) {
      diagnostics.push({
        code: "card_attributes_not_object",
        path: `definitions[${definitionId}].body.cardAttributes`,
        message: "cardAttributes 必须是对象；无属性请**省略**该字段",
      });
      continue;
    }
    const fields: CardAttributeDraft[] = [];
    for (const [name, decl] of Object.entries(raw)) {
      if (!isRecord(decl)) {
        diagnostics.push({
          code: "card_attribute_not_object",
          path: `definitions[${definitionId}].body.cardAttributes.${name}`,
          message: "属性声明必须是 {type, default}",
        });
        continue;
      }
      if (!CARD_FIELD_TYPES.has(String(decl.type))) {
        diagnostics.push({
          code: "card_attribute_type_invalid",
          path: `definitions[${definitionId}].body.cardAttributes.${name}.type`,
          message: `属性类型只支持 ${[...CARD_FIELD_TYPES].join("/")}，`
            + `收到 ${JSON.stringify(decl.type)}`,
        });
      }
      const unknown = Object.keys(decl).filter(
        (key) => !CARD_FIELD_KEYS.has(key));
      if (unknown.length > 0) {
        diagnostics.push({
          code: "card_attribute_unknown_field",
          path: `definitions[${definitionId}].body.cardAttributes.${name}`,
          message: `属性声明含未知字段 ${unknown.join("、")}；`
            + `允许 ${[...CARD_FIELD_KEYS].join("/")}`,
        });
      }
      if (decl.type !== "integer") {
        // **非整数字段**：原样回显成 `declaration`，界面据此显示类型与默认值，
        // 不让整数校验把合法声明（ref/location、集合、枚举…）判成错。
        fields.push({ name, defaultValue: "", declaration: { ...decl } });
        continue;
      }
      const value = decl.default;
      if (typeof value !== "number" || !Number.isInteger(value)
        || !Number.isSafeInteger(value)) {
        diagnostics.push({
          code: "card_attribute_default_invalid",
          path: `definitions[${definitionId}].body.cardAttributes.${name}.default`,
          message: "default 必须是可精确保存的安全整数",
        });
      }
      fields.push({
        name,
        defaultValue: typeof value === "number" && Number.isSafeInteger(value)
          ? String(value) : "",
      });
    }
    out.push({ definitionId, fields });
  }
  return { ok: diagnostics.length === 0, attributes: out, diagnostics };
}

/** 读出**某一个定义**的属性声明（页面按定义操作时用这一个）。 */
export function readDefinitionAttributes(
  documentText: string,
  definitionId: string,
): {
  ok: boolean;
  fields: CardAttributeDraft[];
  version: string;
  writable: boolean;
  diagnostics: readonly CardDiagnostic[];
} {
  const all = readCardAttributes(documentText);
  const doc = parseDocument(documentText);
  const version = doc === null ? "" : schemaVersionOf(doc);
  const writable = (CARD_SCHEMA_VERSIONS as readonly string[]).includes(version);
  const hit = all.attributes.find((one) => one.definitionId === definitionId);
  // 只保留**与该定义相关**的诊断（别的定义的问题不挂到这里）
  const related = all.diagnostics.filter(
    (one) => one.path.includes(`[${definitionId}]`));
  return {
    ok: related.length === 0,
    fields: hit === undefined ? [] : hit.fields,
    version,
    writable,
    diagnostics: related,
  };
}

/** 读出开局卡牌实例。 */
export function readCardInstances(documentText: string): CardInstanceRead {
  const doc = parseDocument(documentText);
  if (doc === null) {
    return {
      ok: false, cards: [],
      diagnostics: [{ code: "card_document_invalid", path: "document",
                      message: "文档不是可解析的 JSON 对象" }],
    };
  }
  const diagnostics: CardDiagnostic[] = [];
  const writable = (CARD_SCHEMA_VERSIONS as readonly string[])
    .includes(schemaVersionOf(doc));
  const setup = isRecord(doc.initialSetup) ? doc.initialSetup : null;
  const raw = setup !== null ? setup.cards : undefined;
  if (raw === undefined) return { ok: true, cards: [], diagnostics: [] };
  if (!writable) {
    diagnostics.push({
      code: "card_version_unsupported",
      path: "initialSetup.cards",
      message: `旧契约不能承载开局卡牌（initialSetup.cards）。`
        + cardVersionCapabilityMessage(schemaVersionOf(doc)),
    });
  }
  if (!Array.isArray(raw)) {
    return {
      ok: false, cards: [],
      diagnostics: [...diagnostics, {
        code: "cards_not_array", path: "initialSetup.cards",
        message: "initialSetup.cards 必须是数组",
      }],
    };
  }
  const cards: CardInstanceDraft[] = [];
  // 覆盖值的判定要先知道**字段声明**（`定义 + 字段名 -> 形状`）。
  const declaredShapes = readDeclaredShapes(doc);
  raw.forEach((one, index) => {
    if (!isRecord(one)) {
      diagnostics.push({
        code: "card_not_object", path: `initialSetup.cards[${index}]`,
        message: "每个卡牌实例必须是对象",
      });
      return;
    }
    const id = typeof one.id === "string" ? one.id : "";
    const definitionId =
      typeof one.definitionId === "string" ? one.definitionId : "";
    if (id === "") {
      diagnostics.push({
        code: "card_id_missing", path: `initialSetup.cards[${index}].id`,
        message: "id 必填",
      });
    }
    if (definitionId === "") {
      diagnostics.push({
        code: "card_definition_missing",
        path: `initialSetup.cards[${index}].definitionId`,
        message: "definitionId 必填",
      });
    }
    const overrides: Record<string, CardOverrideValue> = {};
    if (one.values !== undefined) {
      if (!isRecord(one.values)) {
        diagnostics.push({
          code: "card_values_not_object",
          path: `initialSetup.cards[${index}].values`,
          message: "values 必须是对象",
        });
      } else {
        for (const [name, value] of Object.entries(one.values)) {
          // 按**字段声明**判定值的形状，不只看 JSON 类型：
          // 声明为整数却写了字符串 `"8"` 是类型错误（R221：不能被当成"未覆盖"
          // 而回落默认值），而声明为位置/集合的字段本来就不是整数。
          const shape = declaredShapes.get(`${definitionId}\u0000${name}`);
          const type = shape === undefined ? "integer" : shape.type;
          const refKind = shape === undefined ? "" : shape.refKind;
          const bad = (): void => {
            diagnostics.push({
              code: "card_value_invalid",
              path: `initialSetup.cards[${index}].values.${name}`,
              message: "覆盖值与字段声明不符",
            });
            // 哨兵：保留"这里有值但坏了"，让 resolveCardValue 报错而不是回落默认。
            overrides[name] = BAD_OVERRIDE;
          };
          if (type === "integer") {
            if (typeof value !== "number" || !Number.isInteger(value)
              || !Number.isSafeInteger(value)) {
              bad();
              continue;
            }
            // **PLAN 325 第 1 条**：**保留元素原生类型** —— 整数读回就是数值
            // （原来 `String(value)` 把 8 变成 "8"，读→写一回就把数值覆盖改成字符串，
            // 编译期按声明拒绝）。
            overrides[name] = value;
            continue;
          }
          if (type === "ref" && refKind === "location") {
            // **R338 第 1 条**：`null` 覆盖只在**单值位置 + 声明 `nullable: true`** 时合法
            //（作者显式写"这个字段是空"）。其它类型的 null 仍走 `bad()`，
            // 不能因为"读得出来"就当成合法覆盖。
            if (value === null) {
              if (shape !== undefined && shape.nullable) {
                overrides[name] = null;
                continue;
              }
              bad();
              continue;
            }
            if (!isRecord(value)) {
              bad();
              continue;
            }
            overrides[name] = value as { mapId: string; locationId: string };
            continue;
          }
          if (type === "bounded_set") {
            if (!Array.isArray(value)) {
              bad();
              continue;
            }
            overrides[name] = value as CardOverrideValue;
            continue;
          }
          // 其它标量（bool / enum / ref 字符串）：文档里是字符串或原始标量。
          if (typeof value === "string") {
            overrides[name] = value;
            continue;
          }
          // **PLAN 325**：布尔保留 JSON 布尔；数值保留数值（不再一律 `String()`）
          if (typeof value === "boolean" || typeof value === "number") {
            overrides[name] = value;
            continue;
          }
          if (isRecord(value) || Array.isArray(value)) {
            overrides[name] = value as CardOverrideValue;
            continue;
          }
          bad();
        }
      }
    }
    cards.push({ id, definitionId, overrides });
  });
  return { ok: diagnostics.length === 0, cards, diagnostics };
}

/** 字段声明的形状（读取覆盖值时用；与 materialForm 的同类表同源同义）。 */
interface DeclaredShape {
  type: string;
  refKind: string;
  /** **R338 第 1 条**：声明是否允许 `null`（只有 `nullable: true` 才算）。 */
  nullable: boolean;
}

/** 从文档读出 `定义 + 字段名 -> 形状`。未声明的字段不在表里。 */
function readDeclaredShapes(
  doc: Record<string, unknown>,
): Map<string, DeclaredShape> {
  const shapes = new Map<string, DeclaredShape>();
  for (const one of Array.isArray(doc.definitions) ? doc.definitions : []) {
    if (!isRecord(one)) continue;
    const definitionId = typeof one.id === "string" ? one.id : "";
    if (definitionId === "") continue;
    const body = isRecord(one.body) ? one.body : {};
    const attributes = isRecord(body.cardAttributes) ? body.cardAttributes : null;
    if (attributes === null) continue;
    for (const [name, decl] of Object.entries(attributes)) {
      if (!isRecord(decl)) continue;
      shapes.set(`${definitionId}\u0000${name}`, {
        type: typeof decl.type === "string" ? decl.type : "",
        refKind: typeof decl.refKind === "string" ? decl.refKind : "",
        nullable: decl.nullable === true,
      });
    }
  }
  return shapes;
}

/** 从「实例 ID + 字段名」解出**值来源**：固定（默认）/ 实例覆盖 / 缺失。 */
export function resolveCardValue(
  documentText: string,
  cardId: string,
  fieldName: string,
): { ok: true; value: unknown; source: "default" | "override" }
  | { ok: false; diagnostics: readonly CardDiagnostic[] } {
  const attrs = readCardAttributes(documentText);
  const insts = readCardInstances(documentText);
  // **R223**：旧包（不是 0.2.5）不该"读出数字" —— 卡牌值只在 0.2.5 有意义。
  const doc = parseDocument(documentText);
  if (doc !== null
    && !(CARD_SCHEMA_VERSIONS as readonly string[])
      .includes(schemaVersionOf(doc))) {
    return {
      ok: false,
      diagnostics: [{
        code: "card_version_unsupported",
        path: "initialSetup.cards",
        message: `当前契约 ${schemaVersionOf(doc) || "（未标）"} 不承载卡牌属性，`
          + `不能读出卡牌值。` + cardVersionCapabilityMessage(schemaVersionOf(doc)),
      }],
    };
  }
  // **R223**：**重名实例**不能任选一个读 —— 那会让"读哪个"取决于文档顺序。
  const matches = insts.cards.filter((one) => one.id === cardId);
  if (matches.length > 1) {
    return {
      ok: false,
      diagnostics: [{
        code: "card_id_ambiguous",
        path: `initialSetup.cards.${cardId}`,
        message: `卡牌实例 id ${cardId} 出现 ${matches.length} 次，`
          + "不能任选一个取值",
      }],
    };
  }
  const card = matches[0];
  if (card === undefined) {
    return {
      ok: false,
      diagnostics: [{ code: "card_missing", path: `initialSetup.cards.${cardId}`,
                      message: `找不到卡牌实例 ${cardId}` }],
    };
  }
  const decl = attrs.attributes.find(
    (one) => one.definitionId === card.definitionId);
  const field = decl?.fields.find((one) => one.name === fieldName);
  if (field === undefined) {
    return {
      ok: false,
      diagnostics: [{
        code: "card_field_missing",
        path: `definitions[${card.definitionId}].body.cardAttributes.${fieldName}`,
        message: `定义 ${card.definitionId} 没有声明属性 ${fieldName}`,
      }],
    };
  }
  const override = card.overrides[fieldName];
  if (override === BAD_OVERRIDE) {
    // **R221**：坏覆盖值**不许**回落成默认值 —— 那会把"写错了"伪装成"没写"。
    return {
      ok: false,
      diagnostics: [{
        code: "card_value_invalid",
        path: `initialSetup.cards.${cardId}.values.${fieldName}`,
        message: "覆盖值的类型/范围不合法（不是可精确保存的安全整数），"
          + "不能当成未覆盖去取默认值",
      }],
    };
  }
  // **PLAN 326 第 2 条**：**先按声明类型分流，再解析整数**。
  // 页面会对当前模板的**全部**字段调用本函数，原来把任何非空字符串覆盖都交给
  // `parseExactInteger`，于是单值枚举（如 `red`）和普通引用 ID 在真实展示区
  // 被误报成"整数不合法"。这不是未连接辅助，也不是集合保存/运行失败。
  const declarationType = String(field.declaration?.type ?? "integer");
  if (declarationType !== "integer") {
    if (override === BAD_OVERRIDE) {
      return {
        ok: false,
        diagnostics: [{
          code: "card_value_invalid",
          path: `initialSetup.cards.${cardId}.values.${fieldName}`,
          message: "覆盖值与字段声明不符",
        }],
      };
    }
    if (override !== undefined && override !== "") {
      const problem = cardSingleLocationProblem(documentText, field, override);
      if (problem !== "") {
        return {
          ok: false,
          diagnostics: [{
            code: "card_value_invalid",
            path: `initialSetup.cards.${cardId}.values.${fieldName}`,
            message: `卡牌 ${cardId} 的字段 ${fieldName} 的位置不合法：${problem}`,
          }],
        };
      }
      return { ok: true, value: override, source: "override" };
    }
    if (field.declaration !== undefined && "default" in field.declaration) {
      // **R335 第 2 条**：默认来源同样要核目标 —— 坏默认不能显示成"成功值"。
      const defaultValue = field.declaration.default;
      const problem = cardSingleLocationProblem(documentText, field, defaultValue);
      if (problem !== "") {
        return {
          ok: false,
          diagnostics: [{
            code: "card_value_invalid",
            path: `definitions[${card.definitionId}].body.cardAttributes.${fieldName}.default`,
            message: `卡牌 ${cardId} 的字段 ${fieldName} 的默认位置不合法：${problem}`,
          }],
        };
      }
      return { ok: true, value: defaultValue, source: "default" };
    }
    return {
      ok: false,
      diagnostics: [{
        code: "card_value_invalid",
        path: `initialSetup.cards.${cardId}.values.${fieldName}`,
        message: `字段 ${fieldName} 没有覆盖值也没有声明默认值`,
      }],
    };
  }
  // **PLAN 325**：`readCardInstances` 现在保留**数值**覆盖，这里也要认数值 ——
  // 否则读→写往返后的覆盖会被当成"没覆盖"而回落默认值（6 条既有用例正是这么挂的）。
  if (typeof override === "number") {
    if (!Number.isSafeInteger(override)) {
      return {
        ok: false,
        diagnostics: [{
          code: "card_value_invalid",
          path: `initialSetup.cards.${cardId}.values.${fieldName}`,
          message: "覆盖值不是安全整数",
        }],
      };
    }
    return { ok: true, value: override, source: "override" };
  }
  if (override !== undefined && override !== ""
      && typeof override === "string") {
    const parsed = parseExactInteger(override);
    if (!parsed.ok) {
      return {
        ok: false,
        diagnostics: [{
          code: "card_value_invalid",
          path: `initialSetup.cards.${cardId}.values.${fieldName}`,
          message: `覆盖值不合法：${parsed.reason}`,
        }],
      };
    }
    return { ok: true, value: parsed.value, source: "override" };
  }
  // 余下的整数字段：没有覆盖值 → 回落声明默认。
  const parsed = parseExactInteger(field.defaultValue);
  if (!parsed.ok) {
    return {
      ok: false,
      diagnostics: [{
        code: "card_default_invalid",
        path: `definitions[${card.definitionId}].body.cardAttributes.${fieldName}.default`,
        message: `默认值不合法：${parsed.reason}`,
      }],
    };
  }
  return { ok: true, value: parsed.value, source: "default" };
}

function reject(documentText: string, code: string, path: string,
                message: string): CardWriteResult {
  return { ok: false, documentText, diagnostics: [{ code, path, message }] };
}

/**
 * 收集文档里**引用了卡牌实例/字段**的地方。
 *
 * 表达式读取节点用 `readFrom`（来源对象引用，即实例 id）+ `readField`（字段名）——
 * 这是 PLAN 89 说的「复用组合判定的两个读取节点」。
 * **R223**：删除实例或删除属性前必须查这里，否则会造出**悬空引用**（C 报的缺陷）。
 */
export function collectCardReferences(
  documentText: string,
): {
  /** 被**判定图读取节点**引用的实例 id（`readFrom`）。 */
  readInstances: Set<string>;
  /** 被读取节点引用的字段名（`readField`）。 */
  readFields: Set<string>;
  /** `(readFrom, readField)` 对，用于精确定位。 */
  readPairs: Array<[string, string]>;
  /** 被**摆放**引用的实例 id（`initialSetup.placements[].member`）。 */
  placements: Set<string>;
  /** 被**摆放**引用的字段名。 */
  placementFields: Set<string>;
  /** `(member, field)` 对。 */
  placementPairs: Array<[string, string]>;
} {
  const readInstances = new Set<string>();
  const readFields = new Set<string>();
  const readPairs: Array<[string, string]> = [];
  const placements = new Set<string>();
  const placementFields = new Set<string>();
  const placementPairs: Array<[string, string]> = [];

  const doc = parseDocument(documentText);
  if (doc === null) {
    return { readInstances, readFields, readPairs,
             placements, placementFields, placementPairs };
  }

  /** 只走**判定图**（`queries`/`patterns` 的 `expression` 与事件的 `condition.graph`）。 */
  const walkGraph = (graph: unknown): void => {
    if (!isRecord(graph)) return;
    for (const node of Array.isArray(graph.nodes) ? graph.nodes : []) {
      if (!isRecord(node)) continue;
      // **只认读取节点**：`kind === "read"`。别的节点带 `readFrom` 不算。
      if (node.kind !== "read") continue;
      const from = node.readFrom;
      if (typeof from !== "string" || from === "") continue;
      const field = typeof node.readField === "string" ? node.readField : "";
      readInstances.add(from);
      if (field !== "") {
        readFields.add(field);
        readPairs.push([from, field]);
      }
    }
  };

  // ① 查询／牌型的**实际表达式**
  for (const collection of ["queries", "patterns"]) {
    for (const entry of Array.isArray(doc[collection])
      ? (doc[collection] as unknown[]) : []) {
      if (!isRecord(entry)) continue;
      walkGraph(entry.expression);
    }
  }
  // ② 事件的 `condition.graph`
  for (const event of Array.isArray(doc.events) ? doc.events : []) {
    if (!isRecord(event)) continue;
    const condition = event.condition;
    if (isRecord(condition)) walkGraph(condition.graph);
  }
  // ③ **摆放**：`initialSetup.placements[].member`
  const setup = isRecord(doc.initialSetup) ? doc.initialSetup : null;
  for (const one of (setup !== null && Array.isArray(setup.placements))
    ? (setup.placements as unknown[]) : []) {
    if (!isRecord(one)) continue;
    const member = one.member;
    if (typeof member !== "string" || member === "") continue;
    placements.add(member);
    const field = typeof one.field === "string" ? one.field : "";
    if (field !== "") {
      placementFields.add(field);
      placementPairs.push([member, field]);
    }
  }

  return { readInstances, readFields, readPairs,
           placements, placementFields, placementPairs };
}


/** 写入某个定义的卡牌属性声明（**整体替换**该定义的 cardAttributes）。 */
export function applyCardAttributes(
  documentText: string,
  definitionId: string,
  fields: readonly CardAttributeDraft[],
): CardWriteResult {
  const doc = parseDocument(documentText);
  if (doc === null) {
    return reject(documentText, "card_document_invalid", "document",
                  "文档不是可解析的 JSON 对象");
  }
  if (!(CARD_SCHEMA_VERSIONS as readonly string[])
    .includes(schemaVersionOf(doc))) {
    return reject(documentText, "card_version_unsupported", "cardAttributes",
      `旧契约不能承载卡牌属性。` + cardVersionCapabilityMessage(schemaVersionOf(doc)));
  }
  // **先全部校验再改** —— 校验失败时文档一个字节都不动，作者输入也留着
  const version = schemaVersionOf(doc);
  const allowedTypes = writableFieldTypes(version);
  const built: Record<string, Record<string, unknown>> = {};
  const seen = new Set<string>();
  for (const one of fields) {
    const name = one.name.trim();
    if (name === "") {
      return reject(documentText, "card_attribute_name_missing",
                    "cardAttributes", "属性名必填");
    }
    if (/\s/.test(name)) {
      return reject(documentText, "card_attribute_name_invalid",
                    `cardAttributes.${name}`, "属性名不能含空白");
    }
    if (seen.has(name)) {
      return reject(documentText, "card_attribute_name_duplicated",
                    `cardAttributes.${name}`, `属性名 ${name} 重复`);
    }
    seen.add(name);
    if (one.declaration !== undefined) {
      const checked = checkFieldDeclaration(name, one.declaration);
      if (!checked.ok) {
        return reject(documentText, checked.code,
                      `cardAttributes.${name}${checked.suffix}`, checked.reason);
      }
      // **版本门**：0.2.5 的契约把属性值钉成整数，写布尔/位置/集合都会产出
      // 该版契约不接受的文件（C260 实测）。在对外的写入入口一处拦下。
      const declaredType = String(one.declaration.type ?? "");
      if (!allowedTypes.has(declaredType)) {
        return reject(documentText, "card_attribute_type_unsupported",
          `cardAttributes.${name}.type`,
          `${version} 不支持 ${declaredType} 字段。`
          + cardVersionCapabilityMessage(version));
      }
      built[name] = checked.declaration;
      continue;
    }
    const parsed = parseExactInteger(one.defaultValue);
    if (!parsed.ok) {
      return reject(documentText, "card_attribute_default_invalid",
                    `cardAttributes.${name}.default`,
                    `默认值不合法：${parsed.reason}`);
    }
    built[name] = { type: "integer", default: parsed.value };
  }

  // **PLAN 326 模板**：模板 `default` 的引用成员也要核归属。
  // 编译器对 `default` 与实例覆盖用**同一套** `set_member_problem`，
  // 编辑器只验形状的话，作者能存下一份"保存成功、编译才报错"的工程。
  // 候选来源就是 `listCardSetReferenceIds`（与实例覆盖同一份），不另造解析器。
  for (const [name, declaration] of Object.entries(built)) {
    const declType = String(declaration.type ?? "");
    // **R328 第 1 条**：单值 `ref` 的 `default` 与集合成员同一判据
    //（`table`/`ghost` 进 player 引用、位置写成字符串都要在这里拒）。
    //
    // **R335 / QA-ghost 位置**：原来这里按 `typeof value === "string"` 过滤 ——
    // 位置的默认值是 **`{mapId, locationId}` 对象**，于是**整段被跳过**：
    // `home.default = {mapId:"boardA", locationId:"ghost"}` 能"保存成功"，
    // 直到编译才报错。现在只要 `default` **确实存在且不是 null** 就进同一守卫
    //（形状/地图实例/`materialKind`/地点成员都在 `cardSetReferenceProblem` 里）。
    // `derived` 没有 `default`、`nullable` 的合法 `null` 都跳过存在性检查 ——
    // 这两类由 `checkFieldDeclaration` 先行负责，这里不凭空补值。
    if (declType === "ref") {
      const refKind = String(declaration.refKind ?? "");
      const value = declaration.default;
      if (value !== undefined && value !== null) {
        const problem = cardSetReferenceProblem(documentText, refKind, value);
        if (problem !== "") {
          return reject(documentText, "card_value_invalid",
            `cardAttributes.${name}.default`,
            `属性 ${name} 的默认值不合法（${refKind || "引用"}）：${problem}`);
        }
      }
      continue;
    }
    if (declType !== "bounded_set") continue;
    if (String(declaration.itemType ?? "") !== "ref") continue;
    const refKind = String(declaration.refKind ?? "");
    const members = Array.isArray(declaration.default) ? declaration.default : [];
    for (const member of members) {
      const problem = cardSetReferenceProblem(documentText, refKind, member);
      if (problem !== "") {
        return reject(documentText, "card_value_invalid",
          `cardAttributes.${name}.default`,
          `属性 ${name} 的默认成员不合法（${refKind || "引用"}）：${problem}`);
      }
    }
  }

  const definitions = Array.isArray(doc.definitions) ? doc.definitions : [];
  const hits = definitions.filter(
    (one) => isRecord(one) && one.id === definitionId);
  if (hits.length !== 1) {
    return reject(documentText,
      hits.length === 0 ? "card_definition_missing" : "card_definition_ambiguous",
      "definitions",
      hits.length === 0
        ? `找不到定义 ${definitionId || "（未选）"}`
        : `定义 id ${definitionId} 出现 ${hits.length} 次，不能任选一个改`);
  }
  // **PLAN 314 第 1 条 / CARDOWNER**：写卡牌字段前按 `kind` 判**物料归属**。
  //
  // 这个函数原来拿到定义就直接写字段，**不问它是不是 `material`**
  // （函数体里 `kind` / `material` 各出现 0 次）。于是作者能在区域 `table`
  // 上写 `rank`：编辑界面"写成功了"，可编译器会拒这份工程 ——
  // **作者在界面里做的是不可能做成的事**。
  //
  // 位置在「定义存在且唯一」之后：顺序也是语义 ——
  // 先确认有这个定义，再问它有没有资格写牌字段。
  // 只在**要写入非空声明**时判：清空字段（`fields` 为空）对任何定义都无害。
  if (fields.length > 0) {
    const owner = hits[0] as Record<string, unknown>;
    const ownerKind = String(owner.kind ?? "");
    if (ownerKind !== "material") {
      return reject(documentText, "card_owner_not_material",
                    `definitions.${definitionId}.kind`,
        `${definitionId} 是 ${ownerKind || "未声明 kind"}，`
        + "不是 material —— 牌字段只归物料定义");
    }
  }
  const nextDefinitions = definitions.map((one) => {
    if (!isRecord(one) || one.id !== definitionId) return one;
    const copy: Record<string, unknown> = { ...one };
    const body = isRecord(one.body) ? { ...one.body } : {};
    if (Object.keys(built).length === 0) {
      // **没有属性就省略字段**（不是写空对象）
      delete body.cardAttributes;
    } else {
      body.cardAttributes = built;
    }
    if (Object.keys(body).length === 0) delete copy.body;
    else copy.body = body;
    return copy;
  });

  // **R223**：删除一个**仍被引用**的属性会造出悬空引用 —— 先查再写。
  const before = readCardAttributes(documentText).attributes
    .find((one) => one.definitionId === definitionId);
  const beforeNames = new Set((before?.fields ?? []).map((one) => one.name));
  const afterNames = new Set(Object.keys(built));
  const removed = [...beforeNames].filter((name) => !afterNames.has(name));
  if (removed.length > 0) {
    // ① 还被实例的 `values` 覆盖着
    for (const [index, instance] of readCardInstances(documentText).cards.entries()) {
      if (instance.definitionId !== definitionId) continue;
      for (const name of removed) {
        if (instance.overrides[name] !== undefined
          && instance.overrides[name] !== "") {
          return reject(documentText, "card_field_in_use",
            `definitions[${definitionId}].body.cardAttributes.${name}`,
            `属性 ${name} 仍被实例 initialSetup.cards[${index}]`
            + `（${instance.id}）的覆盖值引用，不能删除`);
        }
      }
    }
    // ② 还被**判定图读取节点**或**摆放**引用着（R224：两种来源要分开判）
    const refs = collectCardReferences(documentText);
    const myInstanceIds = new Set(
      readCardInstances(documentText).cards
        .filter((one) => one.definitionId === definitionId)
        .map((one) => one.id));
    for (const name of removed) {
      // **PLAN 313 第 3 条**：「引用仍在则**指出使用位置**」。
      //
      // 原来这里用 `.find()`，只报**第一处** —— 一个字段被两个查询读时，
      // 作者改掉第一处、重试，才被告知第二处（一处一处挤）。
      // `readPairs` 里本来就有**全部**，所以这里列全：一次说清，作者才知道要改几处。
      const reads = refs.readPairs.filter(
        ([from, field]) => field === name && myInstanceIds.has(from));
      if (reads.length > 0) {
        const where = reads
          .map(([from, field]) => `readFrom=${from}，readField=${field}`)
          .join("；");
        return reject(documentText, "card_field_in_use",
          `definitions[${definitionId}].body.cardAttributes.${name}`,
          `属性 ${name} 仍被判定图读取（${where}），`
          + `不能删除（共 ${reads.length} 处）`);
      }
      const placed = refs.placementPairs.filter(
        ([member, field]) => field === name && myInstanceIds.has(member));
      if (placed.length > 0) {
        const where = placed
          .map(([member, field]) => `member=${member}，field=${field}`)
          .join("；");
        return reject(documentText, "card_field_in_use",
          `definitions[${definitionId}].body.cardAttributes.${name}`,
          `属性 ${name} 仍被摆放引用（${where}），`
          + `不能删除（共 ${placed.length} 处）`);
      }
    }
  }
  // **PLAN 326 模板第 2 条**：改声明会**反过来影响已存的覆盖** ——
  // 提交前用**拟提交的声明**复核一遍：`maxCount` 从 2 缩到 1 而某实例覆盖 `[1,2]`、
  // 或删掉仍被覆盖的枚举成员，都必须在这里拒绝并保留原文。
  // 读**原始 JSON**（不用 `readCardInstances` 的显示转换，否则会掩盖原生类型错误），
  // 只核实例**自己 values 里有的键**，不复用 `applyCardInstances` 重写整套实例。
  {
    const setup = isRecord(doc.initialSetup) ? doc.initialSetup : null;
    const rawCards = setup === null ? []
      : (Array.isArray(setup.cards) ? setup.cards : []);
    for (const [index, one] of rawCards.entries()) {
      if (!isRecord(one)) continue;
      if (String(one.definitionId ?? "") !== definitionId) continue;
      if (!isRecord(one.values)) continue;
      const instanceId = String(one.id ?? `cards[${index}]`);
      for (const [name, raw] of Object.entries(one.values)) {
        const declaration = built[name];
        if (declaration === undefined) continue;   // 该字段已不在新声明里（上方已判删除）
        const field = { name, defaultValue: "", declaration };
        const written = writeOverrideValue(field as never, raw as never, name,
          `initialSetup.cards[${index}].values.${name}`);
        if (!written.ok) {
          return reject(documentText, written.code,
            `initialSetup.cards[${index}].values.${name}`,
            `卡牌实例 ${instanceId} 的字段 ${name} 与新声明冲突：${written.reason}`);
        }
        const declType = String(declaration.type ?? "integer");
        const refKind = String((declaration as Record<string, unknown>).refKind ?? "");
        const isRefSet = declType === "bounded_set"
          && String((declaration as Record<string, unknown>).itemType ?? "") === "ref";
        const isRefField = declType === "ref";
        const members = isRefSet
          ? (written.value as readonly unknown[]) : [written.value];
        for (const member of members) {
          if (!isRefSet && !isRefField) break;
          // **R338 第 1 条**：合法空覆盖没有目标可查，跳过存在性校验。
          if (member === null) continue;
          const problem = cardSetReferenceProblem(documentText, refKind, member);
          if (problem !== "") {
            return reject(documentText, "card_value_invalid",
              `initialSetup.cards[${index}].values.${name}`,
              `卡牌实例 ${instanceId} 的字段 ${name}（${refKind || "引用"}）`
              + `与新声明冲突：${problem}`);
          }
        }
      }
    }
  }
  return {
    ok: true,
    documentText: JSON.stringify({ ...doc, definitions: nextDefinitions }, null, 2),
    diagnostics: [],
  };
}

/** 写入开局卡牌实例（**整体替换** `initialSetup.cards`）。 */
/** 位置复合键的规范化：键集恰好且都非空才算合法。 */
function locationPairOf(value: unknown):
  { mapId: string; locationId: string } | null {
  if (!isRecord(value)) return null;
  if (Object.keys(value).length !== 2) return null;
  const mapId = value.mapId;
  const locationId = value.locationId;
  if (typeof mapId !== "string" || mapId.trim() === "") return null;
  if (typeof locationId !== "string" || locationId.trim() === "") return null;
  return { mapId: mapId.trim(), locationId: locationId.trim() };
}

/**
 * 把一个覆盖草稿值按**字段声明**转成要写进去的 JSON 值。
 *
 * 整数 → number；位置 → `{mapId, locationId}`；集合 → 数组；其余按字符串。
 * 形状不符就拒绝，**不静默改写成字符串**（那会悄悄丢掉结构）。
 */
/**
 * 卡牌集合里 `refKind` 的**合法作者候选**（PLAN 326 第 1 条）。
 *
 * 与编译器 `compile.py` 的 `target_ids` 同义，只映射到作者模型：
 * - `player` / `region`：`definitions[].id`，限定 `kind`
 * - `flow`：顶层 `flows[].id`
 * - `card`：`initialSetup.cards[].id`
 * - `match`：唯一候选 `self`
 * - 物料类（`map`/`pawn`/`site_piece`/`die`/`marker`/`resource`）：
 *   `initialSetup.materials[].id`，其定义 `body.materialKind` 必须等于该 refKind
 * - `location`：由页面两级选单负责，这里不给字符串候选
 * - `real_state`：编译期没有作者生产者，**不造候选**
 * - 未知 refKind：**不兜底**返回全部 ID
 */
export function listCardSetReferenceIds(
  documentText: string,
  refKind: string,
): string[] {
  const doc = parseDocument(documentText);
  if (doc === null) return [];
  const kind = String(refKind ?? "");
  const definitions = Array.isArray(doc.definitions) ? doc.definitions : [];
  const ids = (nodes: readonly unknown[]): string[] => nodes
    .filter((one): one is Record<string, unknown> => isRecord(one))
    .map((one) => (typeof one.id === "string" ? one.id : ""))
    .filter((one) => one !== "");
  if (kind === "player" || kind === "region") {
    return ids(definitions.filter(
      (one) => isRecord(one) && String(one.kind ?? "") === kind));
  }
  if (kind === "flow") {
    return ids(Array.isArray(doc.flows) ? doc.flows : []);
  }
  const setup = isRecord(doc.initialSetup) ? doc.initialSetup : null;
  if (kind === "card") {
    return setup === null ? [] : ids(Array.isArray(setup.cards) ? setup.cards : []);
  }
  if (kind === "match") return ["self"];
  if (kind === "real_state" || kind === "location" || kind === "") return [];
  const materials = setup === null ? []
    : (Array.isArray(setup.materials) ? setup.materials : []);
  const materialKinds = new Map<string, string>();
  for (const one of definitions) {
    if (!isRecord(one)) continue;
    const id = typeof one.id === "string" ? one.id : "";
    if (id === "") continue;
    const body = isRecord(one.body) ? one.body : {};
    materialKinds.set(id, String(body.materialKind ?? ""));
  }
  const found: string[] = [];
  for (const one of materials) {
    if (!isRecord(one)) continue;
    const id = typeof one.id === "string" ? one.id : "";
    const definitionId =
      typeof one.definitionId === "string" ? one.definitionId : "";
    if (id === "" || definitionId === "") continue;
    if (materialKinds.get(definitionId) === kind) found.push(id);
  }
  return found;
}

/**
 * 引用成员**是否合法**（PLAN 326 第 3 条）。
 *
 * 返回 `""` 表示通过，否则返回具名原因。`location` 只认实际存在的地图实例
 * 与其定义里声明的地点；没有物料实例的旧包只验形状，不凭空声称存在性。
 */
/**
 * 单值 `location` 的**实际值**是否落在既有引用守卫里（R335 第 2 条）。
 *
 * 只对「单值 `ref` + `refKind === "location"` + 非 null」生效：
 * `nullable` 的合法 `null` 与 `derived` 的缺省**没有目标值**，不在这里判
 *（它们由声明规则负责，不能凭空补一个位置）。
 * 校验逻辑本身**不复制**，全部走 `cardSetReferenceProblem`。
 */
function cardSingleLocationProblem(
  documentText: string,
  field: { declaration?: Record<string, unknown> },
  value: unknown,
): string {
  const declaration = field.declaration;
  if (declaration === undefined || declaration === null) return "";
  if (String(declaration.type ?? "") !== "ref") return "";
  if (String(declaration.refKind ?? "") !== "location") return "";
  if (value === null || value === undefined) return "";
  return cardSetReferenceProblem(documentText, "location", value);
}

function cardSetReferenceProblem(
  documentText: string,
  refKind: string,
  value: unknown,
): string {
  const kind = String(refKind ?? "");
  if (kind === "location") {
    const pair = locationPairOf(value);
    if (pair === null) {
      return "位置引用必须是 {mapId, locationId}";
    }
    const doc = parseDocument(documentText);
    if (doc === null) return "";
    const setup = isRecord(doc.initialSetup) ? doc.initialSetup : null;
    const materials = setup === null ? []
      : (Array.isArray(setup.materials) ? setup.materials : []);
    if (materials.length === 0) return "";  // 旧包只验形状
    const maps = new Map<string, string>();
    const definitions = Array.isArray(doc.definitions) ? doc.definitions : [];
    for (const one of definitions) {
      if (!isRecord(one)) continue;
      const id = typeof one.id === "string" ? one.id : "";
      const body = isRecord(one.body) ? one.body : {};
      if (id !== "") maps.set(id, String(body.materialKind ?? ""));
    }
    let owner: Record<string, unknown> | null = null;
    for (const one of materials) {
      if (!isRecord(one)) continue;
      if (String(one.id ?? "") === pair.mapId) { owner = one; break; }
    }
    if (owner === null) {
      return `地图实例 ${pair.mapId} 不存在`;
    }
    if (maps.get(String(owner.definitionId ?? "")) !== "map") {
      return `${pair.mapId} 不是地图实例`;
    }
    const mapDefinition = definitions.find(
      (one) => isRecord(one) && String(one.id ?? "")
        === String(owner!.definitionId ?? ""));
    const body = isRecord((mapDefinition as Record<string, unknown>)?.body)
      ? ((mapDefinition as Record<string, unknown>).body as Record<string, unknown>)
      : {};
    const map = isRecord(body.map) ? body.map : {};
    const locations = Array.isArray(map.locations) ? map.locations : [];
    // **地点是字符串**（`body.map.locations: ["start","port"]`，契约与
    // `materialForm.locationsOf` 都是这个形状）。上一版这里按 `{id}` 对象比对，
    // 于是**每个合法地点都被判成"不在地图定义里"** —— 位置覆盖与位置集合
    // 一律写不进去（`cardOverrideTyped` 的 7 条用例因此挂掉）。
    const declared = locations.some((one) => String(
      isRecord(one) ? (one.id ?? "") : one) === pair.locationId);
    if (!declared) {
      return `地点 ${pair.locationId} 不在地图 ${pair.mapId} 的定义里`;
    }
    return "";
  }
  if (typeof value !== "string" || value.trim() === "") {
    return `必须是 ${kind} 的作者 ID 字符串`;
  }
  const candidates = listCardSetReferenceIds(documentText, kind);
  if (candidates.includes(value)) return "";
  if (kind === "real_state") {
    // 编译期只检查字符串，本批不造实态候选，也不新增合法性规则
    return "";
  }
  if (candidates.length === 0) {
    return `当前工程没有 ${kind} 候选，不能写入 ${JSON.stringify(value)}`;
  }
  return `${JSON.stringify(value)} 不是合法的 ${kind} 作者 ID`
    + `（候选：${candidates.slice(0, 8).join("/")}`
    + `${candidates.length > 8 ? "…" : ""}）`;
}

function writeOverrideValue(
  field: CardAttributeDraft | undefined,
  raw: CardOverrideValue,
  name: string,
  path: string,
): { ok: true; value: unknown } | { ok: false; code: string;
                                     path: string; reason: string } {
  const fail = (code: string, reason: string) =>
    ({ ok: false as const, code, path, reason });
  const declaration = field?.declaration;
  const type = declaration === undefined
    ? "integer" : String(declaration.type ?? "integer");

  if (type === "integer") {
    // **PLAN 325**：既接受页面输入框给的**文本**，也接受 `readCardInstances`
    // 读回的**数值**（读→写往返不能因为类型不同就被拒）。
    if (typeof raw === "number") {
      if (!Number.isSafeInteger(raw)) {
        return fail("card_value_invalid",
          `整数字段 ${name} 的覆盖必须是安全整数，收到 ${JSON.stringify(raw)}`);
      }
      return { ok: true, value: raw };
    }
    if (typeof raw !== "string") {
      return fail("card_value_invalid",
        `整数字段 ${name} 的覆盖必须是整数字符串或数值`);
    }
    const parsed = parseExactInteger(raw);
    if (!parsed.ok) {
      return fail("card_value_invalid", `覆盖值不合法：${parsed.reason}`);
    }
    return { ok: true, value: parsed.value };
  }

  if (type === "bounded_set") {
    if (!Array.isArray(raw)) {
      return fail("card_value_invalid",
        `集合字段 ${name} 的覆盖必须是数组`);
    }
    // **PLAN 325 第 1 条**：按声明里的 `itemType` **保留元素原生类型**并逐个校验
    // —— 整数存 JSON 数值、布尔存 `true/false`、枚举存 `enumValues` 里的字串、
    // 引用存该 `refKind` 的合法作者 ID、地图位置存 `{mapId, locationId}`。
    // 原来这里只认数字/字符串，布尔与枚举/引用一律走"字符串"，
    // 于是布尔集合写不进去、错误类型也照收（C325 报的那条）。
    const item = String(declaration?.itemType ?? "");
    const enumValues = Array.isArray(declaration?.enumValues)
      ? declaration!.enumValues.map((one) => String(one)) : [];
    const out: unknown[] = [];
    const seen = new Set<string>();
    for (const element of raw) {
      let value: unknown;
      if (item === "integer") {
        if (typeof element !== "number" || !Number.isSafeInteger(element)) {
          return fail("card_value_invalid",
            `整数集合 ${name} 的成员必须是安全整数，收到 ${JSON.stringify(element)}`);
        }
        value = element;
      } else if (item === "bool") {
        if (typeof element !== "boolean") {
          return fail("card_value_invalid",
            `布尔集合 ${name} 的成员必须是 true/false，收到 ${JSON.stringify(element)}`);
        }
        value = element;
      } else if (item === "enum") {
        if (typeof element !== "string") {
          return fail("card_value_invalid",
            `枚举集合 ${name} 的成员必须是字符串，收到 ${JSON.stringify(element)}`);
        }
        if (enumValues.length > 0 && !enumValues.includes(element)) {
          return fail("card_value_invalid",
            `枚举集合 ${name} 的成员 ${JSON.stringify(element)} 不在 enumValues`
            + `（${enumValues.join("/")}）里`);
        }
        value = element;
      } else if (item === "ref") {
        // **PLAN 326 第 3 条**：先**严格区分** `location` 与其他引用 ——
        // `location` 只认形状正确的复合键，其他引用只认字符串。
        // 原来这里任何 `locationPair` 或非空字符串都通过，
        // 于是 `player` 集合能存位置对象、也能存不存在的 ID。
        const refKind = String(declaration?.refKind ?? "");
        if (refKind === "location") {
          const pair = locationPairOf(element);
          if (pair === null) {
            return fail("card_value_invalid",
              `位置集合 ${name} 的成员必须是 {mapId, locationId}，`
              + `收到 ${JSON.stringify(element)}`);
          }
          value = pair;
        } else {
          if (typeof element !== "string" || element.trim() === "") {
            return fail("card_value_invalid",
              `引用集合 ${name} 的成员必须是 ${refKind || "引用"} 的作者 ID 字符串，`
              + `收到 ${JSON.stringify(element)}`);
          }
          value = element;
        }
      } else {
        return fail("card_value_invalid",
          `集合字段 ${name} 的 itemType「${item}」本入口未支持`);
      }
      // **唯一性**：同一成员不能重复（按 JSON 稳定键比，位置对也算）
      const key = JSON.stringify(value);
      if (seen.has(key)) {
        return fail("card_value_invalid",
          `集合字段 ${name} 的成员 ${key} 重复了`);
      }
      seen.add(key);
      out.push(value);
    }
    // **minCount / maxCount**（声明有就核）
    const minRaw = declaration?.minCount;
    const maxRaw = declaration?.maxCount;
    const min = typeof minRaw === "number" && Number.isSafeInteger(minRaw) ? minRaw : null;
    const max = typeof maxRaw === "number" && Number.isSafeInteger(maxRaw) ? maxRaw : null;
    if (min !== null && out.length < min) {
      return fail("card_value_invalid",
        `集合字段 ${name} 至少要 ${min} 项，现在 ${out.length} 项`);
    }
    if (max !== null && out.length > max) {
      return fail("card_value_invalid",
        `集合字段 ${name} 最多 ${max} 项，现在 ${out.length} 项`);
    }
    return { ok: true, value: out };
  }

  if (type === "bool") {
    // **PLAN 325**：布尔覆盖存 **JSON 布尔**（原来落到最后的"必须字符串"分支，
    // 于是 `"true"` 被写进文件、编译期按声明拒绝）。
    if (typeof raw !== "boolean") {
      return fail("card_value_invalid",
        `布尔字段 ${name} 的覆盖必须是 true/false，收到 ${JSON.stringify(raw)}`);
    }
    return { ok: true, value: raw };
  }

  if (type === "ref" && String(declaration?.refKind ?? "") === "location") {
    // **R338 第 1 条**：声明允许 `null` 时，**空覆盖**是合法值（不是"没写"）。
    // 放在 `locationPairOf` 之前判，避免把 null 当成形状错误。
    if (raw === null) {
      if (declaration?.nullable === true) return { ok: true, value: null };
      return fail("card_value_invalid",
        `位置字段 ${name} 的声明不允许空值（缺少 nullable: true）`);
    }
    const pair = locationPairOf(raw);
    if (pair === null) {
      return fail("card_value_invalid",
        `位置字段 ${name} 的覆盖必须是 {mapId, locationId} 或 null`);
    }
    return { ok: true, value: pair };
  }

  // **R329 / QA-DS654-ENUM01**：单值 `enum` 的**成员隶属**必须在**共用值守卫**里核。
  //
  // 上一版只给 `checkFieldDeclaration` 补了"默认值属于 enumValues"，却漏了
  // **实例覆盖**这条消费者：`writeOverrideValue` 走到最后的"是字符串就收"兜底，
  // 于是模板把 `enumValues` 从 `[red,blue]` 删成 `[blue]` 时，`right.mode="red"`
  // 照样通过 —— 存下一份编译才报错的工程（C329 的 ENUM01）。
  // 放在这里，`applyCardAttributes`（改声明复核既有覆盖）、`applyCardInstances`
  // 与 `applyCardInstancePatch`（直接写覆盖）**同时**受约束。
  if (type === "enum") {
    const choices = Array.isArray(declaration?.enumValues)
      ? declaration!.enumValues.map((one) => String(one)) : [];
    if (typeof raw !== "string") {
      return fail("card_value_invalid",
        `枚举字段 ${name} 的覆盖必须是字符串，收到 ${JSON.stringify(raw)}`);
    }
    if (!choices.includes(raw)) {
      return fail("card_value_invalid",
        `枚举字段 ${name} 的覆盖 ${JSON.stringify(raw)} 不在 enumValues`
        + `（${choices.join("/") || "空"}）里`);
    }
    return { ok: true, value: raw };
  }

  if (typeof raw !== "string") {
    return fail("card_value_invalid",
      `字段 ${name} 的覆盖必须是字符串`);
  }
  return { ok: true, value: raw };
}

/**
 * **批量登记开局牌，全部继承模板默认**（R333 第 1 条）。
 *
 * `ids` 是作者逐行输入的**明确 id**：trim 后逐个校验，空列表/空项都拒绝，
 * **不去重**（重复交给 `applyCardInstances` 的既有判据，报错更准）。
 * 新牌写成 `overrides: {}` —— **不写 `values`**，于是继承模板默认；
 * 既有牌的顺序、typed 覆盖与摆放在原文档里原样保留（只拼接，不重建）。
 *
 * **一次校验、一次提交**：整批交给 `applyCardInstances`，任一失败返回**输入原文**，
 * 不会出现"前几张已落盘、后面失败"的半批。
 */
export function appendInheritedCardInstances(
  documentText: string,
  definitionId: string,
  ids: readonly string[],
): CardWriteResult {
  const reject = (code: string, path: string, message: string): CardWriteResult => ({
    ok: false, documentText,
    diagnostics: [{ code, path, message }] as CardDiagnostic[],
  });
  const template = String(definitionId ?? "").trim();
  if (template === "") {
    return reject("card_definition_missing", "initialSetup.cards",
      "先选一个卡牌模板");
  }
  // 现有实例必须**读得出来**才拼接：读失败说明文档本身有问题，
  // 不能拿"部分解析结果"去重建 cards。
  const read = readCardInstances(documentText);
  if (!read.ok) {
    return reject("card_instances_unreadable", "initialSetup.cards",
      `现有开局实例读不出来，未登记：${read.diagnostics[0]?.message ?? "未知原因"}`);
  }
  const wanted: string[] = [];
  for (const [index, raw] of Array.from(ids ?? []).entries()) {
    const id = String(raw ?? "").trim();
    if (id === "") {
      return reject("card_id_missing", `cards[${index}].id`,
        `第 ${index + 1} 行是空的：批量登记不接受空行/空 ID`);
    }
    wanted.push(id);
  }
  if (wanted.length === 0) {
    return reject("card_id_missing", "initialSetup.cards",
      "至少写一个实例 ID（一行一个）");
  }
  const drafts: CardInstanceDraft[] = [
    ...read.cards.map((one) => ({ ...one })),
    ...wanted.map((id) => ({ id, definitionId: template, overrides: {} })),
  ];
  return applyCardInstances(documentText, drafts);
}

export function applyCardInstances(
  documentText: string,
  cards: readonly CardInstanceDraft[],
): CardWriteResult {
  const doc = parseDocument(documentText);
  if (doc === null) {
    return reject(documentText, "card_document_invalid", "document",
                  "文档不是可解析的 JSON 对象");
  }
  if (!(CARD_SCHEMA_VERSIONS as readonly string[])
    .includes(schemaVersionOf(doc))) {
    return reject(documentText, "card_version_unsupported", "initialSetup.cards",
      `旧契约不能承载开局卡牌。` + cardVersionCapabilityMessage(schemaVersionOf(doc)));
  }
  const built: Array<Record<string, unknown>> = [];
  const seenIds = new Set<string>();
  // **R221**：写入必须核**引用目标**与**字段声明** ——
  // 原来接受不存在的定义、未声明的字段和悬空引用（C 报的三条）。
  const declared = readCardAttributes(documentText);
  const attributesByDefinition = new Map(
    declared.attributes.map((one) => [one.definitionId, one.fields]));
  const definitionIds = new Set<string>();
  for (const one of Array.isArray(doc.definitions) ? doc.definitions : []) {
    if (isRecord(one) && typeof one.id === "string" && one.id !== "") {
      definitionIds.add(one.id);
    }
  }
  // **R333 第 4 条**：实例 id 与 `initialSetup.materials` 的**物料实例**也不能重名。
  // `applyMaterialInstances` 早就双向核过（物料侧挡"与牌重名"），
  // 但卡牌侧没有同向判据 —— 于是批量登记能造出 `boardA` 这种把地图实例
  // 顶掉的 id（细则把"物料 boardA 冲突"列进整批拒绝的判据）。
  const materialInstanceIds = new Set<string>();
  if (isRecord(doc.initialSetup)) {
    const materials = (doc.initialSetup as Record<string, unknown>).materials;
    for (const one of Array.isArray(materials) ? materials : []) {
      if (isRecord(one) && typeof one.id === "string" && one.id !== "") {
        materialInstanceIds.add(one.id);
      }
    }
  }
  for (const [index, one] of cards.entries()) {
    const id = one.id.trim();
    const definitionId = one.definitionId.trim();
    if (id === "") {
      return reject(documentText, "card_id_missing",
                    `cards[${index}].id`, "卡牌实例 id 必填");
    }
    // **PLAN 314 第 2 条 / CARDOWNER**：实例 ID **不能占用定义 ID**。
    //
    // 这里原来只有 `seenIds`（防列表内部重复），**没和 `definitions` 的 ID 比** ——
    // 于是作者能新建 `id: "playingCard"` 的实例，与模板同名；
    // 之后"读 `playingCard`"到底是模板还是那张牌就分不清
    // （C225 第 1 条：「实例与定义不能同名」）。
    //
    // 判据收在**这一处**：`applyCardInstances` 是页面新增与
    // `applyCardInstancePatch` 最终都会经过的整体写入点；
    // `definitionIds` 用的是函数里**原有的那个**集合，不另建一份。
    if (definitionIds.has(id)) {
      return reject(documentText, "card_id_occupies_definition",
                    `cards[${index}].id`,
        `实例 id ${id} 与定义同名（定义 ${id} 已存在，实例不能占用定义 id）`);
    }
    if (materialInstanceIds.has(id)) {
      return reject(documentText, "card_id_occupies_material",
                    `cards[${index}].id`,
        `实例 id ${id} 与物料实例同名（initialSetup.materials 里已有 ${id}）；`
        + "实例 id 不能跨牌与物料重复");
    }
    if (definitionId === "") {
      return reject(documentText, "card_definition_missing",
                    `cards[${index}].definitionId`, "definitionId 必填");
    }
    if (!definitionIds.has(definitionId)) {
      // **悬空引用**：指向一个不存在的定义
      return reject(documentText, "card_definition_not_found",
                    `cards[${index}].definitionId`,
                    `引用的定义 ${definitionId} 不存在（悬空引用）`);
    }
    // **PLAN 315 第 1 条 / CARDTEMPLATE**：按 `definitions` 的**实际匹配条目**
    // 核这个 `definitionId` 是不是**唯一且合法**的卡牌模板。
    //
    // 原来只用 `attributesByDefinition.get(definitionId)`（`readCardAttributes`
    // 的投影、以 **id 做 Map 键**），于是：
    // ① **同名多定义**时 Map 只留后一个 —— `third → playingCard` 照样通过，
    //    **不报"不唯一"**；
    // ② `readCardAttributes` 里 `kind` 出现 0 次 —— 它按 `body.cardAttributes`
    //    有就收录，于是 `table`（region）上放了 `cardAttributes.rank` 之后，
    //    `third → table` **被当成合法模板**。
    //
    // 这里收成**一处解析**（新增与 `applyCardInstancePatch` 的更新都经过它）：
    // 唯一 / kind 是 material / 有声明字段，三件事一次核完。
    const matched = (Array.isArray(doc.definitions) ? doc.definitions : [])
      .filter((one) => isRecord(one) && one.id === definitionId);
    if (matched.length !== 1) {
      return reject(documentText,
        matched.length === 0 ? "card_definition_not_found"
                             : "card_definition_ambiguous",
        `cards[${index}].definitionId`,
        matched.length === 0
          ? `引用的定义 ${definitionId} 不存在（悬空引用）`
          : `模板 ${definitionId} 在 definitions 里出现 ${matched.length} 次，`
            + `不能任选一个作为卡牌模板（cards[${index}].definitionId）`);
    }
    const matchedKind = String(
      (matched[0] as Record<string, unknown>).kind ?? "");
    if (matchedKind !== "material") {
      return reject(documentText, "card_template_not_material",
                    `cards[${index}].definitionId`,
        `模板 ${definitionId} 是 ${matchedKind || "未声明 kind"}，不是 material ——`
        + `卡牌实例只能引用物料模板（cards[${index}].definitionId）`);
    }
    const declaredFields = attributesByDefinition.get(definitionId);
    if (declaredFields === undefined) {
      return reject(documentText, "card_definition_has_no_attributes",
                    `cards[${index}].definitionId`,
                    `定义 ${definitionId} 没有声明任何卡牌属性，`
                    + "不能给它建实例或写覆盖值");
    }
    if (seenIds.has(id)) {
      return reject(documentText, "card_id_duplicated",
                    `cards[${index}].id`, `卡牌实例 id ${id} 重复`);
    }
    seenIds.add(id);
    const declaredByName = new Map(declaredFields.map((two) => [two.name, two]));
    const declaredNames = new Set(declaredByName.keys());
    const values: Record<string, unknown> = {};
    for (const [name, raw] of Object.entries(one.overrides)) {
      if (raw === "") continue;                  // **空 = 不覆盖**（用默认值）
      if (!declaredNames.has(name)) {
        // **未声明字段**
        return reject(documentText, "card_field_not_declared",
                      `cards[${index}].values.${name}`,
                      `定义 ${definitionId} 没有声明属性 ${name}，`
                      + "不能给它写覆盖值");
      }
      const written = writeOverrideValue(
        declaredByName.get(name), raw, name,
        `cards[${index}].values.${name}`);
      if (!written.ok) {
        // **PLAN 326 第 3 条**：引用类字段的拒绝要**同时写实例 id、字段名与 refKind**
        //（形状拒绝发生在 `writeOverrideValue`，它看不到实例 id）。
        const decl = declaredByName.get(name)?.declaration;
        const isRefField = decl !== undefined
          && (String(decl.type ?? "") === "ref"
              || (String(decl.type ?? "") === "bounded_set"
                  && String(decl.itemType ?? "") === "ref"));
        if (isRefField) {
          const refKind = String(decl.refKind ?? "");
          return reject(documentText, written.code, written.path,
            `卡牌实例 ${id} 的字段 ${name}（${refKind || "引用"}）：${written.reason}`);
        }
        // **R333 第 3 条**：非引用字段的拒绝也要**点名实例与字段** ——
        // 原来直接返回 `written.reason`，枚举覆盖写成 `green` 时只报"字段 mode"，
        // 作者不知道是哪张牌（C330 记的低优先跟随项）。`code`/`path`/原文都不变，
        // 只把消息包一层，不改任何校验语义。
        return reject(documentText, written.code, written.path,
          `卡牌实例 ${id} 的字段 ${name}：${written.reason}`);
      }
      // **PLAN 326 第 3 条**：形状过了还要核**归属与存在性** ——
      // UI 的候选可以被绕过，模型必须自己拒绝错属/不存在/错误形状的引用，
      // 并且原样留回原文（不改成默认值或空集）。
      const field = declaredByName.get(name);
      const declaration = field?.declaration;
      if (declaration !== undefined) {
        const declType = String(declaration.type ?? "integer");
        const refKind = String(declaration.refKind ?? "");
        if (declType === "bounded_set"
            && String(declaration.itemType ?? "") === "ref") {
          for (const member of written.value as readonly unknown[]) {
            const problem = cardSetReferenceProblem(documentText, refKind, member);
            if (problem !== "") {
              return reject(documentText, "card_value_invalid",
                `cards[${index}].values.${name}`,
                `卡牌实例 ${id} 的字段 ${name}（${refKind || "引用"} 集合）`
                + `成员不合法：${problem}`);
            }
          }
        } else if (declType === "ref") {
          // **R338 第 1 条**：合法的"空覆盖"（`nullable` 单值位置写 `null`）
          // **没有目标可查**，不能拿它去跑 `cardSetReferenceProblem`
          //（那会把 `null` 判成"形状不是 {mapId, locationId}"）。
          const problem = written.value === null ? ""
            : cardSetReferenceProblem(documentText, refKind, written.value);
          if (problem !== "") {
            return reject(documentText, "card_value_invalid",
              `cards[${index}].values.${name}`,
              `卡牌实例 ${id} 的字段 ${name}（${refKind || "引用"}）`
              + `不合法：${problem}`);
          }
        }
      }
      values[name] = written.value;
    }
    const entry: Record<string, unknown> = { id, definitionId };
    // **没有覆盖就省略 values**（不是写空对象）
    if (Object.keys(values).length > 0) entry.values = values;
    built.push(entry);
  }
  const setup = isRecord(doc.initialSetup) ? { ...doc.initialSetup } : {};
  if (built.length === 0) delete setup.cards;
  else setup.cards = built;
  const next: Record<string, unknown> = { ...doc };
  if (Object.keys(setup).length === 0) delete next.initialSetup;
  else next.initialSetup = setup;

  // **R223**：移除一个**仍被判定图读取**的实例会造出悬空引用 —— 先查再写。
  const keptIds = new Set(built.map((one) => String(one.id)));
  const removedIds = readCardInstances(documentText).cards
    .map((one) => one.id)
    .filter((id) => !keptIds.has(id));
  if (removedIds.length > 0) {
    const refs = collectCardReferences(documentText);
    for (const id of removedIds) {
      // **R224**：**单独的摆放引用也要拦删除**（C 原文："仅摆放引用还拦不住删除"）
      if (refs.placements.has(id)) {
        // **PLAN 313 第 3 条**：`filter` 而不是 `find` —— 消息里要报"共几处"，
        // 就得知道全部；`find` 只给第一个。
        const places = refs.placementPairs.filter(([member]) => member === id);
        const pair = places[0];
        return reject(documentText, "card_instance_in_use",
          `initialSetup.cards.${id}`,
          `实例 ${id} 仍被摆放引用（placements.member=${id}`
          + (pair === undefined ? "" : `，field=${pair[1]}`)
          + `），不能移除；先改掉摆放`
          + (places.length > 1 ? `（共 ${places.length} 处）` : ""));
      }
      if (refs.readInstances.has(id)) {
        const reads = refs.readPairs.filter(([from]) => from === id);
        const pair = reads[0];
        return reject(documentText, "card_instance_in_use",
          `initialSetup.cards.${id}`,
          `实例 ${id} 仍被判定图读取（readFrom=${id}`
          + (pair === undefined ? "" : `，readField=${pair[1]}`)
          + `），不能移除；先改掉引用`
          + (reads.length > 1 ? `（共 ${reads.length} 处）` : ""));
      }
    }
  }
  return { ok: true, documentText: JSON.stringify(next, null, 2),
           diagnostics: [] };
}

/** 一条开局**摆放**：把某张牌放到某个区域。 */
/** 一个形态转换：`from`/`to` 是 formId，`set` 写这次转换要落的字段值。 */
export interface CardFormTransitionDraft {
  from: string;
  to: string;
  set?: Record<string, CardFieldValue>;
}

/** 一个物料定义的形态规则（对应契约 `$defs.CardFormRules`）。 */
export interface CardFormRulesDraft {
  initial: string;
  transitions: CardFormTransitionDraft[];
}

export interface CardFormRulesRead {
  ok: boolean;
  rules: Array<{ definitionId: string; rules: CardFormRulesDraft }>;
  diagnostics: CardDiagnostic[];
}

/** 读各物料定义上的 `body.cardForms`；**省略是合法的**（旧工程没有形态）。 */
export function readCardForms(documentText: string): CardFormRulesRead {
  const doc = parseDocument(documentText);
  if (doc === null) {
    return {
      ok: false, rules: [],
      diagnostics: [{ code: "card_document_invalid", path: "document",
                      message: "文档不是可解析的 JSON 对象" }],
    };
  }
  const diagnostics: CardDiagnostic[] = [];
  const out: Array<{ definitionId: string; rules: CardFormRulesDraft }> = [];
  for (const one of Array.isArray(doc.definitions) ? doc.definitions : []) {
    if (!isRecord(one)) continue;
    const body = isRecord(one.body) ? one.body : null;
    const raw = body !== null ? body.cardForms : undefined;
    if (raw === undefined) continue;
    const definitionId = typeof one.id === "string" ? one.id : "";
    const path = `definitions[${definitionId}].body.cardForms`;
    if (!isRecord(raw)) {
      diagnostics.push({ code: "card_forms_not_object", path,
                         message: "cardForms 必须是对象" });
      continue;
    }
    const initial = typeof raw.initial === "string" ? raw.initial : "";
    if (initial === "") {
      diagnostics.push({ code: "card_forms_initial_missing",
                         path: `${path}.initial`,
                         message: "cardForms 缺少 initial 形态" });
    }
    const transitions: CardFormTransitionDraft[] = [];
    for (const [index, item] of
         (Array.isArray(raw.transitions) ? raw.transitions : []).entries()) {
      if (!isRecord(item)) {
        diagnostics.push({ code: "card_form_transition_invalid",
                           path: `${path}.transitions[${index}]`,
                           message: "转换必须是对象" });
        continue;
      }
      const from = typeof item.from === "string" ? item.from : "";
      const to = typeof item.to === "string" ? item.to : "";
      if (from === "" || to === "") {
        diagnostics.push({ code: "card_form_transition_missing_ends",
                           path: `${path}.transitions[${index}]`,
                           message: "转换缺少 from/to" });
        continue;
      }
      const draft: CardFormTransitionDraft = { from, to };
      if (isRecord(item.set)) {
        draft.set = { ...(item.set as Record<string, CardFieldValue>) };
      }
      transitions.push(draft);
    }
    out.push({ definitionId, rules: { initial, transitions } });
  }
  return { ok: diagnostics.length === 0, rules: out, diagnostics };
}

/**
 * 写一个定义的 `body.cardForms`。
 *
 * 规则按契约 `$defs.CardFormRules` 与 R267-1：
 * - `initial`/`from`/`to` 必须是**本定义 `body.appearance.forms[].formId`**；
 * - 按 **(from, to)** 判重，**同一起点可去不同目标**；
 * - `set` 的字段必须已声明，且该字段 `writes["T.FORM"]` 含 `set`；
 * - 传 `null` 表示**删除**该定义的 `cardForms`（回到"无形态"）。
 */
export function applyCardForms(
  documentText: string,
  definitionId: string,
  rules: CardFormRulesDraft | null,
): CardWriteResult {
  const doc = parseDocument(documentText);
  if (doc === null) {
    return reject(documentText, "card_document_invalid", "document",
                  "文档不是可解析的 JSON 对象");
  }
  const base = `definitions[${definitionId}].body.cardForms`;
  const definitions = Array.isArray(doc.definitions) ? doc.definitions : [];
  const index = definitions.findIndex(
    (one) => isRecord(one) && one.id === definitionId);
  if (index < 0) {
    return reject(documentText, "card_definition_missing", base,
                  `找不到定义 ${definitionId}`);
  }
  const definition = definitions[index] as Record<string, unknown>;
  const body = isRecord(definition.body) ? definition.body : null;
  if (body === null) {
    return reject(documentText, "card_definition_missing", base,
                  `定义 ${definitionId} 没有 body`);
  }
  const nextBody = { ...body };
  if (rules === null) {
    delete nextBody.cardForms;
    const next = { ...definition, body: nextBody };
    const nextDefinitions = definitions.slice();
    nextDefinitions[index] = next;
    return {
      ok: true,
      documentText: JSON.stringify(
        { ...doc, definitions: nextDefinitions }, null, 2),
      diagnostics: [],
    };
  }
  const formIds = new Set<string>();
  const appearance = isRecord(body.appearance) ? body.appearance : null;
  for (const one of (appearance !== null && Array.isArray(appearance.forms)
    ? appearance.forms : [])) {
    if (isRecord(one) && typeof one.formId === "string" && one.formId !== "") {
      formIds.add(one.formId);
    }
  }
  if (formIds.size === 0) {
    return reject(documentText, "card_forms_no_appearance", base,
                  "该定义还没有 appearance.forms，先配置形态再写转换");
  }
  const initial = rules.initial.trim();
  if (initial === "") {
    return reject(documentText, "card_forms_initial_missing",
                  `${base}.initial`, "initial 形态必填");
  }
  if (!formIds.has(initial)) {
    return reject(documentText, "card_forms_initial_unknown",
                  `${base}.initial`,
                  `初始形态 ${initial} 不在 appearance.forms 里`);
  }
  const attributes = isRecord(body.cardAttributes) ? body.cardAttributes : {};
  const seen = new Set<string>();
  const transitions: Array<Record<string, unknown>> = [];
  for (const [i, one] of rules.transitions.entries()) {
    const here = `${base}.transitions[${i}]`;
    const from = one.from.trim();
    const to = one.to.trim();
    for (const [label, value] of [["from", from], ["to", to]] as const) {
      if (!formIds.has(value)) {
        return reject(documentText, "card_form_transition_unknown_form",
                      `${here}.${label}`,
                      `${label}=${value} 不在 appearance.forms 里`);
      }
    }
    const key = `${from}\u0000${to}`;
    if (seen.has(key)) {
      return reject(documentText, "card_form_transition_duplicated", here,
                    `转换 ${from}→${to} 重复`);
    }
    seen.add(key);
    const item: Record<string, unknown> = { from, to };
    if (one.set !== undefined) {
      const writes: Record<string, unknown> = {};
      for (const [fieldName, value] of Object.entries(one.set)) {
        const decl = attributes[fieldName];
        if (!isRecord(decl)) {
          return reject(documentText, "card_form_set_undeclared_field",
                        `${here}.set.${fieldName}`,
                        `字段 ${fieldName} 未在 cardAttributes 里声明`);
        }
        const allowed = isRecord(decl.writes) ? decl.writes["T.FORM"] : undefined;
        if (!Array.isArray(allowed) || !allowed.includes("set")) {
          return reject(documentText, "card_form_set_not_granted",
                        `${here}.set.${fieldName}`,
                        `字段 ${fieldName} 未授权 T.FORM 的 set`);
        }
        writes[fieldName] = value;
      }
      if (Object.keys(writes).length > 0) item.set = writes;
    }
    transitions.push(item);
  }
  nextBody.cardForms = { initial, transitions };
  const nextDefinition = { ...definition, body: nextBody };
  const nextDefinitions = definitions.slice();
  nextDefinitions[index] = nextDefinition;
  return {
    ok: true,
    documentText: JSON.stringify(
      { ...doc, definitions: nextDefinitions }, null, 2),
    diagnostics: [],
  };
}

export interface CardPlacementDraft {
  /** 卡牌实例 id（`initialSetup.cards[].id`）。 */
  member: string;
  /** 目标区域定义 id。 */
  region: string;
}

export interface CardPlacementRead {
  ok: boolean;
  placements: CardPlacementDraft[];
  diagnostics: readonly CardDiagnostic[];
}

/** 读出开局摆放（`initialSetup.placements`）。 */
export function readCardPlacements(documentText: string): CardPlacementRead {
  const doc = parseDocument(documentText);
  if (doc === null) {
    return {
      ok: false, placements: [],
      diagnostics: [{ code: "card_document_invalid", path: "document",
                      message: "文档不是可解析的 JSON 对象" }],
    };
  }
  const diagnostics: CardDiagnostic[] = [];
  const setup = isRecord(doc.initialSetup) ? doc.initialSetup : null;
  const raw = setup !== null ? setup.placements : undefined;
  if (raw === undefined) return { ok: true, placements: [], diagnostics: [] };
  if (!Array.isArray(raw)) {
    return {
      ok: false, placements: [],
      diagnostics: [{ code: "placements_not_array",
                      path: "initialSetup.placements",
                      message: "initialSetup.placements 必须是数组" }],
    };
  }
  const placements: CardPlacementDraft[] = [];
  raw.forEach((one, index) => {
    if (!isRecord(one)) {
      diagnostics.push({
        code: "placement_not_object",
        path: `initialSetup.placements[${index}]`,
        message: "每条摆放必须是对象",
      });
      return;
    }
    const member = typeof one.member === "string" ? one.member : "";
    const region = typeof one.region === "string" ? one.region : "";
    if (member === "") {
      diagnostics.push({
        code: "placement_member_missing",
        path: `initialSetup.placements[${index}].member`,
        message: "member 必填",
      });
      return;
    }
    if (region === "") {
      diagnostics.push({
        code: "placement_region_missing",
        path: `initialSetup.placements[${index}].region`,
        message: "region 必填",
      });
      return;
    }
    placements.push({ member, region });
  });
  return { ok: diagnostics.length === 0, placements, diagnostics };
}

/**
 * 写入开局摆放（**整体替换** `initialSetup.placements`）。
 *
 * 纪律（R224/89）：
 * - `member` 必须是**已存在的卡牌实例**（悬空引用要拒）；
 * - `region` 必须是**已存在的 region 定义**；
 * - 同一张牌**不能重复摆放**；
 * - 失败**保原文**。
 */
export function applyCardPlacements(
  documentText: string,
  placements: readonly CardPlacementDraft[],
): CardWriteResult {
  const doc = parseDocument(documentText);
  if (doc === null) {
    return reject(documentText, "card_document_invalid", "document",
                  "文档不是可解析的 JSON 对象");
  }
  if (!(CARD_SCHEMA_VERSIONS as readonly string[])
    .includes(schemaVersionOf(doc))) {
    return reject(documentText, "card_version_unsupported",
                  "initialSetup.placements",
      `旧契约不能承载开局摆放。` + cardVersionCapabilityMessage(schemaVersionOf(doc)));
  }
  const cardIds = new Set(readCardInstances(documentText).cards.map(
    (one) => one.id));
  const regionIds = new Set<string>();
  for (const one of Array.isArray(doc.definitions) ? doc.definitions : []) {
    if (isRecord(one) && one.kind === "region"
      && typeof one.id === "string" && one.id !== "") {
      regionIds.add(one.id);
    }
  }
  const built: Array<Record<string, unknown>> = [];
  const seen = new Set<string>();
  for (const [index, one] of placements.entries()) {
    const member = one.member.trim();
    const region = one.region.trim();
    if (member === "") {
      return reject(documentText, "placement_member_missing",
                    `placements[${index}].member`, "member 必填");
    }
    if (region === "") {
      return reject(documentText, "placement_region_missing",
                    `placements[${index}].region`, "region 必填");
    }
    if (!cardIds.has(member)) {
      return reject(documentText, "placement_member_not_found",
                    `placements[${index}].member`,
                    `摆放引用的卡牌实例 ${member} 不存在（悬空引用）`);
    }
    if (!regionIds.has(region)) {
      return reject(documentText, "placement_region_not_found",
                    `placements[${index}].region`,
                    `摆放的目标区域 ${region} 不存在`);
    }
    if (seen.has(member)) {
      return reject(documentText, "placement_duplicated",
                    `placements[${index}].member`,
                    `卡牌 ${member} 重复摆放`);
    }
    seen.add(member);
    built.push({ member, region });
  }
  const setup = isRecord(doc.initialSetup) ? { ...doc.initialSetup } : {};
  if (built.length === 0) delete setup.placements;
  else setup.placements = built;
  const next: Record<string, unknown> = { ...doc };
  if (Object.keys(setup).length === 0) delete next.initialSetup;
  else next.initialSetup = setup;
  return { ok: true, documentText: JSON.stringify(next, null, 2),
           diagnostics: [] };
}

/** 比点作者配置：两个实例 + 一个字段 + 出口目标。 */
export interface CardCompareDraft {
  /** 查询 id（会成为 `queries[].id`）。 */
  queryId: string;
  /** 左侧卡牌实例 id。 */
  leftId: string;
  /** 右侧卡牌实例 id。 */
  rightId: string;
  /** 比较的字段名（两侧同一字段）。 */
  field: string;
  /** 出口所属流程。 */
  flowId: string;
  /** 出口所属状态。 */
  stateId: string;
  /** 左大于右时跳到哪个状态。 */
  trueTarget: string;
  /**
   * 左**不大于**右（含平局）时跳到哪个状态。
   *
   * **可选**：不给就只生成"为真时跳出"这一条出口 —— 与 521 的行为一致。
   * 给了就再生成一条 `isElse` 出口，于是**平局也有明确去处**（C 227 提到的那条）。
   */
  falseTarget?: string;
}

/**
 * **作者入口的数据层**：按「两个实例 + 字段」生成一张比点判定图并写进 `queries`。
 *
 * 生成的图与内核既有约定一致（这点是关键 —— 510/519 已验证
 * `evaluate_exits` 与 `advance_by_config` 能跑它）：
 * - 两个 `read` 节点（`readFrom` = **实例 id**，`readField` = 字段名）；
 * - 一个 `gt` 工具节点；
 * - **一条出口**属于给定 `flow`/`state`，条件为 `gt`，目标为 `trueTarget`。
 *
 * 校验：两侧实例必须**已存在**、字段必须**已在该定义声明**、出口流程/状态必须存在、
 * `queryId` 不能与既有查询重名。失败**保原文**。
 */
export function applyCardCompare(
  documentText: string,
  draft: CardCompareDraft,
): CardWriteResult {
  const doc = parseDocument(documentText);
  if (doc === null) {
    return reject(documentText, "card_document_invalid", "document",
                  "文档不是可解析的 JSON 对象");
  }
  if (!(CARD_SCHEMA_VERSIONS as readonly string[])
    .includes(schemaVersionOf(doc))) {
    return reject(documentText, "card_version_unsupported", "queries",
      `旧契约不能承载比点查询。` + cardVersionCapabilityMessage(schemaVersionOf(doc)));
  }
  const queryId = draft.queryId.trim();
  if (queryId === "") {
    return reject(documentText, "card_compare_id_missing", "queries",
                  "比点查询的 id 必填");
  }
  const instances = readCardInstances(documentText);
  const byId = new Map(instances.cards.map((one) => [one.id, one]));
  for (const [side, id] of [["left", draft.leftId],
                            ["right", draft.rightId]] as const) {
    if (!byId.has(id)) {
      return reject(documentText, "card_compare_instance_not_found",
                    `queries.${queryId}.${side}`,
                    `${side} 侧引用的实例 ${id} 不存在（悬空引用）`);
    }
  }
  if (draft.leftId === draft.rightId) {
    return reject(documentText, "card_compare_same_instance",
                  `queries.${queryId}.right`,
                  "两侧不能是同一个实例");
  }
  const field = draft.field.trim();
  if (field === "") {
    return reject(documentText, "card_compare_field_missing",
                  `queries.${queryId}.field`, "比较字段必填");
  }
  // 字段必须**在两侧定义里都声明**（比点是同字段比较）
  for (const [side, id] of [["left", draft.leftId],
                            ["right", draft.rightId]] as const) {
    const one = byId.get(id);
    if (one === undefined) continue;
    const attrs = readDefinitionAttributes(documentText, one.definitionId);
    if (!attrs.fields.some((decl) => decl.name === field)) {
      return reject(documentText, "card_compare_field_not_declared",
                    `queries.${queryId}.${side}.field`,
        `${side} 侧实例 ${id} 的定义 ${one.definitionId} 没有声明字段 ${field}`);
    }
  }
  // 流程与状态必须存在
  const flows = Array.isArray(doc.flows) ? doc.flows : [];
  const flow = flows.find((one) => isRecord(one) && one.id === draft.flowId);
  if (flow === undefined || !isRecord(flow)) {
    return reject(documentText, "card_compare_flow_not_found",
                  `queries.${queryId}.flow`,
                  `形式引用的流程 ${draft.flowId} 不存在`);
  }
  const states = Array.isArray(flow.states) ? flow.states : [];
  if (!states.includes(draft.stateId)) {
    return reject(documentText, "card_compare_state_not_found",
                  `queries.${queryId}.state`,
                  `流程 ${draft.flowId} 没有状态 ${draft.stateId}`);
  }
  if (!states.includes(draft.trueTarget)) {
    return reject(documentText, "card_compare_target_not_found",
                  `queries.${queryId}.target`,
                  `流程 ${draft.flowId} 没有目标状态 ${draft.trueTarget}`);
  }
  // **`falseTarget` 可选**：给了就必须是真实状态。
  // **R228**：**不再限制它与 `trueTarget` 相同** —— C 明确说「两个出口可指向同一个
  // 合法状态」，那条"同目标"限制是**快捷表单自己引入的**，契约里没有。
  const falseTarget = (draft.falseTarget ?? "").trim();
  if (falseTarget !== "" && !states.includes(falseTarget)) {
    return reject(documentText, "card_compare_else_target_not_found",
                  `queries.${queryId}.elseTarget`,
                  `流程 ${draft.flowId} 没有目标状态 ${falseTarget}`);
  }
  // 查询 id 不能与既有查询重名
  const queries = Array.isArray(doc.queries) ? [...doc.queries] : [];
  if (queries.some((one) => isRecord(one) && one.id === queryId)) {
    return reject(documentText, "card_compare_id_duplicated",
                  `queries.${queryId}`,
                  `查询 id ${queryId} 已存在`);
  }
  queries.push({
    id: queryId,
    expression: {
      basis: "committed_state",
      nodes: [
        { id: `${queryId}_l`, kind: "read", type: { type: "integer" },
          readFrom: draft.leftId, readField: field },
        { id: `${queryId}_r`, kind: "read", type: { type: "integer" },
          readFrom: draft.rightId, readField: field },
        { id: `${queryId}_gt`, kind: "tool", type: { type: "bool" },
          tool: "gt",
          args: [{ param: "a", from: `${queryId}_l` },
                 { param: "b", from: `${queryId}_r` }] },
      ],
      exits: exitsFor(queryId, draft),
    },
  });
  const next: Record<string, unknown> = { ...doc, queries };
  return { ok: true, documentText: JSON.stringify(next, null, 2),
           diagnostics: [] };
}

/** 生成出口列表：`trueTarget` 必给；`falseTarget` 给了就再加一条 `isElse`。 */
function exitsFor(
  queryId: string,
  draft: CardCompareDraft,
): Array<Record<string, unknown>> {
  const out: Array<Record<string, unknown>> = [{
    id: `${queryId}_true`,
    flow: draft.flowId,
    state: draft.stateId,
    condition: `${queryId}_gt`,
    target: draft.trueTarget,
  }];
  const elseTarget = (draft.falseTarget ?? "").trim();
  if (elseTarget !== "") {
    // **平局与"左小"都走这条**：`isElse` 出口在内核里是"其余情形"。
    // **`condition` 仍必填** —— 契约要求每个出口都有条件节点，
    // 不给会被编译期拒（「exit … condition node not found」）。
    // 指向同一个 `gt` 节点；"是否走这条"由 `isElse` 语义决定。
    out.push({
      id: `${queryId}_else`,
      flow: draft.flowId,
      state: draft.stateId,
      isElse: true,
      condition: `${queryId}_gt`,
      target: elseTarget,
    });
  }
  return out;
}

/** 读出所有比点查询（只认"两 read + 一个 gt + 一条出口"这一形态）。 */
export function readCardCompares(documentText: string): Array<{
  queryId: string; leftId: string; rightId: string; field: string;
  flowId: string; stateId: string; trueTarget: string; elseTarget: string;
}> {
  const doc = parseDocument(documentText);
  if (doc === null) return [];
  const out: Array<{ queryId: string; leftId: string; rightId: string;
                     field: string; flowId: string; stateId: string;
                     trueTarget: string; elseTarget: string }> = [];
  for (const one of Array.isArray(doc.queries) ? doc.queries : []) {
    if (!isRecord(one) || typeof one.id !== "string") continue;
    const expression = one.expression;
    if (!isRecord(expression)) continue;
    const nodes = Array.isArray(expression.nodes) ? expression.nodes : [];
    const exits = Array.isArray(expression.exits) ? expression.exits : [];
    // **R229**：C 要求「一条**普通**出口 + **最多一条同 flow/state 的其余出口**」。
    // 两条普通出口 = 三向比较，**交通用图编辑器**。
    // **基准必须是 `committed_state`**：别的基准（locked_input/history/plan_state）
    // 的读取来源不是本局已提交值，不能还原成"比两张牌的字段"。
    if (String(expression.basis ?? "") !== "committed_state") continue;
    if (exits.length < 1 || exits.length > 2) continue;
    const normalExits = exits.filter(
      (one) => isRecord(one) && one.isElse !== true);
    if (normalExits.length !== 1) continue;
    const exit = normalExits[0];
    if (!isRecord(exit)) continue;
    const elseExit = exits.find(
      (one) => isRecord(one) && one.isElse === true);
    // 其余出口必须属**同一个 flow/state**，否则不是"这条比较的其余"
    if (elseExit !== undefined && isRecord(elseExit)) {
      if (String(elseExit.flow ?? "") !== String(exit.flow ?? "")
        || String(elseExit.state ?? "") !== String(exit.state ?? "")) continue;
    }

    // **R228**：C 要求「**先沿普通出口的 `condition` 找 gt**，再按执行器的**参数绑定**
    // 找到两个 `read`」。原来我是"从 nodes 里挑唯一一个 gt" —— 图上若有多个 gt，
    // 挑错就会把无关的比较当成这条出口的依据。
    const byNodeId = new Map<string, Record<string, unknown>>();
    for (const node of nodes) {
      const one = node;
      if (isRecord(one) && typeof one.id === "string") byNodeId.set(one.id, one);
    }
    const conditionId = typeof exit.condition === "string" ? exit.condition : "";
    const gt = conditionId === "" ? undefined : byNodeId.get(conditionId);
    if (gt === undefined || gt.kind !== "tool" || gt.tool !== "gt") continue;

    // 参数绑定：**优先按参数名**（`a`=左、`b`=右）；没有名字就按**位置**取前两个。
    const args = Array.isArray(gt.args) ? gt.args : [];
    const pick = (param: string, index: number): string => {
      const named = args.find((one) => isRecord(one) && one.param === param);
      if (isRecord(named) && typeof named.from === "string") return named.from;
      const positional = args[index];
      return isRecord(positional) && typeof positional.from === "string"
        ? positional.from : "";
    };
    const leftNodeId = pick("a", 0);
    const rightNodeId = pick("b", 1);
    const leftNode = leftNodeId === "" ? undefined : byNodeId.get(leftNodeId);
    const rightNode = rightNodeId === "" ? undefined : byNodeId.get(rightNodeId);
    // 解析不出两侧读取 → **这一条不算比点**，交给通用图编辑器（C 明确要求）
    if (leftNode === undefined || rightNode === undefined) continue;
    if (leftNode.kind !== "read" || rightNode.kind !== "read") continue;
    // **R229**：两侧必须读**同一个字段**。不同字段比较（如 left.rank > right.suit）
    // 还原不成"比点"，C 要求交给通用图编辑器。
    const leftField = String(leftNode.readField ?? "");
    const rightField = String(rightNode.readField ?? "");
    if (leftField === "" || leftField !== rightField) continue;
    // 两侧必须是**合法卡牌实例**（`readFrom` 在 initialSetup.cards 里）
    const instanceIds = new Set(
      (parseDocument(documentText) === null
        ? []
        : (readCardInstances(documentText).cards.map((one) => one.id))));
    if (!instanceIds.has(String(leftNode.readFrom ?? ""))
      || !instanceIds.has(String(rightNode.readFrom ?? ""))) continue;
    // 两侧的**类型声明必须都是 integer** —— 比点的前提是整数比较
    const bothInteger = [leftNode, rightNode].every((node) => {
      const decl = isRecord(node.type) ? node.type : null;
      return decl !== null && decl.type === "integer";
    });
    if (!bothInteger) continue;
    out.push({
      queryId: one.id,
      leftId: String(leftNode.readFrom ?? ""),
      rightId: String(rightNode.readFrom ?? ""),
      field: leftField,
      flowId: String(exit.flow ?? ""),
      stateId: String(exit.state ?? ""),
      trueTarget: String(exit.target ?? ""),
      elseTarget: isRecord(elseExit) ? String(elseExit.target ?? "") : "",
    });
  }
  return out;
}

/** 就地**更新**一个已有实例的覆盖（不新增、不动别的实例）。 */
export interface CardInstancePatch {
  /** 要改的实例 id（必须已存在）。 */
  id: string;
  /** 字段名 → 新值。**省略 = 保留原覆盖**，**空串 = 清掉该字段的覆盖**（回落到定义默认值）。 */
  overrides: Record<string, CardOverrideValue>;
  /** `replace`（默认）只改给出的字段；`overwrite` 把这批字段**整体替换**。 */
  mode?: "replace" | "overwrite";
}

/**
 * **R231/PLAN 89 第 4 条**：按**已选实例 id** 就地更新覆盖。
 *
 * C 的要求是「按已选实例 ID **局部更新**覆盖，**清单个字段后恢复默认**」：
 * - `mode: "replace"`（默认）：只动 `overrides` 里给出的字段，
 *   **其它字段原样保留**；某字段给**空串** = 删掉它的覆盖 → 回落到定义默认值。
 * - `mode: "overwrite"`：把这批字段整体替换（清掉未列出的覆盖）。
 *
 * 找不到该实例 → 拒绝并保原文（不静默新增）。
 */
export function applyCardInstancePatch(
  documentText: string,
  patch: CardInstancePatch,
): CardWriteResult {
  const doc = parseDocument(documentText);
  if (doc === null) {
    return reject(documentText, "card_document_invalid", "document",
                  "文档不是可解析的 JSON 对象");
  }
  if (!(CARD_SCHEMA_VERSIONS as readonly string[])
    .includes(schemaVersionOf(doc))) {
    return reject(documentText, "card_version_unsupported",
                  "initialSetup.cards",
      `旧契约不能承载卡牌实例。` + cardVersionCapabilityMessage(schemaVersionOf(doc)));
  }
  const current = readCardInstances(documentText);
  const target = current.cards.find((one) => one.id === patch.id);
  if (target === undefined) {
    return reject(documentText, "card_instance_not_found",
                  `initialSetup.cards.${patch.id}`,
                  `实例 ${patch.id} 不存在（不能就地更新）`);
  }
  const overwrite = patch.mode === "overwrite";
  const nextOverrides: Record<string, CardOverrideValue> = overwrite
    ? {} : { ...target.overrides };
  for (const [field, value] of Object.entries(patch.overrides)) {
    // 省略 = 保留原覆盖；空串 = 清除（回到模板默认）；其余原样写。
    if (typeof value === "string" && value.trim() === "") {
      delete nextOverrides[field];
      continue;
    }
    nextOverrides[field] = value;
  }
  const cards = current.cards.map((one) => one.id === patch.id
    ? { id: one.id, definitionId: one.definitionId,
        overrides: nextOverrides }
    : { id: one.id, definitionId: one.definitionId,
        overrides: { ...one.overrides } });
  return applyCardInstances(documentText, cards);
}

/** **按单牌**修改开局摆放（R235 / CARDREF01）。 */
export interface CardPlacementPatch {
  /** 要摆的卡实例 id（必须是 `initialSetup.cards` 里的）。 */
  instanceId: string;
  /** 目标区域 id；**省略或空串表示"清除这张牌的摆放"**。 */
  regionId?: string;
  /** 朝向（可选；不给就沿用已有的，再不然 `face_up`）。 */
  facing?: string;
}

/**
 * **R235 / CARDREF01**：只改**一张牌**的摆放，**局部更新**原数组。
 *
 * 为什么不能沿用 `applyCardPlacements`：那个是全表函数，页面把
 * `readCardPlacements()` 读出来的列表（**只含 `member`/`region`**）改一改再整份写回 ——
 * 于是**区域里已有的筹码（chip）等非卡条目被抹掉**、**别的牌的朝向也丢了**。
 * C 235 实测：「清空摆放会连筹码及另一张牌一起移除」。
 *
 * 本函数保证：
 * - **其它条目原样保留**（对象身份、顺序、朝向、非卡条目都照原文带着）；
 * - 同一张牌**同区域只留一条**（重复的先删再插）；
 * - **卡模板**（只有定义、没有实例）→ 拒绝；未知实例 / 未知区域 → 拒绝；
 * - 原 `placements` **不是数组**（损坏）→ 拒绝；
 * - 一切拒绝都**保原文**（`documentText` 原样返回）。
 */
export function applyCardPlacement(
  documentText: string,
  patch: CardPlacementPatch,
): CardWriteResult {
  const doc = parseDocument(documentText);
  if (doc === null) {
    return reject(documentText, "card_document_invalid", "document",
                  "文档不是可解析的 JSON 对象");
  }
  if (!(CARD_SCHEMA_VERSIONS as readonly string[])
    .includes(schemaVersionOf(doc))) {
    return reject(documentText, "card_version_unsupported",
                  "initialSetup.placements",
      `旧契约不能承载开局摆放。` + cardVersionCapabilityMessage(schemaVersionOf(doc)));
  }
  const instanceId = String(patch.instanceId ?? "");
  // 必须是**实例**，不是**模板**
  const instances = readCardInstances(documentText);
  if (!instances.cards.some((one) => one.id === instanceId)) {
    const templates = new Set<string>();
    for (const one of Array.isArray(doc.definitions) ? doc.definitions : []) {
      if (isRecord(one) && one.kind === "material"
          && isRecord(one.body) && isRecord(one.body.cardAttributes)) {
        templates.add(String(one.id));
      }
    }
    const why = templates.has(instanceId)
      ? `${instanceId} 是牌模板，能摆的是开局声明的实例`
      : `${instanceId} 不是开局声明的卡实例`;
    return reject(documentText, "card_instance_unknown",
                  "initialSetup.placements", why);
  }
  const regionId = String(patch.regionId ?? "");
  if (regionId !== "") {
    const regionIds = new Set<string>();
    for (const one of Array.isArray(doc.definitions) ? doc.definitions : []) {
      if (isRecord(one) && one.kind === "region") {
        regionIds.add(String(one.id));
      }
    }
    if (!regionIds.has(regionId)) {
      return reject(documentText, "card_region_unknown",
                    "initialSetup.placements",
                    `${regionId} 不是区域定义（已定义：${[...regionIds]}）`);
    }
  }
  const setup = isRecord(doc.initialSetup) ? doc.initialSetup : null;
  const raw = setup !== null ? setup.placements : undefined;
  if (raw !== undefined && !Array.isArray(raw)) {
    return reject(documentText, "placements_not_array",
                  "initialSetup.placements",
                  "原 placements 不是数组，不能安全局部更新");
  }
  // **R240 / 89 第 3 条**：C 报「**`applyCardPlacement` 修改前要核原 placements 的条目；
  // 已有 `null` 时定位到原下标并返回原文**」。
  // 原来这里是 `raw.filter(isRecord)` —— **静默丢掉 `null` 和非对象条目**，
  // 于是作者文件里的坏条目会被悄悄抹掉、还以为只是摆了一张牌。
  // 现在逐个核对：任何非对象条目都**按原下标拒绝**并保留原文。
  if (Array.isArray(raw)) {
    for (let index = 0; index < raw.length; index += 1) {
      if (!isRecord(raw[index])) {
        return reject(documentText, "placement_entry_invalid",
                      `initialSetup.placements[${index}]`,
                      `placements[${index}] 不是对象，不能安全局部更新`);
      }
    }
  }
  const existing: Array<Record<string, unknown>> =
    Array.isArray(raw) ? raw.map((one) => ({ ...(one as Record<string, unknown>) })) : [];
  // **其它条目原样保留**；只把这张牌的条目摘出来
  const kept = existing.filter((one) => String(one.member ?? "") !== instanceId);
  if (regionId !== "") {
    const before = existing.find(
      (one) => String(one.member ?? "") === instanceId);
    const facing = patch.facing !== undefined
      ? String(patch.facing)
      : (before !== undefined && before.facing !== undefined
        ? String(before.facing) : "face_up");
    kept.push({ member: instanceId, region: regionId, facing });
  }
  const next = isRecord(doc.initialSetup)
    ? { ...doc.initialSetup, placements: kept }
    : { placements: kept };
  const updated: Record<string, unknown> = { ...doc, initialSetup: next };
  if (kept.length === 0) delete (updated.initialSetup as Record<string, unknown>)
    .placements;
  return { ok: true,
           documentText: `${JSON.stringify(updated, null, 2)}\n`,
           diagnostics: [] };
}

/** **显式**把文档升到 0.2.5（卡牌用）。只改两个版本字段，**永不降级**。 */
export function enableCardVersion(
  documentText: string,
  options: { explicit?: boolean; baseDocument?: string } = {},
): {
  ok: boolean;
  documentText: string;
  status: "upgraded" | "already_enabled" | "unsupported" | "rejected";
  changed: boolean;
  diagnostics: readonly CardDiagnostic[];
} {
  const rejectUpgrade = (code: string, message: string,
                         status: "unsupported" | "rejected" = "rejected") => ({
    ok: false, documentText, status, changed: false,
    diagnostics: [{ code, path: "schemaVersion", message }] as CardDiagnostic[],
  });
  if (options.explicit !== true) {
    return rejectUpgrade("card_upgrade_not_explicit",
      "升级必须由用户**显式点击**触发，不做自动升级");
  }
  if (options.baseDocument !== undefined
    && options.baseDocument !== documentText) {
    return rejectUpgrade("card_upgrade_stale_draft",
      "草稿不是基于当前文档；请重新读取后再改（防止旧草稿覆盖新改动）");
  }
  const doc = parseDocument(documentText);
  if (doc === null) {
    return rejectUpgrade("card_document_invalid", "当前文档不是合法 JSON 对象");
  }
  const version = schemaVersionOf(doc);
  if (version === "") {
    return rejectUpgrade("card_version_missing", "缺少 schemaVersion");
  }
  if (version === CARD_SCHEMA_VERSION) {
    return { ok: true, documentText, status: "already_enabled",
             changed: false, diagnostics: [] };
  }
  // **已知的旧版本**才能升；`0.1.999` 形状像旧版本但没有契约目录
  if (!(KNOWN_CARD_SOURCE_VERSIONS as readonly string[]).includes(version)) {
    return rejectUpgrade("card_version_unsupported",
      `不支持的契约版本 ${version}：只从**已知的**更旧版本升到 `
      + `${CARD_SCHEMA_VERSION}，不会改写`, "unsupported");
  }
  return {
    ok: true,
    documentText: JSON.stringify({
      ...doc,
      schemaVersion: CARD_SCHEMA_VERSION,
      semanticVersion: CARD_SCHEMA_VERSION,
    }, null, 2),
    status: "upgraded",
    changed: true,
    diagnostics: [],
  };
}

/** 能升到 0.2.5 的**已知**旧版本（镜像 `packages/contracts/schema/rules-v1/`）。 */
export const KNOWN_CARD_SOURCE_VERSIONS = [
  "0.1.0", "0.1.1", "0.1.2", "0.1.3", "0.1.4",
  "0.1.5", "0.1.6", "0.1.7", "0.1.8", "0.1.9",
  "0.2.0", "0.2.1", "0.2.2", "0.2.3", "0.2.4",
] as const;
