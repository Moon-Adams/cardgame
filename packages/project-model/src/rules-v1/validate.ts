/** 契约校验与共享夹具判定（TypeScript 端，用 ajv Draft 2020-12）。 */

import { readFileSync, readdirSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { Ajv2020 } from "ajv/dist/2020.js";

/** 项目根（由本文件位置推导，不依赖 cwd）。 */
const __dirname = dirname(fileURLToPath(import.meta.url));
const ROOT = join(__dirname, "..", "..", "..", "..");

/**
 * 已发布的契约版本；0.1.x 冻结，0.2.0 / 0.2.1 为候选。
 *
 * R84-1（QA-EC08-NUM01）：0.2.1 必须在这里登记——
 * `SUPPORTED_TOOL_VERSIONS`（expression.ts）已含它，但工程校验漏了，
 * 导致实际下载的合法 0.2.1 包在 `/api/validate-project` 被拒、无法重导入。
 */
export const SUPPORTED_SCHEMA_VERSIONS = [
  "0.1.0", "0.1.1", "0.1.2", "0.1.3", "0.1.4",
  "0.1.5", "0.1.6", "0.1.7", "0.1.8", "0.1.9", "0.2.0", "0.2.1", "0.2.2",
  // R195-83：0.2.3 候选只多出可选 `event.trigger`；旧版本一旦出现 trigger
  // 必须给**显式升级**诊断，不能靠旧 schema 的 additionalProperties 放行新语义。
  "0.2.3",
  // R211-86：0.2.4 候选多出可选 `event.quota`（B 发布，frozen=false）。
  // 与 0.2.3 同一条纪律：旧版本一旦出现 quota，必须给**显式升级**诊断，
  // 由作者显式选择升级，**不静默执行**。
  "0.2.4",
  // R219-89：0.2.5 候选多出**物料属性**（`definition.body.cardAttributes`）
  // 与开局卡牌（`initialSetup.cards`）。同一条纪律：旧版本一旦出现这些字段，
  // 必须给**显式升级**诊断，由作者显式选择升级，**不静默执行**。
  "0.2.5",
  // 0.2.6 候选：卡牌字段从 `{type:"integer",default}` 扩成**有类型声明**
  // （`source`、`bool`/`enum`/`ref`/`bounded_set`、`integerMin/Max`、`enumValues`…）。
  // 同一条纪律：旧版本出现这些形状必须显式升级。
  "0.2.6",
  // 0.2.9 候选（frozen-for-implementation）：物料类别 `body.materialKind`、
  // 地图地点 `body.map.locations`、开局物料实例 `initialSetup.materials`。
  // 打开 0.2.9 工程时按包声明取本目录，编译产物带 `materialIndex`。
  "0.2.9", "0.2.11"
] as const;

export type SupportedSchemaVersion = (typeof SUPPORTED_SCHEMA_VERSIONS)[number];

/** 默认仍在 0.1.9（冻结）；需要 0.2.0 时用 `schemaDirFor("0.2.0")` 显式选择。 */
export const SCHEMA_DIR = join(ROOT, "packages", "contracts", "schema", "rules-v1", "0.1.9");

/** 按版本选择契约目录（EC-04-R1 版本入口）。 */
export function schemaDirFor(version: SupportedSchemaVersion): string {
  if (!SUPPORTED_SCHEMA_VERSIONS.includes(version)) {
    throw new Error(`unsupported schema version: ${version}`);
  }
  return join(ROOT, "packages", "contracts", "schema", "rules-v1", version);
}
export const FIXTURES_DIR = join(ROOT, "tests", "rules_v1", "fixtures", "contracts");

interface ManifestCase {
  id: string;
  fixture: string;
  schema: string;
  ref: string;
  expect: "valid" | "invalid";
}

interface CaseResult {
  id: string;
  expect: "valid" | "invalid";
  actual: "valid" | "invalid";
  errorCount: number;
}

export function buildValidator(version: SupportedSchemaVersion = "0.1.9"): Ajv2020 {
  // 显式选择契约版本；默认仍是冻结的 0.1.9，既有调用方行为不变。
  const directory = schemaDirFor(version);
  const ajv = new Ajv2020({ allErrors: true, strict: false });
  for (const file of readdirSync(directory)) {
    if (file.endsWith(".schema.json")) {
      const doc = JSON.parse(readFileSync(join(directory, file), "utf-8"));
      ajv.addSchema(doc);
    }
  }
  // **89 · 保存后打不开**：`author-package.schema.json` 会 `$ref` **版本目录之外**的
  // 格式定义（0.2.9 引用 `editor-material-appearance/1.0.0/appearance.schema.json`）。
  // 只加载版本目录时该引用无法解析，`/api/validate-project` 会把**合法工程**判为
  // `valid:false`，作者关闭页面后再打开就被挡住。
  // 这里把 `packages/contracts/schema` 下其它目录的格式定义一并注册：ajv 按 `$id`
  // 建索引，没被引用的不会参与校验，不会放宽任何判断。
  for (const doc of externalSchemas(directory)) {
    ajv.addSchema(doc);
  }
  return ajv;
}

/** 版本目录之外、可被 `$ref` 引用的格式定义。 */
function externalSchemas(versionDirectory: string): object[] {
  const root = join(ROOT, "packages", "contracts", "schema");
  const out: object[] = [];
  let entries: string[] = [];
  try {
    entries = readdirSync(root);
  } catch {
    return out;
  }
  for (const name of entries) {
    const sub = join(root, name);
    let files: string[] = [];
    try {
      files = readdirSync(sub);
    } catch {
      continue;
    }
    for (const file of files) {
      // 只走一层 `<产品>/<版本>/`；版本目录本身已在上一步加载。
      const dir = join(sub, file);
      if (dir === versionDirectory) continue;
      let inner: string[] = [];
      try {
        inner = readdirSync(dir);
      } catch {
        continue;
      }
      for (const schemaFile of inner) {
        if (!schemaFile.endsWith(".schema.json")) continue;
        try {
          out.push(JSON.parse(readFileSync(join(dir, schemaFile), "utf-8")));
        } catch {
          continue;
        }
      }
    }
  }
  return out;
}

export function runContractCases(): { passed: CaseResult[]; failed: CaseResult[] } {
  const ajv = buildValidator();
  const manifest = JSON.parse(readFileSync(join(FIXTURES_DIR, "manifest.json"), "utf-8")) as {
    cases: ManifestCase[];
  };
  const passed: CaseResult[] = [];
  const failed: CaseResult[] = [];
  for (const c of manifest.cases) {
    const fixture = JSON.parse(readFileSync(join(FIXTURES_DIR, c.fixture), "utf-8"));
    const schemaId = docId(c.schema);
    const target = c.ref === "#" ? schemaId : `${schemaId}${c.ref}`;
    const validate = ajv.compile({ $ref: target });
    const ok = validate(fixture);
    const actual: "valid" | "invalid" = ok ? "valid" : "invalid";
    const errorCount = validate.errors ? validate.errors.length : 0;
    const record: CaseResult = { id: c.id, expect: c.expect, actual, errorCount };
    (actual === c.expect ? passed : failed).push(record);
  }
  return { passed, failed };
}

function docId(fileName: string): string {
  const doc = JSON.parse(readFileSync(join(SCHEMA_DIR, fileName), "utf-8"));
  return doc.$id as string;
}
