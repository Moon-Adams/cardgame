/**
 * R84-1 验证：0.2.1 包能否通过**与 `handleValidateProject` 相同**的工程校验。
 *
 * 契约照 `tools/serve_editor.mjs`：`buildValidator(version).compile({$ref: schemaId})`。
 */
import { readFile } from "node:fs/promises";
import { join } from "node:path";
import { SUPPORTED_SCHEMA_VERSIONS, buildValidator, schemaDirFor } from
  "../../packages/project-model/src/rules-v1/validate.ts";

const PACKAGE_SCHEMA_FILE = "author-package.schema.json";

const pkg = {
  schemaVersion: "0.2.1", semanticVersion: "0.2.1",
  packageId: "r84-1-probe", revision: 1,
  definitions: [{ kind: "real_state", id: "game", fields: ["pc"] }],
  flows: [{ id: "main", states: ["s1", "s2"] }],
  queries: [{
    id: "q1",
    expression: {
      basis: "committed_state",
      nodes: [
        { id: "values", kind: "constant",
          type: { type: "bounded_set", itemType: "integer" },
          literal: { type: "bounded_set", value: [3, 5, 7] } },
        { id: "step", kind: "constant", type: { type: "integer" },
          literal: { type: "integer", value: 2 } },
        { id: "seq", kind: "tool", type: { type: "bool" },
          tool: "consecutive_numeric",
          args: [{ param: "values", from: "values" },
                 { param: "step", from: "step" }] },
      ],
      exits: [{ id: "go", flow: "main", state: "s1",
                condition: "seq", target: "s2" }],
    },
  }],
  events: [], invocations: [],
};

const problems = [];
const note = (s) => console.log(s);

/** 与 handleValidateProject 同一条路径。 */
async function validateLikeServer(document) {
  const declared = document.schemaVersion;
  if (!SUPPORTED_SCHEMA_VERSIONS.includes(declared)) {
    return { valid: false, why: `不支持的契约版本 ${declared}` };
  }
  const raw = await readFile(
    join(schemaDirFor(declared), PACKAGE_SCHEMA_FILE), "utf-8");
  const schemaId = JSON.parse(raw)?.$id;
  if (typeof schemaId !== "string" || !schemaId) {
    return { valid: false, why: "缺少 $id" };
  }
  try {
    const ajv = buildValidator(declared);
    const validate = ajv.compile({ $ref: schemaId });
    if (validate(document)) return { valid: true };
    return {
      valid: false,
      why: (validate.errors ?? []).slice(0, 4)
        .map((e) => `${e.instancePath || "/"} ${e.message}`).join("；"),
    };
  } catch (error) {
    return { valid: false, why: `校验器异常：${error.message}` };
  }
}

note("=== R84-1 工程版本入口 ===");
note(`SUPPORTED_SCHEMA_VERSIONS 含 0.2.1: ${
  SUPPORTED_SCHEMA_VERSIONS.includes("0.2.1")}`);

const ok021 = await validateLikeServer(pkg);
note(`0.2.1 合法包 → valid=${ok021.valid} ${ok021.why ?? ""}`);
if (!ok021.valid) problems.push(`0.2.1 合法包应通过：${ok021.why}`);

// 旧 0.2.0 仍可校验
const ok020 = await validateLikeServer({ ...pkg, schemaVersion: "0.2.0",
                                         semanticVersion: "0.2.0" });
note(`0.2.0 包 → valid=${ok020.valid} ${ok020.why ?? ""}`);
if (!ok020.valid) problems.push(`0.2.0 应仍通过：${ok020.why}`);

// 未知版本仍拒绝
const bad = await validateLikeServer({ ...pkg, schemaVersion: "9.9.9" });
note(`9.9.9 → valid=${bad.valid}（应 false）${bad.why ?? ""}`);
if (bad.valid) problems.push("未知版本必须被拒绝");

// 非法包仍被拒（例如缺 packageId）
const invalid = await validateLikeServer({ ...pkg, packageId: undefined });
note(`缺 packageId → valid=${invalid.valid}（应 false）`);
if (invalid.valid) problems.push("非法包必须被拒绝");

// 0.2.0 包里出现新工具 → 应被 schema 或校验拒（工具名不在目录不影响 schema，
// 这里只断言版本入口不越界）
note("");
if (problems.length > 0) {
  for (const p of problems) console.log("[FAIL]", p);
  process.exitCode = 1;
} else {
  console.log("PASS: R84-1 —— 0.2.1 工程校验入口生效（合法包通过、"
    + "旧 0.2.0 仍通过、未知版本与非法包仍拒绝）");
}
